"""Offline API-level regression tests. No model, HTTP, existing database, or real history."""
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from lab import Lab

QUESTION = "餐厅每晚都卖完，能从销量判断实际需求吗？"
EVENT = "热线工单只含接通记录。另有来电在等待时挂断。"
DIRECT = "当日增备菜品后，关门时仍有大量顾客在排队。"
SURPRISE = "异常：自助机明明显示有余票，现场却说已售罄。"
FOLLOWUP = "没有接通的来电会改变高峰排班吗？"


class ScriptedBrain:
    """An intentionally dumb test double. Never infer truth from the case names."""
    status = "ready"
    error = ""

    def __init__(self):
        self.calls = []
        self.fail_once = None
        self.accept = True
        self.before_return = {}
        self.corrupt_quote = False

    def __call__(self, op, **req):
        self.calls.append((op, req))
        fn = self.before_return.pop(op, None)
        if fn:
            fn()
        if self.fail_once == op:
            self.fail_once = None
            raise RuntimeError("模拟离线，稍后重试")
        if op == "question":
            return dict(title=req["text"][:26], h1="需求有限", h2="容量限制",
                        test="对比条件相近但容量不同的时段", cue="统计只覆盖被服务者",
                        prediction1="记录数不变", prediction2="记录数增加")
        if op == "observe":
            text = req["text"]
            q = "为什么线上和现场余票不一致？" if "异常" in text else ""
            return dict(cue="部分请求未进入汇总", question=q, quote=text[:15])
        if op == "route":
            n = len(req["questions"])
            return dict(index=0, admit=self.accept, axis1=5, axis2=5,
                        raw=[5] * n, enriched=[5] * n)
        if op == "connect":
            text = req["event"]["text"]
            return dict(related=True, mapping="等待离开与售罄离开都可能漏记",
                        limit="通话有独立呼叫流水，餐厅未必有",
                        probe="核对两边未被服务的请求",
                        quote="伪造的原文引用" if self.corrupt_quote else text[:15])
        if op == "deepen":
            return dict(gap="可能是定时促销影响了需求",signal="查看同日有无折扣",question="折扣力度会改变排队时长吗？")
        if op == "reflect":
            return dict(watch="限量取消后是否出现新购买",caution="可能是客流波动",question="是否有人提前离开？")
        if op == "ping":
            return {"ready": True}
        raise AssertionError("未约定的模型接口 " + repr(op))


class LabTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / "test.sqlite"
        self.brain = ScriptedBrain()
        self.lab = Lab(self.db, self.brain)

    def do(self, action, space="personal", **args):
        result = self.lab.action(dict(space=space, action=action, **args))
        self.assertTrue(result["ok"], result)
        return result

    def state(self, space="personal"):
        return self.lab.state(space)

    def drain(self, *, allow_error=False):
        for _ in range(40):
            if not self.lab.work_once():
                break
        else:
            self.fail("任务未收敛，可能出现重复排队")
        if not allow_error:
            self.assertFalse([j for j in self.state()["jobs"] if j["status"] == "error"],
                             self.state()["jobs"])

    def question(self):
        self.do("add", kind="question", text=QUESTION)
        self.drain()
        qs = self.state()["questions"]
        self.assertEqual(len(qs), 1)
        return qs[0]

    def find(self, qid):
        return next(q for q in self.state()["questions"] if q["id"] == qid)

    def linked(self, *, direct=False):
        qid = self.question()["id"]
        opts = dict(question_id=qid) if direct else {}
        self.do("add", kind="event", text=DIRECT if direct else EVENT, source="合成记录", **opts)
        self.drain()
        links = self.find(qid)["links"]
        self.assertEqual(len(links), 1)
        self.assertEqual(links[0]["kind"], "evidence" if direct else "analogy")
        self.assertEqual(links[0]["verdict"], "pending")
        return qid, links[0]

    def test_question_generated_and_restored(self):
        q = self.question()
        self.assertEqual(q["origin"], "user")
        for a,b in (("h1","h2"),("prediction1","prediction2")):
            self.assertTrue(q[a] and q[b])
            self.assertNotEqual(q[a], q[b])
        self.assertTrue(q["test"] and q["cue"])
        n = len(self.brain.calls)
        self.lab = Lab(self.db, self.brain)
        self.drain()
        self.assertEqual(self.find(q["id"])["test"], q["test"])
        self.assertEqual(len(self.brain.calls), n)

    def test_analogy_is_not_direct_evidence(self):
        qid, link = self.linked()
        self.assertTrue(link["quote"] and link["quote"] in EVENT)
        self.assertTrue(link["limit"] and link["probe"])
        for bad in ("supports1", "supports2", "inconclusive", "pending"):
            with self.assertRaises(ValueError):
                self.do("feedback", id=link["id"], verdict=bad)
        self.assertEqual(self.find(qid)["links"][0]["verdict"], "pending")
        self.do("feedback", id=link["id"], verdict="useful", note="可借鉴取证方法")
        self.do("branch", id=link["id"], text=FOLLOWUP)
        self.drain()
        children = [q for q in self.state()["questions"] if q["parent_id"] == qid]
        self.assertEqual(len(children), 1)
        self.assertEqual(children[0]["origin"], "branch")
        self.assertNotEqual(self.find(qid)["status"], "closed")

    def test_evidence_feedback_then_withdrawal(self):
        qid, link = self.linked(direct=True)
        self.do("feedback", id=link["id"], verdict="supports2", note="可继续观察")
        q = self.find(qid)
        self.assertEqual(q["links"][0]["verdict"], "supports2")
        self.assertTrue(q["history"])
        self.do("withdraw", id=link["event_id"])
        self.drain()
        self.lab = Lab(self.db, self.brain)
        self.assertNotIn(link["event_id"], [e["id"] for e in self.state()["events"]])
        self.assertNotIn(link["event_id"], [l["event_id"] for l in self.find(qid)["links"]])

    def test_spaces_isolated(self):
        qid, link = self.linked(direct=True)
        with self.assertRaises(ValueError):self.state("demo")
        with self.assertRaises(ValueError):
            self.do("feedback", space="demo", id=link["id"], verdict="supports2")
        with self.assertRaises(ValueError):
            self.do("withdraw", space="demo", id=link["event_id"])
        with self.assertRaises(ValueError):
            self.do("add", space="demo", kind="event", question_id=qid, text="跨区探针")
        self.assertEqual(self.find(qid)["links"][0]["verdict"], "pending")

    def test_skip_and_pause(self):
        qid = self.question()["id"]
        self.brain.accept = False
        self.do("add", kind="event", text=EVENT)
        self.drain()
        self.assertFalse(self.find(qid)["links"])
        self.assertNotIn("connect", [op for op,_ in self.brain.calls])
        self.do("status", id=qid, status="paused")
        self.assertEqual(self.find(qid)["status"], "paused")
        self.brain.accept = True
        self.do("add", kind="event", text="今日有顾客在排队时离开。")
        self.drain()
        self.assertFalse(self.find(qid)["links"])
        for new in ("waiting", "closed"):
            self.do("status", id=qid, status=new)
            self.assertEqual(self.find(qid)["status"], new)

    def test_repeat_does_not_duplicate(self):
        qid, link = self.linked()
        try:
            self.do("add", kind="event", text=EVENT, source="合成记录")
        except ValueError:
            pass
        self.lab.tick()
        self.lab.tick()
        self.drain()
        self.assertEqual([l["id"] for l in self.find(qid)["links"]], [link["id"]])
        self.assertEqual(sum(e["text"] == EVENT for e in self.state()["events"]), 1)

    def test_failed_task_is_retryable(self):
        self.brain.fail_once = "question"
        self.do("add", kind="question", text=QUESTION)
        self.drain(allow_error=True)
        failed = [j for j in self.state()["jobs"] if j["status"] == "error"]
        self.assertEqual(len(failed), 1)
        self.assertTrue(failed[0]["error"])
        self.do("retry", id=failed[0]["id"])
        self.drain()
        self.assertEqual(len(self.state()["questions"]), 1)
        self.assertTrue(self.state()["questions"][0]["test"])

    def test_new_question_from_anomaly(self):
        self.do("auto", enabled=True)
        self.assertTrue(self.state()["auto"])
        self.do("add", kind="event", text=SURPRISE)
        self.drain()
        self.lab.tick()
        self.drain()
        auto = [q for q in self.state()["questions"] if q["origin"] == "auto"]
        self.assertEqual(len(auto), 1)
        self.assertTrue(auto[0]["test"])
        with self.assertRaises(ValueError):
            self.do("add", kind="event", text=SURPRISE, question_id=auto[0]["id"])
        self.do("review")
        self.drain()
        self.assertFalse(self.find(auto[0]["id"])["links"])
        self.do("withdraw", id=self.state()["events"][0]["id"])
        self.assertFalse(self.state()["questions"])
        self.do("auto", enabled=False)
        self.assertFalse(self.state()["auto"])

    def tick_after(self, seconds):
        stamp = self.state()["last_scan"] + seconds
        with patch("lab.time.time", return_value=stamp):
            self.lab.tick()

    def test_review_later_when_event_precedes_question(self):
        self.do("add", kind="event", text=EVENT)
        self.drain()
        qid = self.question()["id"]
        self.do("auto", enabled=False)
        self.tick_after(601)
        self.assertFalse(self.state()["jobs"])
        self.do("auto", enabled=True)
        self.tick_after(599)
        self.assertFalse(self.state()["jobs"])
        self.tick_after(601)
        self.assertEqual(len(self.state()["jobs"]),1)
        self.lab = Lab(self.db, self.brain)
        self.drain()
        self.assertEqual(len(self.find(qid)["links"]), 1)
        self.tick_after(601)
        self.assertFalse(self.state()["jobs"])

    def test_review_daily_budget_expires(self):
        self.brain.accept = False
        for i in range(7):
            self.do("add", kind="event", text=f"第{i}天 " + EVENT)
        self.drain()
        self.question()
        for _ in range(7):
            self.tick_after(601)
            self.drain()
        def reviews():
            return [r["text"] for op,r in self.brain.calls if op == "route"]
        self.assertEqual(len(reviews()), 6)
        self.assertEqual(len(set(reviews())), 6)
        self.tick_after(86401)
        self.drain()
        self.assertEqual(len(set(reviews())), 7)

    def test_multiple_batches_respect_candidate_bound(self):
        self.brain.accept = False
        texts = {f"问题 {n} 是否和容量限制有关？" for n in range(17)}
        for t in sorted(texts):
            self.do("add", kind="question", text=t)
        self.drain()
        self.do("add", kind="event", text=EVENT)
        self.drain()
        for _ in range(4):
            self.do("review")
            self.drain()
        batches = [req["questions"] for op,req in self.brain.calls if op == "route"]
        self.assertTrue(all(1 <= len(items) <= 8 for items in batches))
        seen = [q["text"] for items in batches for q in items]
        self.assertCountEqual(seen, texts)

    def test_withdrawal_clears_dependent_branches_but_keeps_parent(self):
        qid, link = self.linked()
        self.do("feedback", id=link["id"], verdict="useful", note="相关批注")
        child = self.do("branch", id=link["id"], text=FOLLOWUP)["id"]
        self.drain()
        self.do("add", kind="event", question_id=child, text=DIRECT)
        self.drain()
        child_link = self.find(child)["links"][0]
        self.do("branch", id=child_link["id"], text="第二层分支是否还有遗漏？")
        self.do("withdraw", id=link["event_id"])
        self.drain()
        self.lab = Lab(self.db, self.brain)
        self.assertEqual([q["id"] for q in self.state()["questions"]], [qid])
        self.assertNotIn("相关批注", json.dumps(self.state(),ensure_ascii=False))
        self.assertFalse(self.find(qid)["links"])
        self.assertFalse(self.state()["jobs"])

    def test_withdraw_while_model_runs_does_not_resurrect(self):
        qid = self.question()["id"]
        eid = self.do("add", kind="event", text=EVENT)["id"]
        self.brain.before_return["connect"] = lambda: self.do("withdraw", id=eid)
        self.drain()
        self.assertFalse(self.brain.before_return)
        self.assertFalse(self.state()["events"])
        self.assertFalse(self.find(qid)["links"])

    def test_reject_non_verbatim_model_quote(self):
        qid = self.question()["id"]
        self.brain.corrupt_quote = True
        self.do("add", kind="event", text=EVENT)
        self.drain()
        self.assertIn("connect", [op for op,_ in self.brain.calls])
        self.assertFalse(self.find(qid)["links"])

    def test_repeated_feedback_idempotent_and_new_note_supersedes(self):
        qid, link = self.linked(direct=True)
        self.do("feedback", id=link["id"], verdict="supports1", note="第一观察")
        snapshot = self.find(qid)
        self.do("feedback", id=link["id"], verdict="supports1", note="第一观察")
        self.assertEqual(self.find(qid), snapshot)
        self.do("feedback", id=link["id"], verdict="inconclusive", note="证据不足")
        updated = self.find(qid)
        self.assertEqual(updated["links"][0]["verdict"], "inconclusive")
        self.assertIn("第一观察", json.dumps(updated["history"], ensure_ascii=False))
        self.assertIn("证据不足", json.dumps(updated["history"], ensure_ascii=False))

    def test_feedback_changed_during_reflection_discards_stale_result(self):
        qid, link = self.linked(direct=True)
        self.do("feedback", id=link["id"], verdict="supports2", note="排队人数增多")
        self.brain.before_return["reflect"] = lambda: self.do(
            "feedback", id=link["id"], verdict="inconclusive", note="时间段不同")
        self.assertTrue(self.lab.work_once())
        q = self.find(qid)
        self.assertEqual(q["links"][0]["verdict"], "inconclusive")
        self.assertNotIn("reflection", q["links"][0])
        self.assertNotIn("watch", q["next"])
        self.drain()
        drafts = [req for op,req in self.brain.calls if op == "reflect"]
        self.assertEqual(len(drafts), 2)
        self.assertIn("排队人数增多", drafts[0]["judgment"])
        self.assertIn("时间段不同", drafts[1]["judgment"])
        self.assertTrue(self.find(qid)["next"]["watch"])

    def test_withdraw_during_reflection_cancels_all_effects(self):
        qid, link = self.linked()
        self.do("feedback", id=link["id"], verdict="useful", note="摘记将被撤回")
        self.brain.before_return["reflect"] = lambda: self.do("withdraw", id=link["event_id"])
        self.drain()
        self.assertFalse(self.brain.before_return)
        self.lab = Lab(self.db, self.brain)
        self.assertIsNone(self.find(qid)["next"])
        self.assertFalse(self.find(qid)["links"])
        self.assertNotIn("摘记将被撤回", json.dumps(self.state(), ensure_ascii=False))
        self.assertFalse(self.state()["jobs"])

    def test_reflection_only_enriches_routing_until_withdrawn(self):
        qid, link = self.linked(direct=True)
        baseline = self.find(qid)["cue"]
        self.do("feedback", id=link["id"], verdict="supports2", note="核查增加供给的影响")
        self.drain()
        self.lab = Lab(self.db, self.brain)
        step = self.find(qid)["next"]
        self.assertEqual(step["link_id"], link["id"])
        self.assertTrue(step["watch"] and step["question"] and step["caution"])
        self.do("add", kind="event", text=EVENT)
        self.drain()
        route = next(req for op,req in self.brain.calls if op == "route")
        self.assertIn(step["watch"], route["questions"][0]["cue"])
        self.assertEqual(route["questions"][0]["text"], QUESTION)
        connect = next(req for op,req in self.brain.calls if op == "connect")
        self.assertEqual(connect["question"]["cue"], baseline)
        self.assertEqual(self.find(qid)["cue"], baseline)
        self.do("withdraw", id=link["event_id"])
        self.assertIsNone(self.find(qid)["next"])
        self.do("add", kind="event", text="游泳馆限流放开后入馆人数变化。")
        self.drain()
        routes = [req for op,req in self.brain.calls if op == "route"]
        self.assertEqual(len(routes), 2)
        self.assertEqual(routes[-1]["questions"][0]["cue"], baseline)

    def test_contradictory_evidence_reverts_to_prior_reflection_on_withdrawal(self):
        qid, first = self.linked(direct=True)
        self.do("feedback", id=first["id"], verdict="supports2")
        self.drain()
        prior = self.find(qid)["next"]
        second_id = self.do("add", kind="event", question_id=qid,
                            text="另一次加量当天有余菜，实际销量未变。")["id"]
        second = next(l for l in self.find(qid)["links"] if l["event_id"] == second_id)
        self.do("feedback", id=second["id"], verdict="supports1")
        self.drain()
        q = self.find(qid)
        self.assertEqual(q["next"]["link_id"], second["id"])
        self.assertIn("分歧", q["next"]["summary"])
        self.assertIn("1 条支持 A", q["next"]["summary"])
        self.assertIn("1 条支持 B", q["next"]["summary"])
        self.assertNotEqual(q["status"], "closed")
        self.do("withdraw", id=second_id)
        self.assertEqual(self.find(qid)["next"], prior)

    def test_grandchild_cannot_reuse_ancestor_observation(self):
        qid, link = self.linked()
        with self.assertRaises(ValueError):
            self.do("add", kind="event", question_id=qid, text=EVENT)
        child = self.do("branch", id=link["id"], text=FOLLOWUP)["id"]
        self.drain()
        self.assertEqual(self.find(child)["from_event"], link["event_id"])
        self.do("add", kind="event", question_id=child, text=DIRECT)
        child_link = self.find(child)["links"][0]
        grandchild = self.do("branch", id=child_link["id"], text="排队离开会漏计多少？")["id"]
        self.drain()
        self.assertEqual(self.find(grandchild)["parent_id"], child)
        self.assertEqual(self.find(grandchild)["from_event"], child_link["event_id"])
        drafts = [req["text"] for op,req in self.brain.calls if op == "question"]
        self.assertIn(EVENT, drafts[1])
        self.assertIn(DIRECT, drafts[2])
        with self.assertRaises(ValueError):
            self.do("add", kind="event", question_id=grandchild, text=EVENT)
        self.do("review")
        self.drain()
        self.assertFalse(self.find(grandchild)["links"])
        self.assertEqual(sum(op == "route" for op,_ in self.brain.calls), 1)

    def test_detached_evidence_stays_private_until_reassigned(self):
        qid, link = self.linked()
        child = self.do("branch", id=link["id"], text=FOLLOWUP)["id"]
        self.drain()
        # Withdraw while the observation is still queued. It must not spawn a new question.
        eid = self.do("add", kind="event", question_id=child, text=SURPRISE)["id"]
        self.do("withdraw", id=link["event_id"])
        self.drain()
        self.do("review")
        self.tick_after(601)
        self.drain()
        self.assertEqual([q["id"] for q in self.state()["questions"]], [qid])
        self.assertFalse(self.find(qid)["links"])
        self.assertTrue(self.state()["events"][0]["detached"])
        self.assertEqual(sum(op == "route" for op,_ in self.brain.calls), 1)
        reused = self.do("add", kind="event", question_id=qid, text=SURPRISE)
        self.assertEqual(reused["id"], eid)
        self.assertFalse(self.state()["events"][0]["detached"])
        self.assertEqual(self.find(qid)["links"][0]["kind"], "evidence")

    def test_deepen_once_and_confirm_child(self):
        qid = self.question()["id"]
        self.tick_after(601)
        self.do("deepen", id=qid)
        self.drain()
        self.assertEqual(len(self.state()["questions"]), 1)
        query = self.find(qid)["inquiry"]["question"]
        self.tick_after(601)
        self.do("deepen", id=qid)
        self.drain()
        self.assertEqual(sum(op == "deepen" for op,_ in self.brain.calls), 1)
        cid = self.do("fork", id=qid, text=query)["id"]
        self.drain()
        self.assertEqual(self.find(cid)["parent_id"],qid)
        self.assertIn(QUESTION,self.brain.calls[-1][1]["text"])

    def test_opt_out_or_pause_during_deepen(self):
        qid = self.question()["id"]
        self.tick_after(601)
        self.brain.before_return["deepen"] = lambda: self.do("auto",enabled=False)
        self.drain()
        self.assertNotIn("inquiry", self.find(qid))
        self.do("deepen",id=qid)
        self.brain.before_return["deepen"] = lambda: self.do("status",id=qid,status="paused")
        self.drain()
        self.assertNotIn("inquiry", self.find(qid))

    def test_withdraw_watch_during_routing(self):
        qid, link = self.linked(direct=True)
        self.do("feedback", id=link["id"], verdict="inconclusive")
        self.drain()
        self.brain.before_return["route"] = lambda: self.do("withdraw",id=link["event_id"])
        self.do("add", kind="event", text=EVENT)
        self.drain()
        self.assertFalse(self.find(qid)["links"])
        self.assertFalse(self.state()["events"][0]["checked"])
        self.do("review")
        self.drain()
        self.assertEqual(len(self.find(qid)["links"]),1)

    def test_no_retroactive_prediction(self):
        qid = self.do('add', kind='question', text=QUESTION)['id']
        self.do('add', kind='event', text=DIRECT, question_id=qid)
        lid = self.find(qid)['links'][0]['id']
        with self.assertRaises(ValueError):
            self.do('feedback', id=lid, verdict='supports2')
        self.drain()
        self.do('feedback', id=lid, verdict='supports2')

    def test_deepen_check_is_not_a_verdict(self):
        from brain import parse
        for signal in ("若变化同步发生则说明响应延迟","比较前30秒和后30秒"):
            raw = dict(gap="可能漏掉了时间差",signal=signal,question="时间差有多长？")
            with self.assertRaises(ValueError):
                parse('deepen',{'problem':'排队问题'},json.dumps(raw))
        raw['signal']="比较提示发布的时间与队伍开始变化的时间"
        self.assertEqual(parse('deepen',{'problem':'排队问题'},json.dumps(raw)),raw)

    def test_reject_bad_input(self):
        for kind, text in (("event"," "),("question",""),("other","x"),("event","字"*1501)):
            with self.subTest(kind=kind, length=len(text)), self.assertRaises(ValueError):
                self.do("add", kind=kind, text=text)
        with self.assertRaises(ValueError):
            self.do("add", space="other", kind="question", text=QUESTION)
        self.assertFalse(self.state()["events"])
        self.assertFalse(self.state()["questions"])


if __name__ == "__main__":
    unittest.main(verbosity=2)

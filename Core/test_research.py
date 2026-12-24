"""Agenda tests with a disposable DB and explicit clock. No server, MLX, or network."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from lab import Lab
import research


START = 1_800_000_000
QUESTION = '为什么图书馆延长了开放时间，借阅数却没有变化？'
OBS = '试点期间晚间借书柜未开放。'
NOTE = '单独查看晚间归还记录。'


class FakeBrain:
    status = 'ready'
    error = ''

    def __init__(self):
        self.prompts = []
        self.before_answer = None

    def __call__(self, op, **data):
        if op == 'question':
            return dict(title='借阅量为何不变？', cue='开放未必能使用', h1='晚间需求少', h2='配套未开放',
                        prediction1='开放后无增量', prediction2='开放后有增量', test='比较晚间开放记录')
        if op == 'observe':
            return dict(cue='服务存在限制', question='', quote=data['text'])
        if op in ('discuss', 'pursue'):
            self.prompts.append((op, json.loads(data['text'])))
            if self.before_answer:
                fn, self.before_answer = self.before_answer, None
                fn()
            return dict(title='再看一个限制条件', result='先排除统计口径不同。', limit='待核实', next='能否逐日核对？')
        raise AssertionError('unexpected model operation ' + op)


class ResearchTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.db = Path(tmp.name) / 'fictional.sqlite'
        self.brain = FakeBrain()
        self.reopen()
        self.sim = self.thread('simulation')['id']
        self.audit = self.thread('audit')['id']

    def reopen(self):
        self.lab = Lab(self.db, self.brain)
        research.initialize(self.lab)

    def raw(self):
        with self.lab.edit('personal', write=False) as d:
            return d['research']

    def thread(self, kind):
        return next(t for t in self.raw()['threads'] if t['kind'] == kind)

    def action(self, action, **body):
        return self.lab.action(dict(space='personal', action=action, **body))

    def command(self, command, **body):
        return self.action('research', command=command, **body)

    def question_with_evidence(self):
        qid = self.action('add', kind='question', text=QUESTION)['id']
        self.assertTrue(self.lab.work_once())
        eid = self.action('add', kind='event', text=OBS, question_id=qid)['id']
        self.assertTrue(self.lab.work_once())
        self.assertFalse(self.lab.state('personal')['jobs'])
        return qid, eid

    def test_real_simulation_then_same_topic_then_audit(self):
        self.assertTrue(research.pump(self.lab, START))
        first = self.thread('simulation')['posts'][0]
        self.assertEqual(first['key'], 'shared')
        self.assertIn('means', first['data'])
        self.assertEqual(first['read'], not first['meaningful'])
        self.assertFalse(self.thread('audit')['posts'])
        self.reopen()
        self.assertFalse(research.pump(self.lab, START + 89))
        self.assertTrue(research.pump(self.lab, START + 90))
        posts = self.thread('simulation')['posts']
        self.assertEqual(len(posts), 2)
        self.assertEqual(posts[0]['title'], first['next'])
        self.assertNotEqual(posts[0]['key'], first['key'])
        self.assertEqual(posts[1], first)
        due = START + 90 + 4 * 3600
        self.assertFalse(research.pump(self.lab, due - 1))
        self.assertTrue(research.pump(self.lab, due))
        audit = self.thread('audit')
        self.assertEqual(audit['id'], self.raw()['active_id'])
        self.assertEqual(audit['posts'][0]['key'], 'stages')
        self.assertIn('已知题', audit['posts'][0]['limit'])
        self.assertEqual(self.raw()['rounds'], [START, START+90, due])
        self.assertFalse(self.brain.prompts)

    def test_ui_snapshot_read_and_space_isolation(self):
        with self.assertRaises(ValueError):self.lab.state('demo')
        with self.assertRaises(ValueError):
            self.lab.action(dict(space='demo', action='research', command='enabled', value=False))
        with self.assertRaises(ValueError):
            self.command('enabled', value=1)
        self.assertTrue(self.raw()['enabled'])
        self.command('notify', value=False)
        self.assertFalse(self.raw()['notify'])
        self.command('advance', id=self.audit)
        self.assertTrue(self.lab.state('personal')['research']['busy'])
        self.assertTrue(research.pump(self.lab, START))
        view = self.lab.state('personal')['research']
        self.assertFalse(view['busy'])
        self.assertTrue(view['next_at'])
        self.assertFalse({'rounds', 'running', 'queue', 'seen', 'outreach'} & set(view))
        current = view['threads'][0]
        self.assertEqual(current['id'], self.audit)
        self.assertNotIn('data', current['posts'][0])
        self.assertIn('data', self.thread('audit')['posts'][0])
        self.assertFalse(current['posts'][0]['read'])
        self.command('read', id=self.audit)
        self.assertTrue(self.thread('audit')['posts'][0]['read'])
        self.command('notify', value=True)
        self.assertTrue(self.raw()['notify'])

    def test_manual_work_when_auto_off_resume_and_duplicate_guard(self):
        self.command('enabled', value=False)
        self.assertFalse(research.pump(self.lab, START))
        self.assertFalse(self.lab.state('personal')['research']['next_at'])
        self.command('advance', id=self.audit)
        with self.assertRaises(ValueError):
            self.command('advance', id=self.audit)
        self.command('pause', id=self.audit)
        self.assertFalse(research.pump(self.lab, START))
        with self.assertRaises(ValueError):
            self.command('advance', id=self.audit)
        self.command('resume', id=self.audit)
        self.command('advance', id=self.audit)
        self.assertTrue(research.pump(self.lab, START))
        self.assertFalse(self.raw()['rounds'])
        self.assertEqual(len(self.thread('audit')['posts']), 1)
        self.assertFalse(research.pump(self.lab, START + 86400))
        self.command('prefer', id=self.audit)
        self.command('enabled', value=True)
        self.assertTrue(research.pump(self.lab, START + 86400))
        self.assertEqual(len(self.raw()['rounds']), 1)

    def test_reply_keeps_original_results_and_resumes_experiment(self):
        self.command('enabled', value=False)
        self.command('advance', id=self.audit)
        self.assertTrue(research.pump(self.lab, START))
        original = self.thread('audit')['posts'][0]
        for invalid in ('   ', '字' * 1001):
            with self.assertRaises(ValueError):
                self.command('reply', id=self.audit, text=invalid)
        self.command('reply', id=self.audit, text=NOTE)
        with self.assertRaises(ValueError):
            self.command('reply', id=self.audit, text='重复发一条')
        self.assertTrue(research.pump(self.lab, START + 1))
        op, prompt = self.brain.prompts[-1]
        self.assertEqual(op, 'discuss')
        self.assertEqual(prompt['上次讨论'][-1]['内容'], NOTE)
        self.assertEqual(prompt['上次讨论'][-2]['内容'], original['result'][:420])
        self.assertEqual(prompt['原始材料'], {})
        self.command('advance', id=self.audit)
        self.assertTrue(research.pump(self.lab, START + 2))
        posts = self.thread('audit')['posts']
        self.assertEqual([p['kind'] for p in posts], ['audit', 'reply', 'user', 'audit'])
        self.assertEqual(posts[0]['title'], original['next'])
        self.assertEqual(posts[-1]['data'], original['data'])

    def test_manual_job_survives_restart_once(self):
        self.command('enabled', value=False)
        self.command('advance', id=self.audit)
        self.assertIsNotNone(research.claim(self.lab, START))
        self.assertIsNone(research.claim(self.lab, START + 1))
        self.reopen()
        self.reopen()
        self.assertTrue(research.pump(self.lab, START + 2))
        self.assertFalse(research.pump(self.lab, START + 3))
        self.assertEqual(len(self.thread('audit')['posts']), 1)

    def test_disabled_mid_automatic_experiment_discards_outcome(self):
        def interrupt(previous):
            self.command('enabled', value=False)
            return dict(key='discard', title='过期输出', design='测试', result='不得入库', limit='测试',
                        next='', meaningful=True, data={})
        with patch('experiments.next_experiment', side_effect=interrupt):
            self.assertTrue(research.pump(self.lab, START))
        self.assertFalse(self.raw()['enabled'])
        self.assertFalse(self.thread('simulation')['posts'])
        self.assertFalse(self.raw()['running'])
        self.assertFalse(research.pump(self.lab, START + 86400))

    def test_follow_no_repeat_then_withdraw_dependent_replies(self):
        self.command('enabled', value=False)
        qid, eid = self.question_with_evidence()
        tid = self.command('follow', id=qid)['id']
        self.assertTrue(research.pump(self.lab, START))
        op, prompt = self.brain.prompts[-1]
        self.assertEqual(op, 'pursue')
        self.assertEqual(prompt['原始材料']['text'], QUESTION)
        self.assertEqual(prompt['原始材料']['记录'][0]['内容'], OBS)
        self.assertEqual(self.thread('question')['posts'][0]['refs'], [eid])
        self.command('advance', id=tid)
        self.assertTrue(research.pump(self.lab, START + 1))
        self.assertEqual(len(self.brain.prompts), 1)
        self.command('reply', id=tid, text=NOTE)
        self.assertTrue(research.pump(self.lab, START + 2))
        self.command('advance', id=tid)
        self.action('withdraw', id=eid)
        thread = self.thread('question')
        self.assertEqual(thread['question_id'], qid)
        self.assertEqual([p['kind'] for p in thread['posts']], ['user'])
        self.assertEqual(thread['posts'][0]['result'], NOTE)
        self.assertFalse(research.pump(self.lab, START + 3))
        self.command('advance', id=tid)
        self.assertTrue(research.pump(self.lab, START + 4))
        self.assertEqual(self.brain.prompts[-1][1]['原始材料']['记录'], [])
        self.assertNotIn(OBS, json.dumps(self.brain.prompts[-1], ensure_ascii=False))

    def test_withdraw_during_inference_ignores_stale_result(self):
        qid, eid = self.question_with_evidence()
        self.command('follow', id=qid)
        self.brain.before_answer = lambda: self.action('withdraw', id=eid)
        self.assertTrue(research.pump(self.lab, START))
        self.assertFalse(self.thread('question')['posts'])
        self.assertIsNone(self.raw()['running'])
        self.assertFalse(self.lab.state('personal')['events'])

    def test_unrelated_withdrawal_during_reply_keeps_original_work(self):
        qid, eid = self.question_with_evidence()
        other = self.action('add', kind='question', text='为什么纸箱折叠后仍占用库房？')['id']
        self.assertTrue(self.lab.work_once())
        other_eid = self.action('add', kind='event', text='小号箱还未入库。', question_id=other)['id']
        self.assertTrue(self.lab.work_once())
        tid = self.command('follow', id=qid)['id']
        self.assertTrue(research.pump(self.lab, START))
        original = self.thread('question')['posts'][0]
        self.assertEqual(original['refs'], [eid])
        self.command('reply', id=tid, text=NOTE)
        self.brain.before_answer = lambda: self.action('withdraw', id=other_eid)
        self.assertTrue(research.pump(self.lab, START + 1))
        posts = self.thread('question')['posts']
        self.assertEqual([p['kind'] for p in posts], ['reply', 'user', 'hypothesis'])
        self.assertEqual(posts[-1], original)
        self.assertEqual([e['id'] for e in self.lab.state('personal')['events']], [eid])

    def test_opposing_evidence_promotes_question_once(self):
        qid, _ = self.question_with_evidence()
        self.action('add', kind='event', text='后一天借书柜已开，借阅量仍然不变。', question_id=qid)
        self.assertTrue(self.lab.work_once())
        links = self.lab.state('personal')['questions'][0]['links']
        for link, verdict in zip(links, ('supports1','supports2')):
            self.action('feedback', id=link['id'], verdict=verdict)
        self.assertTrue(research.pump(self.lab, START))
        self.assertEqual(self.thread('question')['question_id'], qid)
        self.assertEqual(self.brain.prompts[0][0], 'pursue')
        facts = self.brain.prompts[0][1]['原始材料']['记录']
        self.assertEqual({f['判断'] for f in facts}, {'supports1', 'supports2'})
        self.command('pause', id=self.sim)
        self.command('pause', id=self.audit)
        self.assertFalse(research.pump(self.lab, START + 4 * 3600))
        self.assertEqual(len([t for t in self.raw()['threads'] if t['question_id'] == qid]), 1)
        self.assertEqual(len(self.brain.prompts), 1)

    def test_terminal_simulation_clears_previous_question(self):
        terminal = dict(key='final', title='最后一项对照', design='测试', result='没有可区分的差异',
                        limit='合成示例', next='', meaningful=False, data={})
        with patch('experiments.next_experiment', return_value=terminal):
            self.assertTrue(research.pump(self.lab, START))
        t = self.thread('simulation')
        self.assertTrue(t['exhausted'])
        self.assertEqual(t['next'], '')
        self.assertNotEqual(self.raw()['active_id'], self.sim)
        self.assertTrue(research.pump(self.lab, START + 4 * 3600))
        self.assertEqual(self.raw()['active_id'], self.audit)

    def test_removing_source_of_branch_removes_entire_thread(self):
        qid, eid = self.question_with_evidence()
        link = self.lab.state('personal')['questions'][0]['links'][0]
        child = self.action('branch', id=link['id'], text='晚间有多少人只还书？')['id']
        self.assertTrue(self.lab.work_once())
        tid = self.command('follow', id=child)['id']
        self.assertTrue(research.pump(self.lab, START))
        self.command('reply', id=tid, text=NOTE)
        self.action('withdraw', id=eid)
        self.assertNotIn(tid, [t['id'] for t in self.raw()['threads']])
        self.assertNotIn(tid, [j['id'] for j in self.raw()['queue']])
        self.assertNotEqual(tid, self.raw()['active_id'])
        self.assertEqual([q['id'] for q in self.lab.state('personal')['questions']], [qid])

    def test_paused_source_stops_followed_question(self):
        self.command('enabled', value=False)
        qid, _ = self.question_with_evidence()
        tid = self.command('follow', id=qid)['id']
        self.action('status', id=qid, status='paused')
        self.assertEqual(self.thread('question')['status'], 'paused')
        self.assertFalse(research.pump(self.lab, START))
        with self.assertRaises(ValueError):
            self.command('resume', id=tid)
        self.action('status', id=qid, status='waiting')
        self.command('resume', id=tid)
        self.command('advance', id=tid)
        self.assertTrue(research.pump(self.lab, START + 1))
        self.assertEqual(len(self.thread('question')['posts']), 1)

    def test_rolling_budget_does_not_block_manual_work(self):
        with self.lab.edit('personal') as d:
            d['research']['rounds'] = [START - i for i in range(research.MAX_ROUNDS, 0, -1)]
        self.assertFalse(research.pump(self.lab, START))
        self.command('advance', id=self.audit)
        self.assertTrue(research.pump(self.lab, START + 1))
        self.assertEqual(len(self.raw()['rounds']), research.MAX_ROUNDS)
        self.assertTrue(research.pump(self.lab, START + 86401))
        self.assertEqual(self.raw()['rounds'], [START + 86401])


if __name__ == '__main__':
    unittest.main()

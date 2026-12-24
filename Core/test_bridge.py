"""Exercise the public-research bridge against disposable SQLite files only.

No service, network, model or notification is used. A selection records an intent,
not delivery. All clock boundaries use local wall time as the bridge does.
"""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from datetime import datetime
from io import StringIO
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import bridge
from lab import Lab, find
import research


NOON = datetime(2026, 6, 3, 12).timestamp()
DAY = 86400
SIX_HOURS = 6 * 3600
SECRET = '虚构私人记录不应出现在摘要'


class BridgeTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.db = root / 'openintp.sqlite3'
        self.stop = root / 'stopped'
        # Also isolate the defaults, so CLI tests cannot reach a running installation.
        overrides = patch.multiple(bridge, DATA=root, STOP=self.stop)
        overrides.start()
        self.addCleanup(overrides.stop)
        self.lab = Lab(self.db, None)
        research.initialize(self.lab)
        ids = {t['kind']:t['id'] for t in self.raw()['threads']}
        self.sim, self.audit = ids['simulation'], ids['audit']

    def raw(self):
        with self.lab.edit('personal', write=False) as d:
            return d['research']

    def command(self, command, **args):
        return self.lab.action(dict(space='personal', action='research', command=command, **args))

    def brief(self, stamp=NOON):
        with bridge.database(self.db).edit('personal', write=False) as d:
            return bridge.snapshot(d, stamp)

    def mark(self, pid, stamp=NOON):
        with bridge.database(self.db).edit('personal') as d:
            return bridge.mark(d, pid, stamp)

    def post(self, tid, kind=None, stamp=NOON, meaningful=True, result='模拟观察'):
        with self.lab.edit('personal') as d:
            t = find(d['research']['threads'], tid)
            p = research.add_post(d, t, kind or t['kind'], '对照问题', result,
                                  design='固定到达次序', limit='虚构', meaningful=meaningful)
            p['created'] = research.iso(stamp)
            return p['id']

    def publish(self, stamp=NOON, **overrides):
        body = dict(thread=self.sim, title='阅读摘记', design='对比两种提示方式',
                    result='模拟里有等待差异。', limit='仅为测试材料', next='换一批数据再试？',
                    meaningful=True, url='https://example.org/article?id=1')
        body.update(overrides)
        with patch.object(research, 'now', return_value=research.iso(stamp)):
            with bridge.database(self.db).edit('personal') as d:
                return bridge.publish(d, body, stamp)

    def test_stop_file_blocks_all_cli_paths_without_opening_database(self):
        self.stop.touch()
        with patch.object(bridge, 'database', side_effect=AssertionError('database opened while stopped')):
            for op in ('brief', 'publish', 'select'):
                output = StringIO()
                with patch('sys.argv', ['bridge.py', op]), redirect_stdout(output):
                    bridge.main()
                self.assertEqual(json.loads(output.getvalue()), {'enabled':False})

    def test_cli_roundtrip_preserves_inflight_jobs(self):
        # Reinitializing Lab on the same file would reset a live job to "queued".
        self.lab.action(dict(space='personal', action='add', kind='question', text=SECRET))
        with self.lab.edit('personal') as d:
            d['jobs'][0]['status'] = 'running'
        def cli(*args, payload=None):
            output = StringIO()
            with patch('sys.argv', ['bridge.py', *args]), redirect_stdout(output), \
                 patch('sys.stdin', StringIO(json.dumps(payload))), \
                 patch.object(bridge.time, 'time', return_value=NOON), \
                 patch.object(research, 'now', return_value=research.iso(NOON)):
                bridge.main()
            self.assertNotIn(SECRET, output.getvalue())
            return json.loads(output.getvalue())
        source = dict(thread=self.sim, title='公开题示例', design='合成对照', result='两次方向一致',
                      limit='没有实际来源', next='扩大对照吗？', meaningful=True, url='https://example.org/a')
        stored = cli('publish', payload=source)
        self.assertEqual(cli('brief')['candidate']['post']['id'], stored['stored'])
        self.assertEqual(cli('select', str(stored['stored']))['selected'], stored['stored'])
        self.assertIsNone(cli('brief')['candidate'])
        with self.lab.edit('personal', write=False) as d:
            self.assertEqual(d['jobs'][0]['status'], 'running')
            self.assertEqual(len(d['research']['outreach']), 1)

    def test_disabled_rejects_existing_candidate_and_import(self):
        pid = self.post(self.sim)
        self.command('enabled', value=False)
        self.assertEqual(self.brief(), {'enabled':False})
        with self.assertRaises(ValueError):
            self.mark(pid)
        with self.assertRaises(ValueError):
            self.publish()
        self.assertEqual(self.raw()['outreach'], [])
        self.assertEqual(self.raw()['seen'], [])

    def test_paused_and_muted_preexisting_posts_not_replayed(self):
        pid = self.post(self.sim)
        self.command('pause', id=self.sim)
        self.assertNotIn(self.sim, [t['id'] for t in self.brief()['topics']])
        with self.assertRaises(ValueError):
            self.publish(thread=self.sim)
        with self.assertRaises(ValueError):
            self.mark(pid)
        self.command('resume', id=self.sim)
        self.assertIsNone(self.brief()['candidate'])
        pid = self.post(self.sim, result='下一次模拟')
        self.command('notify', value=False)
        brief = self.brief()
        self.assertTrue(brief['enabled'])
        self.assertFalse(brief['may_contact'])
        self.assertIsNone(brief['candidate'])
        with self.assertRaises(ValueError):
            self.mark(pid)
        self.post(self.sim, result='关闭提醒期间的发现')
        self.command('notify', value=True)
        self.assertIsNone(self.brief()['candidate'])
        fresh = self.post(self.sim, result='重新开启之后')
        self.assertEqual(self.brief()['candidate']['post']['id'], fresh)

    def test_local_quiet_hours_rechecked_at_selection(self):
        stamp = lambda h, m: datetime(2026, 6, 3, h, m).timestamp()
        pid = self.post(self.sim, stamp=stamp(7, 0))
        for h, m, allowed in [(8,59,False), (9,0,True), (20,59,True), (21,0,False), (23,59,False)]:
            with self.subTest(hour=h, minute=m):
                brief = self.brief(stamp(h,m))
                self.assertEqual(brief['may_contact'], allowed)
                self.assertEqual(bool(brief['candidate']), allowed)
                if not allowed:
                    with self.assertRaises(ValueError):
                        self.mark(pid, stamp(h,m))
        self.assertFalse(self.raw()['outreach'])

    def test_public_only_even_if_private_text_is_newer_and_marked_meaningful(self):
        safe = self.post(self.sim)
        qid = self.lab.action(dict(space='personal', action='add', kind='question', text=SECRET))['id']
        tid = self.command('follow', id=qid)['id']
        self.post(tid, 'hypothesis', result=SECRET)
        for kind in ('user', 'reply', 'hypothesis'):
            self.post(self.sim, kind, result=SECRET)
        with self.lab.edit('personal') as d:
            t = find(d['research']['threads'], self.sim)
            t.update(next=SECRET, reason=SECRET)
            find(t['posts'], safe).update(data={'internal':SECRET}, refs=[qid], private_note=SECRET)
        brief = self.brief()
        self.assertNotIn(SECRET, json.dumps(brief, ensure_ascii=False))
        self.assertNotIn(tid, [t['id'] for t in brief['topics']])
        self.assertEqual(brief['candidate']['post']['id'], safe)
        self.assertEqual([p['id'] for t in brief['topics'] for p in t['notes']], [safe])
        with self.assertRaises(ValueError):
            self.publish(thread=tid)

    def test_read_stale_and_nonmeaningful_records_cannot_be_selected(self):
        self.post(self.sim, stamp=NOON - 3 * DAY)
        self.post(self.sim, meaningful=False)
        self.assertIsNone(self.brief()['candidate'])
        pid = self.post(self.audit, stamp=NOON - 3 * DAY + 1)
        self.assertEqual(self.brief()['candidate']['post']['id'], pid)
        self.command('read', id=self.audit)
        with self.assertRaises(ValueError):
            self.mark(pid)
        self.assertFalse(self.raw()['outreach'])

    def test_select_exactly_one_with_rolling_cooldown_and_no_repeat(self):
        other = self.post(self.audit)
        chosen = self.post(self.sim)
        self.assertEqual(self.brief()['candidate']['post']['id'], chosen)
        with self.assertRaises(ValueError):
            self.mark(other)
        self.assertEqual(self.mark(chosen)['selected'], chosen)
        self.assertEqual([x['post'] for x in self.raw()['outreach']], [chosen])
        self.assertIsNone(self.brief(NOON + DAY - 1)['candidate'])
        with self.assertRaises(ValueError):
            self.mark(other, NOON + DAY - 1)
        self.assertEqual(self.brief(NOON + DAY)['candidate']['post']['id'], other)
        with self.assertRaises(ValueError):
            self.mark(chosen, NOON + DAY)
        self.assertEqual(self.mark(other, NOON + DAY)['selected'], other)
        self.assertIsNone(self.brief(NOON + 2*DAY)['candidate'])
        self.assertEqual([x['status'] for x in self.raw()['outreach']], ['selected', 'selected'])

    def test_concurrent_selects_cannot_consume_twice(self):
        pid = self.post(self.sim)
        def select(_):
            try:
                return self.mark(pid)['selected']
            except ValueError:
                return None
        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertCountEqual(pool.map(select, range(2)), [pid, None])
        self.assertEqual(len(self.raw()['outreach']), 1)

    def test_publish_branch_persists_one_source_and_enforces_six_hour_spacing(self):
        stored = self.publish(branch='另一个合成场景')
        self.assertNotEqual(stored['thread'], self.sim)
        t = find(self.raw()['threads'], stored['thread'])
        self.assertEqual((t['kind'], t['parent']), ('reading', self.sim))
        self.assertTrue(t['review_source'])
        self.assertEqual(t['posts'][0]['kind'], 'source')
        self.assertEqual(self.brief()['candidate']['post']['id'], stored['stored'])
        self.assertFalse(self.brief(NOON + SIX_HOURS - 1)['may_research'])
        before = self.raw()
        update = dict(url='https://example.org/article?id=2', result='对照结果不同', meaningful=False)
        with self.assertRaises(ValueError):
            self.publish(NOON + SIX_HOURS - 1, **update)
        self.assertEqual(before, self.raw())
        self.assertTrue(self.brief(NOON + SIX_HOURS)['may_research'])
        self.publish(NOON + SIX_HOURS, **update)
        self.assertEqual(len(self.raw()['seen']), 2)
        self.assertEqual(self.brief(NOON + SIX_HOURS)['candidate']['post']['id'], stored['stored'])

    def test_duplicate_source_or_conclusion_cannot_change_state(self):
        self.publish(url='https://export.arxiv.org/pdf/2601.12345v2.pdf')
        before = self.raw()
        retry_at = NOON + SIX_HOURS
        for url in ('https://arxiv.org/abs/2601.12345v3#page=4',
                    'https://www.arxiv.org/abs/2601.12345/?utm_source=test'):
            with self.assertRaises(ValueError):
                self.publish(retry_at, url=url, result='改写后的另一段文字')
        with self.assertRaises(ValueError):
            self.publish(retry_at, url='https://example.org/different', result='模拟里，有等待差异！')
        self.assertEqual(before, self.raw())

    def test_url_normalization_keeps_article_id_but_ignores_tracking(self):
        original = bridge.canonical('https://example.org/article?id=1')
        for suffix in ('?utm_source=test&id=1', '?id=1&utm_campaign=test#section'):
            self.assertEqual(bridge.canonical('https://www.example.org/article/' + suffix), original)
        self.assertNotEqual(bridge.canonical('https://example.org/article?utm_source=test&id=2'), original)

    def test_invalid_source_rejected_before_persisting_anything(self):
        before = self.raw()
        for url in ('http://example.org', 'https://test.local/paper', 'https://localhost/paper',
                    'https://127.0.0.1/article', 'https://192.168.1.1/paper',
                    'https://user:pass@example.org/article', 'https://example.org:8080/paper'):
            with self.subTest(url=url), self.assertRaises(ValueError):
                self.publish(url=url)
        with self.assertRaises(ValueError):
            self.publish(meaningful='yes')
        self.assertEqual(self.raw(), before)


if __name__ == '__main__':
    unittest.main()

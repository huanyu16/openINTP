from pathlib import Path
import tempfile,unittest
from desktop import Desktop
from engine import Brain
import research


class TestDesktop(unittest.TestCase):
    def setUp(self):
        folder=tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path=Path(folder.name)/'lab.sqlite3'
        self.d=Desktop(self.path,Brain())

    def test_guide_survives_restart_and_never_grants_consent(self):
        self.assertFalse(self.d.summary()['onboarded'])
        self.assertFalse(self.d.summary()['notify'])
        self.assertTrue(research.pump(self.d.lab))
        self.assertEqual(self.d.summary()['unread'],1)
        self.assertIsNone(self.d.summary()['candidate'])
        self.d.handle(dict(op='onboarded'))
        reopened=Desktop(self.path,Brain())
        self.assertTrue(reopened.handle(dict(op='state',space='personal'))['desktop']['onboarded'])
        self.assertTrue(reopened.summary()['onboarded'])
        self.assertFalse(reopened.summary()['notify'])
        self.assertEqual(reopened.summary()['unread'],1)

    def test_atomic_quick_question(self):
        body=dict(space='personal',action='quick',text='为什么有空位还要排队？')
        one=self.d.handle(dict(op='action',body=body))
        self.assertEqual(self.d.handle(dict(op='action',body=body))['id'],one['id'])
        data=self.d.handle(dict(op='export',space='personal'))
        self.assertNotIn('desktop',data)
        self.assertEqual(len(data['questions']),1)
        self.assertEqual(data['research']['active_id'],one['id'])
        self.assertTrue(data['research']['busy'])
        self.assertEqual(len(data['jobs']),1)
        with self.assertRaises(ValueError):
            self.d.handle(dict(op='action',body=dict(body,space='demo',text='不该留在示例区')))

    def test_cannot_bypass_consent_or_send_stale_post(self):
        self.d.handle(dict(op='onboarded'))
        with self.assertRaises(ValueError):
            self.d.handle(dict(op='action',body=dict(space='personal',action='research',command='notify',value=True)))
        research.pump(self.d.lab)
        self.d.handle(dict(op='setNotify',enabled=True))
        self.assertTrue(self.d.summary()['notify'])
        self.assertIsNone(self.d.summary()['candidate'])

    def test_cancelled_work_resumes_with_no_fabricated_failure(self):
        def cancel(*args,**kwargs):
            self.d.stop.set()
            raise RuntimeError('cancelled')
        self.d.lab.brain=cancel
        result=self.d.handle(dict(op='action',body=dict(space='personal',action='quick',text='一条私人问题')))
        self.assertNotIn('私人',self.d.summary()['topic'])
        self.d.lab.work_once()
        with self.d.lab.edit('personal',False) as d:self.assertEqual(d['jobs'][0]['status'],'running')
        self.d.stop.clear()
        research.pump(self.d.lab)
        with self.d.lab.edit('personal',False) as d:self.assertEqual(d['research']['running']['id'],result['id'])
        reopened=Desktop(self.path,Brain())
        with reopened.lab.edit('personal',False) as d:
            self.assertEqual(d['jobs'][0]['status'],'queued')
            self.assertEqual(d['research']['queue'][0]['id'],result['id'])

    def test_reminder_reserved_exactly_once_and_released_on_error(self):
        import bridge
        from unittest.mock import patch
        from datetime import datetime
        self.d.handle(dict(op='onboarded'))
        self.d.handle(dict(op='setNotify',enabled=True))
        stamp=datetime.now().replace(hour=12).timestamp()
        with patch.object(bridge.time,'time',return_value=stamp):
            research.pump(self.d.lab)
            p=self.d.summary()['candidate']['post']['id']
            self.assertEqual(self.d.handle(dict(op='reserve',id=p))['selected'],p)
            with self.assertRaises(ValueError):self.d.handle(dict(op='reserve',id=p))
            self.d.handle(dict(op='release',id=p))
            self.assertEqual(self.d.summary()['candidate']['post']['id'],p)
            self.d.handle(dict(op='reserve',id=p))
            self.assertIsNone(self.d.summary()['candidate'])

    def test_only_personal_data_is_created_and_old_examples_are_ignored(self):
        import sqlite3
        from contextlib import closing
        with closing(sqlite3.connect(self.path)) as db, db:
            self.assertEqual(db.execute("select name from workspaces").fetchall(),[('personal',)])
            db.execute("insert into workspaces values ('demo','legacy-obsolete-fixture')")
        reopened=Desktop(self.path,Brain())
        for op in ('export','state'):
            with self.assertRaises(ValueError):reopened.handle(dict(op=op,space='demo'))
        personal=reopened.handle(dict(op='export',space='personal'))
        self.assertEqual(personal['questions'],[])
        self.assertEqual(personal['events'],[])
        self.assertFalse(reopened.lab.work_once())
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("select body from workspaces where name='demo'").fetchone()[0],'legacy-obsolete-fixture')

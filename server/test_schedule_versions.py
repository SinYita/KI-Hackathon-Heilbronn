import sqlite3
import unittest
from uuid import uuid4
from schedule_workflow import Command, VersionConflict, Workflow, WorkflowError


class RevisionTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.workflow = Workflow(self.db)
        self.course = dict(title='German A1', teacher='t3', room='Online',
                           time='17:15-20:30', ue=4, dates=['2027-10-20'])

    def call(self, **fields):
        with self.db:
            return self.workflow.execute(Command(**fields))

    def test_two_windows_and_retries(self) -> None:
        a = dict(action='describe',description='German A1',preview_id=uuid4(),
                 confirmation_id=uuid4(),base_version=0,courses=[self.course])
        review = self.call(**a)
        self.assertEqual(self.call(**a)['id'],review['id'])
        for key in (a['confirmation_id'],uuid4()):
            with self.assertRaises(VersionConflict):
                self.call(**(a | dict(confirmation_id=key,courses=[self.course | dict(dates=['2027-10-21'])])))
        correction = self.course | dict(sheet='Course request',row=1,evidence='Calendar and resources confirmed')
        draft_cmd = dict(action='schedule_workbook',id=review['id'],confirmation_id=uuid4(),
                         base_version=0,corrections=[correction])
        draft = self.call(**draft_cmd)
        self.assertEqual(self.call(**draft_cmd)['id'],draft['id'])
        edit = draft_cmd | dict(confirmation_id=uuid4(),corrections=[correction | dict(dates=['2027-10-22'])])
        with self.assertRaises(VersionConflict):
            self.call(**edit)
        latest = self.call(**(edit | dict(base_version=1)))
        with self.assertRaises(VersionConflict):
            self.call(action='publish',id=draft['id'])
        published = self.call(action='publish',id=latest['id'],base_version=2)
        self.assertEqual(published['sessions'][0]['start'][:10],'2027-10-22')
        self.assertEqual(self.call(action='get',id=published['id']),published)
        with self.assertRaises(VersionConflict):
            self.call(**(edit | dict(base_version=2,confirmation_id=uuid4())))

    def test_blocked_publish_does_not_consume_version(self) -> None:
        review = self.call(action='describe',description='unconfirmed',courses=[self.course])
        partial = self.call(action='schedule_workbook',id=review['id'])
        with self.assertRaises(WorkflowError):
            self.call(action='publish',id=partial['id'])
        self.assertEqual(self.call(action='get',id=partial['id'])['status'],'draft')
        self.assertEqual(self.call(action='get',id=review['id'])['version'],1)

    def test_conflicting_adoption_remains_read_only(self) -> None:
        request = dict(action='describe',description='Two classes',preview_id=uuid4(),confirmation_id=uuid4(),
                       courses=[self.course,self.course | dict(title='German A2', teacher='Planung 3')])
        with self.assertRaisesRegex(ValueError,'overlaps'):
            self.call(**request)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM plans').fetchone()[0],0)
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM confirmations').fetchone()[0],0)

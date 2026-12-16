from __future__ import annotations
import sqlite3
import unittest
from unittest.mock import patch
from datetime import datetime, timezone, tzinfo
from pathlib import Path

from annual_settlement import workbook_comparison
from deputat_preview import WorkbookPreview
from schedule_workflow import Workflow, Command, WorkflowError, VersionConflict


class AfterWinter(datetime):
    @classmethod
    def now(cls, tz: tzinfo | None = None) -> 'AfterWinter':
        return cls(2029,1,1,tzinfo=timezone.utc).astimezone(tz)


class AnnualTests(unittest.TestCase):
    def setUp(self) -> None:
        clock = patch('schedule_workflow.datetime',AfterWinter)
        clock.start()
        self.addCleanup(clock.stop)
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        self.workflow = Workflow(db)
        course = dict(title='German A1',teacher='Planung 3',room='Online',time='17:15-20:30',
                      ue=4,dates=['2027-12-20','2028-01-10'])
        review = self.call('describe',description='Winter course',courses=[course])
        draft = self.call('schedule_workbook',id=review['id'],corrections=[dict(**course,sheet='Course request',
                          row=1,evidence='Timetable and availability confirmed')])
        self.plan = self.call('publish',id=draft['id'])
        self.actuals = {s['id']:dict(status='completed',date=s['start'][:10],teacher=s['teacher'],ue=4)
                        for s in self.plan['sessions']}

    def call(self, action: str, **fields: object) -> dict:
        with self.workflow.db:
            return self.workflow.execute(Command(action=action,**fields))

    def test_cross_year_date_shift_and_pending(self) -> None:
        self.actuals[next(iter(self.actuals))]['date']='2028-01-03'
        result=self.call('settle',id=self.plan['id'],actuals=self.actuals)
        self.assertEqual([(r['year'],r['planned'],r['actual']) for r in result['settlement']],[(2027,4,0),(2028,4,8)])
        for r in result['settlement']:
            self.assertEqual((r['target'],r['carry'],r['status']),(None,None,'pending'))
        self.assertEqual(result['status'],'published')
        with self.assertRaises(VersionConflict):
            self.call('settle',id=self.plan['id'],actuals=self.actuals)
        self.assertEqual(self.call('get',id=self.plan['id']),result)

    def test_substitution_and_zero_confirmations(self) -> None:
        self.actuals[list(self.actuals)[1]].update(teacher='t2',ue=3)
        result=self.call('settle',id=self.plan['id'],actuals=self.actuals)
        self.assertEqual([(r['teacher'],r['year'],r['planned'],r['actual']) for r in result['settlement']],
                         [('t2',2028,0,3),('t3',2027,4,4),('t3',2028,4,0)])
        decisions = {}
        for r in result['settlement']:
            decisions.setdefault(r['teacher'],{})[r['year']] = dict(target=0,target_source='Approved test target',
                carry=0,carry_rule='Test policy: no transfer to the next year.')
        settled=self.call('settle',id=self.plan['id'],actuals=self.actuals,annual_decisions=decisions,settlement_version=1)
        self.assertEqual(settled['status'],'settled')
        self.assertTrue(all(row['carry']==0 and row['source_target'] is None for row in settled['settlement']))

    def test_unconfirmed_workbook_values_and_ist(self) -> None:
        with (Path(__file__).resolve().parents[1]/'deputat.xlsx').open('rb') as f:
            sheets=WorkbookPreview(False).read(f)
        rows=workbook_comparison({'sheets':sheets})
        year=[r for r in rows if r['year']==2027]
        self.assertEqual((sum(r['ist'] for r in year),sum(r['course_total'] for r in year)),(4980,5036))
        self.assertEqual([(r['sheet'],r['difference']) for r in year if r['difference']],[('Planung1',40),('Planung 7',16)])
        self.assertTrue(all(r['outside_sum'] for r in year if r['difference']))
        from annual_settlement import reconcile
        from schedule_workflow import Actual
        result=reconcile(self.plan,{k:Actual(**v) for k,v in self.actuals.items()},{},rows)
        p7=next(r for r in result if r['teacher']=='t7' and r['year']==2027)
        self.assertEqual((p7['source_target'],p7['source_carry'],p7['target'],p7['carry'],p7['status']),(879,-3,None,None,'pending'))

    def test_partial_confirmation_preserves_another_year(self) -> None:
        saved=self.call('settle',id=self.plan['id'],actuals=self.actuals)
        decision=dict(target=4,target_source='Annual allocation',carry=0,carry_rule='No transfer under approved rule')
        for year in (2027,2028):
            saved=self.call('settle',id=self.plan['id'],actuals=self.actuals,settlement_version=saved['settlement_version'],
                            annual_decisions={'t3':{year:decision}})
        self.assertEqual(saved['status'],'settled')
        self.assertEqual([r['target'] for r in saved['settlement']],[4,4])

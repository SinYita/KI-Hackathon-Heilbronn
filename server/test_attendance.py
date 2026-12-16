import copy
from datetime import datetime, timezone, tzinfo
import sqlite3
import unittest
from unittest.mock import patch
from typing import Optional

from attendance import synchronize_attendance
from schedule_workflow import Command, Workflow, WorkflowError


class AttendanceTests(unittest.TestCase):
    def test_end_time_boundary_and_berlin_summer_offset(self) -> None:
        plan = dict(status='published', sessions=[dict(id='winter',teacher='t3',start='2027-01-04T09:00:00',end='2027-01-04T09:45:00',ue=1),
            dict(id='summer',teacher='t3',start='2027-07-05T09:00:00',end='2027-07-05T09:45:00',ue=1)])
        original = copy.deepcopy(plan)
        before = synchronize_attendance(plan,datetime(2027,1,4,8,44,59,tzinfo=timezone.utc))
        self.assertFalse(before['actuals'])
        ended = synchronize_attendance(plan,datetime(2027,1,4,8,45,tzinfo=timezone.utc))
        self.assertEqual(ended['actuals']['winter']['ue'],1)
        self.assertNotIn('summer',ended['actuals'])
        repeated = synchronize_attendance(ended,datetime(2027,1,4,8,46,tzinfo=timezone.utc))
        self.assertEqual(repeated,ended)
        summer = synchronize_attendance(ended,datetime(2027,7,5,7,45,tzinfo=timezone.utc))
        self.assertEqual(summer['actuals']['summer']['status'],'completed')
        self.assertEqual(plan,original)

    def test_cancelled_and_manual_records_are_never_overwritten(self) -> None:
        actual = dict(status='cancelled',date='2026-12-31',teacher='t3',ue=0)
        plan = dict(status='published', sessions=[dict(id='cancelled',teacher='t3',start='2026-12-31T09:00:00',end='2026-12-31T09:45:00',ue=4)],actuals={'cancelled':actual})
        result = synchronize_attendance(plan,datetime(2028,1,1,tzinfo=timezone.utc))
        self.assertEqual(result['actuals']['cancelled'],actual)
        self.assertEqual((result['attendance'][0]['planned'],result['attendance'][0]['actual']),(4,0))
        self.assertEqual(result['attendance'][0]['cancelled'],1)


    def test_manual_substitution_is_counted_for_the_actual_teacher_and_year(self) -> None:
        plan = dict(status='published', sessions=[dict(id='moved',teacher='t3',start='2027-12-31T09:00:00',end='2027-12-31T12:15:00',ue=4)],
                    actuals={'moved':dict(status='completed',date='2028-01-03',teacher='t2',ue=3)})
        result = synchronize_attendance(plan,datetime(2028,2,1,tzinfo=timezone.utc))
        rows = {(row['teacher'],row['year']):row for row in result['attendance']}
        self.assertEqual((rows[('t3',2027)]['planned'],rows[('t3',2027)]['actual']),(4,0))
        self.assertEqual((rows[('t2',2028)]['actual'],rows[('t2',2028)]['completed']),(3,1))


class FrozenClock(datetime):
    @classmethod
    def now(cls, tz: Optional[tzinfo] = None) -> datetime:
        value = datetime(2026,12,3,12,tzinfo=timezone.utc)
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)


class PublishedCalendarTests(unittest.TestCase):
    def setUp(self) -> None:
        clock = patch('schedule_workflow.datetime', FrozenClock)
        clock.start()
        self.addCleanup(clock.stop)
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.workflow = Workflow(self.db)
        self.course = dict(title='German A1',teacher='t3',room='Online',ue=1,time='05:30-06:15',dates=['2026-11-02','2026-11-09','2027-01-04'])

    def call(self, action: str, **fields: object) -> dict:
        if action in ('cancel_sessions','cancel_published_sessions'):
            fields.setdefault('actor', dict(id='test-admin',name='Test Scheduler'))
        with self.db:
            return self.workflow.execute(Command(action=action,**fields))

    def publish(self, description: str = 'Attendance test', **changes: object) -> dict:
        course = dict(self.course,**changes)
        source = self.call('describe',description=description,courses=[course])
        draft = self.call('schedule_workbook',id=source['id'],corrections=[dict(**course,row=1,sheet='Course request',evidence='Synthetic calendar and resources confirmed')])
        self.assertFalse(draft.get('actuals'))
        return self.call('publish',id=draft['id'])

    def test_completed_after_end_and_cross_year_totals_persist(self) -> None:
        published = self.publish()
        rows = {r['year']:r for r in published['attendance']}
        self.assertEqual((rows[2026]['planned'],rows[2026]['actual'],rows[2026]['completed']),(2,2,2))
        self.assertEqual((rows[2027]['planned'],rows[2027]['actual'],rows[2027]['scheduled']),(1,0,1))
        self.assertEqual(self.call('get',id=published['id']),published)
        saved = self.call('published_calendar')['plans'][0]
        self.assertEqual([s['status'] for s in saved['sessions']],['completed','completed','scheduled'])
        self.assertTrue(all(s['teacher_id']=='t3' for s in saved['sessions']))

    def test_cancel_completed_and_future_is_idempotent(self) -> None:
        published = self.publish()
        first,last = published['sessions'][0]['id'],published['sessions'][-1]['id']
        cancelled = self.call('cancel_sessions',id=published['id'],session_ids=[first,last])
        repeated = self.call('cancel_sessions',id=published['id'],session_ids=[first,last])
        self.assertEqual(repeated,cancelled)
        self.assertEqual(cancelled['attendance_version'],published['attendance_version']+1)
        self.assertTrue(all(cancelled['actuals'][key]['ue']==0 for key in (first,last)))
        self.assertEqual(sum(r['planned'] for r in cancelled['attendance']),3)
        self.assertEqual(sum(r['actual'] for r in cancelled['attendance']),1)
        self.assertEqual([s['ue'] for s in cancelled['sessions']],[1,1,1])

    def test_parallel_names_stay_distinct_and_draft_is_excluded(self) -> None:
        first = self.publish('Parallel A')
        second = self.publish('Parallel B',teacher='t1')
        self.call('describe',description='Unpublished',courses=[self.course])
        plans = self.call('published_calendar')['plans']
        self.assertEqual({p['id'] for p in plans},{first['id'],second['id']})
        self.assertEqual(len(plans),2)

    def test_automatic_records_can_be_settled_without_manual_status_entry(self) -> None:
        published = self.publish(dates=['2026-11-02','2026-11-09'])
        settled = self.call('settle',id=published['id'],actuals=published['actuals'],annual_decisions={'t3':{2026:dict(target=2,target_source='Approved test target',carry=0,carry_rule='No transfer under test policy')}})
        self.assertEqual(settled['status'],'settled')
        self.assertEqual(settled['settlement'][0]['actual'],2)
        self.assertTrue(all(a['automatic'] for a in settled['actuals'].values()))
        corrected = self.call('cancel_sessions',id=settled['id'],session_ids=[settled['sessions'][0]['id']])
        self.assertEqual(corrected['status'],'published')
        self.assertEqual(corrected['settlement'][0]['actual'],1)
        self.assertEqual(corrected['settlement'][0]['status'],'pending')
        self.assertEqual(corrected['settlement_history'][-1]['settlement'][0]['actual'],2)
        self.assertEqual(sum(r['planned'] for r in corrected['attendance']),2)

    def test_bulk_cancellation_is_atomic_across_plans(self) -> None:
        first = self.publish('Atomic A')
        second = self.publish('Atomic B',teacher='t1')
        with self.assertRaises(WorkflowError):
            self.call('cancel_published_sessions',cancellations={first['id']:[first['sessions'][0]['id']],second['id']:['missing-session']})
        self.assertEqual(self.call('get',id=first['id'])['actuals'][first['sessions'][0]['id']]['status'],'completed')
        self.call('cancel_published_sessions',cancellations={first['id']:[first['sessions'][0]['id']],second['id']:[second['sessions'][0]['id']]})
        for plan in (first,second):
            self.assertEqual(self.call('get',id=plan['id'])['actuals'][plan['sessions'][0]['id']]['status'],'cancelled')

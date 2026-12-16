"""Cross-plan and attendance rules at the scheduling entry point."""
from __future__ import annotations
from typing import Any
import sqlite3
import unittest
from unittest.mock import patch
from deputat_preview import WorkbookPreview
from qualifications import ROOT
from workbook_schedule import WorkbookScheduler
from schedule_workflow import Command, Workflow, VersionConflict


class RegistrarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.db = sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.w = Workflow(self.db)
        self.actor = dict(id='registrar', name='Test Registrar')

    def request(self, action: str, **args: Any) -> dict[str, Any]:
        with self.db:
            return self.w.execute(Command(action=action, actor=self.actor, **args))

    def draft(self, name: str, teacher: str = 't3', room: str = 'Aula',
              time: str = '09:00-10:30', dates: tuple[str,...] = ('2032-05-03',)) -> str:
        course = dict(title='German A1 '+name, teacher=teacher, room=room, time=time, ue=2, dates=dates)
        review = self.request('describe',description=name,courses=[course])
        draft = self.request('schedule_workbook',id=review['id'],corrections=[
            dict(**course,row=1,sheet='Course request',evidence='Confirmed by test registrar')])
        return draft['id']

    def test_holiday_rechecked_for_import_and_old_draft(self) -> None:
        with self.assertRaisesRegex(ValueError,'2028-12-25 is closed'):
            self.draft('Christmas',dates=('2028-12-25',))
        # Simulate a pre-fix draft saved while only the 2027 calendar was available.
        with patch('allocation.is_public_holiday',return_value=False):
            old = self.draft('Legacy',dates=('2028-12-25',))
        with self.assertRaisesRegex(ValueError,'2028-12-25 is closed'):
            self.request('publish',id=old)
        self.assertEqual(self.request('get',id=old)['status'],'draft')
        self.assertEqual(self.request('published_calendar')['plans'],[])

    def test_two_drafts_compete_for_one_teacher(self) -> None:
        a, b = self.draft('A'), self.draft('B','Planung 3','Annex','10:00-11:30')
        first = self.request('publish',id=a)
        with self.assertRaisesRegex(ValueError,'Teacher conflict'):
            self.request('publish',id=b)
        self.assertEqual(self.request('get',id=b)['status'],'draft')
        self.request('cancel_sessions',id=a,session_ids=[first['sessions'][0]['id']])
        self.assertEqual(self.request('publish',id=b)['status'],'published')

    def test_room_and_adjacent_or_online(self) -> None:
        self.request('publish',id=self.draft('A'))
        with self.assertRaisesRegex(ValueError,'Room conflict'):
            self.request('publish',id=self.draft('B','t1',' aula '))
        self.request('publish',id=self.draft('C','t1','Aula','10:30-12:00'))
        for who in ('t1','t3'):
            self.request('publish',id=self.draft('Remote '+who,who,'Online','14:00-15:30'))

    def test_partial_correction_preserves_future_and_rejects_stale(self) -> None:
        plan = self.request('publish',id=self.draft('Partial',dates=('2020-05-04','2032-05-03')))
        past, future = plan['sessions']
        correction = dict(id=plan['id'],attendance_version=plan['attendance_version'],
                          actuals={past['id']:dict(status='completed',teacher='t1',ue=1,date='2020-05-04')})
        updated = self.request('correct_attendance',**correction)
        self.assertEqual(updated['actuals'][past['id']]['teacher'],'t1')
        self.assertNotIn(future['id'],updated['actuals'])
        with self.assertRaises(VersionConflict):
            self.request('correct_attendance',**correction)
        with self.assertRaisesRegex(ValueError,'end'):
            self.request('correct_attendance',id=plan['id'],attendance_version=updated['attendance_version'],
                         actuals={future['id']:dict(status='completed',teacher='t3',ue=2,date='2032-05-03')})
        self.assertEqual(self.request('get',id=plan['id']),updated)


    def test_future_cannot_be_settled_as_completed(self) -> None:
        plan = self.request('publish',id=self.draft('Unfinished'))
        item = plan['sessions'][0]
        with self.assertRaisesRegex(ValueError,'end time'):
            self.request('settle',id=plan['id'],actuals={
                item['id']:dict(status='completed',teacher='t3',ue=2,date='2032-05-03')})
        self.assertEqual(self.request('get',id=plan['id']),plan)

    def test_change_is_atomic_and_rechecks_room_and_version(self) -> None:
        plan = self.request('publish',id=self.draft('Move',dates=('2032-05-03','2032-05-10')))
        a,b = [dict(plan=plan['id'],session=s['id'],expected_start=s['start'],expected_teacher='t3')
               for s in plan['sessions']]
        with self.assertRaisesRegex(ValueError,'Room conflict'):
            self.request('change_sessions',changes=[dict(a,weeks=1),dict(b,teacher='t1')])
        self.assertEqual(self.request('get',id=plan['id']),plan)
        # 17 May 2032 is Whit Monday. Neither part of the change may be committed.
        with self.assertRaisesRegex(ValueError,'holiday'):
            self.request('change_sessions',changes=[dict(a,teacher='t1'),dict(b,weeks=1)])
        self.assertEqual(self.request('get',id=plan['id']),plan)
        changes = [dict(a,teacher='t1'),dict(b,weeks=2)]
        self.assertEqual(self.request('change_sessions',changes=changes)['changed'],2)
        with self.assertRaisesRegex(ValueError,'changed'):
            self.request('change_sessions',changes=changes)
        with self.assertRaisesRegex(ValueError,'changed'):
            self.request('cancel_published_sessions',changes=[b],cancellations={plan['id']:[b['session']]})
        after = self.request('get',id=plan['id'])
        self.assertEqual(after['sessions'][0]['teacher'],'t1')
        self.assertEqual(after['sessions'][1]['start'][:10],'2032-05-24')
        self.assertEqual(len(after['changes']),2)
        with self.assertRaisesRegex(ValueError,'Teacher conflict'):
            self.request('publish',id=self.draft('Collision','t1','Online'))

    def test_teacher_cannot_overwrite_a_newer_edit(self) -> None:
        info = dict(firstName='Test',lastName='Registrar',quota=500,color='#448899',
                    preferredDays=[1,3],languages=['German'])
        saved = self.request('save_teacher',id='t3',teacher_details=info)
        self.assertEqual(saved['details']['revision'],1)
        with self.assertRaisesRegex(ValueError,'another window'):
            self.request('save_teacher',id='t3',teacher_details=dict(info,quota=300))
        self.request('publish',id=self.draft('Original'))
        with self.assertRaisesRegex(ValueError,'Teacher conflict'):
            self.request('publish',id=self.draft('Alias','Test Registrar','Online'))

    def test_resaved_workbook_keeps_aim_review_by_course(self) -> None:
        with (ROOT / 'deputat.xlsx').open('rb') as stream:
            sheets = WorkbookPreview(False).read(stream)
        p5 = next(s for s in sheets if s['sheet']=='Planung 5')
        moved = next(r for r in p5['courses'] if r['row']==18)
        moved['row'] = 35
        p5['courses'].append(dict(moved,row=18,title='A different course'))
        rows = WorkbookScheduler().rows(dict(sheets=sheets,sha256='re-saved'))
        self.assertEqual([(r['sheet'],r['row']) for r in rows if r['aim_pending']],
                         [('Planung 5',35),('Planung 5',19),('Planung 5',20),('Planung 7',17)])

    def test_reject_ue_that_will_not_fit(self) -> None:
        with self.assertRaisesRegex(ValueError,'too short'):
            self.draft('Overfull',time='09:00-09:45')

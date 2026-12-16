"""Teacher calendars, race protection, publication and CP-SAT integration."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from datetime import date
import os
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from threading import Barrier
from typing import Any
import unittest
from unittest.mock import patch
from uuid import uuid4

from availability import Availability, DatedHours
from schedule_preview import preview
from schedule_workflow import Command, Workflow


class AvailabilityTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name)/'availability.db'
        env = patch.dict(os.environ, PLANBAR_SCHEDULE_DB=str(self.path))
        env.start()
        self.addCleanup(env.stop)

    def call(self, action: str, user: str='admin', **params: Any) -> dict[str, Any]:
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            return Workflow(db).execute(Command(action=action,actor=dict(id=user,name=user),
                actor_role='admin' if user=='admin' else 'teacher',staff_ids=['t1','t3'],**params))

    def test_scoped_updates_and_effective_dates(self) -> None:
        baseline = [dict(day=1,start='09:00',end='13:00')]
        afternoon = [dict(day=1,start='13:00',end='17:00')]
        off = [dict(first='2033-01-03',last='2033-01-03',start='10:00',end='11:00')]
        def save(version, **edit):
            return self.call('save_availability','t1',base_version=version,availability=edit)
        save(0, weekly=baseline, leave=[])
        save(1, effective='2033-01-17', weekly=None)
        save(2, effective='2033-01-10', weekly=afternoon)
        with self.assertRaisesRegex(ValueError,'another window'):
            save(2,scope='leave',leave=off)
        saved = save(3,scope='leave',leave=off)
        rule = Availability.model_validate(saved['availability'])
        first,second,third = (date(2033,1,n) for n in (3,10,17))
        self.assertTrue(rule.permits(first,540,600))
        self.assertFalse(rule.permits(first,600,660))
        self.assertFalse(rule.permits(first,780,840))
        self.assertFalse(rule.permits(second,540,600))
        self.assertTrue(rule.permits(second,780,840))
        self.assertTrue(rule.permits(third,540,600))
        self.assertTrue(rule.permits(third,780,840))
        with self.assertRaisesRegex(ValueError,'scheduled teaching hours'):
            save(4, weekly=baseline, leave=[])
        with self.assertRaisesRegex(ValueError,'past'):
            save(4, effective='2001-01-01',weekly=[])
        with self.assertRaises(ValueError):
            save(4, scope='leave',leave=[],weekly=None)
        with self.assertRaises(ValueError):
            save(4, effective='2033-01-17',weekly=afternoon*2)
        with self.assertRaises(ValueError):
            save(4, remove='2001-01-01')
        updated = save(4,effective='2033-01-10',weekly=[])
        self.assertEqual(len(updated['availability']['changes']),2)
        self.assertTrue(updated['availability']['leave'])
        updated = save(5,remove='2033-01-10')
        self.assertEqual(updated['availability']['changes'],[dict(effective='2033-01-17',weekly=None)])
        restored = Availability.model_validate(updated['availability'])
        self.assertTrue(restored.permits(second,540,600))
        self.assertFalse(restored.permits(second,780,840))
        self.assertFalse(restored.permits(first,600,660))
        self.assertEqual(save(6,scope='leave',leave=[])['availability']['changes'],updated['availability']['changes'])

    def test_temporary_hours_expire_and_do_not_overwrite_prior_hours(self) -> None:
        profile = self.call('get_availability','t1')['profile']
        self.assertEqual(profile['name'], 'Lena Hoffmann')
        self.assertIn('English',profile['levels'])
        morning = [dict(day=1,start='09:00',end='13:00')]
        self.call('save_availability','t1',base_version=0,availability=dict(effective='2033-01-03',weekly=morning))
        params = dict(base_version=1,availability=dict(effective='2033-01-10',through='2033-01-17',weekly=[]))
        check = self.call('get_availability','t1',**params)
        self.assertEqual(self.call('get_availability','t1')['version'],1)
        with self.assertRaisesRegex(ValueError,'own availability'):
            self.call('get_availability','t3',id='t1',**params)
        saved = self.call('save_availability','t1',hours_review=check['hours_review'],**params)
        rule = Availability.model_validate(saved['availability'])
        self.assertEqual([rule.permits(date(2033,1,n),540,600) for n in (3,10,17,24)], [True,False,False,True])
        self.assertFalse(rule.permits(date(2033,1,24),840,900))
        for start,end in [('2033-01-11',None),('2033-01-09','2033-01-10'),('2033-01-28','2033-01-27')]:
            with self.assertRaises(ValueError):
                self.call('get_availability','t1',base_version=2,availability=dict(effective=start,through=end,weekly=[]))
        self.assertEqual(self.call('get_availability','t1')['availability'],saved['availability'])

    def test_shorten_an_active_temporary_period(self) -> None:
        today = date(2033,1,12)
        rule = Availability(weekly=None, leave=[], changes=[
            DatedHours(effective=date(2033,1,10),through=date(2033,1,31),weekly=[])])
        revised = rule.edited(DatedHours(effective=today,through=date(2033,1,15),weekly=[]),today)
        self.assertFalse(revised.permits(date(2033,1,11),540,600))
        self.assertFalse(revised.permits(date(2033,1,15),540,600))
        self.assertTrue(revised.permits(date(2033,1,16),540,600))

    def test_future_hours_apply_to_each_occurrence(self) -> None:
        self.call('save_availability','t1',base_version=0,availability=dict(
            effective='2033-01-10',weekly=[dict(day=1,start='11:00',end='13:00')]))
        fields=dict(language='English',level='A1',start='2033-01-03',end='2033-01-10',frequency=1,
                    weekdays=[1],window='09:00-10:30',duration=90,ue=2,interactive=True)
        self.assertFalse(preview(dict(conditions=fields,calendar=dict(rooms=['Aula'])))['options'])
        fields['window']='09:00-13:00'
        choices=preview(dict(conditions=fields,calendar=dict(rooms=['Aula'])))
        self.assertEqual(choices['options'][0]['courses'][0]['time'],'11:00-12:30')

    def test_calendar_boundaries(self) -> None:
        day = date(2033,1,3)
        rules = Availability.model_validate(dict(weekly=[
            dict(day=1,start='09:00',end='10:00'),dict(day=1,start='10:00',end='12:00'),
            dict(day=1,start='13:00',end='17:00')], leave=[
            dict(first='2033-01-03',last='2033-01-03',start='14:00',end='15:00')]))
        self.assertTrue(rules.permits(day,540,720))
        self.assertFalse(rules.permits(day,719,781))
        self.assertTrue(rules.permits(day,780,840))
        self.assertTrue(rules.permits(day,900,930))
        self.assertFalse(rules.permits(day,839,901))
        self.assertFalse(rules.permits(date(2033,1,4),540,600))
        self.assertFalse(Availability(weekly=[],leave=[]).permits(day,540,600))
        self.assertTrue(Availability(weekly=None,leave=[]).permits(day,540,600))

    def test_leave_and_invalid_ranges(self) -> None:
        rules = Availability.model_validate(dict(weekly=None,leave=[
            dict(first='2032-12-31',last='2033-01-02'),
            dict(first='2033-01-04',last='2033-01-06',start='13:00',end='11:00')]))
        for day in (date(2032,12,31),date(2033,1,1),date(2033,1,2),date(2033,1,5)):
            self.assertFalse(rules.permits(day,780,840))
        self.assertTrue(rules.permits(date(2033,1,4),720,780))
        self.assertTrue(rules.permits(date(2033,1,6),660,720))
        for bad in [dict(first='2033-01-03',last='2033-01-01'),
                    dict(first='2033-01-01',last='2033-01-01',start='10:00')]:
            with self.assertRaises(ValueError):
                Availability.model_validate(dict(weekly=None,leave=[bad]))
        with self.assertRaisesRegex(ValueError,'overlap'):
            Availability.model_validate(dict(weekly=[dict(day=1,start='09:00',end='12:00')]*2,leave=[]))

    def test_isolation_and_stale_tabs(self) -> None:
        with self.assertRaises(ValueError):
            self.call('get_availability','t3',id='t1')
        with self.assertRaises(ValueError):
            self.call('get_availability','admin')
        gate=Barrier(2)
        def save(day: int) -> int:
            gate.wait(timeout=5)
            try:
                self.call('save_availability','t1',base_version=0,
                          availability=dict(weekly=[dict(day=day,start='09:00',end='11:00')],leave=[]))
                return day
            except ValueError as exc:
                self.assertIn('another window',str(exc))
                return 0
        with ThreadPoolExecutor(2) as pool:
            outcomes=list(pool.map(save,[1,2]))
        self.assertEqual(outcomes.count(0),1)
        stored=self.call('get_availability','t1')
        self.assertEqual(stored['availability']['weekly'][0]['day'],max(outcomes))
        self.assertEqual(stored['version'],1)
        retry=self.call('save_availability','t1',base_version=0,availability=stored['availability'])
        self.assertEqual(retry,stored)
        self.assertIsNone(self.call('get_availability','t3')['availability']['weekly'])

    def test_recurring_and_selected_preview(self) -> None:
        self.call('save_availability','t1',base_version=0,availability=dict(
            weekly=[dict(day=1,start='09:00',end='13:00')],leave=[
                dict(first='2033-01-10',last='2033-01-10',start='09:30',end='10:30')]))
        calendar=dict(rooms=['Aula'])
        fields=dict(language='English',level='A1',start='2033-01-03',end='2033-01-10',frequency=1,
                    weekdays=[1],window='09:00-13:00',duration=90,ue=2,interactive=True)
        choices=preview(dict(conditions=fields,calendar=calendar))
        course=choices['options'][0]['courses'][0]
        self.assertEqual(course['time'],'10:30-12:00')
        self.assertEqual(len(course['dates']),2)
        self.assertFalse(preview(dict(previous=[course],calendar=calendar))['blockers'])
        self.assertTrue(preview(dict(previous=[dict(course,time='09:00-10:30')],calendar=calendar))['blockers'])
        self.assertTrue(preview(dict(previous=[dict(course,time='09:00-10:30')]))['blockers'])
        blocked=preview(dict(conditions=dict(fields,window='09:00-10:30'),calendar=calendar))
        self.assertEqual(blocked['options'],[])

    def test_new_leave_after_draft_and_substitution(self) -> None:
        course=dict(title='German A1',teacher='Planung 3',room='Online',ue=2,dates=['2033-01-03'],time='09:00-10:30')
        review=self.call('describe',description='Test',courses=[course])
        draft=self.call('schedule_workbook',id=review['id'],corrections=[dict(**course,row=1,
                        sheet='Course request',evidence='Test resources confirmed')])
        away=dict(weekly=None,leave=[dict(first='2033-01-03',last='2033-01-04')])
        self.call('save_availability','t3',base_version=0,availability=away)
        with self.assertRaisesRegex(ValueError,'unavailable'):
            self.call('publish',id=draft['id'])
        self.assertEqual(self.call('get',id=draft['id'])['status'],'draft')
        self.call('save_availability','t3',base_version=1,availability=dict(weekly=None,leave=[]))
        plan=self.call('publish',id=draft['id'])
        s=plan['sessions'][0]
        ticket=self.call('ticket_create','t3',ticket=dict(key=str(uuid4()),kind='substitute',reason='Leave',
            sessions=[dict(plan=plan['id'],session=s['id'],expected_start=s['start'],expected_teacher='t3',teacher='t1')]))
        reply=self.call('ticket_reply','t1',id=ticket['id'],item_index=0,decision='accepted')
        self.call('save_availability','t1',base_version=0,availability=away)
        with self.assertRaisesRegex(ValueError,'unavailable'):
            self.call('ticket_decide',id=ticket['id'],decision='approved',base_version=reply['version'])
        self.assertEqual(self.call('get',id=plan['id'])['sessions'],plan['sessions'])

    def test_pinned_workbook_and_resource_review(self) -> None:
        day = '2033-01-03'
        window = [[day+'T09:00', day+'T10:30']]
        resource = dict(skills=['German A1'], available=window, annual_target={2033: 2})
        resources = dict(teachers={'t3': resource, 't4': resource},
                         rooms={'Online': dict(capacity=12, available=window)})
        course = dict(title='German A1', teacher='Planung 3', room='Online', ue=2, dates=[day], time='09:00-10:30')
        review = self.call('describe', description='Test', courses=[course])
        self.call('save_availability', 't3', base_version=0,
                  availability=dict(weekly=None, leave=[dict(first=day, last=day)]))
        with self.assertRaisesRegex(ValueError, 'Teacher conflict'):
            self.call('schedule_workbook', id=review['id'], corrections=[
                dict(**course, row=1, sheet='Course request', evidence='Confirmed resource')])
        row = dict(sheet='Course request', row=1, dates=[day], ue=2, evidence='Confirmed', skill='A1', size=6)
        result = self.call('review_and_solve', id=review['id'], reviewed=[row], resources=resources)
        self.assertEqual(result['sessions'][0]['teacher'], 't4')

"""Regression cases for CP-SAT through the actual preview and workbook commands."""
from __future__ import annotations

from base64 import b64encode
from datetime import date
from io import BytesIO
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
from typing import Any
import unittest
from unittest.mock import patch

from openpyxl import Workbook
from ortools.sat.python import cp_model

from schedule_options import Calendar, Conditions, schedule_options
from schedule_workflow import Command, Workflow
from workbook_schedule import WorkbookScheduleError


class AllocationTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / 'school.sqlite3'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.workflow = Workflow(self.db)
        self.command('record_credential', credential=dict(teacher='t3',language='English',level='A1',
                                                         source='https://example.org/credentials/3'))
        for key in ('t1', 't3'):
            self.command('save_teacher', id=key, teacher_details=dict(firstName='Teacher', lastName=key,
                         quota=100, color='#abcdef', languages=['English'], preferredDays=[1, 2, 3, 4, 5]))

    def command(self, action: str, **fields: Any) -> dict[str, Any]:
        with self.db:
            return self.workflow.execute(Command(action=action, actor=dict(id='admin', name='Test'), **fields),
                                         reviewer='Test reviewer')

    def upload(self, *rows: tuple[str, str, str, str]) -> str:
        book = Workbook()
        sheet = book.active
        sheet.title = 'Winter'
        sheet.append(['Teacher', 'Room', 'Course title', 'Period', 'Weekday', 'UE/session', 'UE 2033'])
        for teacher, room, level, time in rows:
            sheet.append([teacher, room, 'English '+level, f'03.01.2033-10.01.2033 ({time} Uhr)', 'Monday', 2, 4])
        data = BytesIO()
        book.save(data)
        book.close()
        return self.command('import', workbook=b64encode(data.getvalue()).decode())['id']

    def preview(self, year: int, time: str = '09:00-10:30') -> dict[str, Any]:
        day = date(year, 1, 3)
        return schedule_options(Conditions(language='English',level='A1',start=day,end=day,frequency=1,
                                window=time,duration=90,ue=2,interactive=True), Calendar(rooms=['Aula']), self.path)

    def test_solver_is_called_and_annual_load_changes_the_winner(self) -> None:
        original = cp_model.CpSolver.solve
        with patch.object(cp_model.CpSolver, 'solve', autospec=True, side_effect=original) as spy:
            first = self.preview(2033)
            self.assertTrue(spy.called)
            first_key = first['options'][0]['courses'][0]['teacher'].split()[-1]
            other = 't3' if first_key == 't1' else 't1'
            spy.reset_mock()
            source = self.upload((first_key, 'Online', 'A1', '14:00-15:30'))
            plan = self.command('schedule_workbook', id=source)
            self.assertTrue(spy.called)
            self.command('publish', id=plan['id'])
            # Neither teacher is busy at 09:00. The same-year workload alone breaks the tie.
            self.assertEqual(self.preview(2033)['options'][0]['courses'][0]['teacher'], 'Teacher '+other)
            self.assertEqual(self.preview(2034)['options'][0]['courses'][0]['teacher'], 'Teacher '+first_key)
            candidate = self.command('schedule_workbook', id=self.upload(('', '', 'A1', '09:00-10:30')))
            self.assertEqual({s['teacher'] for s in candidate['sessions']}, {other})
            self.command('cancel_sessions', id=plan['id'], session_ids=[s['id'] for s in plan['sessions']])
            self.assertEqual(self.preview(2033)['options'][0]['courses'][0]['teacher'], 'Teacher '+first_key)

    def test_availability_windows_and_non_greedy_parallel_assignment(self) -> None:
        source = self.upload(('', '', 'A1', '09:00-10:30'), ('', '', 'B1', '09:00-10:30'))
        hours = [('2033-01-03T08:00','2033-01-03T12:00'), ('2033-01-10T08:00','2033-01-10T12:00')]
        people = {k:dict(skills=[], available=hours, annual_target={2033:100}) for k in ('t1','t3')}
        rooms = {k:dict(capacity=20,available=hours) for k in ('A','B')}
        resources = dict(teachers=people,rooms=rooms)
        people['t3']['available'] = hours[:1]
        with self.assertRaises(WorkbookScheduleError):
            self.command('schedule_workbook',id=source,resources=resources)
        people['t3']['available'] = hours
        result = self.command('schedule_workbook',id=source,resources=resources)
        self.assertEqual([r['teacher'] for r in result['source']['approved']], ['t3','t1'])
        self.assertEqual(len({s['room'] for s in result['sessions']}), 2)
        self.assertEqual(result['solver']['status'], 'OPTIMAL')

    def test_locked_time_and_ineligible_teachers_are_not_silently_changed(self) -> None:
        source = self.upload(('t1', 'Online', 'A1', '09:00-10:30'))
        first = self.command('schedule_workbook',id=source)
        self.command('publish', id=first['id'])
        slot = self.preview(2033)['options'][0]['courses'][0]
        self.assertEqual((slot['teacher'], slot['time']), ('Teacher t3', '09:00-10:30'))
        self.command('set_language_limits',id='t3',language_limits={'English':None})
        alternatives = self.preview(2033)['options']
        self.assertTrue(alternatives)
        self.assertTrue(all(o['courses'][0]['time'] != '09:00-10:30' for o in alternatives))
        with self.assertRaisesRegex(WorkbookScheduleError, 'Teacher conflict'):
            self.command('schedule_workbook',id=self.upload(('', 'Aula', 'A1', '09:00-10:30')))
        with self.assertRaisesRegex(WorkbookScheduleError, 'closed'):
            self.command('schedule_workbook',id=self.upload(('', '', 'A1', '12:00-13:30')),
                         scheduling_calendar=dict(rooms=['Aula'],closures=['2033-01-03']))

    def test_recurring_preview_uses_same_qualified_teacher_on_every_date(self) -> None:
        result = schedule_options(Conditions(language='English', level='A1', start=date(2033,1,3),end=date(2033,1,16),
            weekdays=[1],frequency=1,window='09:00-10:30',duration=90,ue=2,interactive=True),
            Calendar(rooms=['Aula'], bookings=[dict(date='2033-01-10',time='09:15-09:30',teacher='t1')]), self.path)
        self.assertEqual(result['solver']['engine'], 'CP-SAT')
        course = result['options'][0]['courses'][0]
        self.assertEqual(course['dates'], ['2033-01-03','2033-01-10'])
        self.assertEqual(course['teacher'], 'Teacher t3')

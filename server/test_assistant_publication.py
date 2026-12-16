"""Transactional Assistant confirmation with an isolated school and a fixed Berlin clock."""
from datetime import datetime
from pathlib import Path
import sqlite3
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch
from uuid import uuid4

from attendance import TEACHING_ZONE
from schedule_options import Calendar, Conditions, schedule_options
from schedule_workflow import Workflow, Command, WorkflowError


class AssistantPublicationTests(unittest.TestCase):
    def setUp(self):
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name)/'school.sqlite'
        self.db = sqlite3.connect(self.path)
        self.addCleanup(self.db.close)
        self.workflow = Workflow(self.db)
        self.calendar = Calendar(rooms=['Aula', 'R 1.01'])
        self.fields = dict(interactive=True, language='English', level='A1', start='2032-12-16',
                           end='2032-12-16', window='11:00-12:00', frequency=1, duration=60, ue=1)
        clock = patch('schedule_options.datetime', wraps=datetime)
        self.clock = clock.start()
        self.addCleanup(clock.stop)
        self.clock.now.return_value = datetime(2026,12,16,12,0,tzinfo=TEACHING_ZONE)

    def options(self, **changes):
        return schedule_options(Conditions(**(self.fields | changes)),self.calendar,self.path)

    def choice(self, **changes):
        preview = self.options(**changes)
        return Command(action='publish', actor_role='admin', actor={'id':'registrar','name':'Test'},
                       confirmation_id=uuid4(), assistant_choice={'calendar':self.calendar,
                       'option_id':preview['options'][0]['option_id'],'conditions':preview['conditions']})

    def publish(self, command):
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            return self.workflow.execute(command)

    def counts(self):
        return tuple(self.db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0]
                     for table in ('plans','confirmations'))

    def test_cross_year_holidays_match_dashboard_without_browser_closures(self):
        holidays = self.workflow.execute(Command(action='published_calendar'))['resources']['holidays']
        for day in ['2026-12-25','2027-12-25','2028-12-25','2028-04-14','2028-04-17',
                    '2028-05-25','2028-06-05','2028-06-15','2033-01-06']:
            with self.subTest(day=day):
                self.assertIn(day, holidays)
                result = self.options(start=day, end=day)
                self.assertFalse(result['options'])
                self.assertIn('closed',result['message'])
        self.assertTrue(self.options(start='2028-12-27',end='2028-12-27')['options'])
        self.assertEqual(self.counts(),(0,0))

    def test_calendar_rejects_unknown_rooms_closed_years_and_past_times(self):
        self.calendar.rooms.append('Imaginary')
        with self.assertRaisesRegex(ValueError,'school directory'):
            self.options(room='Imaginary')
        self.assertFalse(self.options(start='2027-01-01',end='2027-01-01')['options'])
        with self.assertRaisesRegex(ValueError,'passed'):
            self.options(start='2026-12-15',end='2026-12-15')
        today = self.options(start='2026-12-16',end='2026-12-16')
        self.assertIn('passed',today['message'])
        self.assertTrue(today['options'])
        self.assertTrue(all(o['courses'][0]['time'][:5]>='12:00' for o in today['options']))
        with self.db:
            self.db.execute('INSERT INTO school_years VALUES (?,?)',(2032,'{"status":"closed"}'))
        with self.assertRaisesRegex(ValueError,'closed'):
            self.options()

    def test_workload_change_invalidates_a_still_free_option_and_no_partial_plan_survives(self):
        old = self.choice()
        self.publish(self.choice(window='14:00-15:00'))
        before = self.counts()
        with self.assertRaisesRegex(WorkflowError,'no longer available'):
            self.publish(old)
        self.assertEqual(self.counts(),before)
        fresh = self.choice()
        self.assertNotEqual(fresh.assistant_choice.option_id, old.assistant_choice.option_id)
        self.assertEqual(self.publish(fresh)['status'],'published')

    def test_failure_after_drafting_rolls_back_every_record_and_can_retry(self):
        choice = self.choice()
        with patch('schedule_workflow.check_bookings', side_effect=ValueError('booking changed')):
            with self.assertRaisesRegex(ValueError,'booking changed'):
                self.publish(choice)
        self.assertEqual(self.counts(),(0,0))
        result = self.publish(choice)
        before = self.counts()
        self.assertEqual(self.publish(choice)['id'],result['id'])
        self.assertEqual(self.counts(),before)

    def test_changed_qualification_and_teacher_role_fail_without_writes(self):
        choice = self.choice()
        with self.assertRaisesRegex(WorkflowError,'administrator'):
            self.publish(choice.model_copy(update={'actor_role':'teacher'}))
        with self.db:
            self.workflow.execute(Command(action='set_language_limits',id='t1',language_limits={'English':None}))
        with self.assertRaisesRegex(WorkflowError,'no longer available'):
            self.publish(choice)
        self.assertEqual(self.counts(),(0,0))

    def test_recurring_choice_is_published_without_changing_teacher_room_dates_or_ue(self):
        selected = self.choice(end='2033-01-15',weekdays=[4],room='R 1.01',excluded=['2032-12-23'])
        result = self.publish(selected)
        self.assertEqual([s['start'] for s in result['sessions']],
                         [day+'T11:00:00' for day in ['2032-12-16','2032-12-30','2033-01-13']])
        self.assertEqual({(s['teacher'],s['room'],s['ue']) for s in result['sessions']},{('t1','R 1.01',1)})

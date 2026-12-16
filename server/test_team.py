"""Shared database rules with real transactions and unrelated synthetic classes."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from unittest.mock import patch
import sqlite3
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from typing import Any
from uuid import uuid4

from schedule_workflow import Workflow, Command

Record = dict[str, Any]


class TeamTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Path(directory.name)/'test.sqlite3'

    def call(self, action: str, user: str='admin', **params: Any) -> Record:
        with closing(sqlite3.connect(self.db)) as db, db:
            db.execute('BEGIN IMMEDIATE')
            return Workflow(db).execute(Command(action=action,actor=dict(id=user,name=user),
                actor_role='admin' if user in ('admin','other') else 'teacher',staff_ids=['t1','t2','t3'],**params))

    def publish(self, title: str, days: list[str], who: str='t3', draft: bool=False) -> Record:
        course = dict(title='German A1 '+title,teacher=who,dates=days,room='Online',ue=2,time='09:00-10:30')
        review = self.call('describe',description=title,courses=[course])
        plan = self.call('schedule_workbook',id=review['id'],corrections=[dict(**course,row=1,
                        sheet='Course request',evidence='Test resources confirmed')])
        return plan if draft else self.call('publish',id=plan['id'])

    def selection(self, plan: Record, kind: str='substitute') -> Record:
        return dict(key=str(uuid4()),kind=kind,reason='Leave',note='Private information',
                    sessions=[dict(plan=plan['id'],session=s['id'],expected_start=s['start'],
                                   expected_teacher='t3',teacher='t1' if kind=='substitute' else '') for s in plan['sessions']])

    def close(self, view: Record, **extra: Any) -> Record:
        year = view['year']
        decisions = {r['teacher']:{year:dict(target=4,target_source='Test allocation',carry=-1,
                     carry_rule='Approved signed adjustment')} for r in view['rows']}
        return self.call('school_close',source_year=year,digest=view['digest'],
                         settlement_version=view['version'],annual_decisions=decisions,**extra)

    def reviewed_hours(self, user: str, edit: Record) -> Record:
        params = dict(base_version=0, availability=edit)
        check = self.call('get_availability', user, **params)
        return self.call('save_availability', user, hours_review=check['hours_review'], **params)

    def test_review_expires_when_a_new_booking_conflicts(self) -> None:
        params = dict(base_version=0, availability=dict(effective='2033-05-04',through='2033-05-05',weekly=[]))
        check = self.call('get_availability','t3',**params)
        self.assertEqual(check['conflicts'], [])
        plan = self.publish('Unexpected',['2033-05-04','2033-05-11'])
        with self.assertRaisesRegex(ValueError, 'schedule changed'):
            self.call('save_availability','t3',hours_review=check['hours_review'],**params)
        with self.assertRaisesRegex(ValueError, 'Review the affected'):
            self.call('save_availability','t3',**params)
        self.assertEqual(self.call('get_availability','t3')['version'],0)
        updated = self.call('get_availability','t3',**params)
        self.assertEqual([(c['start'][:10],c['new_conflict']) for c in updated['conflicts']], [('2033-05-04',True)])
        self.call('save_availability','t3',hours_review=updated['hours_review'],**params)
        self.assertEqual(self.call('get',id=plan['id']),plan)
        self.assertFalse(self.call('ticket_list')['requests'])

    def test_scoped_queue_and_atomic_decision(self) -> None:
        plan = self.publish('Parallel',['2033-05-04','2033-05-11'])
        data = self.selection(plan)
        with self.assertRaisesRegex(ValueError,'own sessions'):
            self.call('ticket_create','t2',ticket=data)
        ticket = self.call('ticket_create','t3',ticket=data)
        self.assertEqual(ticket,self.call('ticket_create','t3',ticket=data))
        self.assertFalse(self.call('ticket_list','t2')['requests'])
        self.assertFalse(self.call('ticket_list','t1')['requests'][0]['note'])
        with self.assertRaisesRegex(ValueError,'pending'):
            self.call('ticket_create','t3',ticket=self.selection(plan))
        for index in (0,1):
            self.call('ticket_reply','t1',id=ticket['id'],item_index=index,decision='accepted')
        self.publish('Busy',['2033-05-11'],'t1')
        with self.assertRaisesRegex(ValueError,'Teacher conflict'):
            self.call('ticket_decide',id=ticket['id'],base_version=3,decision='approved')
        self.assertEqual(self.call('get',id=plan['id']),plan)
        self.assertEqual(self.call('ticket_list')['requests'][0]['status'],'pending_admin')
        self.call('ticket_decide',id=ticket['id'],base_version=3,decision='declined')
        self.assertEqual(self.call('ticket_list','t3')['requests'][0]['status'],'declined')

    def test_simultaneous_replies_and_duplicate_approval(self) -> None:
        plan = self.publish('Race',['2033-05-04','2033-05-11'])
        ticket = self.call('ticket_create','t3',ticket=self.selection(plan))
        gate = Barrier(2)
        def accept(index: int) -> Record:
            gate.wait(timeout=5)
            return self.call('ticket_reply','t1',id=ticket['id'],decision='accepted',item_index=index)
        def approve(_: int) -> Record:
            gate.wait(timeout=5)
            return self.call('ticket_decide',id=ticket['id'],base_version=3,decision='approved')
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(accept,[0,1]))
            results = list(pool.map(approve,[0,1]))
        self.assertEqual(results[0],results[1])
        self.assertEqual(len(self.call('ticket_list')['requests'][0]['history']),4)
        after=self.call('get',id=plan['id'])
        self.assertEqual(len(after['changes']),2)
        self.assertEqual([s['teacher'] for s in after['sessions']],['t1','t1'])

    def test_declined_substitute_and_cancel(self) -> None:
        plan = self.publish('Cancellation',['2032-05-03'])
        ticket = self.call('ticket_create','t3',ticket=self.selection(plan))
        self.call('ticket_reply','t1',id=ticket['id'],decision='declined',item_index=0)
        with self.assertRaises(ValueError):
            self.call('ticket_decide',id=ticket['id'],decision='approved',base_version=2)
        cancel = self.call('ticket_create','t3',ticket=self.selection(plan,'cancel'))
        self.call('ticket_decide',id=cancel['id'],decision='approved',base_version=1)
        self.assertEqual(self.call('get',id=plan['id'])['attendance'][0]['cancelled'],1)

    def test_cross_year_actuals_aliases_and_lock(self) -> None:
        plan = self.publish('Combined',['2020-05-04','2021-05-05'])
        self.publish('Alias',['2020-05-11'],'Planung 3')
        self.publish('Unpublished',['2020-06-12'],draft=True)
        session = plan['sessions'][0]
        self.call('correct_attendance',id=plan['id'],attendance_version=plan['attendance_version'],
            actuals={session['id']:dict(date='2021-01-05',teacher='t1',status='completed',ue=1)})
        y20=self.call('school_review',source_year=2020)
        self.assertEqual((len(y20['rows']),y20['plan_count'],y20['planned'],y20['actual']),(1,2,4,2))
        self.close(y20)
        y21=self.call('school_review',source_year=2021)
        self.assertEqual((y21['planned'],y21['actual']),(2,3))
        self.assertEqual([(r['teacher'],r['opening']) for r in y21['rows']],[('t1',None),('t3',-1)])
        self.close(y21)
        with self.assertRaisesRegex(ValueError,'2021 first'):
            self.call('school_reopen',source_year=2020,settlement_version=1,reason='Correction')
        with self.assertRaisesRegex(ValueError,'closed'):
            self.call('cancel_sessions',id=plan['id'],session_ids=[session['id']])
        with self.assertRaisesRegex(ValueError,'closed'):
            self.publish('After close',['2020-06-16'])
        self.assertEqual(self.call('school_review',source_year=2020)['actual'],2)
        self.assertEqual(self.call('get',id=plan['id'])['actuals'][session['id']]['ue'],1)

    def test_stale_review_and_simultaneous_close(self) -> None:
        self.publish('Start',['2020-05-04'])
        view=self.call('school_review',source_year=2020)
        self.publish('More',['2020-05-11'])
        with self.assertRaisesRegex(ValueError,'changed'):
            self.close(view)
        fresh=self.call('school_review',source_year=2020)
        with self.assertRaisesRegex(ValueError,'each teacher'):
            self.call('school_close',source_year=2020,digest=fresh['digest'])
        gate=Barrier(2)
        def submit(user: str) -> str:
            gate.wait(timeout=5)
            try:
                return self.close(fresh,user=user)['status']
            except ValueError as exc:
                self.assertIn('administrator changed',str(exc))
                return 'stale'
        with ThreadPoolExecutor(2) as pool:
            self.assertCountEqual(pool.map(submit,['admin','other']),['closed','stale'])
        self.assertEqual(len(self.call('school_review',source_year=2020)['history']),1)
        with self.assertRaisesRegex(ValueError,'reason'):
            self.call('school_reopen',source_year=2020,settlement_version=1)

    def test_incomplete_year(self) -> None:
        self.publish('Future',['2034-05-04'])
        with self.assertRaisesRegex(ValueError,'outstanding'):
            self.close(self.call('school_review',source_year=2034))
        with self.assertRaisesRegex(ValueError,'non-empty'):
            self.close(self.call('school_review',source_year=2001))


    def test_postponement_checks_at_submission_and_again_at_approval(self) -> None:
        plan=self.publish('Move',['2033-05-04','2033-05-11'])
        request=self.selection(plan,'postpone')
        request['weeks']=1
        first=dict(request,sessions=request['sessions'][:1])
        with self.assertRaisesRegex(ValueError,'already booked'):
            self.call('ticket_create','t3',ticket=first)
        self.call('save_availability','t3',base_version=0,
                  availability=dict(effective='2033-05-18',weekly=[]))
        with self.assertRaisesRegex(ValueError,'unavailable'):
            self.call('ticket_create','t3',ticket=request)
        self.assertEqual(self.call('ticket_list')['requests'],[])
        self.call('save_availability','t3',base_version=1,availability=dict(remove='2033-05-18'))
        ticket=self.call('ticket_create','t3',ticket=request)
        self.assertEqual(self.call('get',id=plan['id']),plan)
        self.call('save_availability','t3',base_version=2,availability=dict(scope='leave',
                  leave=[dict(first='2033-05-18',last='2033-05-18')]))
        with self.assertRaisesRegex(ValueError,'unavailable'):
            self.call('ticket_decide',id=ticket['id'],decision='approved',base_version=ticket['version'])
        self.assertEqual(self.call('get',id=plan['id']),plan)
        self.call('save_availability','t3',base_version=3,availability=dict(scope='leave',leave=[]))
        self.call('ticket_decide',id=ticket['id'],decision='approved',base_version=ticket['version'])
        self.assertEqual([s['start'][:10] for s in self.call('get',id=plan['id'])['sessions']],
                         ['2033-05-11','2033-05-18'])

    def test_new_rules_flag_specific_sessions_only_until_approval(self) -> None:
        days = ['2033-05-04','2033-05-11','2033-05-18']
        plan = self.publish('Teaching hours',days)
        one = self.reviewed_hours('t3', dict(effective=days[2],weekly=[]))
        self.assertEqual([c['reasons'] for c in one['conflicts']],[['hours']])
        two = self.call('save_availability','t3',base_version=1,availability=dict(
            scope='leave',leave=[dict(first=days[1],last=days[2])]))
        self.assertEqual([c['reasons'] for c in two['conflicts']],[['leave'],['leave','hours']])
        self.assertEqual(self.call('ticket_list')['requests'],[])
        self.assertEqual(self.call('get',id=plan['id']),plan)
        request=self.selection(plan)
        request['sessions']=request['sessions'][1:]
        ticket=self.call('ticket_create','t3',ticket=request)
        for index in range(2):
            ticket=self.call('ticket_reply','t1',id=ticket['id'],item_index=index,decision='accepted')
        self.assertEqual(self.call('get',id=plan['id']),plan)
        self.assertTrue(all(c['pending']=='pending_admin' for c in self.call('get_availability','t3')['conflicts']))
        self.call('ticket_decide',id=ticket['id'],decision='approved',base_version=ticket['version'])
        self.assertEqual(self.call('get_availability','t3')['conflicts'],[])
        own=self.call('published_calendar','t3')['plans'][0]['sessions']
        self.assertEqual([s['start'][:10] for s in own],days[:1])
        self.assertEqual(len(self.call('published_calendar','t1')['plans'][0]['sessions']),2)

    def test_leave_cover_filters_and_rechecks(self) -> None:
        day = '2033-05-04'
        plan = self.publish('Coverage', [day])
        leave = dict(weekly=None, leave=[dict(first=day, last=day, start='09:15', end='09:45')])
        def options() -> list[str]:
            conflict = self.call('get_availability', 't3')['conflicts'][0]
            return [t['id'] for t in conflict['substitutes']]
        self.call('save_availability', 't3', base_version=0, availability=leave)
        self.assertCountEqual(options(), ['t1', 't2'])
        self.call('save_availability', 't2', base_version=0, availability=dict(weekly=[], leave=[]))
        self.assertEqual(options(), ['t1'])
        self.call('save_availability', 't1', base_version=0, availability=leave)
        self.assertEqual(options(), [])
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            self.call('ticket_create', 't3', ticket=self.selection(plan))
        self.call('save_availability', 't1', base_version=1, availability=dict(weekly=None, leave=[]))
        ticket = self.call('ticket_create', 't3', ticket=self.selection(plan))
        self.assertEqual(options(), [])
        self.publish('New booking', [day], who='t1')
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            self.call('ticket_reply', 't1', id=ticket['id'], item_index=0, decision='accepted')
        self.call('ticket_reply', 't1', id=ticket['id'], item_index=0, decision='declined')
        self.assertEqual(options(), [])
        self.assertEqual(self.call('get', id=plan['id'])['sessions'], plan['sessions'])

    def test_cover_qualification_and_busy_alias(self) -> None:
        day = '2033-05-04'
        course = dict(title='German C1', teacher='t3', room='Online', dates=[day], time='09:00-10:30', ue=2)
        source = self.call('describe', description='Coverage', courses=[course])
        draft = self.call('schedule_workbook', id=source['id'], corrections=[
            dict(**course, row=1, sheet='Course request', evidence='Confirmed')])
        plan = self.call('publish', id=draft['id'])
        saved = self.reviewed_hours('t3', dict(weekly=[], leave=[]))
        self.assertEqual(saved['conflicts'][0]['substitutes'], [dict(id='t1', name='Lena Hoffmann')])
        forged = self.selection(plan)
        forged['sessions'][0]['teacher'] = 't2'
        with self.assertRaisesRegex(ValueError, 'Qualification'):
            self.call('ticket_create', 't3', ticket=forged)
        self.publish('Busy alias', [day], who='Planung 1')
        self.assertEqual(self.call('get_availability', 't3')['conflicts'][0]['substitutes'], [])
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            self.call('ticket_create', 't3', ticket=self.selection(plan))

    def test_cover_approval_and_automatic_actuals(self) -> None:
        day = '2033-05-04'
        plan = self.publish('Absence', [day])
        self.reviewed_hours('t3', dict(weekly=[], leave=[]))
        ticket = self.call('ticket_create', 't3', ticket=self.selection(plan))
        reply = self.call('ticket_reply', 't1', id=ticket['id'], item_index=0, decision='accepted')
        self.assertEqual(self.call('published_calendar','t3')['coverage'], [])
        self.assertEqual(self.call('get_availability', 't3')['conflicts'][0]['pending'], 'pending_admin')
        self.assertEqual(self.call('get', id=plan['id'])['sessions'][0]['teacher'], 't3')
        self.call('ticket_decide', id=ticket['id'], decision='approved', base_version=reply['version'])
        with closing(sqlite3.connect(self.db)) as db:
            stored = json.loads(db.execute('SELECT payload FROM plans WHERE id=?', (plan['id'],)).fetchone()[0])
        self.assertEqual([(r['teacher'], r['planned'], r['actual']) for r in stored['attendance']], [('t1', 2, 0)])
        self.assertEqual(self.call('get_availability', 't3')['conflicts'], [])
        original = self.call('published_calendar', 't3')
        self.assertEqual(original['plans'], [])
        notice, = original['coverage']
        self.assertEqual(set(notice), {'course','start','end','room','status','covered_by'})
        self.assertEqual(notice['covered_by'], 'Lena Hoffmann')
        for user in ('admin','t2','t1'):
            self.assertEqual(self.call('published_calendar',user)['coverage'], [])
        self.assertEqual(sum(r['planned'] for r in self.call('get_availability','t3')['profile']['years']),0)
        with patch('schedule_workflow.datetime', wraps=datetime) as clock:
            clock.now.return_value = datetime(2033, 5, 4, 8, 30, tzinfo=timezone.utc)
            for _ in range(2):
                result = self.call('published_calendar', 't1')['plans'][0]
                self.assertEqual(result['sessions'][0]['status'], 'completed')
                self.assertEqual(result['sessions'][0]['actual_ue'], 2)
                self.assertEqual(result['attendance'][0]['teacher'], 't1')
                annual = self.call('get_availability','t1')['profile']['years']
                self.assertEqual([(y['planned'], y['actual']) for y in annual if y['year']==2033], [(2,2)])
                ledger = self.call('school_review', source_year=2033)
                self.assertEqual((ledger['planned'], ledger['actual']), (2, 2))
                self.assertEqual(ledger['sessions'][0]['actual_teacher'], 't1')

    def test_cover_decline_and_pending_acceptance(self) -> None:
        day = '2033-05-04'
        first = self.publish('First', [day])
        second = self.publish('Second', [day], who='t2')
        for user in ('t3', 't2'):
            self.reviewed_hours(user, dict(weekly=[], leave=[]))
        ticket = self.call('ticket_create', 't3', ticket=self.selection(first))
        other = self.selection(second)
        other['sessions'][0]['expected_teacher'] = 't2'
        second_ticket = self.call('ticket_create', 't2', ticket=other)
        reply = self.call('ticket_reply', 't1', id=ticket['id'], item_index=0, decision='accepted')
        with self.assertRaisesRegex(ValueError, 'unavailable'):
            self.call('ticket_reply', 't1', id=second_ticket['id'], item_index=0, decision='accepted')
        self.call('ticket_decide', id=ticket['id'], decision='declined', base_version=reply['version'])
        self.call('ticket_reply', 't1', id=second_ticket['id'], item_index=0, decision='declined')
        self.assertEqual(self.call('get_availability', 't2')['conflicts'][0]['substitutes'], [])
        self.assertEqual(self.call('get_availability', 't3')['conflicts'][0]['substitutes'][0]['id'], 't1')

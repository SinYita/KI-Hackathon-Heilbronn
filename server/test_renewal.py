import sqlite3
import unittest

from schedule_workflow import Command, VersionConflict, Workflow


class AnnualRenewalTests(unittest.TestCase):
    def call(self, action: str, **fields: object) -> dict:
        with self.db:
            return self.workflow.execute(Command(action=action,**fields))

    def setUp(self) -> None:
        self.db=sqlite3.connect(':memory:')
        self.addCleanup(self.db.close)
        self.workflow=Workflow(self.db)
        first=dict(title='German A1',teacher='t3',room='Room A',dates=['2027-10-04','2028-10-02'],time='09:00-10:30',ue=2)
        second=dict(first,teacher='t2',room='Room B',dates=['2027-10-04'])
        source=self.call('describe',description='Parallel classes',courses=[first,second])
        corrections=[dict(c,sheet='Course request',row=i,evidence='Confirmed timetable') for i,c in enumerate([first,second],1)]
        draft=self.call('schedule_workbook',id=source['id'],corrections=corrections)
        self.baseline=self.call('publish',id=draft['id'])
        self.args=dict(id=draft['id'],source_year=2027)
        sections=self.call('renew_sections',**self.args)['sections']
        self.calendar=dict(start='2028-10-02',end='2028-10-23',source='Registrar calendar v1',
                           availability_source='Confirmed room and teacher ledger v1',closed=['2028-10-16'],
                           rules=[dict(s,start='2028-10-02',end='2028-10-23') for s in sections])

    def view(self) -> dict:
        return self.call('renew_preview',**self.args,calendar=self.calendar)

    def adopt(self,v: dict,action: str='renew_adopt') -> dict:
        return self.call(action,**self.args,calendar=self.calendar,base_version=v['version'],digest=v['digest'])

    def test_parallel_sections_closure_and_change(self) -> None:
        self.calendar['unavailable']=[dict(kind='teacher',name='Planung 2',day='2028-10-09')]
        v=self.view()
        self.assertEqual((len(v['rows']),len(v['existing'])),(5,1))
        self.assertEqual([r['room'] for r in v['rows'] if r['renewal_issues']],['Room B'])
        review=self.adopt(v)
        self.assertEqual(self.adopt(self.view())['id'],review['id'])
        blocked=next(r for r in v['rows'] if r['renewal_issues'])
        corrections=[dict(sheet='Annual renewal',row=blocked['row'],teacher='t4',room='Room B',dates=blocked['dates'],ue=2,
                          evidence='Confirmed substitute available')]
        plan=self.call('schedule_workbook',id=review['id'],base_version=review['version'],corrections=corrections)
        self.assertEqual(len(plan['sessions']),5)
        self.calendar['source']='Registrar v2'
        self.calendar['unavailable'].append(dict(kind='room',name='Room A',day='2028-10-23'))
        update=self.view()
        self.assertEqual([(c['date'],c['after']['room']) for c in update['changes']],[('2028-10-23','Room A')])
        self.assertEqual(self.call('get',id=plan['id'])['sessions'],plan['sessions'])
        adopted=self.adopt(update)
        with self.assertRaises(VersionConflict):
            self.call('publish',id=plan['id'])
        closure=next(r for r in update['rows'] if r['room']=='Room A' and r['dates']==['2028-10-23'])
        fixes=adopted['corrections']+[dict(sheet='Annual renewal',row=closure['row'],room='Room C',dates=closure['dates'],ue=2,evidence='Confirmed replacement room')]
        revised=self.call('schedule_workbook',id=review['id'],base_version=adopted['version'],corrections=fixes)
        published=self.call('publish',id=revised['id'])
        self.calendar['unavailable'].append(dict(kind='room',name='Room C',day='2028-10-23'))
        v=self.view()
        self.assertEqual(v['published_id'],published['id'])
        self.assertEqual(len(v['changes']),1)
        with self.assertRaises(ValueError):
            self.adopt(v)
        req=self.adopt(v,'renew_change')
        self.assertEqual(req['status'],'pending')
        self.assertEqual(self.adopt(v,'renew_change')['id'],req['id'])
        self.assertEqual(len(self.call('plan_changes')['changes']),1)
        self.assertEqual(self.call('get',id=published['id'])['sessions'],published['sessions'])
        self.assertEqual(self.call('get',id=self.baseline['id']),self.baseline)

    def test_no_duplicate_via_review_correction(self) -> None:
        view=self.view()
        review=self.adopt(view)
        row=next(r for r in view['rows'] if r['teacher']=='t3')
        with self.assertRaisesRegex(ValueError,'already has a published'):
            self.call('schedule_workbook',id=review['id'],base_version=review['version'],
                      corrections=[dict(sheet='Annual renewal',row=row['row'],dates=['2028-10-02'],ue=2,evidence='Trying published date')])

    def test_ambiguous_existing_session_requires_identity(self) -> None:
        from renewal import Calendar, proposal
        source=dict(self.baseline,sessions=[dict(s) for s in self.baseline['sessions']])
        pinned=next(s for s in source['sessions'] if s['start'].startswith('2028'))
        pinned['id']='legacy-lesson-17'
        with self.assertRaisesRegex(ValueError,'Confirm the section identity'):
            proposal(source,2027,Calendar(**self.calendar))
        self.calendar['existing_matches']={pinned['id']:'Course request!1'}
        self.calendar['availability_source']=''
        result=proposal(source,2027,Calendar(**self.calendar))
        self.assertEqual(len(result['sheets'][0]['courses']),5)
        self.assertTrue(all('Resource availability needs confirmation.' in r['renewal_issues']
                            for r in result['sheets'][0]['courses']))

    def test_room_change_preserves_confirmed_substitution(self) -> None:
        preview = self.view()
        review = self.adopt(preview)
        original_day = '2028-10-09'
        row = next(r for r in preview['rows'] if r['teacher'] == 't2' and r['dates'] == [original_day])
        # Keep a per-session date and UE distinct from the default recurrence.
        correction = dict(sheet='Annual renewal', row=row['row'], teacher='t4', room='Room B',
                          dates=['2028-10-10'], time='09:00-11:15', ue=3, evidence='Confirmed substitute, date and hours')
        first = self.call('schedule_workbook', id=review['id'], base_version=review['version'],
                          corrections=[correction])
        rule = next(rule for rule in self.calendar['rules'] if rule['section'] == row['section'])
        rule['room'] = 'Room C'
        update = self.view()
        delta = next(c for c in update['changes'] if c['section'] == row['section'] and c['date'] == original_day)
        self.assertEqual(delta['before']['teacher'], 't4')
        self.assertEqual(delta['after'], dict(delta['before'], room='Room C'))
        adopted = self.adopt(update)
        for record in (adopted, self.call('get', id=review['id'])):
            self.assertEqual(len(record['corrections']), 1)
            saved = record['corrections'][0]
            self.assertEqual({k:saved[k] for k in correction}, dict(correction, room='Room C'))
        final = self.call('schedule_workbook', id=review['id'], base_version=adopted['version'],
                          corrections=adopted['corrections'])
        reopened = self.call('get', id=final['id'])
        self.assertEqual(reopened['sessions'], [
            dict(session, room='Room C') if session['section_id'] == row['section'] else session
            for session in first['sessions']
        ])

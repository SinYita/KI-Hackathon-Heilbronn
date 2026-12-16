"""Regression coverage for the Assistant review and publication boundaries."""
import sqlite3
import unittest

from qualifications import profiles, qualification_issue
from schedule_workflow import Command, Workflow, WorkflowError
from workbook_schedule import WorkbookScheduleError


class AssistantWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.workflow = Workflow(self.db)
        self.course = dict(title="German A1", teacher="Planung 3", room="Online",
                           dates=["2027-10-20"], time="17:15-20:30", ue=4)

    def call(self, action, **fields):
        with self.db:
            return self.workflow.execute(Command(action=action, **fields))

    def preview(self, **changes):
        return self.call("describe", description="Example", courses=[self.course | changes])

    def correction(self, **changes):
        return dict(sheet="Course request", row=1, teacher=self.course["teacher"], room="Online",
                    dates=self.course["dates"], time=self.course["time"], ue=4,
                    evidence="Coordinator confirmed dates and room") | changes

    def test_reference_evidence_is_language_specific(self):
        self.assertEqual(set(profiles()), {f"t{i}" for i in range(1,8)})
        self.assertEqual(profiles()["t3"]["languages"]["German"]["source"], "Planung 3!A4")
        self.assertFalse(qualification_issue("Anna Schneider", "German A1"))
        self.assertTrue(qualification_issue("Planung 3", "English A1"))
        self.assertTrue(qualification_issue("Planung 2", "German C1"))
        self.assertTrue(qualification_issue("Planung 2", "Grammar club"))

    def test_repeat_read_retry_and_renewal(self):
        review = self.preview()
        self.assertEqual(review["id"], self.preview()["id"])
        self.call("get",id=review["id"])
        self.assertEqual(self.db.execute("SELECT COUNT(*) FROM plans").fetchone()[0],1)
        with self.assertRaises(WorkbookScheduleError):
            self.call("schedule_workbook", id=review["id"], corrections=[self.correction(evidence="")])
        cmd = dict(id=review["id"], corrections=[self.correction()])
        draft = self.call("schedule_workbook", **cmd)
        self.assertEqual(draft["id"],self.call("schedule_workbook", **cmd)["id"])
        published = self.call("publish", id=draft["id"])
        renewed = self.call("renew", id=published["id"], source_year=2027)
        self.assertEqual(renewed["review_rows"][0]["dates"],["2028-10-18"])
        self.assertTrue(renewed["review_rows"][0]["issues"])
        self.assertEqual(self.call("get",id=published["id"])["sessions"], published["sessions"])

    def test_unknown_never_self_certifies(self):
        review = self.preview(teacher="Unknown")
        self.assertTrue(any("Qualification unknown" in i for i in review["review_rows"][0]["issues"]))
        with self.assertRaises(WorkbookScheduleError):
            self.call("schedule_workbook",id=review["id"],corrections=[self.correction(teacher="Unknown")])
        pending = self.call("schedule_workbook",id=review["id"])
        with self.assertRaises(WorkflowError):
            self.call("publish",id=pending["id"])

    def test_manual_submission_and_atomic_substitution(self) -> None:
        assignment = dict(id='course-1', teacher='t3', title='German A1', language='German', level='A1')
        record = self.call('create_assignment', assignments=[assignment])['assignments'][0]
        self.assertEqual(record['qualification']['source'], 'Planung 3!A4')
        with self.assertRaises(ValueError):
            self.call('create_assignment', assignments=[assignment | dict(title='English A1',language='English')])
        with self.assertRaises(ValueError):
            self.call('approve_substitution', assignments=[assignment, assignment | dict(id='course-2',level='C2')])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM assignment_checks').fetchone()[0], 1)

    def test_reviewer_evidence_reopens_and_cannot_transfer(self) -> None:
        credential = dict(teacher='Anna Schneider',language='English',level='A1',source='https://docs.example.org/credentials/42')
        command = Command(action='record_credential',credential=credential)
        with self.assertRaises(ValueError):
            self.workflow.execute(command)
        with self.assertRaises(ValueError):
            self.workflow.execute(Command(action='record_credential',credential=credential | dict(source='abcd')), reviewer='Registrar')
        receipt = self.workflow.execute(command, reviewer='Registrar')
        review = self.preview(title='English A1')
        draft = self.call('schedule_workbook',id=review['id'],corrections=[self.correction()])
        self.call('publish',id=draft['id'])
        opened = Workflow(self.db).execute(Command(action='get',id=draft['id']))
        proof = opened['source']['approved'][0]['qualification_evidence']
        self.assertEqual(proof,receipt)
        self.assertTrue(proof['confirmed_at'])
        self.assertEqual((proof['teacher'], proof['confirmed_by']),('t3','Registrar'))
        with self.assertRaises(ValueError):
            self.call('schedule_workbook',id=review['id'],corrections=[
                self.correction(teacher='t2',qualification_evidence=proof['source'])])
        with self.assertRaises(ValueError):
            self.call('create_assignment', assignments=[dict(id='a',teacher='t3',title='English A2',level='A2',language='English')])

    def test_confirm_missing_requirement_and_recheck_actuals(self) -> None:
        self.course['dates'] = ['2020-10-20']
        review = self.preview(title='Conversation practice')
        with self.assertRaises(ValueError):
            self.call('schedule_workbook',id=review['id'],corrections=[self.correction(qualification_evidence='abcd')])
        draft = self.call('schedule_workbook',id=review['id'],corrections=[self.correction(language='German',level='A1')])
        plan = self.call('publish',id=draft['id'])
        session = plan['sessions'][0]
        actual = dict(date=session['start'][:10],teacher=session['teacher'],status='completed',ue=4)
        settled = self.call('settle',id=plan['id'],targets={session['teacher']:{2020:4}},actuals={session['id']:actual})
        self.assertEqual(settled['actuals'][session['id']]['qualification']['teacher'],'t3')

    def test_solver_review_and_actual_substitute_use_the_directory(self) -> None:
        start, end = '2027-10-20T17:15', '2027-10-20T20:30'
        resource = dict(skills=['English C2'], available=[[start,end]], annual_target={2027:4})
        resources = dict(teachers={'t3':resource,'t2':resource},rooms={'Online':dict(capacity=12,available=[[start,end]])},holidays=[])
        lesson = dict(id='1',course='German C1',skill='C1',size=6,ue=4,confirmed=True,
                      slots=[dict(start=start,end=end,teacher='t3',room='Online')])
        draft = self.call('solve',plan=resources | dict(lessons=[lesson]))
        self.assertEqual(draft['sessions'][0]['qualification']['teacher'],'t3')
        published = self.call('publish',id=draft['id'])
        actual = dict(date='2027-10-20',ue=4,status='completed',teacher='t2')
        with self.assertRaises(WorkflowError):
            self.call('settle',id=published['id'],actuals={'1':actual})
        self.assertEqual(self.call('get',id=draft['id'])['status'],'published')
        with self.assertRaises(WorkflowError):
            self.call('solve',plan=resources | dict(lessons=[lesson | dict(course='English C1',qualification_title='German C1')]))
        review = self.preview(title='German C1')
        row = dict(sheet='Course request',row=1,dates=self.course['dates'],ue=4,evidence='Coordinator confirmed',skill='C1',size=6)
        solved = self.call('review_and_solve',id=review['id'],reviewed=[row],resources=resources)
        self.assertEqual(solved['sessions'][0]['teacher'],'t3')
        with self.assertRaisesRegex(ValueError, 'Teacher conflict'):
            self.call('publish',id=solved['id'])
        self.call('cancel_sessions',id=published['id'],session_ids=['1'],actor=dict(id='admin',name='Test Registrar'))
        self.assertEqual(self.call('publish',id=solved['id'])['status'],'published')

    def test_reassignment_checks_against_current_teacher_not_receipt(self) -> None:
        assignment = dict(id='change-1',teacher='t3',title='German C1',language='German',level='C1')
        proof = self.call('approve_substitution', assignments=[assignment])['assignments'][0]['qualification']
        with self.assertRaises(ValueError):
            self.call('approve_substitution',assignments=[assignment | dict(id='change-2',teacher='t2',qualification=proof)])
        self.assertEqual(self.db.execute('SELECT COUNT(*) FROM assignment_checks').fetchone()[0],1)

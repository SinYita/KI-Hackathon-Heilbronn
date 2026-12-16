"""HTTP acceptance tests for administrator-only scheduling writes."""
from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
from secrets import token_urlsafe
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]


class ScheduleAccessTests(unittest.TestCase):
    @contextmanager
    def server(self, identities: list):
        with tempfile.TemporaryDirectory() as directory, socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            port = probe.getsockname()[1]
            probe.close()
            self.url = f'http://127.0.0.1:{port}'
            env = dict(os.environ, PORT=str(port), PLANBAR_PYTHON=sys.executable,
                       PLANBAR_AI_PROVIDER='disabled', PLANBAR_SCHEDULE_DB=directory+'/plans.sqlite',
                       PLANBAR_SCHEDULE_IDENTITIES=json.dumps(identities))
            process = subprocess.Popen(['node','server/index.mjs'], cwd=ROOT, env=env,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                for _ in range(100):
                    try:
                        with urlopen(self.url+'/', timeout=1):
                            break
                    except URLError:
                        if process.poll() is not None:
                            self.fail('Planbar server stopped during startup.')
                        time.sleep(.05)
                else:
                    self.fail('Planbar server did not start.')
                yield
            finally:
                process.terminate()
                process.wait(timeout=5)

    def access_configured(self) -> bool:
        with urlopen(self.url+'/api/schedule/access', timeout=5) as response:
            value = json.load(response)
            self.assertEqual(set(value), {'administratorConfigured','user','teamEnabled','staff','managed'})
            return value['administratorConfigured']

    def call(self, action: str, expected: int, token: str = '', **fields: object) -> dict:
        headers = {'Content-Type':'application/json'}
        if token:
            headers['Authorization'] = 'Bearer '+token
        request = Request(self.url+'/api/schedule', data=json.dumps(dict(action=action,**fields)).encode(),headers=headers)
        try:
            response = urlopen(request, timeout=15)
        except HTTPError as exc:
            response = exc
        with response:
            value = json.load(response)
            self.assertEqual(response.status,expected,value)
            return value

    def test_teacher_denied_admin_can_publish_and_settle(self) -> None:
        teacher, admin = token_urlsafe(32), token_urlsafe(32)
        identities = [dict(id=name,role=role,sha256=sha256(token.encode()).hexdigest())
                      for name,role,token in [('t3','teacher',teacher),('registrar','admin',admin)]]
        with self.server(identities):
            self.assertTrue(self.access_configured())
            course = dict(title='German A1',teacher='t3',room='Online',ue=4,
                          time='17:15-20:30',dates=['2020-10-20'])
            review = self.call('describe',200,admin,description='Access test',courses=[course])
            draft = self.call('schedule_workbook',200,admin,id=review['id'],corrections=[
                dict(**course,row=1,sheet='Course request',evidence='Confirmed test timetable')])
            plan_id = draft['id']
            self.call('publish',401,id=plan_id)
            self.call('publish',401,token_urlsafe(32),id=plan_id)
            self.call('publish',403,teacher,id=plan_id)
            self.assertEqual(self.call('get',200,admin,id=plan_id),draft)
            published = self.call('publish',200,admin,id=plan_id)
            self.assertEqual(published['status'],'published')
            self.call('publish',403,teacher,id=plan_id)
            actuals = {published['sessions'][0]['id']:dict(status='completed',date='2020-10-20',teacher='t3',ue=4)}
            self.call('settle',403,teacher,id=plan_id,actuals=actuals)
            self.assertEqual(self.call('get',200,admin,id=plan_id),published)
            pending = self.call('settle',200,admin,id=plan_id,actuals=actuals)
            confirmation = dict(id=plan_id,actuals=actuals,settlement_version=pending['settlement_version'],
                                annual_decisions={'t3':{2020:dict(target=4,target_source='Test allocation',
                                                                  carry=0,carry_rule='Test policy: no carryover')}})
            self.call('settle',403,teacher,**confirmation)
            self.assertEqual(self.call('get',200,admin,id=plan_id),pending)
            settled = self.call('settle',200,admin,**confirmation)
            self.assertEqual(settled['status'],'settled')
            self.assertEqual(self.call('get',200,admin,id=plan_id),settled)

    def test_missing_admin_configuration_fails_closed(self) -> None:
        with self.server([]):
            self.assertFalse(self.access_configured())
            for action in ('publish','settle','correct_attendance','change_sessions','save_teacher'):
                self.call(action,503,id='example')

    def test_signed_in_session_records_publisher_and_logout_revokes_it(self) -> None:
        password = token_urlsafe(32)
        identities = [dict(id='admin',name='Test Registrar',role='admin',sha256=sha256(password.encode()).hexdigest())]
        with self.server(identities):
            login = Request(self.url+'/api/schedule/login',data=json.dumps(dict(username='admin',password=password,name='Forged name')).encode(),headers={'Content-Type':'application/json'})
            with urlopen(login,timeout=10) as response:
                cookie = response.headers['Set-Cookie']
                self.assertIn('HttpOnly',cookie)
                self.assertIn('SameSite=Strict',cookie)
                self.assertEqual(json.load(response)['user']['name'],'Test Registrar')
            cookie = cookie.split(';',1)[0]
            course = dict(title='German A1',teacher='t3',room='Online',ue=4,time='09:00-12:15',dates=['2030-11-04'])
            review = self.call('describe',200,description='Session audit test',courses=[course])
            draft = self.call('schedule_workbook',200,id=review['id'],corrections=[dict(**course,row=1,sheet='Course request',evidence='Synthetic calendar and resources confirmed')])
            request = Request(self.url+'/api/schedule',data=json.dumps(dict(action='publish',id=draft['id'],actor=dict(id='forged',name='Forged publisher'))).encode(),headers={'Content-Type':'application/json','Cookie':cookie})
            with urlopen(request,timeout=10) as response:
                published = json.load(response)
            self.assertEqual(published['publication']['actor'],dict(id='admin',name='Test Registrar'))
            self.assertTrue(published['publication']['at'])
            self.assertEqual(self.call('get',200,id=draft['id'])['publication'],published['publication'])
            self.call('publish',401,id=draft['id'])
            with urlopen(Request(self.url+'/api/schedule/logout',data=b'{}',headers={'Cookie':cookie}),timeout=10):
                pass
            request = Request(self.url+'/api/schedule',data=json.dumps(dict(action='publish',id=draft['id'])).encode(),headers={'Content-Type':'application/json','Cookie':cookie})
            with self.assertRaises(HTTPError) as denied:
                urlopen(request,timeout=10)
            self.assertEqual(denied.exception.code,401)
            denied.exception.close()

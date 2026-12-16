import unittest
from schedule_preview import preview


class PreviewTests(unittest.TestCase):
    def setUp(self) -> None:
        self.pattern = dict(title='A2 German', ue=4, room='Online', time='17:15–20:30',
                            start='2027-10-11', end='2027-10-27', weekdays=[1,3])

    def test_expand_then_move(self) -> None:
        original = preview({'patterns':[self.pattern | {'dates':['2027-10-11']}]})
        course = original['courses'][0]
        self.assertEqual(course['dates'],[f'2027-10-{n}' for n in (11,13,18,20,25,27)])
        changed = preview({'previous':[course], 'move':{'index':0,'from':'2027-10-20','to':'2027-10-21'}})
        self.assertEqual(changed['courses'][0],course | {'dates':[f'2027-10-{n}' for n in (11,13,18,21,25,27)]})
        self.assertEqual(6*course['ue'],24)
        self.assertTrue(any('teacher needed' in issue for issue in changed['issues']))

    def test_move_rechecks_both_resources(self) -> None:
        patterns = [self.pattern | dict(teacher='t3',room='R1'),
                    dict(title='Conversation',ue=2,teacher='Planung 3',room='R1',dates=['2027-10-21'],time='19:00-21:00')]
        before = preview({'patterns':patterns})
        self.assertFalse(before['issues'])
        after = preview({'previous':before['courses'],'move':{'index':0,'from':'2027-10-20','to':'2027-10-21'}})
        self.assertEqual(len(after['issues']),2)
        for issue in after['issues']:
            self.assertIn('2027-10-21 19:00–20:30',issue)
            self.assertIn('Conversation',issue)
        self.assertEqual(before['courses'][1],after['courses'][1])

    def test_missing_repeat_or_duplicate_move(self) -> None:
        with self.assertRaises(ValueError):
            preview({'patterns':[self.pattern | dict(weekdays=[])]})
        courses = preview({'patterns':[self.pattern]})['courses']
        with self.assertRaises(ValueError):
            preview({'previous':courses,'move':{'index':0,'from':'2027-10-20','to':'2027-10-25'}})

from contextlib import closing

from roster.store import RosterStore
from sessions.lifecycle import UnknownWorkPeriod
from sessions.service import SessionService
from web.routing import connect_database

from tests.test_workday import BrowserTestCase


class SessionTests(BrowserTestCase):
    def test_open_and_enroll(self):
        opened = self.open_period()
        self.assertIn('材料组', self.browser.get(opened.location).body)
        self.enroll(person='P01')
        page = self.enroll(person='P02')
        intake = self.browser.get(page.location)
        self.assertEqual(intake.status, 200)
        self.assertIn('<option value="P01">阿青（P01）</option>', intake.body)
        self.assertIn('<option value="P02">阿青（P02）</option>', intake.body)
        self.assertGreaterEqual(intake.body.count('<option value="P01">'), 1)
        accepted = self.record(person='P02')
        self.assertEqual(accepted.status, 303)
        self.assertIn('确认个人号 P02', self.browser.get(accepted.location).body)
        self.assertLess(intake.body.index('阿青（P01）'), intake.body.index('阿青（P02）'))

    def test_invalid_period(self):
        reply = self.browser.post('/periods/open', period='BAD', start=0, end=0, groups='materials=材料组')
        self.assertEqual(reply.status, 422)
        with closing(connect_database(self.db)) as db:
            with self.assertRaises(UnknownWorkPeriod):
                SessionService(db).get('BAD')
            self.assertEqual(db.execute('SELECT COUNT(*) FROM work_groups').fetchone()[0], 0)
        self.assertEqual(self.browser.get('/intake', period='BAD').status, 404)

    def test_foreign_group(self):
        self.open_period(groups='materials=材料组')
        self.open_period(period='OTHER', groups='outline=描线组')
        self.enroll()
        self.enroll(person='P02')
        for person in ('P02', 'P03'):
            reply = self.browser.post('/roster/enroll', period='DAY', person=person, group='outline', name='阿青')
            self.assertEqual(reply.status, 404)
        with closing(connect_database(self.db)) as db:
            roster = RosterStore(db)
            self.assertIsNone(roster.get_person('DAY', 'P03'))
            self.assertFalse(roster.has_membership('DAY', 'P02', 'outline'))
            self.assertEqual([person.person_id for person in roster.list_group_members('DAY', 'materials')], ['P01', 'P02'])

    def test_multigroup(self):
        self.open_period()
        self.enroll()
        self.enroll(group='outline')
        for group in ('materials', 'outline'):
            intake = self.browser.get('/intake', period='DAY', group=group)
            self.assertEqual(intake.status, 200)
            self.assertIn('<option value="P01">阿青（P01）</option>', intake.body)
        with closing(connect_database(self.db)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM participants').fetchone()[0], 1)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM memberships').fetchone()[0], 2)

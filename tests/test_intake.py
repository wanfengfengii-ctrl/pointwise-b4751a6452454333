from contextlib import closing

from attendance.store import AttendanceStore, TicketKey
from sessions.service import SessionService
from web.routing import connect_database, transaction

from tests.test_workday import BrowserTestCase


class IntakeTests(BrowserTestCase):
    def setUp(self):
        super().setUp()
        self.open_period()
        self.enroll()

    def test_receive_and_repeat(self):
        first = self.record()
        repeated = self.record()
        self.assertEqual((first.status, repeated.status), (303, 303))
        self.assertEqual(first.location, repeated.location)
        original = self.browser.get(first.location)
        self.assertEqual(original.status, 200)
        self.assertIn('材料站 / A', original.body)
        self.assertIn('首收时段 [0,40)', original.body)
        with closing(connect_database(self.db)) as db:
            store = AttendanceStore(db)
            originals = store.list_current('DAY', 'P01')
            self.assertEqual([(row.key.number, row.version) for row in originals], [('A', 1)])

    def test_outside_period(self):
        response = self.record(start=55, end=61)
        self.assertEqual(response.status, 422)
        self.assertEqual(self.browser.get('/tickets/original', period='DAY', station='材料站', number='A').status, 404)
        with closing(connect_database(self.db)) as db:
            self.assertEqual(AttendanceStore(db).list_current('DAY', 'P01'), ())

    def test_changed_repeat(self):
        original = self.record()
        self.assertEqual(original.status, 303)
        self.assertEqual(self.record(end=41).status, 409)
        self.assertEqual(self.record(end=61).status, 409)
        self.assertIn('首收时段 [0,40)', self.browser.get(original.location).body)
        with closing(connect_database(self.db)) as db:
            current = AttendanceStore(db).get_current(TicketKey('DAY', '材料站', 'A'))
            self.assertEqual((current.start, current.end, current.version), (0, 40, 1))

    def test_group_gate(self):
        self.assertEqual(self.record().status, 303)
        rejected = self.record(number='B', station='描线站', group='outline', start=30, end=60)
        self.assertEqual(rejected.status, 422)
        with closing(connect_database(self.db)) as db:
            self.assertIsNone(AttendanceStore(db).get_original(TicketKey('DAY', '描线站', 'B')))
            self.assertEqual(db.execute('SELECT COUNT(*) FROM tickets').fetchone()[0], 1)

    def test_station_scope(self):
        self.enroll(group='outline')
        material = self.record(number='007')
        line = self.record(number='007', station='描线站', group='outline', start=30, end=60)
        self.assertEqual((material.status, line.status), (303, 303))
        self.assertNotEqual(material.location, line.location)
        self.assertIn('首收时段 [0,40)', self.browser.get(material.location).body)
        self.assertIn('首收时段 [30,60)', self.browser.get(line.location).body)
        self.assertEqual(self.record(number='007').location, material.location)
        self.assertEqual(self.record(number='007', station='描线站', group='outline', start=30, end=60).location, line.location)

    def test_closed_replay(self):
        original = self.record()
        self.assertEqual(original.status, 303)
        with closing(connect_database(self.db)) as db, transaction(db):
            sessions = SessionService(db)
            self.assertFalse(sessions.close('DAY').is_open)
            self.assertFalse(sessions.close('DAY').is_open)
        replay = self.record()
        self.assertEqual((replay.status, replay.location), (303, original.location))
        self.assertEqual(self.record(end=35).status, 409)
        self.assertEqual(self.record(number='B').status, 409)
        with closing(connect_database(self.db)) as db:
            self.assertFalse(SessionService(db).get('DAY').is_open)
            self.assertIsNone(AttendanceStore(db).get_original(TicketKey('DAY', '材料站', 'B')))

    def test_corrected_receipt(self):
        original = self.record(end=30)
        self.assertEqual(original.status, 303)
        original_body = self.browser.get(original.location).body
        correction = self.correct(end=40)
        self.assertEqual(correction.status, 303)
        history = self.browser.get(correction.location)
        self.assertIn('第 1 版 · [0,30) · 首收', history.body)
        self.assertIn('第 2 版 · [0,40) · 值班员林禾', history.body)
        replay = self.record(end=30)
        self.assertEqual((replay.status, replay.location), (303, original.location))
        self.assertEqual(self.browser.get(replay.location).body, original_body)
        self.assertEqual(self.record(end=40).status, 409)
        with closing(connect_database(self.db)) as db:
            current = AttendanceStore(db).get_current(TicketKey('DAY', '材料站', 'A'))
            self.assertEqual((current.original.end, current.start, current.end, current.version), (30, 0, 40, 2))
            self.assertEqual((current.original.group_code, current.original.person_id), ('materials', 'P01'))

    def test_minute_edges(self):
        self.assertEqual(self.record(start=0, end=60).status, 303)
        self.assertEqual(self.record(number='EMPTY', start=60, end=60).status, 422)
        self.assertEqual(self.record(number='OVER', start=55, end=61).status, 422)
        self.assertEqual(self.record(number='FRACTION', start='1.5', end=9).status, 422)
        with closing(connect_database(self.db)) as db:
            current = AttendanceStore(db).list_current('DAY', 'P01')
            self.assertEqual([(row.key.number, row.start, row.end) for row in current], [('A', 0, 60)])

    def test_correction_scope_and_bounds(self):
        self.assertEqual(self.record(end=30).status, 303)
        self.assertEqual(self.correct(station='描线站').status, 404)
        self.assertEqual(self.correct(end=61).status, 422)
        self.assertEqual(self.correct(editor='  ').status, 422)
        self.assertEqual(self.correct(end=40).status, 303)
        self.assertEqual(self.correct(start=5, end=45, editor='值班员方苇').status, 303)
        with closing(connect_database(self.db)) as db:
            store = AttendanceStore(db)
            original = store.get_original(TicketKey('DAY', '材料站', 'A'))
            versions = store.history(original)
            self.assertEqual([(row.version, row.start, row.end) for row in versions], [(1, 0, 30), (2, 0, 40), (3, 5, 45)])
            self.assertEqual(versions[-1].editor, '值班员方苇')

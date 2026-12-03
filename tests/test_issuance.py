from contextlib import closing
import json

from attendance.store import AttendanceStore, TicketKey
from web.routing import connect_database

from tests.test_workday import BrowserTestCase


class IssuanceTests(BrowserTestCase):
    def prepare(self, end=60):
        self.open_period(end=end)
        self.enroll()
        self.enroll(group='outline')

    def assert_no_issuance(self):
        with closing(connect_database(self.db)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM hours_confirmations').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM certificates').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT COUNT(*) FROM tickets WHERE sealed = 1').fetchone()[0], 0)

    def test_cross_station_overlap(self):
        self.prepare()
        self.assertEqual(self.record(end=40).status, 303)
        self.assertEqual(self.record(number='B', station='描线站', group='outline', start=30, end=60).status, 303)
        preview = self.preview()
        self.assertIn('60 分钟', preview.body)
        self.assertIn('覆盖区间 [0,60)', preview.body)
        self.assertIn('材料站 / A', preview.body)
        self.assertIn('描线站 / B', preview.body)
        issued = self.issue(preview)
        self.assertEqual(issued.status, 303, issued.body)
        repeated = self.issue(preview)
        self.assertEqual((repeated.status, repeated.location), (303, issued.location))
        received = self.browser.get(issued.location)
        self.assertEqual(received.status, 200)
        self.assertIn('完成 60 分钟志愿服务', received.body)
        basis = self.certificate_at(issued.location).basis
        refs = [(source.station, source.number, source.version) for source in basis.sources]
        self.assertEqual((basis.minutes, basis.intervals), (60, ((0, 60),)))
        self.assertEqual(refs, [('材料站', 'A', 1), ('描线站', 'B', 1)])
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 't5',
            'input': {'period_end': 60, 'person': 'P01', 'tickets': [['材料站', 'A', 0, 40], ['描线站', 'B', 30, 60]]},
            'expected': {'has_minutes': True, 'has_interval': True},
            'actual': {'has_minutes': '60 分钟' in preview.body, 'has_interval': '覆盖区间 [0,60)' in preview.body},
            'downstream_expected': {'minutes': 60, 'intervals': [[0, 60]], 'sources': [['材料站', 'A', 1], ['描线站', 'B', 1]]},
            'downstream_actual': {'minutes': basis.minutes, 'intervals': basis.intervals, 'sources': refs},
            'code_paths': ['attendance/store.py', 'review/coverage.py', 'review/previews.py', 'certificates/issue.py'],
            'oracle': '40 加 30 减重叠的 10 等于 60。覆盖从 0 连到 60，两张原单均为首收版本。',
        }, ensure_ascii=False), flush=True)

    def test_disjoint_gap(self):
        self.prepare(end=90)
        self.assertEqual(self.record(number='C', start=65, end=70).status, 303)
        self.assertEqual(self.record(number='B', station='描线站', group='outline', start=30, end=60).status, 303)
        self.assertEqual(self.record().status, 303)
        preview = self.preview()
        self.assertIn('覆盖区间 [0,60), [65,70)', preview.body)
        issued = self.issue(preview)
        self.assertEqual(issued.status, 303)
        basis = self.certificate_at(issued.location).basis
        self.assertEqual(basis.intervals, ((0, 60), (65, 70)))
        self.assertEqual(basis.minutes, 65)
        self.assertEqual([source.number for source in basis.sources], ['A', 'B', 'C'])

    def test_stale_after_correction(self):
        self.prepare()
        self.assertEqual(self.record(end=30).status, 303)
        old = self.preview()
        self.assertIn('30 分钟', old.body)
        self.assertEqual(self.correct(end=40).status, 303)
        rejected = self.issue(old)
        self.assertEqual(rejected.status, 409)
        self.assertIn('刷新工时依据', rejected.body)
        self.assert_no_issuance()
        refreshed = self.preview()
        self.assertIn('40 分钟', refreshed.body)
        issued = self.issue(refreshed)
        self.assertEqual(issued.status, 303)
        self.assertEqual(self.certificate_at(issued.location).basis.minutes, 40)

    def test_same_total_shift(self):
        self.prepare()
        self.assertEqual(self.record().status, 303)
        self.assertEqual(self.record(number='B', station='描线站', group='outline', start=10, end=20).status, 303)
        old = self.preview()
        self.assertIn('40 分钟', old.body)
        self.assertIn('描线站 / B</a> · 第 1 版', old.body)
        self.assertEqual(self.correct(number='B', station='描线站', start=15, end=25).status, 303)
        rejected = self.issue(old)
        self.assertEqual(rejected.status, 409)
        self.assertIsNone(rejected.location)
        self.assert_no_issuance()
        current = self.preview()
        self.assertIn('40 分钟', current.body)
        self.assertIn('覆盖区间 [0,40)', current.body)
        self.assertIn('描线站 / B</a> · 第 2 版 · [15,25)', current.body)
        accepted = self.issue(current)
        self.assertEqual(accepted.status, 303)
        basis = self.certificate_at(accepted.location).basis
        self.assertEqual([(source.number, source.version) for source in basis.sources], [('A', 1), ('B', 2)])

    def test_issued_source_locked(self):
        self.prepare()
        self.assertEqual(self.record().status, 303)
        issued = self.issue(self.preview())
        self.assertEqual(issued.status, 303)
        before = self.browser.get(issued.location)
        self.assertEqual(self.correct(end=45).status, 409)
        self.assertEqual(self.browser.get(issued.location).body, before.body)
        with closing(connect_database(self.db)) as db:
            store = AttendanceStore(db)
            key = TicketKey('DAY', '材料站', 'A')
            self.assertTrue(store.is_sealed(key))
            current = store.get_current(key)
            self.assertEqual((current.start, current.end, current.version), (0, 40, 1))

    def test_no_attendance(self):
        self.prepare()
        preview = self.preview()
        self.assertIn('无可签工时', preview.body)
        self.assertIn('0 分钟', preview.body)
        self.assertIn('无有效原单', preview.body)
        response = self.issue(preview)
        self.assertEqual(response.status, 409)
        self.assertIsNone(response.location)
        self.assert_no_issuance()

    def test_unknown_person(self):
        self.prepare()
        self.assertEqual(self.browser.get('/review', period='DAY', person='UNKNOWN').status, 404)
        self.assertIn('无可签工时', self.preview().body)
        self.assert_no_issuance()

    def test_rejected_intake(self):
        self.prepare()
        self.assertEqual(self.record(start=55, end=61).status, 422)
        preview = self.preview()
        self.assertIn('无可签工时', preview.body)
        self.assertEqual(self.issue(preview).status, 409)
        self.assert_no_issuance()
        with closing(connect_database(self.db)) as db:
            self.assertEqual(AttendanceStore(db).list_current('DAY', 'P01'), ())

    def test_seen_belongs_to_period_and_person(self):
        self.prepare()
        self.enroll(person='P02')
        self.open_period(period='OTHER')
        self.enroll(period='OTHER')
        self.assertEqual(self.record().status, 303)
        page = self.preview()
        self.assertEqual(self.issue(page, person='P02').status, 409)
        self.assertEqual(self.issue(page, period='OTHER').status, 409)
        self.assert_no_issuance()
        self.assertEqual(self.issue(page).status, 303)

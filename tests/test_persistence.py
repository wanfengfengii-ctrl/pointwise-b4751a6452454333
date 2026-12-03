from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from attendance.store import AttendanceStore, TicketKey
from certificates.lookup import collect_certificate
from roster.store import RosterStore
from sessions.lifecycle import PeriodLedger
from sessions.service import SessionService
from sessions.stations import UnknownWorkGroup
from web.routing import connect_database, initialize_database, load_sample, transaction

from tests.test_workday import BrowserTestCase, read_sample


class PersistenceTests(BrowserTestCase):
    def test_reinitialize(self):
        self.assertTrue(load_sample(self.db))
        sample = read_sample()
        period = sample['period']
        self.enroll(person='P03', name='小林', period=period)
        self.assertEqual(self.record(period=period, end=30).status, 303)
        self.assertEqual(self.correct(period=period, end=40).status, 303)
        issued = self.issue(self.preview(period=period), period=period)
        self.assertEqual(issued.status, 303)
        self.assertEqual(self.browser.post(issued.location + '/notes', note=sample['note']).status, 303)
        before = self.browser.get(issued.location)
        self.assertEqual(before.status, 200)
        with closing(connect_database(self.db)) as db, transaction(db):
            closed = SessionService(db).close(period)
        initialize_database(self.db)
        self.assertFalse(load_sample(self.db))
        self.assertEqual(self.browser.get(issued.location).body, before.body)
        replay = self.record(period=period, end=30)
        self.assertEqual(replay.status, 303)
        self.assertIn('首收时段 [0,30)', self.browser.get(replay.location).body)
        self.assertEqual(self.record(period=period, number='NEW').status, 409)
        key = TicketKey(period, '材料站', 'A')
        with closing(connect_database(self.db)) as db, transaction(db, write=False):
            self.assertEqual(SessionService(db).get(period), closed)
            people = RosterStore(db).list_group_members(period, 'materials')
            self.assertEqual({person.person_id for person in people}, {'P01', 'P02', 'P03'})
            current = AttendanceStore(db).get_current(key)
            self.assertEqual((current.version, current.start, current.end), (2, 0, 40))
            kept = collect_certificate(db, issued.location.rsplit('/', 1)[1])
            self.assertEqual(kept.certificate.basis.minutes, 40)
            self.assertEqual([(ref.number, ref.version) for ref in kept.certificate.basis.sources], [('A', 2)])
            self.assertEqual([note.text for note in kept.notes], [sample['note']])

    def test_sample_is_atomic(self):
        document = read_sample()
        document['people'][1]['groups'].append('missing')
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'sample.sqlite3'
            initialize_database(path)
            with self.assertRaises(UnknownWorkGroup):
                load_sample(path, document)
            with closing(connect_database(path)) as db:
                self.assertFalse(PeriodLedger(db).exists(document['period']))
                for table in ('work_groups', 'participants', 'memberships'):
                    self.assertEqual(db.execute(f'SELECT COUNT(*) FROM {table}').fetchone()[0], 0)
            self.assertTrue(load_sample(path))

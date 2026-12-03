from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from attendance.intake import receive_ticket
from attendance.store import TicketKey
from certificates.issue import issue_certificate
from certificates.lookup import collect_certificate
from certificates.notes import add_note
from review.previews import create_preview
from roster.membership import enroll
from sessions.service import SessionService
from sessions.stations import WorkGroup
from web.routing import connect_database, initialize_database, transaction

from tests.test_workday import BrowserTestCase


class CollectionTests(BrowserTestCase):
    def issue_one(self):
        self.open_period()
        self.enroll()
        self.assertEqual(self.record().status, 303)
        response = self.issue(self.preview())
        self.assertEqual(response.status, 303)
        return response.location

    def test_note_and_reopen(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'receipt.sqlite3'
            initialize_database(path)
            with closing(connect_database(path)) as db, transaction(db):
                SessionService(db).open('ART', 0, 60, [WorkGroup('materials', '材料组')])
                enroll(db, 'ART', 'materials', 'P01', '阿青')
                receive_ticket(db, TicketKey('ART', '材料站', 'A'), 'materials', 'P01', 5, 40)
                seen = create_preview(db, 'ART', 'P01')
                certificate = issue_certificate(db, 'ART', 'P01', seen.seen_id)
                add_note(db, certificate.number, '校正标题留白。')
                add_note(db, certificate.number, '装订时保留原件。')
            initialize_database(path)
            with closing(connect_database(path)) as db, transaction(db, write=False):
                reopened = collect_certificate(db, certificate.number)
            self.assertEqual(reopened.certificate, certificate)
            self.assertEqual(reopened.certificate.body, '阿青（P01）在 ART 社区壁画制作活动完成 35 分钟志愿服务。')
            basis = reopened.certificate.basis
            self.assertEqual((basis.intervals, basis.minutes), (((5, 40),), 35))
            self.assertEqual([(s.station, s.number, s.version) for s in basis.sources], [('材料站', 'A', 1)])
            self.assertEqual([note.text for note in reopened.notes], ['校正标题留白。', '装订时保留原件。'])

    def test_blank_note(self):
        location = self.issue_one()
        before = self.browser.get(location)
        self.assertEqual(before.status, 200)
        self.assertEqual(self.browser.post(location + '/notes', note=' \n ').status, 422)
        after = self.browser.get(location)
        self.assertEqual(after.body, before.body)
        with closing(connect_database(self.db)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM certificate_notes').fetchone()[0], 0)

    def test_unknown_receipt(self):
        unknown = '/receipts/HY-999999'
        self.assertEqual(self.browser.get(unknown).status, 404)
        self.assertEqual(self.browser.post(unknown + '/notes', note='勘误').status, 404)
        with closing(connect_database(self.db)) as db:
            self.assertEqual(db.execute('SELECT COUNT(*) FROM certificate_notes').fetchone()[0], 0)

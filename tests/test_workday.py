from contextlib import closing, contextmanager
from dataclasses import dataclass
from http.server import ThreadingHTTPServer
import json
from pathlib import Path
import re
from tempfile import TemporaryDirectory
from threading import Thread
import unittest
from urllib.error import HTTPError
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener

from certificates.lookup import collect_certificate
from web.routing import SAMPLE_PATH, build_handler, connect_database, initialize_database, load_sample, transaction


class ManualRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class Page:
    status: int
    body: str
    location: str | None


class Browser:
    def __init__(self, base: str):
        self.base = base
        self.opener = build_opener(ManualRedirects())

    def _request(self, path: str, data: bytes | None = None) -> Page:
        request = Request(self.base + path, data=data)
        try:
            response = self.opener.open(request, timeout=5)
        except HTTPError as error:
            response = error
        with closing(response):
            return Page(response.code, response.read().decode('utf-8'), response.headers.get('Location'))

    def get(self, path: str, **fields) -> Page:
        if fields:
            path += '?' + urlencode(fields)
        return self._request(path)

    def post(self, path: str, **fields) -> Page:
        return self._request(path, urlencode(fields).encode('ascii'))


@contextmanager
def serve_database(path: Path, port: int = 0):
    initialize_database(path)
    handler = build_handler(path, log_requests=False)
    with ThreadingHTTPServer(('127.0.0.1', port), handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={'poll_interval': 0.02}, daemon=True)
        thread.start()
        try:
            yield f'http://127.0.0.1:{server.server_port}'
        finally:
            server.shutdown()
            thread.join(timeout=5)
            if thread.is_alive():
                raise RuntimeError('环回测试服务未停止')


def read_sample() -> dict:
    with SAMPLE_PATH.open(encoding='utf-8') as file:
        return json.load(file)


def seen_number(page: Page) -> str:
    match = re.search(r'name="seen" value="([0-9]+)"', page.body)
    if match is None:
        raise AssertionError('核对页面缺少所见号')
    return match.group(1)


class BrowserTestCase(unittest.TestCase):
    def setUp(self):
        directory = self.enterContext(TemporaryDirectory())
        self.db = Path(directory) / 'workday.sqlite3'
        self.browser = Browser(self.enterContext(serve_database(self.db)))

    def open_period(self, period='DAY', end=60, groups='materials=材料组\noutline=描线组'):
        page = self.browser.post('/periods/open', period=period, start=0, end=end, groups=groups)
        self.assertEqual(page.status, 303, page.body)
        return page

    def enroll(self, person='P01', group='materials', name='阿青', period='DAY'):
        page = self.browser.post('/roster/enroll', period=period, person=person, group=group, name=name)
        self.assertEqual(page.status, 303, page.body)
        return page

    def record(self, *, number='A', station='材料站', group='materials', person='P01', start=0, end=40, period='DAY'):
        return self.browser.post('/tickets/record', period=period, station=station, number=number,
                                 group=group, person=person, start=start, end=end)

    def correct(self, *, number='A', station='材料站', start=0, end=40, period='DAY', editor='值班员林禾'):
        return self.browser.post('/tickets/correct', period=period, station=station, number=number,
                                 start=start, end=end, editor=editor)

    def preview(self, person='P01', period='DAY'):
        page = self.browser.get('/review', period=period, person=person)
        self.assertEqual(page.status, 200, page.body)
        return page

    def issue(self, page: Page, person='P01', period='DAY'):
        return self.browser.post('/certificates/issue', period=period, person=person, seen=seen_number(page))

    def certificate_at(self, location: str):
        with closing(connect_database(self.db)) as db, transaction(db, write=False):
            return collect_certificate(db, location.rsplit('/', 1)[1]).certificate


class WorkdayTests(unittest.TestCase):
    def test_two_browser_reopen(self):
        sample = read_sample()
        period = sample['period']
        expected_body = '阿青（P01）在 HUAI-01 社区壁画制作活动完成 60 分钟志愿服务。'
        expected_sources = [('材料站', 'A', 2), ('描线站', 'B', 1)]
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'mural.sqlite3'
            with serve_database(path) as base:
                self.assertTrue(load_sample(path))
                first = Browser(base)
                intake = first.get('/intake', period=period, group='materials')
                self.assertEqual(intake.status, 200)
                self.assertIn('阿青（P01）', intake.body)
                self.assertIn('阿青（P02）', intake.body)
                for ticket in sample['tickets']:
                    recorded = first.post('/tickets/record', period=period, **ticket)
                    self.assertEqual(recorded.status, 303, recorded.body)
                    self.assertEqual(first.get(recorded.location).status, 200)
                revised = first.post('/tickets/correct', period=period, **sample['correction'])
                self.assertEqual(revised.status, 303, revised.body)
                self.assertIn('第 2 版 · [0,40)', first.get(revised.location).body)
                second_person = first.get('/review', period=period, person='P02')
                self.assertIn('10 分钟', second_person.body)
                self.assertIn('材料站 / C', second_person.body)
                self.assertNotIn('材料站 / A', second_person.body)
                preview = first.get('/review', period=period, person='P01')
                self.assertEqual(preview.status, 200)
                self.assertIn('60 分钟', preview.body)
                self.assertIn('覆盖区间 [0,60)', preview.body)
                issued = first.post('/certificates/issue', period=period, person='P01', seen=seen_number(preview))
                self.assertEqual(issued.status, 303, issued.body)
                location = issued.location
                before = first.get(location)
                self.assertEqual(before.status, 200)
                self.assertIn(expected_body, before.body)
                updated = first.post(location + '/notes', note=sample['note'])
                self.assertEqual((updated.status, updated.location), (303, location))
                annotated = first.get(location)
                self.assertEqual(annotated.status, 200)
                self.assertIn(sample['note'], annotated.body)
            with serve_database(path, urlsplit(base).port) as reopened:
                self.assertEqual(reopened, base)
                second = Browser(reopened)
                after = second.get(location)
                self.assertEqual(after.status, 200)
                self.assertEqual(after.body, annotated.body)
                self.assertIn(f'<p id="certificate-body">{expected_body}</p>', after.body)
                self.assertIn('材料站 / A</a> · 第 2 版', after.body)
                self.assertIn('描线站 / B</a> · 第 1 版', after.body)
                self.assertIn(f'<h2>排版勘误说明</h2><ol><li>{sample["note"]}</li></ol>', after.body)
                with closing(connect_database(path)) as db, transaction(db, write=False):
                    collected = collect_certificate(db, location.rsplit('/', 1)[1])
                basis = collected.certificate.basis
                sources = [(source.station, source.number, source.version) for source in basis.sources]
                notes = [note.text for note in collected.notes]
                self.assertEqual((basis.minutes, basis.intervals, sources), (60, ((0, 60),), expected_sources))
                self.assertEqual(collected.certificate.body, expected_body)
                self.assertEqual(notes, [sample['note']])
        print('POINTWISE_SCENARIO ' + json.dumps({
            'case_id': 't8.two_browser_reopen',
            'input': {'tickets': sample['tickets'], 'correction': sample['correction'], 'person': 'P01'},
            'expected': {'preview_shows_60': True, 'preview_shows_0_to_60': True},
            'actual': {'preview_shows_60': '60 分钟' in preview.body,
                       'preview_shows_0_to_60': '覆盖区间 [0,60)' in preview.body},
            'downstream_expected': {'minutes': 60, 'intervals': [[0, 60]], 'sources': expected_sources,
                                    'body': expected_body, 'notes': [sample['note']], 'same_page': True},
            'downstream_actual': {'minutes': basis.minutes, 'intervals': basis.intervals, 'sources': sources,
                                  'body': collected.certificate.body, 'notes': notes,
                                  'same_page': after.body == annotated.body},
            'code_paths': ['attendance/corrections.py', 'review/coverage.py', 'review/approval.py',
                           'certificates/issue.py', 'certificates/lookup.py', 'web/routing.py'],
            'oracle': 'A 更正后覆盖第 0 至 39 分钟，B 覆盖第 30 至 59 分钟。去掉重复的 10 分钟后为 60，C 属另一人。签发正文和逐条原单版本按样例手算，另对照同地址重开前的领取页。',
        }, ensure_ascii=False), flush=True)

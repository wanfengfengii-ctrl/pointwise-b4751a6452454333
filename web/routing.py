import argparse
from contextlib import closing, contextmanager
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import re
import sqlite3
from urllib.parse import parse_qs, unquote, urlencode, urlsplit

from attendance.corrections import CorrectionLocked, MissingEditor, UnknownTicket
from attendance.eligibility import ClosedWorkPeriod, IneligibleParticipant
from attendance.intake import TicketConflict
from attendance.store import AttendanceStore, InvalidTicketKey
from certificates.lookup import UnknownReceipt
from certificates.notes import EmptyNote
from certificates.store import CertificateStore
from kits.errors import (
    KitFormError,
    KitMoveConflict,
    KitNoPlan,
    KitSpecError,
    UnknownKit,
    UnknownKitNote,
    UnknownKitReport,
)
from kits.store import KitStore
from review.approval import NoBillableHours, StalePreview
from review.previews import UnknownParticipant
from review.store import ReviewStore
from roster.membership import enroll
from roster.people import InvalidParticipant, ParticipantConflict
from roster.store import RosterStore
from sessions.lifecycle import PeriodExists, PeriodLedger, UnknownWorkPeriod
from sessions.periods import InvalidInterval, InvalidPeriod
from sessions.service import SessionService
from sessions.stations import InvalidWorkGroup, UnknownWorkGroup, WorkGroup
from web import intake_pages, kit_pages, receipt_pages, review_pages


SAMPLE_PATH = Path(__file__).resolve().parents[1] / 'examples' / 'mural-day.json'
_MAX_FORM_SIZE = 65536


class InvalidForm(ValueError):
    pass


class UnknownPage(LookupError):
    pass


_NOT_FOUND = (UnknownPage, UnknownParticipant, UnknownReceipt, UnknownTicket, UnknownWorkGroup,
              UnknownWorkPeriod, UnknownKit, UnknownKitReport, UnknownKitNote)
_CONFLICT = (ClosedWorkPeriod, CorrectionLocked, NoBillableHours, ParticipantConflict, PeriodExists,
             StalePreview, TicketConflict, KitNoPlan, KitMoveConflict)
_UNPROCESSABLE = (EmptyNote, InvalidInterval, InvalidParticipant, InvalidPeriod, InvalidTicketKey,
                  InvalidWorkGroup, MissingEditor, KitFormError, KitSpecError)


def connect_database(path: str | Path) -> sqlite3.Connection:
    db = sqlite3.connect(path, isolation_level=None, timeout=5)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA foreign_keys = ON')
    return db


@contextmanager
def transaction(db: sqlite3.Connection, *, write: bool = True):
    db.execute('BEGIN IMMEDIATE' if write else 'BEGIN')
    try:
        yield db
        db.commit()
    except BaseException:
        db.rollback()
        raise


def initialize_database(path: str | Path) -> None:
    with closing(connect_database(path)) as db, transaction(db):
        PeriodLedger(db).initialize()
        RosterStore(db).initialize()
        AttendanceStore(db).initialize()
        ReviewStore(db).initialize()
        CertificateStore(db).initialize()
        KitStore(db).initialize()


def load_sample(path: str | Path, document: dict | None = None) -> bool:
    if document is None:
        with SAMPLE_PATH.open(encoding='utf-8') as sample:
            document = json.load(sample)
    period_id = document['period']
    with closing(connect_database(path)) as db, transaction(db):
        if PeriodLedger(db).exists(period_id):
            return False
        groups = [WorkGroup(**group) for group in document['groups']]
        SessionService(db).open(period_id, document['start'], document['end'], groups)
        for person in document['people']:
            for group_code in person['groups']:
                enroll(db, period_id, group_code, person['person'], person['name'])
    return True


def _layout(title: str, body: str) -> str:
    return f'''<!doctype html>
<html lang="zh-CN"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · 槐荫社区壁画</title>
<style>
:root {{ color-scheme: light; color: #25352d; background: #f6f4eb; font: 16px/1.55 system-ui, sans-serif; }}
body {{ margin: 0; }} header {{ background: #203e31; padding: 1rem max(1rem, calc((100% - 48rem) / 2)); }}
header a {{ color: #fff9e7; font-weight: 700; text-decoration: none; }} main {{ max-width: 48rem; margin: auto; padding: 1rem; }}
h1, h2, h3, p {{ margin: 0 0 .75rem; }} h1 {{ margin-block: .5rem 1.25rem; }}
section {{ background: #fffdf6; border: 1px solid #d7d9cb; border-radius: .65rem; padding: 1.15rem; margin-bottom: 1rem; }}
form {{ display: flex; align-items: end; flex-wrap: wrap; gap: .75rem; }} label {{ display: grid; gap: .2rem; }}
input, select, textarea, button {{ font: inherit; padding: .45rem .65rem; border: 1px solid #778779; border-radius: .3rem; }}
input, select, textarea {{ background: white; color: inherit; max-width: 100%; box-sizing: border-box; }}
button {{ background: #2a5942; color: white; cursor: pointer; }} button:disabled {{ background: #68766a; cursor: default; }}
a {{ color: #216044; }} .minutes {{ font-size: 1.5rem; font-weight: 700; }} #certificate-body {{ overflow-wrap: anywhere; }}
</style></head><body><header><a href="/">槐荫社区壁画</a></header>
<main><h1>{escape(title)}</h1>{body}</main></body></html>'''


def _fields(encoded: str) -> dict[str, str]:
    try:
        values = parse_qs(encoded, keep_blank_values=True, max_num_fields=40, errors='strict')
    except ValueError as error:
        raise InvalidForm('表单编码无效或字段过多。') from error
    fields = {}
    for name, entries in values.items():
        if len(entries) != 1:
            raise InvalidForm(f'字段 {name} 只能填写一次。')
        value = entries[0].strip()
        if '\x00' in value:
            raise InvalidForm(f'字段 {name} 含无效字符。')
        fields[name] = value
    return fields


def _get(db: sqlite3.Connection, path: str, fields: dict[str, str]) -> tuple[str, str]:
    if path == '/':
        return '工时凭据工作台', intake_pages.render_start()
    if path == '/intake':
        return '点收台', intake_pages.render_intake(db, fields.get('period', ''), fields.get('group', ''), fields.get('station', ''))
    if path == '/tickets/original':
        return '签到原执', intake_pages.render_original_receipt(db, fields)
    if path == '/tickets/history':
        return '更正记录', intake_pages.render_ticket_history(db, fields)
    if path == '/review':
        return '核对与签发', review_pages.render_preview(db, fields.get('period', ''), fields.get('person', ''))
    receipt = re.fullmatch(r'/receipts/([^/]+)', path)
    if receipt:
        return '领取凭据', receipt_pages.render_receipt(db, receipt.group(1))
    raise UnknownPage('没有该办理入口。')


def _post(db: sqlite3.Connection, path: str, fields: dict[str, str]) -> str:
    action = {
        '/periods/open': intake_pages.submit_open,
        '/roster/enroll': intake_pages.submit_enrollment,
        '/tickets/record': intake_pages.submit_record,
        '/tickets/correct': intake_pages.submit_correction,
        '/certificates/issue': review_pages.submit_issue,
    }.get(path)
    if action is not None:
        return action(db, fields)
    note = re.fullmatch(r'/receipts/([^/]+)/notes', path)
    if note:
        return receipt_pages.submit_note(db, note.group(1), fields)
    raise UnknownPage('没有该办理入口。')


def _return_link(path: str, fields: dict[str, str]) -> tuple[str, str]:
    period = fields.get('period', '')
    if path == '/certificates/issue' and period and fields.get('person'):
        query = urlencode({'period': period, 'person': fields['person']})
        return '/review?' + query, '刷新工时依据'
    receipt = re.fullmatch(r'/receipts/(HY-[0-9]+)/notes', path)
    if receipt:
        return '/receipts/' + receipt.group(1), '返回领取页'
    kit_preview = re.fullmatch(r'/receipts/([^/]+)/kits(?:/preview)?', path)
    if kit_preview:
        return '/receipts/' + kit_preview.group(1) + '/kits', '返回勘误套件工单'
    kit_move = re.fullmatch(r'/kits/([^/]+)/move', path)
    if kit_move:
        return '/kits/' + kit_move.group(1), '返回套件现场页'
    kit_page = re.fullmatch(r'/kits/([^/]+)(?:/print|/state)?', path)
    if kit_page:
        return '/kits/' + kit_page.group(1), '返回套件现场页'
    if period and path != '/periods/open':
        query = urlencode({key: fields[key] for key in ('period', 'group', 'station') if key in fields})
        return '/intake?' + query, '返回本场点收台'
    return '/', '返回工作台'


def build_handler(path: str | Path, *, log_requests: bool = True) -> type[BaseHTTPRequestHandler]:
    db_path = path

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format_string, *args):
            if log_requests:
                super().log_message(format_string, *args)

        def do_GET(self):
            self._dispatch(post=False)

        def do_POST(self):
            self._dispatch(post=True)

        def _form(self) -> dict[str, str]:
            if self.headers.get_content_type() != 'application/x-www-form-urlencoded':
                raise InvalidForm('请使用网页表单提交。')
            try:
                length = int(self.headers.get('Content-Length', ''))
                if not 0 <= length <= _MAX_FORM_SIZE:
                    raise ValueError('invalid size')
                encoded = self.rfile.read(length).decode('utf-8')
            except ValueError as error:
                raise InvalidForm('表单大小或编码无效。') from error
            return _fields(encoded)

        def _dispatch(self, *, post: bool):
            route = '/'
            fields = {}
            try:
                try:
                    target = urlsplit(self.path)
                    route = unquote(target.path, errors='strict')
                except ValueError as error:
                    raise InvalidForm('地址编码无效。') from error
                fields = self._form() if post else _fields(target.query)
                with closing(connect_database(db_path)) as db, transaction(db, write=post or route == '/review'):
                    response = kit_pages.dispatch(db, route, fields, post)
                    if response is None:
                        if post:
                            response = kit_pages.KitResponse(
                                kind='redirect', location=_post(db, route, fields))
                        else:
                            title, body = _get(db, route, fields)
                            response = kit_pages.KitResponse(kind='html', title=title, fragment=body)
                if response.kind == 'redirect':
                    self.send_response(303)
                    self.send_header('Location', response.location)
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('Content-Length', '0')
                    self.end_headers()
                elif response.kind == 'json':
                    self._json(200, response.json_text or '')
                else:
                    self._html(response.status, response.title, response.fragment)
            except InvalidForm as error:
                self._problem(400, error, route, fields)
            except _NOT_FOUND as error:
                self._problem(404, error, route, fields)
            except _CONFLICT as error:
                self._problem(409, error, route, fields)
            except (IneligibleParticipant, *_UNPROCESSABLE) as error:
                self._problem(422, error, route, fields)

        def _problem(self, status: int, error: Exception, route: str, fields: dict[str, str]):
            href, label = _return_link(route, fields)
            self._html(status, '办理未完成', f'<section><p>{escape(str(error))}</p><a href="{escape(href)}">{label}</a></section>')

        def _html(self, status: int, title: str, fragment: str):
            content = _layout(title, fragment).encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'text/html; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def _json(self, status: int, text: str):
            content = text.encode('utf-8')
            self.send_response(status)
            self.send_header('Content-Type', 'application/json; charset=utf-8')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)

    return Handler


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description='启动槐荫社区壁画工时凭据工作台')
    parser.add_argument('--db', type=Path, default=Path('mural.sqlite3'))
    parser.add_argument('--port', type=int, default=8000)
    parser.add_argument('--load-sample', action='store_true')
    args = parser.parse_args(argv)
    initialize_database(args.db)
    if args.load_sample:
        load_sample(args.db)
    with ThreadingHTTPServer(('127.0.0.1', args.port), build_handler(args.db)) as server:
        print(f'工作台 http://127.0.0.1:{server.server_port}/', flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            return


if __name__ == '__main__':
    main()

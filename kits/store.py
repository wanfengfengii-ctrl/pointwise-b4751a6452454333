"""勘误套件的 SQLite 持久化、当前实装帧与回报办理。"""

import json
import sqlite3
from dataclasses import dataclass, replace

from certificates.store import CertificateStore, receipt_id_of
from kits.errors import KitFormError, KitMoveConflict, UnknownKit, UnknownKitReport, UnknownKitNote
from kits.planner import Plan, materialize, plan_from_dict, plan_to_dict
from kits.spec import KitSpec, spec_from_dict, spec_to_dict


def kit_number(kit_id: int) -> str:
    return f'KIT-{kit_id:06d}'


def report_number(report_id: int) -> str:
    return f'RPT-{report_id:06d}'


def _kit_id(number: str) -> int | None:
    suffix = number.removeprefix('KIT-')
    if not (6 <= len(suffix) <= 19 and suffix.isascii() and suffix.isdecimal()):
        return None
    kit_id = int(suffix)
    if not (0 < kit_id <= 2**63 - 1 and kit_number(kit_id) == number):
        return None
    return kit_id


def _report_id(number: str) -> int | None:
    suffix = number.removeprefix('RPT-')
    if not (6 <= len(suffix) <= 19 and suffix.isascii() and suffix.isdecimal()):
        return None
    report_id = int(suffix)
    if not (0 < report_id <= 2**63 - 1 and report_number(report_id) == number):
        return None
    return report_id


@dataclass(frozen=True)
class KitRecord:
    id: int
    number: str
    receipt_number: str
    receipt_id: int
    spec: KitSpec
    plan: Plan
    note_texts: dict[str, str]
    current_version: int
    current_mask: int
    current_seen: str
    latest_report_id: int | None

    @property
    def latest_report_number(self) -> str | None:
        return report_number(self.latest_report_id) if self.latest_report_id else None


@dataclass(frozen=True)
class ReportView:
    number: str
    seq: int
    note_id: int
    remove: str
    install: str
    mask_after: int
    cells: tuple[str, ...]
    created_at: str


class KitStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS kit_kits (
                id INTEGER PRIMARY KEY,
                receipt_id INTEGER NOT NULL REFERENCES certificates(id),
                spec_json TEXT NOT NULL,
                plan_json TEXT NOT NULL,
                note_texts_json TEXT NOT NULL DEFAULT '{}',
                current_version INTEGER NOT NULL DEFAULT 0,
                current_mask INTEGER NOT NULL DEFAULT 0,
                current_seen TEXT NOT NULL DEFAULT '',
                latest_report_id INTEGER
            )
        ''')
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS kit_seens (
                id INTEGER PRIMARY KEY,
                kit_id INTEGER NOT NULL REFERENCES kit_kits(id),
                version INTEGER NOT NULL,
                UNIQUE(kit_id, version)
            )
        ''')
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS kit_reports (
                id INTEGER PRIMARY KEY,
                kit_id INTEGER NOT NULL REFERENCES kit_kits(id),
                seq INTEGER NOT NULL,
                seen_submitted TEXT NOT NULL,
                note_id INTEGER NOT NULL,
                remove_piece TEXT NOT NULL,
                install_piece TEXT NOT NULL,
                mask_after INTEGER NOT NULL,
                seen_after TEXT NOT NULL,
                snapshot_json TEXT NOT NULL,
                created_at TEXT NOT NULL DEFAULT (datetime('now'))
            )
        ''')
        self.db.execute('CREATE INDEX IF NOT EXISTS kit_reports_by_kit ON kit_reports(kit_id, id)')

    def create_kit(self, receipt_number: str, spec: KitSpec, local_plan: Plan,
                   note_texts: dict[str, str]) -> KitRecord:
        receipt_id = receipt_id_of(receipt_number)
        if receipt_id is None or CertificateStore(self.db).get_certificate(receipt_number) is None:
            from certificates.lookup import UnknownReceipt
            raise UnknownReceipt(f'没有领取号 {receipt_number}。')
        cursor = self.db.execute(
            '''INSERT INTO kit_kits
               (receipt_id, spec_json, plan_json, note_texts_json,
                current_version, current_mask, current_seen)
               VALUES (?, ?, '{}', ?, 0, 0, '')''',
            (receipt_id, json.dumps(spec_to_dict(spec), ensure_ascii=False),
             json.dumps(note_texts, ensure_ascii=False)),
        )
        kit_id = cursor.lastrowid
        number = kit_number(kit_id)
        plan = materialize(local_plan, number)
        seen_cursor = self.db.execute(
            'INSERT INTO kit_seens (kit_id, version) VALUES (?, 0)', (kit_id,))
        initial_seen = str(seen_cursor.lastrowid)
        self.db.execute(
            'UPDATE kit_kits SET plan_json = ?, current_seen = ? WHERE id = ?',
            (json.dumps(plan_to_dict(plan), ensure_ascii=False), initial_seen, kit_id),
        )
        record = self.get_kit(number)
        assert record is not None
        return record

    def get_kit(self, number: str) -> KitRecord | None:
        kit_id = _kit_id(number)
        if kit_id is None:
            return None
        row = self.db.execute('SELECT * FROM kit_kits WHERE id = ?', (kit_id,)).fetchone()
        if row is None:
            return None
        spec = spec_from_dict(json.loads(row['spec_json']))
        plan = plan_from_dict(json.loads(row['plan_json']))
        note_texts = {str(k): str(v) for k, v in json.loads(row['note_texts_json'] or '{}').items()}
        receipt_row = self.db.execute('SELECT id FROM certificates WHERE id = ?',
                                      (row['receipt_id'],)).fetchone()
        receipt_number = f'HY-{row["receipt_id"]:06d}' if receipt_row else ''
        return KitRecord(
            id=row['id'],
            number=kit_number(row['id']),
            receipt_number=receipt_number,
            receipt_id=row['receipt_id'],
            spec=spec,
            plan=plan,
            note_texts=note_texts,
            current_version=row['current_version'],
            current_mask=row['current_mask'],
            current_seen=row['current_seen'],
            latest_report_id=row['latest_report_id'],
        )

    def require_kit(self, number: str) -> KitRecord:
        record = self.get_kit(number)
        if record is None:
            raise UnknownKit(f'没有套件号 {number}。')
        return record

    def get_report_frame(self, kit_number: str, report_number_value: str) -> dict:
        record = self.require_kit(kit_number)
        report_id = _report_id(report_number_value)
        if report_id is None:
            raise UnknownKitReport(f'没有回报号 {report_number_value}。')
        row = self.db.execute(
            'SELECT snapshot_json, kit_id FROM kit_reports WHERE id = ?', (report_id,)).fetchone()
        if row is None or row['kit_id'] != record.id:
            raise UnknownKitReport(f'回报号 {report_number_value} 不属于套件 {kit_number}。')
        frame = json.loads(row['snapshot_json'])
        # 以存储的当时快照为准；补齐与当前帧一致的键形状。
        return frame

    def list_reports(self, record: KitRecord) -> tuple[ReportView, ...]:
        rows = self.db.execute(
            '''SELECT id, seq, note_id, remove_piece, install_piece, mask_after, created_at
               FROM kit_reports WHERE kit_id = ? ORDER BY id''',
            (record.id,),
        ).fetchall()
        views = []
        for row in rows:
            views.append(ReportView(
                number=report_number(row['id']),
                seq=row['seq'],
                note_id=row['note_id'],
                remove=row['remove_piece'],
                install=row['install_piece'],
                mask_after=row['mask_after'],
                cells=record.plan.faces[row['mask_after']],
                created_at=row['created_at'],
            ))
        return tuple(views)

    def list_kits_for_receipt(self, receipt_number: str) -> tuple[tuple[str, int, tuple[str, ...]], ...]:
        receipt_id = receipt_id_of(receipt_number)
        if receipt_id is None:
            return ()
        rows = self.db.execute(
            'SELECT id, current_mask, plan_json FROM kit_kits WHERE receipt_id = ? ORDER BY id',
            (receipt_id,),
        ).fetchall()
        result = []
        for row in rows:
            plan = plan_from_dict(json.loads(row['plan_json']))
            result.append((kit_number(row['id']), row['current_mask'], plan.faces[row['current_mask']]))
        return result

    def submit_move(self, kit_number: str, fields: dict[str, str]) -> str:
        record = self.require_kit(kit_number)

        required = ('seen', 'note', 'remove', 'install')
        missing = [name for name in required if name not in fields]
        if missing:
            raise KitFormError('回报缺少字段：' + '、'.join(missing) + '。')
        seen_raw = fields['seen']
        note_raw = fields['note']
        remove = fields['remove']
        install = fields['install']

        if not seen_raw:
            raise KitFormError('回报缺少该页所见号 seen。')
        if not note_raw or not note_raw.isascii() or not note_raw.isdecimal():
            raise KitFormError('说明编号 note 必须是整数编号。')
        note_id = int(note_raw)
        if not remove and not install:
            raise KitFormError('取下件号与装入件号不能同时为空。')

        # 旧页：所见号必须是套件当前装法对应的最新页号；每次成功换装都会换号。
        if seen_raw != record.current_seen:
            raise KitMoveConflict('该页所见号已失效：套件已经换装，请用当前现场页的所见号报办。')

        note_index = next(
            (i for i, note in enumerate(record.spec.notes) if note.note_id == note_id), None)
        if note_index is None:
            known = {note.note_id for note in CertificateStore(self.db).list_notes(record.receipt_number)}
            if note_id not in known:
                raise UnknownKitNote(f'说明编号 {note_id} 在领取件 {record.receipt_number} 的排版说明中查不到。')
            raise KitMoveConflict(f'说明 {note_id} 不是套件 {record.number} 选定的两条说明之一。')

        action = next(a for a in record.plan.actions[record.current_mask] if a.note_id == note_id)
        if remove != action.remove or install != action.install:
            raise KitMoveConflict(
                '实报的取下/装入件号与该步的固定装法不符（或件号不属于本套件）；'
                '当前实装与回报均未改变。'
            )

        next_mask = record.current_mask ^ (1 << note_index)
        next_version = record.current_version + 1
        seen_cursor = self.db.execute(
            'INSERT INTO kit_seens (kit_id, version) VALUES (?, ?)',
            (record.id, next_version),
        )
        new_seen = str(seen_cursor.lastrowid)
        report_cursor = self.db.execute(
            '''INSERT INTO kit_reports
               (kit_id, seq, seen_submitted, note_id, remove_piece, install_piece,
                mask_after, seen_after, snapshot_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, '{}')''',
            (record.id, next_version, seen_raw, note_id, remove, install,
             next_mask, new_seen),
        )
        report_id = report_cursor.lastrowid
        report_no = report_number(report_id)
        updated = replace(
            record,
            current_version=next_version,
            current_mask=next_mask,
            current_seen=new_seen,
            latest_report_id=report_id,
        )
        frame = build_frame(updated, mask=next_mask, seen=new_seen, report_no=report_no)
        self.db.execute(
            'UPDATE kit_reports SET snapshot_json = ? WHERE id = ?',
            (json.dumps(frame, ensure_ascii=False), report_id),
        )
        self.db.execute(
            '''UPDATE kit_kits
               SET current_version = ?, current_mask = ?, current_seen = ?, latest_report_id = ?
               WHERE id = ?''',
            (next_version, next_mask, new_seen, report_id, record.id),
        )
        return f'/kits/{record.number}'


def build_frame(record: KitRecord, *, mask: int | None = None, seen: str | None = None,
               report_no: str | None = None) -> dict:
    """构造 KIT.md 约定的 JSON 当前实装帧（键序固定）。"""
    mask = record.current_mask if mask is None else mask
    seen = record.current_seen if seen is None else seen
    if report_no is None:
        report_no = record.latest_report_number
    mounting = record.plan.mountings[mask]
    return {
        'kit': record.number,
        'receipt': record.receipt_number,
        'seen': str(seen),
        'enabled': [note.note_id for i, note in enumerate(record.spec.notes) if mask & (1 << i)],
        'card': mounting.card,
        'strips': list(mounting.strips),
        'cells': list(record.plan.faces[mask]),
        'report': report_no,
        'actions': [
            {'note': action.note_id, 'remove': action.remove, 'install': action.install}
            for action in record.plan.actions[mask]
        ],
    }

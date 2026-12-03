from dataclasses import dataclass
import sqlite3

from review.store import PreviewBasis, decode_basis, encode_basis


@dataclass(frozen=True)
class Certificate:
    number: str
    body: str
    basis: PreviewBasis


@dataclass(frozen=True)
class CertificateNote:
    note_id: int
    text: str


def _receipt_number(receipt_id: int) -> str:
    return f'HY-{receipt_id:06d}'


def receipt_id_of(number: str) -> int | None:
    """领取号对应的 certificates 主键；格式不合法返回 None。"""
    return _receipt_id(number)


def _receipt_id(number: str) -> int | None:
    suffix = number.removeprefix('HY-')
    if not (6 <= len(suffix) <= 19 and suffix.isascii() and suffix.isdecimal()):
        return None
    receipt_id = int(suffix)
    if not 0 < receipt_id <= 2**63 - 1 or _receipt_number(receipt_id) != number:
        return None
    return receipt_id


def _from_row(row: sqlite3.Row) -> Certificate:
    return Certificate(_receipt_number(row['id']), row['body'], decode_basis(row['payload']))


class CertificateStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS certificates (
                id INTEGER PRIMARY KEY,
                confirmation_id INTEGER NOT NULL UNIQUE REFERENCES hours_confirmations(id),
                body TEXT NOT NULL,
                payload TEXT NOT NULL
            )
        ''')
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS certificate_notes (
                id INTEGER PRIMARY KEY,
                certificate_id INTEGER NOT NULL REFERENCES certificates(id),
                text TEXT NOT NULL
            )
        ''')
        self.db.execute('CREATE INDEX IF NOT EXISTS notes_by_certificate ON certificate_notes(certificate_id, id)')

    def insert_certificate(self, confirmation_id: int, body: str, basis: PreviewBasis) -> Certificate:
        cursor = self.db.execute('''
            INSERT INTO certificates (confirmation_id, body, payload) VALUES (?, ?, ?)
        ''', (confirmation_id, body, encode_basis(basis)))
        return Certificate(_receipt_number(cursor.lastrowid), body, basis)

    def for_confirmation(self, confirmation_id: int) -> Certificate | None:
        row = self.db.execute('''
            SELECT id, body, payload FROM certificates WHERE confirmation_id = ?
        ''', (confirmation_id,)).fetchone()
        return None if row is None else _from_row(row)

    def get_certificate(self, number: str) -> Certificate | None:
        receipt_id = _receipt_id(number)
        if receipt_id is None:
            return None
        row = self.db.execute('SELECT id, body, payload FROM certificates WHERE id = ?', (receipt_id,)).fetchone()
        return None if row is None else _from_row(row)

    def append_note(self, number: str, text: str) -> CertificateNote:
        cursor = self.db.execute('''
            INSERT INTO certificate_notes (certificate_id, text) VALUES (?, ?)
        ''', (_receipt_id(number), text))
        return CertificateNote(cursor.lastrowid, text)

    def list_notes(self, number: str) -> tuple[CertificateNote, ...]:
        rows = self.db.execute('''
            SELECT id, text FROM certificate_notes WHERE certificate_id = ? ORDER BY id
        ''', (_receipt_id(number),))
        return tuple(CertificateNote(row['id'], row['text']) for row in rows)

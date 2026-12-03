from dataclasses import asdict, dataclass
import json
import sqlite3


@dataclass(frozen=True)
class SourceReference:
    station: str
    number: str
    group_code: str
    version: int
    start: int
    end: int


@dataclass(frozen=True)
class PreviewBasis:
    period_id: str
    person_id: str
    short_name: str
    intervals: tuple[tuple[int, int], ...]
    minutes: int
    sources: tuple[SourceReference, ...]


@dataclass(frozen=True)
class HoursPreview:
    seen_id: int
    basis: PreviewBasis


def encode_basis(basis: PreviewBasis) -> str:
    return json.dumps(asdict(basis), ensure_ascii=False)


def decode_basis(payload: str) -> PreviewBasis:
    values = json.loads(payload)
    values['intervals'] = tuple(tuple(interval) for interval in values['intervals'])
    values['sources'] = tuple(SourceReference(**source) for source in values['sources'])
    return PreviewBasis(**values)


class ReviewStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS hours_previews (
                id INTEGER PRIMARY KEY,
                payload TEXT NOT NULL
            )
        ''')
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS hours_confirmations (
                id INTEGER PRIMARY KEY,
                seen_id INTEGER NOT NULL UNIQUE REFERENCES hours_previews(id)
            )
        ''')

    def save_preview(self, basis: PreviewBasis) -> HoursPreview:
        cursor = self.db.execute('INSERT INTO hours_previews (payload) VALUES (?)', (encode_basis(basis),))
        return HoursPreview(cursor.lastrowid, basis)

    def get_preview(self, seen_id: int) -> HoursPreview | None:
        if type(seen_id) is not int or not 0 < seen_id <= 2**63 - 1:
            return None
        row = self.db.execute('SELECT payload FROM hours_previews WHERE id = ?', (seen_id,)).fetchone()
        return None if row is None else HoursPreview(seen_id, decode_basis(row['payload']))

    def save_confirmation(self, seen_id: int) -> int:
        self.db.execute('''
            INSERT INTO hours_confirmations (seen_id) VALUES (?) ON CONFLICT (seen_id) DO NOTHING
        ''', (seen_id,))
        row = self.db.execute('SELECT id FROM hours_confirmations WHERE seen_id = ?', (seen_id,)).fetchone()
        return row['id']

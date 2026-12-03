from collections.abc import Iterable
from dataclasses import dataclass
import sqlite3


class InvalidTicketKey(ValueError):
    pass


@dataclass(frozen=True)
class TicketKey:
    period_id: str
    station: str
    number: str

    def __post_init__(self) -> None:
        if not all(isinstance(value, str) and value.strip() for value in self.parts()):
            raise InvalidTicketKey('请填写活动号、原站和原号。')

    def parts(self) -> tuple[str, str, str]:
        return self.period_id, self.station, self.number


@dataclass(frozen=True)
class OriginalTicket:
    key: TicketKey
    group_code: str
    person_id: str
    start: int
    end: int


@dataclass(frozen=True)
class EffectiveTicket:
    original: OriginalTicket
    version: int
    start: int
    end: int
    editor: str | None

    @property
    def key(self) -> TicketKey:
        return self.original.key


_CURRENT = '''
    SELECT t.*, COALESCE(c.version, 1) AS effective_version,
           COALESCE(c.start_minute, t.start_minute) AS effective_start,
           COALESCE(c.end_minute, t.end_minute) AS effective_end, c.editor
    FROM tickets AS t
    LEFT JOIN ticket_corrections AS c
      ON c.period_id = t.period_id AND c.station = t.station AND c.number = t.number
      AND c.version = (
          SELECT MAX(history.version) FROM ticket_corrections AS history
          WHERE history.period_id = t.period_id AND history.station = t.station AND history.number = t.number
      )
'''


def _original_from_row(row: sqlite3.Row) -> OriginalTicket:
    key = TicketKey(row['period_id'], row['station'], row['number'])
    return OriginalTicket(key, row['group_code'], row['person_id'], row['start_minute'], row['end_minute'])


def _effective_from_row(row: sqlite3.Row) -> EffectiveTicket:
    return EffectiveTicket(
        _original_from_row(row), row['effective_version'], row['effective_start'],
        row['effective_end'], row['editor'],
    )


class AttendanceStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS tickets (
                period_id TEXT NOT NULL,
                station TEXT NOT NULL,
                number TEXT NOT NULL,
                group_code TEXT NOT NULL,
                person_id TEXT NOT NULL,
                start_minute INTEGER NOT NULL CHECK (start_minute >= 0),
                end_minute INTEGER NOT NULL CHECK (end_minute > start_minute),
                sealed INTEGER NOT NULL DEFAULT 0 CHECK (sealed IN (0, 1)),
                PRIMARY KEY (period_id, station, number),
                FOREIGN KEY (period_id, person_id, group_code)
                    REFERENCES memberships(period_id, person_id, group_code)
            )
        ''')
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS ticket_corrections (
                period_id TEXT NOT NULL,
                station TEXT NOT NULL,
                number TEXT NOT NULL,
                version INTEGER NOT NULL CHECK (version > 1),
                start_minute INTEGER NOT NULL CHECK (start_minute >= 0),
                end_minute INTEGER NOT NULL CHECK (end_minute > start_minute),
                editor TEXT NOT NULL,
                PRIMARY KEY (period_id, station, number, version),
                FOREIGN KEY (period_id, station, number) REFERENCES tickets(period_id, station, number)
            )
        ''')
        self.db.execute('CREATE INDEX IF NOT EXISTS tickets_by_person ON tickets(period_id, person_id)')

    def get_original(self, key: TicketKey) -> OriginalTicket | None:
        row = self.db.execute('''
            SELECT * FROM tickets WHERE period_id = ? AND station = ? AND number = ?
        ''', key.parts()).fetchone()
        return None if row is None else _original_from_row(row)

    def insert_original(self, ticket: OriginalTicket) -> None:
        self.db.execute('''
            INSERT INTO tickets (period_id, station, number, group_code, person_id, start_minute, end_minute)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (*ticket.key.parts(), ticket.group_code, ticket.person_id, ticket.start, ticket.end))

    def get_current(self, key: TicketKey) -> EffectiveTicket | None:
        row = self.db.execute(
            _CURRENT + ' WHERE t.period_id = ? AND t.station = ? AND t.number = ?', key.parts(),
        ).fetchone()
        return None if row is None else _effective_from_row(row)

    def append_correction(self, ticket: EffectiveTicket) -> None:
        self.db.execute('''
            INSERT INTO ticket_corrections (period_id, station, number, version, start_minute, end_minute, editor)
            VALUES (?, ?, ?, ?, ?, ?, ?)
        ''', (*ticket.key.parts(), ticket.version, ticket.start, ticket.end, ticket.editor))

    def history(self, original: OriginalTicket) -> tuple[EffectiveTicket, ...]:
        rows = self.db.execute('''
            SELECT version, start_minute, end_minute, editor FROM ticket_corrections
            WHERE period_id = ? AND station = ? AND number = ? ORDER BY version
        ''', original.key.parts())
        initial = EffectiveTicket(original, 1, original.start, original.end, None)
        revisions = tuple(
            EffectiveTicket(original, row['version'], row['start_minute'], row['end_minute'], row['editor'])
            for row in rows
        )
        return (initial, *revisions)

    def list_current(self, period_id: str, person_id: str) -> tuple[EffectiveTicket, ...]:
        rows = self.db.execute(_CURRENT + '''
            WHERE t.period_id = ? AND t.person_id = ?
            ORDER BY effective_start, effective_end, t.station, t.number
        ''', (period_id, person_id))
        return tuple(_effective_from_row(row) for row in rows)

    def is_sealed(self, key: TicketKey) -> bool:
        row = self.db.execute('''
            SELECT sealed FROM tickets WHERE period_id = ? AND station = ? AND number = ?
        ''', key.parts()).fetchone()
        return row is not None and bool(row['sealed'])

    def seal_sources(self, keys: Iterable[TicketKey]) -> None:
        self.db.executemany('''
            UPDATE tickets SET sealed = 1 WHERE period_id = ? AND station = ? AND number = ?
        ''', (key.parts() for key in keys))

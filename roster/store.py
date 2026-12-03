import sqlite3

from roster.people import Participant


class RosterStore:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS participants (
                period_id TEXT NOT NULL REFERENCES work_periods(period_id),
                person_id TEXT NOT NULL,
                short_name TEXT NOT NULL,
                PRIMARY KEY (period_id, person_id)
            )
        ''')
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS memberships (
                period_id TEXT NOT NULL,
                person_id TEXT NOT NULL,
                group_code TEXT NOT NULL,
                PRIMARY KEY (period_id, person_id, group_code),
                FOREIGN KEY (period_id, person_id) REFERENCES participants(period_id, person_id),
                FOREIGN KEY (period_id, group_code) REFERENCES work_groups(period_id, code)
            )
        ''')
        self.db.execute('''
            CREATE INDEX IF NOT EXISTS memberships_by_group ON memberships(period_id, group_code, person_id)
        ''')

    def get_person(self, period_id: str, person_id: str) -> Participant | None:
        row = self.db.execute(
            'SELECT short_name FROM participants WHERE period_id = ? AND person_id = ?',
            (period_id, person_id),
        ).fetchone()
        if row is None:
            return None
        return Participant(period_id, person_id, row['short_name'])

    def add_membership(self, participant: Participant, group_code: str) -> None:
        self.db.execute('''
            INSERT INTO participants (period_id, person_id, short_name) VALUES (?, ?, ?)
            ON CONFLICT (period_id, person_id) DO NOTHING
        ''', (participant.period_id, participant.person_id, participant.short_name))
        self.db.execute('''
            INSERT INTO memberships (period_id, person_id, group_code) VALUES (?, ?, ?)
            ON CONFLICT (period_id, person_id, group_code) DO NOTHING
        ''', (participant.period_id, participant.person_id, group_code))

    def has_membership(self, period_id: str, person_id: str, group_code: str) -> bool:
        row = self.db.execute('''
            SELECT 1 FROM memberships WHERE period_id = ? AND person_id = ? AND group_code = ?
        ''', (period_id, person_id, group_code)).fetchone()
        return row is not None

    def list_group_members(self, period_id: str, group_code: str) -> tuple[Participant, ...]:
        rows = self.db.execute('''
            SELECT p.person_id, p.short_name
            FROM memberships AS m JOIN participants AS p USING (period_id, person_id)
            WHERE m.period_id = ? AND m.group_code = ?
            ORDER BY p.short_name, p.person_id
        ''', (period_id, group_code))
        return tuple(Participant(period_id, row['person_id'], row['short_name']) for row in rows)

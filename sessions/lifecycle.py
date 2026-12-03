import sqlite3

from sessions.periods import WorkPeriod
from sessions.stations import WorkGroup


class UnknownWorkPeriod(LookupError):
    pass


class PeriodExists(Exception):
    pass


class PeriodLedger:
    def __init__(self, db: sqlite3.Connection):
        self.db = db

    def initialize(self) -> None:
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS work_periods (
                period_id TEXT PRIMARY KEY NOT NULL,
                start_minute INTEGER NOT NULL CHECK (start_minute = 0),
                end_minute INTEGER NOT NULL CHECK (end_minute > start_minute),
                is_open INTEGER NOT NULL CHECK (is_open IN (0, 1))
            )
        ''')
        self.db.execute('''
            CREATE TABLE IF NOT EXISTS work_groups (
                period_id TEXT NOT NULL REFERENCES work_periods(period_id),
                code TEXT NOT NULL,
                label TEXT NOT NULL,
                PRIMARY KEY (period_id, code)
            )
        ''')

    def exists(self, period_id: str) -> bool:
        return self.db.execute(
            'SELECT 1 FROM work_periods WHERE period_id = ?', (period_id,)
        ).fetchone() is not None

    def create(self, period: WorkPeriod, groups: tuple[WorkGroup, ...]) -> None:
        if self.exists(period.period_id):
            raise PeriodExists(f'工作场 {period.period_id} 已建立。')
        self.db.execute(
            'INSERT INTO work_periods (period_id, start_minute, end_minute, is_open) VALUES (?, ?, ?, ?)',
            (period.period_id, period.start, period.end, period.is_open),
        )
        self.db.executemany(
            'INSERT INTO work_groups (period_id, code, label) VALUES (?, ?, ?)',
            ((period.period_id, group.code, group.label) for group in groups),
        )

    def get(self, period_id: str) -> WorkPeriod:
        row = self.db.execute(
            'SELECT start_minute, end_minute, is_open FROM work_periods WHERE period_id = ?',
            (period_id,),
        ).fetchone()
        if row is None:
            raise UnknownWorkPeriod(f'没有工作场 {period_id}。')
        return WorkPeriod(period_id, row['start_minute'], row['end_minute'], bool(row['is_open']))

    def groups(self, period_id: str) -> tuple[WorkGroup, ...]:
        rows = self.db.execute(
            'SELECT code, label FROM work_groups WHERE period_id = ? ORDER BY code',
            (period_id,),
        )
        return tuple(WorkGroup(row['code'], row['label']) for row in rows)

    def close(self, period_id: str) -> WorkPeriod:
        period = self.get(period_id)
        if period.is_open:
            self.db.execute('UPDATE work_periods SET is_open = 0 WHERE period_id = ?', (period_id,))
        return WorkPeriod(period.period_id, period.start, period.end, False)

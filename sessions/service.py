from collections.abc import Iterable
import sqlite3

from sessions.lifecycle import PeriodLedger
from sessions.periods import InvalidPeriod, WorkPeriod, validate_period
from sessions.stations import WorkGroup, normalize_groups, require_group


class SessionService:
    def __init__(self, db: sqlite3.Connection):
        self.ledger = PeriodLedger(db)

    def open(self, period_id: str, start: int, end: int, groups: Iterable[WorkGroup]) -> WorkPeriod:
        period_id = period_id.strip()
        if not period_id:
            raise InvalidPeriod('请填写活动号。')
        validate_period(start, end)
        work_groups = normalize_groups(groups)
        period = WorkPeriod(period_id, start, end, True)
        self.ledger.create(period, work_groups)
        return period

    def get(self, period_id: str) -> WorkPeriod:
        return self.ledger.get(period_id)

    def groups(self, period_id: str) -> tuple[WorkGroup, ...]:
        self.get(period_id)
        return self.ledger.groups(period_id)

    def require_group(self, period_id: str, code: str) -> WorkGroup:
        return require_group(self.groups(period_id), code)

    def close(self, period_id: str) -> WorkPeriod:
        return self.ledger.close(period_id)

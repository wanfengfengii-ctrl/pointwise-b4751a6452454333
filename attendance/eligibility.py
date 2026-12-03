import sqlite3

from roster.membership import is_group_member
from sessions.periods import validate_interval
from sessions.service import SessionService


class ClosedWorkPeriod(Exception):
    pass


class IneligibleParticipant(Exception):
    pass


def require_first_intake(db: sqlite3.Connection, period_id: str, group_code: str,
                         person_id: str, start: int, end: int) -> None:
    sessions = SessionService(db)
    period = sessions.get(period_id)
    if not period.is_open:
        raise ClosedWorkPeriod('工作场已关闭，不能首次点收。')
    sessions.require_group(period_id, group_code)
    if not is_group_member(db, period_id, group_code, person_id):
        raise IneligibleParticipant(f'个人号 {person_id} 未取得本场 {group_code} 组准入。')
    validate_interval(period, start, end)


def validate_ticket_interval(db: sqlite3.Connection, period_id: str, start: int, end: int) -> None:
    validate_interval(SessionService(db).get(period_id), start, end)

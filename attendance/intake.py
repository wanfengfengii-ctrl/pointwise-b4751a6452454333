import sqlite3

from attendance.eligibility import require_first_intake
from attendance.store import AttendanceStore, OriginalTicket, TicketKey
from sessions.periods import InvalidInterval


class TicketConflict(Exception):
    pass


def receive_ticket(db: sqlite3.Connection, key: TicketKey, group_code: str,
                   person_id: str, start: int, end: int) -> OriginalTicket:
    store = AttendanceStore(db)
    original = store.get_original(key)
    if type(start) is not int or type(end) is not int:
        raise InvalidInterval('起止须为整数分钟。')
    submission = OriginalTicket(key, group_code, person_id, start, end)
    if original is not None:
        if original != submission:
            raise TicketConflict('该场该站的原号已登记，复投参数与首收不同。')
        return original
    require_first_intake(db, key.period_id, group_code, person_id, start, end)
    store.insert_original(submission)
    return submission

import sqlite3

from attendance.eligibility import validate_ticket_interval
from attendance.store import AttendanceStore, EffectiveTicket, TicketKey


class UnknownTicket(LookupError):
    pass


class CorrectionLocked(Exception):
    pass


class MissingEditor(ValueError):
    pass


def correct_ticket(db: sqlite3.Connection, key: TicketKey, start: int,
                   end: int, editor: str) -> EffectiveTicket:
    store = AttendanceStore(db)
    current = store.get_current(key)
    if current is None:
        raise UnknownTicket(f'本场在 {key.station} 未收到原号 {key.number}。')
    if store.is_sealed(key):
        raise CorrectionLocked('原单已用于签发，时段已封存。')
    validate_ticket_interval(db, key.period_id, start, end)
    editor = editor.strip()
    if not editor:
        raise MissingEditor('请填写办理更正的署名。')
    revised = EffectiveTicket(current.original, current.version + 1, start, end, editor)
    store.append_correction(revised)
    return revised

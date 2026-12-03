import sqlite3

from attendance.store import AttendanceStore
from review.coverage import merge_intervals, total_minutes
from review.store import HoursPreview, PreviewBasis, ReviewStore, SourceReference
from roster.store import RosterStore


class UnknownParticipant(LookupError):
    pass


def calculate_preview_basis(db: sqlite3.Connection, period_id: str, person_id: str) -> PreviewBasis:
    person = RosterStore(db).get_person(period_id, person_id)
    if person is None:
        raise UnknownParticipant(f'工作场 {period_id} 没有登记个人号 {person_id}。')
    tickets = AttendanceStore(db).list_current(period_id, person_id)
    intervals = merge_intervals((ticket.start, ticket.end) for ticket in tickets)
    sources = tuple(
        SourceReference(ticket.key.station, ticket.key.number, ticket.original.group_code,
                        ticket.version, ticket.start, ticket.end)
        for ticket in tickets
    )
    return PreviewBasis(period_id, person.person_id, person.short_name, intervals, total_minutes(intervals), sources)


def create_preview(db: sqlite3.Connection, period_id: str, person_id: str) -> HoursPreview:
    basis = calculate_preview_basis(db, period_id, person_id)
    return ReviewStore(db).save_preview(basis)

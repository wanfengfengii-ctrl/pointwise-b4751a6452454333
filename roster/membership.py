import sqlite3

from roster.people import Participant, ParticipantConflict, validate_participant
from roster.store import RosterStore
from sessions.service import SessionService


def enroll(db: sqlite3.Connection, period_id: str, group_code: str,
           person_id: str, short_name: str) -> Participant:
    group = SessionService(db).require_group(period_id, group_code)
    participant = validate_participant(period_id, person_id, short_name)
    roster = RosterStore(db)
    existing = roster.get_person(period_id, participant.person_id)
    if existing is not None and existing != participant:
        raise ParticipantConflict(f'个人号 {participant.person_id} 已登记为 {existing.short_name}。')
    roster.add_membership(participant, group.code)
    return participant


def is_group_member(db: sqlite3.Connection, period_id: str, group_code: str, person_id: str) -> bool:
    return RosterStore(db).has_membership(period_id, person_id, group_code)

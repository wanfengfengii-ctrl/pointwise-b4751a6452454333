import sqlite3

from roster.store import RosterStore


def group_person_options(db: sqlite3.Connection, period_id: str,
                         group_code: str) -> tuple[tuple[str, str], ...]:
    people = RosterStore(db).list_group_members(period_id, group_code)
    return tuple((person.person_id, f'{person.short_name}（{person.person_id}）') for person in people)

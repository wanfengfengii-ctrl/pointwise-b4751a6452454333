from dataclasses import dataclass


class InvalidParticipant(ValueError):
    pass


class ParticipantConflict(Exception):
    pass


@dataclass(frozen=True)
class Participant:
    period_id: str
    person_id: str
    short_name: str


def validate_participant(period_id: str, person_id: str, short_name: str) -> Participant:
    person_id = person_id.strip()
    short_name = short_name.strip()
    if not person_id or not short_name:
        raise InvalidParticipant('请填写已确认个人号和显示短名。')
    return Participant(period_id, person_id, short_name)

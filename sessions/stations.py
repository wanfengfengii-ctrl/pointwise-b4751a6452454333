from collections.abc import Iterable
from dataclasses import dataclass


class InvalidWorkGroup(ValueError):
    pass


class UnknownWorkGroup(LookupError):
    pass


@dataclass(frozen=True)
class WorkGroup:
    code: str
    label: str


def normalize_groups(groups: Iterable[WorkGroup]) -> tuple[WorkGroup, ...]:
    normalized = {}
    for group in groups:
        code = group.code.strip()
        label = group.label.strip()
        if not code or not label:
            raise InvalidWorkGroup('工作组须同时填写组码和组名。')
        if code in normalized:
            raise InvalidWorkGroup(f'组码重复：{code}')
        normalized[code] = WorkGroup(code, label)
    if not normalized:
        raise InvalidWorkGroup('请至少建立一个工作组。')
    return tuple(normalized[code] for code in sorted(normalized))


def require_group(groups: Iterable[WorkGroup], code: str) -> WorkGroup:
    for group in groups:
        if group.code == code:
            return group
    raise UnknownWorkGroup(f'本场没有工作组 {code}。')

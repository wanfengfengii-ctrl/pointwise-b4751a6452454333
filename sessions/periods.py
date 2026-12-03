from dataclasses import dataclass
import re


MAX_MINUTE = 2**63 - 1


class InvalidPeriod(ValueError):
    pass


class InvalidInterval(ValueError):
    pass


@dataclass(frozen=True)
class WorkPeriod:
    period_id: str
    start: int
    end: int
    is_open: bool


def validate_period(start: int, end: int) -> None:
    if type(start) is not int or type(end) is not int:
        raise InvalidPeriod('工作场边界须为整数分钟。')
    if start != 0 or not start < end <= MAX_MINUTE:
        raise InvalidPeriod('开工为第 0 分钟，场末须晚于开工且在可记录范围内。')


def validate_interval(period: WorkPeriod, start: int, end: int) -> None:
    if type(start) is not int or type(end) is not int:
        raise InvalidInterval('起止须为整数分钟。')
    if not period.start <= start < end <= period.end:
        raise InvalidInterval(f'签到须为场内非空区间，场界为 [{period.start},{period.end})。')


def parse_minute(value: str, error_type: type[ValueError] = InvalidInterval) -> int:
    if re.fullmatch(r'[+-]?[0-9]+', value) is None:
        raise error_type('请输入十进制整数分钟。')
    try:
        return int(value)
    except ValueError as error:
        raise error_type('整数分钟超出可输入范围。') from error

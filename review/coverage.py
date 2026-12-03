from collections.abc import Iterable


Interval = tuple[int, int]


def merge_intervals(intervals: Iterable[Interval]) -> tuple[Interval, ...]:
    merged: list[Interval] = []
    for start, end in sorted(intervals):
        if not merged or start > merged[-1][1]:
            merged.append((start, end))
            continue
        previous_start, previous_end = merged[-1]
        merged[-1] = previous_start, max(previous_end, end)
    return tuple(merged)


def total_minutes(intervals: Iterable[Interval]) -> int:
    return sum(end - start for start, end in intervals)

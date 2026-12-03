from dataclasses import dataclass
import sqlite3

from review.previews import calculate_preview_basis
from review.store import PreviewBasis, ReviewStore


class StalePreview(Exception):
    pass


class NoBillableHours(Exception):
    pass


@dataclass(frozen=True)
class ApprovedHours:
    confirmation_id: int
    basis: PreviewBasis


def approve_preview(db: sqlite3.Connection, period_id: str, person_id: str, seen_id: int) -> ApprovedHours:
    review = ReviewStore(db)
    seen = review.get_preview(seen_id)
    if seen is None or (seen.basis.period_id, seen.basis.person_id) != (period_id, person_id):
        raise StalePreview('所见号与本场个人不符，请重新打开核对页。')
    current = calculate_preview_basis(db, period_id, person_id)
    if current != seen.basis:
        raise StalePreview('工时依据已变化，请刷新核对页后确认。')
    if current.minutes <= 0:
        raise NoBillableHours('无可签工时。')
    return ApprovedHours(review.save_confirmation(seen_id), current)

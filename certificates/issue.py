import sqlite3

from attendance.store import AttendanceStore, TicketKey
from certificates.store import Certificate, CertificateStore
from review.approval import approve_preview


def issue_certificate(db: sqlite3.Connection, period_id: str, person_id: str, seen_id: int) -> Certificate:
    approved = approve_preview(db, period_id, person_id, seen_id)
    certificates = CertificateStore(db)
    existing = certificates.for_confirmation(approved.confirmation_id)
    if existing is not None:
        return existing
    basis = approved.basis
    body = (
        f'{basis.short_name}（{basis.person_id}）在 {basis.period_id} 社区壁画制作活动'
        f'完成 {basis.minutes} 分钟志愿服务。'
    )
    certificate = certificates.insert_certificate(approved.confirmation_id, body, basis)
    AttendanceStore(db).seal_sources(
        TicketKey(basis.period_id, source.station, source.number) for source in basis.sources
    )
    return certificate

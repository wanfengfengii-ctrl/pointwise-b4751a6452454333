from dataclasses import dataclass
import sqlite3

from certificates.store import Certificate, CertificateNote, CertificateStore


class UnknownReceipt(LookupError):
    pass


@dataclass(frozen=True)
class CollectedReceipt:
    certificate: Certificate
    notes: tuple[CertificateNote, ...]


def require_certificate(store: CertificateStore, number: str) -> Certificate:
    certificate = store.get_certificate(number)
    if certificate is None:
        raise UnknownReceipt(f'没有领取号 {number}。')
    return certificate


def collect_certificate(db: sqlite3.Connection, number: str) -> CollectedReceipt:
    store = CertificateStore(db)
    certificate = require_certificate(store, number)
    return CollectedReceipt(certificate, store.list_notes(certificate.number))

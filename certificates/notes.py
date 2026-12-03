import sqlite3

from certificates.lookup import require_certificate
from certificates.store import CertificateNote, CertificateStore


class EmptyNote(ValueError):
    pass


def add_note(db: sqlite3.Connection, number: str, text: str) -> CertificateNote:
    store = CertificateStore(db)
    certificate = require_certificate(store, number)
    text = text.strip()
    if not text:
        raise EmptyNote('请填写排版勘误说明。')
    return store.append_note(certificate.number, text)

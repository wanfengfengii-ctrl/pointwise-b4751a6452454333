from html import escape
import sqlite3
from urllib.parse import quote

from certificates.lookup import collect_certificate
from certificates.notes import add_note
from review.store import PreviewBasis
from web.review_pages import render_basis


def render_receipt(db: sqlite3.Connection, number: str) -> str:
    collected = collect_certificate(db, number)
    certificate = collected.certificate
    basis: PreviewBasis = certificate.basis
    note_items = ''.join(f'<li>{escape(note.text)}</li>' for note in collected.notes)
    notes = f'<ol>{note_items}</ol>' if note_items else '<p>暂无说明</p>'
    note_action = '/receipts/' + quote(certificate.number, safe='') + '/notes'
    kit_entry = '/receipts/' + quote(certificate.number, safe='') + '/kits'
    return f'''
    <section><h2>志愿服务工时凭据</h2>
      <p>领取号 {escape(certificate.number)}</p>
      <p id="certificate-body">{escape(certificate.body)}</p>
      {render_basis(basis)}
    </section>
    <section><h2>排版勘误说明</h2>{notes}
      <form method="post" action="{escape(note_action)}">
        <label>附加说明 <textarea name="note" rows="3" required></textarea></label>
        <button>登记说明</button>
      </form>
      <p style="margin-top:.75rem"><a href="{escape(kit_entry)}">勘误套件工单：选同一领取件的两条说明，排印四态固定装法与动作表 →</a></p>
    </section>
    '''


def submit_note(db: sqlite3.Connection, number: str, form: dict[str, str]) -> str:
    add_note(db, number, form.get('note', ''))
    return '/receipts/' + quote(number, safe='')

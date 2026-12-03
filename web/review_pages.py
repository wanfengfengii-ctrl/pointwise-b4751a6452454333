from html import escape
import sqlite3
from urllib.parse import quote, urlencode

from certificates.issue import issue_certificate
from review.previews import create_preview
from review.store import PreviewBasis


def render_basis(basis: PreviewBasis) -> str:
    intervals = ', '.join(f'[{start},{end})' for start, end in basis.intervals) or '无'
    sources = []
    for source in basis.sources:
        reference = escape(urlencode({'period': basis.period_id, 'station': source.station, 'number': source.number}))
        sources.append(
            f'<li><a href="/tickets/history?{reference}">{escape(source.station)} / {escape(source.number)}</a>'
            f' · 第 {source.version} 版 · [{source.start},{source.end})</li>'
        )
    source_list = f'<ul>{"".join(sources)}</ul>' if sources else '<p>无有效原单</p>'
    return (f'<p class="minutes">{basis.minutes} 分钟</p><p>覆盖区间 {intervals}</p>'
            f'<h3>采用原单</h3>{source_list}')


def render_preview(db: sqlite3.Connection, period_id: str, person_id: str) -> str:
    preview = create_preview(db, period_id, person_id)
    basis = preview.basis
    availability = '<p>无可签工时</p>' if not basis.minutes else ''
    button_state = ' disabled' if not basis.minutes else ''
    return f'''
    <section><h2>工时预览</h2>
      <p>{escape(basis.period_id)} · {escape(basis.short_name)}（{escape(basis.person_id)}）</p>
      {render_basis(basis)}{availability}
      <form method="post" action="/certificates/issue">
        <input type="hidden" name="period" value="{escape(period_id)}">
        <input type="hidden" name="person" value="{escape(person_id)}">
        <input type="hidden" name="seen" value="{preview.seen_id}">
        <button{button_state}>确认并签发</button>
      </form>
    </section>
    '''


def submit_issue(db: sqlite3.Connection, form: dict[str, str]) -> str:
    value = form.get('seen', '')
    seen_id = int(value) if len(value) <= 19 and value.isascii() and value.isdecimal() else 0
    certificate = issue_certificate(db, form.get('period', ''), form.get('person', ''), seen_id)
    return '/receipts/' + quote(certificate.number, safe='')

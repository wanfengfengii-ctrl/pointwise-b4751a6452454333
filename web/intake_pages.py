from html import escape
import sqlite3
from urllib.parse import urlencode

from attendance.corrections import UnknownTicket, correct_ticket
from attendance.intake import receive_ticket
from attendance.store import AttendanceStore, OriginalTicket, TicketKey
from roster.membership import enroll
from roster.search import group_person_options
from sessions.periods import InvalidPeriod, parse_minute
from sessions.service import SessionService
from sessions.stations import InvalidWorkGroup, WorkGroup


def _hidden(name: str, value: str) -> str:
    return f'<input type="hidden" name="{name}" value="{escape(value)}">'


def _ticket_key(form: dict[str, str]) -> TicketKey:
    return TicketKey(form.get('period', ''), form.get('station', ''), form.get('number', ''))


def _ticket_url(path: str, key: TicketKey) -> str:
    return path + '?' + urlencode({'period': key.period_id, 'station': key.station, 'number': key.number})


def _intake_url(period: str, group: str = '', station: str = '') -> str:
    return '/intake?' + urlencode({'period': period, 'group': group, 'station': station})


def _minute_fields() -> str:
    return ('<label>起点分钟 <input name="start" inputmode="numeric" required></label>'
            '<label>终点分钟 <input name="end" inputmode="numeric" required></label>')


def render_start() -> str:
    return '''
    <section><h2>进入工作场</h2>
      <form method="get" action="/intake">
        <label>活动号 <input name="period" required></label>
        <button>打开点收台</button>
      </form>
    </section>
    <section><h2>登记新工作场</h2>
      <form method="post" action="/periods/open">
        <label>活动号 <input name="period" required></label>
        <label>开工分钟 <input name="start" inputmode="numeric" value="0" required></label>
        <label>场末分钟 <input name="end" inputmode="numeric" required></label>
        <label>工作组，每行填写组码=组名
          <textarea name="groups" rows="3" required></textarea>
        </label>
        <button>开场</button>
      </form>
    </section>
    '''


def render_intake(db: sqlite3.Connection, period_id: str, group_code: str, station: str) -> str:
    sessions = SessionService(db)
    period = sessions.get(period_id)
    groups = sessions.groups(period_id)
    group = sessions.require_group(period_id, group_code) if group_code else groups[0]
    station = station or group.code
    group_options = []
    for candidate in groups:
        selected = ' selected' if candidate.code == group.code else ''
        group_options.append(f'<option value="{escape(candidate.code)}"{selected}>{escape(candidate.label)}</option>')
    people_options = group_person_options(db, period_id, group.code)
    people = ''.join(f'<option value="{escape(key)}">{escape(label)}</option>' for key, label in people_options)
    person_field = f'<label>确认个人 <select name="person" required>{people}</select></label>'
    entry_context = _hidden('period', period_id) + _hidden('group', group.code)
    station_entry = f'<label>原站 <input name="station" value="{escape(station)}" required></label>'
    origin_fields = station_entry + '<label>原号 <input name="number" required></label>'
    open_state = '开放' if period.is_open else '已闭场，可复领原执'
    if people_options:
        record = (f'<form method="post" action="/tickets/record">{entry_context}{origin_fields}'
                  f'{person_field}{_minute_fields()}<button>提交点收</button></form>')
        review = (f'<form method="get" action="/review">{_hidden("period", period_id)}'
                  f'{person_field}<button>打开工时预览</button></form>')
    else:
        record = '<p>本组还没有已确认人员，请先登记。</p>'
        review = '<p>本组还没有可核对的人员。</p>'
    return f'''
    <section><h2>{escape(period_id)} · {escape(group.label)}</h2>
      <p>计时 [{period.start},{period.end}) 分钟，{open_state}</p>
      <form method="get" action="/intake">{_hidden('period', period_id)}
        <label>工作组 <select name="group">{''.join(group_options)}</select></label>
        <label>原站 <input name="station" placeholder="留空使用所选组码"></label>
        <button>打开所选工作组</button>
      </form>
    </section>
    <section><h2>登记组内成员</h2>
      <form method="post" action="/roster/enroll">{entry_context}{_hidden('station', station)}
        <label>确认个人号 <input name="person" required></label>
        <label>显示短名 <input name="name" required></label>
        <button>登记</button>
      </form>
    </section>
    <section><h2>点收签到</h2>{record}</section>
    <section><h2>更正未封存签到的时段</h2>
      <form method="post" action="/tickets/correct">{_hidden('period', period_id)}
        {origin_fields}{_minute_fields()}
        <label>办理署名 <input name="editor" required></label>
        <button>登记更正</button>
      </form>
    </section>
    <section><h2>按人核对</h2>{review}</section>
    '''


def submit_open(db: sqlite3.Connection, form: dict[str, str]) -> str:
    groups = []
    for line in form.get('groups', '').splitlines():
        if not line.strip():
            continue
        code, separator, label = line.partition('=')
        if not separator:
            raise InvalidWorkGroup('每行请使用组码=组名。')
        groups.append(WorkGroup(code, label))
    period = SessionService(db).open(
        form.get('period', ''), parse_minute(form.get('start', ''), InvalidPeriod),
        parse_minute(form.get('end', ''), InvalidPeriod), groups,
    )
    return _intake_url(period.period_id)


def submit_enrollment(db: sqlite3.Connection, form: dict[str, str]) -> str:
    period = form.get('period', '')
    group = form.get('group', '')
    enroll(db, period, group, form.get('person', ''), form.get('name', ''))
    return _intake_url(period, group, form.get('station', ''))


def submit_record(db: sqlite3.Connection, form: dict[str, str]) -> str:
    original = receive_ticket(
        db, _ticket_key(form), form.get('group', ''), form.get('person', ''),
        parse_minute(form.get('start', '')), parse_minute(form.get('end', '')),
    )
    return _ticket_url('/tickets/original', original.key)


def submit_correction(db: sqlite3.Connection, form: dict[str, str]) -> str:
    current = correct_ticket(
        db, _ticket_key(form), parse_minute(form.get('start', '')),
        parse_minute(form.get('end', '')), form.get('editor', ''),
    )
    return _ticket_url('/tickets/history', current.key)


def _require_original(store: AttendanceStore, key: TicketKey) -> OriginalTicket:
    original = store.get_original(key)
    if original is None:
        raise UnknownTicket(f'本场在 {key.station} 未收到原号 {key.number}。')
    return original


def _origin_title(original: OriginalTicket) -> str:
    key = original.key
    return f'{escape(key.period_id)} · {escape(key.station)} / {escape(key.number)}'


def _back_to_intake(original: OriginalTicket) -> str:
    return escape(_intake_url(original.key.period_id, original.group_code, original.key.station))


def render_original_receipt(db: sqlite3.Connection, form: dict[str, str]) -> str:
    original = _require_original(AttendanceStore(db), _ticket_key(form))
    history = escape(_ticket_url('/tickets/history', original.key))
    return f'''
    <section><h2>首收原执</h2><p>{_origin_title(original)}</p>
      <p>确认个人号 {escape(original.person_id)} · 工作组 {escape(original.group_code)}</p>
      <p>首收时段 [{original.start},{original.end})</p>
      <p><a href="{history}">查阅有效版本及更正历史</a></p>
      <a href="{_back_to_intake(original)}">回点收台</a>
    </section>
    '''


def render_ticket_history(db: sqlite3.Connection, form: dict[str, str]) -> str:
    store = AttendanceStore(db)
    original = _require_original(store, _ticket_key(form))
    entries = []
    for revision in store.history(original):
        editor = escape(revision.editor) if revision.editor is not None else '首收'
        entries.append(f'<li>第 {revision.version} 版 · [{revision.start},{revision.end}) · {editor}</li>')
    state = '已封存' if store.is_sealed(original.key) else '可更正'
    receipt = escape(_ticket_url('/tickets/original', original.key))
    return f'''
    <section><h2>签到版本</h2><p>{_origin_title(original)}</p>
      <p>个人号 {escape(original.person_id)} · 工作组 {escape(original.group_code)} · {state}</p>
      <p>末条为当前有效版本。</p><ol>{''.join(entries)}</ol>
      <p><a href="{receipt}">首收原执</a></p><a href="{_back_to_intake(original)}">回点收台</a>
    </section>
    '''

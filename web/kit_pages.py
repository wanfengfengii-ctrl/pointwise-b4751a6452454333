"""勘误套件的网页、打印页与 JSON 接口渲染及路由分发。"""

import json
import re
import sqlite3
from dataclasses import dataclass
from html import escape

from certificates.lookup import collect_certificate
from kits.errors import KitNoPlan, UnknownKitNote
from kits.planner import Plan, solve_plan
from kits.spec import parse_spec, spec_to_dict, state_name
from kits.store import KitStore, build_frame


@dataclass
class KitResponse:
    kind: str  # 'html' | 'json' | 'redirect'
    status: int = 200
    title: str = ''
    fragment: str = ''
    json_text: str | None = None
    location: str | None = None


KIT_STYLE = '''
<style>
.kg-grid { border-collapse: collapse; margin: .35rem 0 .8rem; table-layout: fixed; width: 100%; max-width: 34rem; }
.kg-grid th, .kg-grid td { border: 1px solid #8a978b; padding: .35rem .25rem; text-align: center; min-width: 2.2rem; }
.kg-grid thead th { background: #e7ece2; color: #33503f; font-weight: 600; }
.kg-pos { font-size: .72rem; color: #5a6b5e; }
.kg-char { font-size: 1.25rem; font-weight: 700; }
.kg-blank { color: #9aa39a; font-size: .85rem; }
.kg-pieces { display: grid; gap: .8rem; }
.kg-piece { border: 1px solid #d7d9cb; border-radius: .55rem; padding: .8rem 1rem; background: #fff; }
.kg-piece h4 { margin: 0 0 .25rem; font-size: 1rem; }
.kg-meta { color: #526157; font-size: .9rem; margin: 0 0 .4rem; }
.kg-moves { display: grid; gap: .8rem; }
.kg-move { border: 1px solid #d7d9cb; border-radius: .55rem; padding: .8rem 1rem; background: #fff; align-items: start; }
.kg-move label { font-size: .85rem; }
.kg-move input { width: 13rem; font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .85rem; }
.kg-action-desc { margin: .4rem 0 0; font-size: .88rem; color: #33503f; width: 100%; }
.kg-table { width: 100%; border-collapse: collapse; font-size: .9rem; margin-bottom: 1rem; }
.kg-table th, .kg-table td { border: 1px solid #d7d9cb; padding: .4rem .5rem; text-align: left; vertical-align: top; }
.kg-table th { background: #eef1e8; }
.kg-mono { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: .85rem; }
.kg-chip { display: inline-block; background: #e7ece2; border: 1px solid #c4cec2; border-radius: 999px; padding: .05rem .6rem; margin: 0 .3rem .3rem 0; font-size: .85rem; }
.kg-state { border-left: 4px solid #2a5942; padding-left: .9rem; margin-bottom: 1.1rem; }
.kg-spec-notes { width: 100%; }
.kg-print-btn { margin: .5rem 0 1rem; }
@media print {
  header, .kg-no-print, .kg-move, .kg-print-btn, button { display: none !important; }
  main { max-width: none; padding: 0; }
  section, .kg-piece, .kg-state { break-inside: avoid; box-shadow: none; }
  body { background: #fff; }
}
</style>
'''


def _cell_html(char: str) -> str:
    if char == '':
        return '<span class="kg-blank">纸白</span>'
    return escape(char)


def _grid_html(cells: list[str] | tuple[str, ...]) -> str:
    head = ''.join(f'<th scope="col"><span class="kg-pos">{i + 1}</span></th>'
                   for i in range(len(cells)))
    body = ''.join(f'<td><span class="kg-char">{_cell_html(char)}</span></td>' for char in cells)
    return f'<table class="kg-grid"><thead><tr>{head}</tr></thead><tbody><tr>{body}</tr></tbody></table>'


def _strip_grid_html(piece) -> str:
    """贴条只画本条所占格：表头是实际格位号，表体是逐格替换文字。"""
    headers = ''.join(f'<th scope="col"><span class="kg-pos">{pos}</span></th>'
                      for pos in piece.positions)
    body = ''.join(f'<td><span class="kg-char">{_cell_html(char)}</span></td>'
                   for char in piece.cells)
    return f'<table class="kg-grid"><thead><tr>{headers}</tr></thead><tbody><tr>{body}</tr></tbody></table>'


def _pid_label(pid: str, plan: Plan, spec) -> str:
    piece = plan.pieces[pid]
    if piece.kind == 'original':
        return f'原底样 <code class="kg-mono">{escape(pid)}</code>（现场原样）'
    if piece.kind == 'card':
        return f'新底卡 <code class="kg-mono">{escape(pid)}</code>'
    note_id = spec.notes[piece.note_index].note_id
    return f'贴条 <code class="kg-mono">{escape(pid)}</code>（对应说明 {note_id}）'


def _action_desc(remove: str, install: str) -> str:
    if remove and install:
        return f'换底卡：取下 <code class="kg-mono">{escape(remove)}</code>，装上 <code class="kg-mono">{escape(install)}</code>；夹上贴条保留。'
    if install:
        return f'装贴条：只装 <code class="kg-mono">{escape(install)}</code>。'
    if remove:
        return f'卸贴条：只取下 <code class="kg-mono">{escape(remove)}</code>。'
    return '本步无实体换装。'


def _load_checked_spec(db: sqlite3.Connection, receipt: str, raw_spec: str):
    collected = collect_certificate(db, receipt)  # 未知领取号 → UnknownReceipt 404
    spec = parse_spec(raw_spec)                   # 格式/格位错误 → 422
    known_ids = {note.note_id for note in collected.notes}
    for note in spec.notes:
        if note.note_id not in known_ids:
            raise UnknownKitNote(
                f'说明编号 {note.note_id} 在领取件 {receipt} 的排版说明中查不到；'
                f'该领取件现有说明号：{"、".join(str(i) for i in sorted(known_ids)) or "无"}。'
            )
    return collected, spec


def _spec_summary(spec, note_texts: dict[str, str]) -> str:
    base_grid = _grid_html(spec.base)
    rows = []
    for note in spec.notes:
        text = note_texts.get(str(note.note_id), '（签出时未留存原文）')
        cells = '｜'.join(c if c != '' else '纸白' for c in note.cells)
        priority_mark = ' ★重叠优先' if note.note_id == spec.priority_id else ''
        rows.append(
            '<tr>'
            f'<td class="kg-mono">{note.note_id}{priority_mark}</td>'
            f'<td>{escape(text)}</td>'
            f'<td>第 {note.start}–{note.end} 格（共 {note.length} 格）</td>'
            f'<td class="kg-mono">{escape(cells)}</td>'
            '</tr>'
        )
    return f'''
    <section><h2>排印单内容</h2>
      <h3>原底样（{spec.width} 格）</h3>{base_grid}
      <table class="kg-table"><thead><tr><th>说明号</th><th>领取件原说明</th><th>连续格位</th><th>逐格替换文字</th></tr></thead>
      <tbody>{''.join(rows)}</tbody></table>
      <p>额度：新底卡 <strong>{spec.cards}</strong> 张、贴条 <strong>{spec.strips}</strong> 条、
      重叠格夹槽层数 <strong>{spec.layers}</strong>（0–2）；重叠时优先说明
      <strong>{spec.priority_id}</strong> 的贴条在前。</p>
    </section>'''


def render_entry(db: sqlite3.Connection, receipt: str) -> str:
    collected = collect_certificate(db, receipt)
    certificate = collected.certificate
    notes = collected.notes
    note_rows = ''.join(
        f'<li><code class="kg-mono">{note.note_id}</code> — {escape(note.text)}</li>'
        for note in notes
    ) or '<li>该领取件暂无排版说明，无法选取两条说明。</li>'
    first_id = notes[0].note_id if len(notes) >= 1 else 1
    second_id = notes[1].note_id if len(notes) >= 2 else 2
    priority_id = notes[1].note_id if len(notes) >= 2 else second_id
    template = {
        'base': ['北', '门', '集合'],
        'notes': [
            {'id': first_id, 'start': 1, 'cells': ['东', '廊']},
            {'id': second_id, 'start': 2, 'cells': ['厅', '签到']},
        ],
        'priority': priority_id,
        'cards': 1,
        'strips': 1,
        'layers': 1,
    }
    template_text = json.dumps(template, ensure_ascii=False, indent=2)
    kits = KitStore(db).list_kits_for_receipt(receipt)
    if kits:
        kit_rows = ''.join(
            f'<tr><td><a href="/kits/{escape(number)}">{escape(number)}</a></td>'
            f'<td>态 {mask}</td>'
            f'<td class="kg-mono">{escape("｜".join(c if c else "纸白" for c in cells))}</td>'
            f'<td><a href="/kits/{escape(number)}/print">打印印件与动作表</a></td></tr>'
            for number, mask, cells in kits
        )
        kits_section = f'''
        <section><h2>该领取件已签套件</h2>
          <table class="kg-table"><thead><tr><th>套件号</th><th>当前态位</th><th>当前纸面</th><th>印件</th></tr></thead>
          <tbody>{kit_rows}</tbody></table>
        </section>'''
    else:
        kits_section = '<section><h2>该领取件已签套件</h2><p>还没有签出套件。同一领取件可签多套，每套件号各自归属。</p></section>'
    return KIT_STYLE + f'''
    <section><p>领取号 <code class="kg-mono">{escape(certificate.number)}</code> ·
      <a href="/receipts/{escape(receipt)}">查阅原领取正文与排版说明</a> ·
      <a href="/">返回工作台</a></p>
      <h2>勘误套件工单</h2>
      <p>印务员选取同一领取件的<strong>两条</strong>排版说明，填写原底样各格文字、每条的连续格位与逐格替换文字，
      指定重叠时优先的一条，并填写新底卡、贴条与重叠格夹槽额度。系统先预览四种启停的固定装法与换装动作；
      有可行套件即可签出，无解返回 409 且不留套件。</p>
      <h3>可选说明的原编号</h3><ol>{note_rows}</ol>
      <form method="post" action="/receipts/{escape(receipt)}/kits/preview">
        <label style="width:100%">排印单 spec（JSON）
          <textarea name="spec" rows="18" required spellcheck="false"
            style="font-family:ui-monospace,Menlo,monospace;font-size:.85rem;width:100%">{escape(template_text)}</textarea>
        </label>
        <button type="submit">预览四态与换装</button>
        <button type="submit" formaction="/receipts/{escape(receipt)}/kits">不预览，直接签出</button>
        <a class="kg-no-print" href="/receipts/{escape(receipt)}">回到领取页</a>
      </form>
    </section>
    {kits_section}
    '''


def render_preview(db: sqlite3.Connection, receipt: str, raw_spec: str) -> str:
    collected, spec = _load_checked_spec(db, receipt, raw_spec)
    plan = solve_plan(spec)
    if plan is None:
        raise KitNoPlan(
            '按所填原底样、格位、贴条与底卡额度及夹槽层数，不存在让四种启停态都能以单次动作往返的固定装法；'
            '请增加新底卡/贴条额度或放宽重叠层数后重试。'
        )
    note_texts = {str(note.note_id): note.text for note in collected.notes}
    canonical = json.dumps(spec_to_dict(spec), ensure_ascii=False)

    state_cards = []
    for mask in (0, 1, 2, 3):
        mounting = plan.mountings[mask]
        face = plan.faces[mask]
        strips_html = '、'.join(_pid_label(pid, plan, spec) for pid in mounting.strips) or '无贴条'
        state_cards.append(f'''
        <div class="kg-state">
          <h3>态 {mask} · {escape(state_name(spec, mask))}</h3>
          {_grid_html(face)}
          <p class="kg-meta">固定装法：底卡 {_pid_label(mounting.card, plan, spec)}；
          贴条（底→前）：{strips_html}</p>
        </div>''')

    edge_rows = []
    for mask in (0, 1, 2, 3):
        for action in plan.actions[mask]:
            after_mask = mask
            for i, note in enumerate(spec.notes):
                if note.note_id == action.note_id:
                    after_mask = mask ^ (1 << i)
            edge_rows.append(
                '<tr>'
                f'<td>态 {mask} · {escape(state_name(spec, mask))}</td>'
                f'<td class="kg-mono">{action.note_id}</td>'
                f'<td>{_action_desc(action.remove, action.install)}</td>'
                f'<td>{escape(state_name(spec, after_mask))}<br><span class="kg-mono">{"｜".join(c if c else "纸白" for c in plan.faces[after_mask])}</span></td>'
                '</tr>'
            )

    return KIT_STYLE + f'''
    <section><p>领取号 <code class="kg-mono">{escape(receipt)}</code> ·
      <a href="/receipts/{escape(receipt)}/kits">返回工单修改</a> ·
      <a href="/receipts/{escape(receipt)}">原领取页</a></p>
      <h2>四态预览与换装安排</h2>
      <p>以下装法随套件固定；签出后每件印件获得套件专属件号
      （形如 <code class="kg-mono">KIT-000001-BASE / -C1 / -S2</code>），本页中的
      <code class="kg-mono">BASE</code> 为原底样、<code class="kg-mono">Cn</code> 为第 n 张新底卡、
      <code class="kg-mono">Sn</code> 为第 n 条说明的贴条。</p>
    </section>
    {_spec_summary(spec, note_texts)}
    <section><h2>四种启停态所见</h2>{''.join(state_cards)}</section>
    <section><h2>换装动作表（每步只做一个实体动作，双向可往返）</h2>
      <table class="kg-table"><thead><tr><th>当前状态</th><th>切换说明</th><th>实体动作</th><th>下一步</th></tr></thead>
      <tbody>{''.join(edge_rows)}</tbody></table>
      <form method="post" action="/receipts/{escape(receipt)}/kits">
        <input type="hidden" name="spec" value="{escape(canonical, quote=True)}">
        <button type="submit">确认无误，签出套件</button>
        <a href="/receipts/{escape(receipt)}/kits">返回修改 spec</a>
      </form>
    </section>
    '''


def render_site(db: sqlite3.Connection, kit_number: str) -> str:
    store = KitStore(db)
    record = store.require_kit(kit_number)
    frame = build_frame(record)
    spec = record.spec
    plan = record.plan

    card_piece = plan.pieces[frame['card']]
    card_block = f'''
    <div class="kg-piece"><h4>当前底卡 <code class="kg-mono">{escape(frame['card'])}</code></h4>
      <p class="kg-meta">{escape(card_piece.kind == 'original' and '原底样（现场原样，自有标识）' or '新底卡（整面印文）')}</p>
      {_grid_html(card_piece.text)}
    </div>'''
    strip_blocks = []
    for pid in frame['strips']:
        piece = plan.pieces[pid]
        note_id = spec.notes[piece.note_index].note_id
        strip_end = piece.start + len(piece.cells) - 1
        strip_blocks.append(f'''
        <div class="kg-piece"><h4>贴条 <code class="kg-mono">{escape(pid)}</code></h4>
          <p class="kg-meta">对应说明 {note_id}；适用第 {piece.start}–{strip_end} 格，只印本条所占格；叠放顺序自底向前。</p>
          {_strip_grid_html(piece)}
        </div>''')
    strips_html = ''.join(strip_blocks) or '<p>夹上当前没有贴条（底卡独自成面）。</p>'

    enabled_chips = ''.join(f'<span class="kg-chip">说明 {nid} 已启用</span>' for nid in frame['enabled']) \
        or '<span class="kg-chip">全停</span>'

    move_forms = []
    for action in frame['actions']:
        is_enabled = action['note'] in frame['enabled']
        button_label = f'暂停说明 {action["note"]}' if is_enabled else f'启用说明 {action["note"]}'
        move_forms.append(f'''
        <form class="kg-move" method="post" action="/kits/{escape(kit_number)}/move">
          <input type="hidden" name="seen" value="{escape(frame['seen'])}">
          <input type="hidden" name="note" value="{action['note']}">
          <label>取下件号
            <input name="remove" value="{escape(action['remove'])}" autocomplete="off" spellcheck="false">
          </label>
          <label>装上件号
            <input name="install" value="{escape(action['install'])}" autocomplete="off" spellcheck="false">
          </label>
          <button type="submit">{button_label}</button>
          <p class="kg-action-desc">本步固定动作：{_action_desc(action['remove'], action['install'])}</p>
        </form>''')

    reports = store.list_reports(record)
    if reports:
        report_rows = ''.join(
            '<tr>'
            f'<td><a class="kg-mono" href="/kits/{escape(kit_number)}/state?report={escape(r.number)}">{escape(r.number)}</a></td>'
            f'<td>{r.seq}</td><td class="kg-mono">{r.note_id}</td>'
            f'<td>{_action_desc(r.remove, r.install)}</td>'
            f'<td class="kg-mono">{"｜".join(c if c else "纸白" for c in r.cells)}</td>'
            f'<td>{escape(r.created_at)}</td></tr>'
            for r in reversed(reports)
        )
        reports_section = f'''
        <section><h2>回报记录（每笔保存当时组合与纸面）</h2>
          <table class="kg-table"><thead><tr><th>回报号</th><th>序</th><th>说明</th><th>实换件号</th><th>完成时纸面</th><th>时间(UTC)</th></tr></thead>
          <tbody>{report_rows}</tbody></table>
        </section>'''
    else:
        reports_section = '<section><h2>回报记录</h2><p>尚无回报。按下方动作表实装后提交第一笔报办。</p></section>'

    return KIT_STYLE + f'''
    <section><p>套件号 <code class="kg-mono">{escape(frame['kit'])}</code> ·
      领取号 <a href="/receipts/{escape(frame['receipt'])}"><code class="kg-mono">{escape(frame['receipt'])}</code></a> ·
      <a href="/receipts/{escape(frame['receipt'])}/kits">套件工单</a> ·
      <a href="/kits/{escape(kit_number)}/print">打印具名印件与动作表</a></p>
      <h2>现场实装</h2>
      <p>本页所见号：<code class="kg-mono">{escape(frame['seen'])}</code>（每次成功换装后换号；
      早先打开的网页即旧页，再提交会被拒绝）。当前启用：{enabled_chips}
      当前回报号：<code class="kg-mono">{escape(frame['report'] or '无')}</code></p>
      <h3>所见纸面</h3>{_grid_html(frame['cells'])}
    </section>
    <section><h2>实际底卡与贴条</h2><div class="kg-pieces">{card_block}{strips_html}</div></section>
    <section><h2>可办动作（按所见与实换件号报办）</h2>
      <p>表单已按套件固定装法预填应换件号；请按现场实际取下/装上的件号核对后提交。
      旧页、非本套件件号或与本步不符的装卸一律 409，现装与回报不变。</p>
      <div class="kg-moves">{''.join(move_forms)}</div>
    </section>
    {reports_section}
    '''


def render_print(db: sqlite3.Connection, kit_number: str) -> str:
    store = KitStore(db)
    record = store.require_kit(kit_number)
    spec = record.spec
    plan = record.plan

    pieces_html = []
    for pid in plan.order:
        piece = plan.pieces[pid]
        if piece.kind == 'original':
            kind_label = '原底样（现场已有的一张纸，本套件自有标识）'
            grid = _grid_html(piece.text)
            range_label = f'整面第 1–{len(piece.text)} 格（底卡印整面）'
        elif piece.kind == 'card':
            kind_label = '新底卡（可印新底卡额度内）'
            grid = _grid_html(piece.text)
            range_label = f'整面第 1–{len(piece.text)} 格（底卡印整面）'
        else:
            note_id = spec.notes[piece.note_index].note_id
            kind_label = f'贴条（一条说明至多一条；对应说明号 {note_id}）'
            grid = _strip_grid_html(piece)
            range_label = f'仅印本条所占第 {piece.start}–{piece.start + len(piece.cells) - 1} 格，不印其他格'
        pieces_html.append(f'''
        <div class="kg-piece"><h4>件号 <code class="kg-mono">{escape(pid)}</code> ｜ {escape(kind_label)}</h4>
          <p class="kg-meta">适用格位：{escape(range_label)}</p>{grid}</div>''')

    state_rows = []
    for mask in (0, 1, 2, 3):
        mounting = plan.mountings[mask]
        strips = '、'.join(escape(pid) for pid in mounting.strips) or '—'
        face = '｜'.join(c if c != '' else '纸白' for c in plan.faces[mask])
        state_rows.append(
            '<tr>'
            f'<td>态 {mask}<br>{escape(state_name(spec, mask))}</td>'
            f'<td class="kg-mono">{escape(mounting.card)}</td>'
            f'<td class="kg-mono">{strips}</td>'
            f'<td class="kg-mono">{escape(face)}</td></tr>'
        )

    action_rows = []
    for mask in (0, 1, 2, 3):
        for action in plan.actions[mask]:
            note_index = spec.note_index(action.note_id)
            after_mask = mask ^ (1 << note_index)
            if action.remove and action.install:
                operation = '换底卡'
                pieces_cell = f'取下 <code class="kg-mono">{escape(action.remove)}</code><br>装上 <code class="kg-mono">{escape(action.install)}</code>'
            elif action.install:
                operation = '装贴条'
                pieces_cell = f'装上 <code class="kg-mono">{escape(action.install)}</code>'
            else:
                operation = '卸贴条'
                pieces_cell = f'取下 <code class="kg-mono">{escape(action.remove)}</code>'
            action_rows.append(
                '<tr>'
                f'<td>态 {mask} → 态 {after_mask}</td>'
                f'<td class="kg-mono">{action.note_id}</td>'
                f'<td>{operation}</td><td>{pieces_cell}</td>'
                f'<td class="kg-mono">{escape("｜".join(c if c else "纸白" for c in plan.faces[after_mask]))}</td>'
                '</tr>'
            )

    note_lines = ''.join(
        f'<li>说明号 <code class="kg-mono">{note.note_id}</code>：{escape(record.note_texts.get(str(note.note_id), "（原文见领取页）"))}'
        f'；格位第 {note.start}–{note.end} 格，替换文字 {"｜".join(escape(c) for c in note.cells)}</li>'
        for note in spec.notes
    )

    return KIT_STYLE + f'''
    <section class="kg-no-print"><button class="kg-print-btn" type="button" onclick="window.print()">打印本页</button>
      <a href="/kits/{escape(kit_number)}">返回现场页</a></section>
    <section><h1 style="font-size:1.4rem">槐荫壁画勘误套件 · 具名印件与动作表</h1>
      <p>套件号 <code class="kg-mono">{escape(record.number)}</code> ｜ 领取号 <code class="kg-mono">{escape(record.receipt_number)}</code>
      ｜ 重叠优先说明 <code class="kg-mono">{spec.priority_id}</code> ｜ 夹槽层数 {spec.layers}</p>
      <p class="kg-meta">本印件在签出时按当时排印单固定，后续换装不改变印件内容；重开服务后仍可凭套件号复印本页并按回报号查回当时纸面。</p>
      <ul>{note_lines}</ul>
    </section>
    <section><h2>一、四种启停固定装法与纸面</h2>
      <table class="kg-table"><thead><tr><th>启停态</th><th>底卡件号</th><th>贴条件号（底→前）</th><th>实见纸面</th></tr></thead>
      <tbody>{''.join(state_rows)}</tbody></table>
      <p class="kg-meta">重叠格两条同装时，高优先说明（{spec.priority_id}）的贴条在前；每层槽位上限 {spec.layers}。</p>
    </section>
    <section><h2>二、具名印件（逐件标明原号、种类、印文与适用格位）</h2>
      <div class="kg-pieces">{''.join(pieces_html)}</div>
    </section>
    <section><h2>三、动作表（按套件号执行；每条启停只做一个动作，邻接态可往返）</h2>
      <table class="kg-table"><thead><tr><th>状态往返</th><th>切换说明</th><th>动作</th><th>实际件号</th><th>完成后纸面</th></tr></thead>
      <tbody>{''.join(action_rows)}</tbody></table>
      <p class="kg-meta">现场不补印：所有件号均为本表具名印件；报办时填写该页所见号、所切换说明与实际取下/装上件号。</p>
    </section>
    '''


def render_state_json(db: sqlite3.Connection, kit_number: str, fields: dict[str, str]) -> str:
    store = KitStore(db)
    report_value = fields.get('report', '')
    if report_value:
        frame = store.get_report_frame(kit_number, report_value)
    else:
        frame = build_frame(store.require_kit(kit_number))
    return json.dumps(frame, ensure_ascii=False)


_ROUTES = [
    re.compile(r'^/receipts/([^/]+)/kits/preview$'),
    re.compile(r'^/receipts/([^/]+)/kits$'),
    re.compile(r'^/kits/([^/]+)/state$'),
    re.compile(r'^/kits/([^/]+)/print$'),
    re.compile(r'^/kits/([^/]+)/move$'),
    re.compile(r'^/kits/([^/]+)$'),
]


def dispatch(db: sqlite3.Connection, route: str, fields: dict[str, str], post: bool) -> KitResponse | None:
    match = _ROUTES[0].fullmatch(route)
    if match and post:
        receipt = match.group(1)
        fragment = render_preview(db, receipt, fields.get('spec', ''))
        return KitResponse(kind='html', title='勘误套件四态预览', fragment=fragment)

    match = _ROUTES[1].fullmatch(route)
    if match:
        receipt = match.group(1)
        if post:
            collected, spec = _load_checked_spec(db, receipt, fields.get('spec', ''))
            plan = solve_plan(spec)
            if plan is None:
                raise KitNoPlan(
                    '按所填额度与夹槽层数不存在可行套件；签出失败，未生成新印件或套件。')
            note_texts = {str(note.note_id): note.text for note in collected.notes}
            record = KitStore(db).create_kit(receipt, spec, plan, note_texts)
            return KitResponse(kind='redirect', location=f'/kits/{record.number}')
        return KitResponse(kind='html', title='勘误套件工单', fragment=render_entry(db, receipt))

    match = _ROUTES[2].fullmatch(route)
    if match and not post:
        return KitResponse(kind='json', json_text=render_state_json(db, match.group(1), fields))

    match = _ROUTES[3].fullmatch(route)
    if match and not post:
        return KitResponse(kind='html', title='套件印件与动作表',
                           fragment=render_print(db, match.group(1)))

    match = _ROUTES[4].fullmatch(route)
    if match and post:
        location = KitStore(db).submit_move(match.group(1), fields)
        return KitResponse(kind='redirect', location=location)

    match = _ROUTES[5].fullmatch(route)
    if match and not post:
        return KitResponse(kind='html', title='勘误套件现场页',
                           fragment=render_site(db, match.group(1)))

    return None

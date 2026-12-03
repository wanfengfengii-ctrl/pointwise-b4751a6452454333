"""勘误套件 spec 的解析、校验与纸面合成。

spec 是一段 JSON（经表单字段 ``spec`` 提交）。格位从 1 起连续编号；
``base`` 是原底样整面各格文字，空字符串表示纸白；每条说明登记一段
连续格位与逐格替换文字。
"""

import json
from dataclasses import dataclass

from kits.errors import KitSpecError


@dataclass(frozen=True)
class NoteSpec:
    note_id: int
    start: int  # 从 1 起的首格位
    cells: tuple[str, ...]

    @property
    def length(self) -> int:
        return len(self.cells)

    @property
    def end(self) -> int:
        return self.start + self.length - 1

    @property
    def positions(self) -> tuple[int, ...]:
        """本条所占的全部格位（1 起）。"""
        return tuple(range(self.start, self.end + 1))

    def covers(self, position: int) -> bool:
        return self.start <= position <= self.end

    def char_at(self, position: int) -> str:
        return self.cells[position - self.start]


@dataclass(frozen=True)
class KitSpec:
    base: tuple[str, ...]
    notes: tuple[NoteSpec, NoteSpec]  # 始终两条，顺序即 spec 顺序
    priority_id: int
    cards: int       # 可印新底卡数（额度上限）
    strips: int      # 可印贴条数（额度上限）
    layers: int      # 相交格位允许的贴条层数 0..2

    @property
    def width(self) -> int:
        return len(self.base)

    def note_index(self, note_id: int) -> int:
        for index, note in enumerate(self.notes):
            if note.note_id == note_id:
                return index
        raise KeyError(note_id)

    def priority_index(self) -> int:
        return self.note_index(self.priority_id)

    def logical_face(self, mask: int) -> tuple[str, ...]:
        """四种启停态的应有纸面。

        mask 的第 i 位对应 ``notes[i]`` 是否启用；重叠处由 priority 指定的
        高优先说明最后覆盖。
        """
        face = list(self.base)
        priority_index = self.priority_index()
        order = sorted(range(2), key=lambda i: (1 if i == priority_index else 0, i))
        for index in order:  # 低优先先盖，高优先后盖（在前）
            if mask & (1 << index):
                note = self.notes[index]
                for offset, char in enumerate(note.cells):
                    face[note.start - 1 + offset] = char
        return tuple(face)


def _integer(value: object, field: str, *, minimum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise KitSpecError(f'字段 {field} 必须是整数。')
    if minimum is not None and value < minimum:
        raise KitSpecError(f'字段 {field} 不能小于 {minimum}。')
    return value


def _string_cells(value: object, field: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise KitSpecError(f'字段 {field} 必须是非空字符串数组。')
    cells = []
    for item in value:
        if not isinstance(item, str):
            raise KitSpecError(f'字段 {field} 的每一格都必须是字符串（空串表示纸白）。')
        cells.append(item)
    return tuple(cells)


def parse_spec(raw: str | None) -> KitSpec:
    """解析并做纯结构校验；说明号是否属于领取件由调用方按 404 核验。"""
    if not isinstance(raw, str) or not raw.strip():
        raise KitSpecError('缺少排印单 spec。')
    try:
        document = json.loads(raw)
    except (json.JSONDecodeError, ValueError) as error:
        raise KitSpecError('spec 不是合法 JSON。') from error
    if not isinstance(document, dict):
        raise KitSpecError('spec 必须是 JSON 对象。')

    base = _string_cells(document.get('base'), 'base')

    raw_notes = document.get('notes')
    if not isinstance(raw_notes, list) or len(raw_notes) != 2:
        raise KitSpecError('notes 必须恰好包含两条说明。')
    notes: list[NoteSpec] = []
    for position, item in enumerate(raw_notes):
        if not isinstance(item, dict):
            raise KitSpecError(f'notes[{position}] 必须是对象。')
        note_id = _integer(item.get('id'), f'notes[{position}].id', minimum=1)
        start = _integer(item.get('start'), f'notes[{position}].start', minimum=1)
        cells = _string_cells(item.get('cells'), f'notes[{position}].cells')
        note = NoteSpec(note_id=note_id, start=start, cells=cells)
        if note.end > len(base):
            raise KitSpecError(
                f'说明 {note_id} 的格位超出纸长：登记到第 {note.end} 格，纸面只有 {len(base)} 格。'
            )
        notes.append(note)
    if notes[0].note_id == notes[1].note_id:
        raise KitSpecError('两条说明必须是不同的说明号。')

    priority_id = _integer(document.get('priority'), 'priority', minimum=1)
    if priority_id not in (notes[0].note_id, notes[1].note_id):
        raise KitSpecError('priority 必须是两条说明之一的编号。')

    cards = _integer(document.get('cards'), 'cards', minimum=0)
    strips = _integer(document.get('strips'), 'strips', minimum=0)
    layers = _integer(document.get('layers'), 'layers', minimum=0)
    if layers > 2:
        raise KitSpecError('layers 只能是 0、1 或 2。')

    return KitSpec(
        base=base,
        notes=(notes[0], notes[1]),
        priority_id=priority_id,
        cards=cards,
        strips=strips,
        layers=layers,
    )


def spec_to_dict(spec: KitSpec) -> dict:
    return {
        'base': list(spec.base),
        'notes': [
            {'id': note.note_id, 'start': note.start, 'cells': list(note.cells)}
            for note in spec.notes
        ],
        'priority': spec.priority_id,
        'cards': spec.cards,
        'strips': spec.strips,
        'layers': spec.layers,
    }


def spec_from_dict(document: dict) -> KitSpec:
    notes = tuple(
        NoteSpec(
            note_id=int(item['id']),
            start=int(item['start']),
            cells=tuple(item['cells']),
        )
        for item in document['notes']
    )
    return KitSpec(
        base=tuple(document['base']),
        notes=notes,
        priority_id=int(document['priority']),
        cards=int(document['cards']),
        strips=int(document['strips']),
        layers=int(document['layers']),
    )


def state_name(spec: KitSpec, mask: int) -> str:
    if mask == 0:
        return '全停（两条说明均暂停）'
    enabled = [spec.notes[i].note_id for i in range(2) if mask & (1 << i)]
    if mask == 3:
        return f'双启（说明 {enabled[0]}、{enabled[1]} 同装）'
    return f'仅启用说明 {enabled[0]}'

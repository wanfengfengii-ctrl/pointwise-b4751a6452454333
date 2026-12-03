"""勘误套件的排印计划求解。

一个套件要把四种启停态（mask 0..3，第 i 位对应 spec.notes[i]）固定为
四个实体装法：每态一张底卡（原底样 BASE 或新底卡 Cn，新卡印整面文字），
外加若干贴条（S{i+1} 固定对应第 i 条说明，只印该条所占格）。

约束：
* 每态按实体叠放渲染出的纸面必须等于逻辑四态纸面（重叠处高优先条在前）；
* 方格图的每条邻接边（翻转一条说明）两端装法只能相差一个实体动作：
  换一张底卡（贴条保留）或装/卸一条贴条；
* 新底卡数 ≤ spec.cards，贴条数 ≤ spec.strips；
* 两条范围相交的格位上，同态实际装入的贴条层数 ≤ spec.layers。

求解用小规模回溯（4 个状态、每态候选 ≤ 20），在全部可行方案中按
“最少新底卡、最少贴条、确定性签名”取唯一计划，保证预览与签出同解。
"""

from dataclasses import dataclass, replace

from kits.spec import KitSpec


BASE_PID = 'BASE'
_MASKS = (0, 1, 2, 3)
_NEIGHBORS = {0: (1, 2), 1: (0, 3), 2: (0, 3), 3: (1, 2)}


@dataclass(frozen=True)
class Piece:
    pid: str
    kind: str  # 'original' | 'card' | 'strip'
    positions: tuple[int, ...]
    note_index: int | None = None
    text: tuple[str, ...] | None = None  # 原底样/新底卡的整面印文
    start: int | None = None              # 贴条首格位
    cells: tuple[str, ...] | None = None  # 贴条逐格替换文字


@dataclass(frozen=True)
class Mounting:
    card: str
    strips: tuple[str, ...]  # 从底向前的贴条件号


@dataclass(frozen=True)
class Action:
    note_id: int
    remove: str  # 取下件号，空串表示本动作不卸件
    install: str  # 装上件号，空串表示本动作不装件


@dataclass(frozen=True)
class Plan:
    pieces: dict[str, Piece]
    order: tuple[str, ...]
    mountings: dict[int, Mounting]
    actions: dict[int, tuple[Action, ...]]
    faces: dict[int, tuple[str, ...]]


def _strip_pid(note_index: int) -> str:
    return f'S{note_index + 1}'


def _card_pid(slot: int) -> str:  # slot 从 1 起
    return f'C{slot}'


def _canonical_strips(spec: KitSpec, owner_mask: int) -> tuple[str, ...]:
    """给定同装的说明集合，返回从底向前的贴条顺序（高优先在最前）。"""
    priority_index = spec.priority_index()
    owners = [i for i in range(2) if owner_mask & (1 << i)]
    owners.sort(key=lambda i: (1 if i == priority_index else 0, i))
    return tuple(_strip_pid(i) for i in owners)


def _layer_allows(spec: KitSpec, owner_mask: int) -> bool:
    overlap = set(spec.notes[0].positions) & set(spec.notes[1].positions)
    if not overlap:
        return True  # 格位不相交，夹槽层数无可管之处
    return owner_mask.bit_count() <= spec.layers


def _edge_compatible(a: Mounting, b: Mounting) -> bool:
    """两个邻接态之间是否恰好是一个实体装配动作。"""
    if a.card != b.card:
        return a.strips == b.strips  # 只换底卡，夹上贴条原样保留
    difference = set(a.strips) ^ set(b.strips)
    return len(difference) == 1  # 同卡，仅装卸一条贴条


def _render_face(spec: KitSpec, card_text: tuple[str, ...],
                 strip_pids: tuple[str, ...], pieces: dict[str, Piece]) -> tuple[str, ...]:
    face = list(card_text)
    for pid in strip_pids:  # 从底向前，后者覆盖前者
        piece = pieces[pid]
        note = spec.notes[piece.note_index]
        for offset, char in enumerate(piece.cells):
            face[note.start - 1 + offset] = char
    return tuple(face)


def _build_plan(spec: KitSpec, assignment: dict[int, Mounting]) -> Plan | None:
    width = spec.width
    card_pids = {cfg.card for cfg in assignment.values() if cfg.card != BASE_PID}
    strip_pids = {pid for cfg in assignment.values() for pid in cfg.strips}

    if len(card_pids) > spec.cards or len(strip_pids) > spec.strips:
        return None
    # 新底卡槽位编号连续且不超过 4 个状态，这里再核一次额度。
    for pid in card_pids:
        if not pid.startswith('C') or int(pid[1:]) > spec.cards:
            return None

    # 汇总每张新底卡各格在“未被贴条盖住”的状态里必须显示的文字。
    required: dict[str, dict[int, str]] = {pid: {} for pid in card_pids}
    for mask in _MASKS:
        cfg = assignment[mask]
        expected = spec.logical_face(mask)
        covered: set[int] = set()
        for pid in cfg.strips:
            note_index = int(pid[1:]) - 1
            note = spec.notes[note_index]
            covered.update(range(note.start - 1, note.start - 1 + note.length))
        for pos in range(width):
            if pos in covered:
                continue
            char = expected[pos]
            if cfg.card == BASE_PID:
                if spec.base[pos] != char:
                    return None
            else:
                constraints = required[cfg.card]
                if pos in constraints and constraints[pos] != char:
                    return None
                constraints[pos] = char

    pieces: dict[str, Piece] = {
        BASE_PID: Piece(
            pid=BASE_PID, kind='original', positions=tuple(range(1, width + 1)),
            text=spec.base,
        )
    }
    for slot in range(1, 5):
        pid = _card_pid(slot)
        if pid not in card_pids:
            continue
        text = tuple(required[pid].get(pos, spec.base[pos]) for pos in range(width))
        pieces[pid] = Piece(
            pid=pid, kind='card', positions=tuple(range(1, width + 1)), text=text,
        )
    for note_index in range(2):
        pid = _strip_pid(note_index)
        if pid not in strip_pids:
            continue
        note = spec.notes[note_index]
        pieces[pid] = Piece(
            pid=pid, kind='strip', positions=note.positions, note_index=note_index,
            start=note.start, cells=note.cells,
        )

    order = (BASE_PID,) + tuple(_card_pid(slot) for slot in range(1, 5)
                               if _card_pid(slot) in pieces) + \
            tuple(_strip_pid(i) for i in range(2) if _strip_pid(i) in pieces)

    faces: dict[int, tuple[str, ...]] = {}
    for mask in _MASKS:
        cfg = assignment[mask]
        card_text = pieces[cfg.card].text
        face = _render_face(spec, card_text, cfg.strips, pieces)
        if face != spec.logical_face(mask):
            return None
        faces[mask] = face

    actions: dict[int, tuple[Action, ...]] = {}
    for mask in _MASKS:
        current = assignment[mask]
        mask_actions: list[Action] = []
        for note_index in range(2):  # 按 spec 说明顺序给出可办动作
            other_mask = mask ^ (1 << note_index)
            nxt = assignment[other_mask]
            note_id = spec.notes[note_index].note_id
            if current.card != nxt.card:
                if current.strips != nxt.strips:
                    return None
                mask_actions.append(Action(note_id, current.card, nxt.card))
            else:
                added = [pid for pid in nxt.strips if pid not in current.strips]
                removed = [pid for pid in current.strips if pid not in nxt.strips]
                if len(added) + len(removed) != 1:
                    return None
                if added:
                    mask_actions.append(Action(note_id, '', added[0]))
                else:
                    mask_actions.append(Action(note_id, removed[0], ''))
        actions[mask] = tuple(mask_actions)

    mountings = {mask: assignment[mask] for mask in _MASKS}
    return Plan(pieces=pieces, order=order, mountings=mountings, actions=actions, faces=faces)


def solve_plan(spec: KitSpec) -> Plan | None:
    """返回最优可行计划；无解返回 None（调用方据此回 409）。"""
    card_options = [BASE_PID] + [_card_pid(slot) for slot in range(1, min(spec.cards, 4) + 1)]
    strip_options: list[tuple[str, ...]] = []
    for owner_mask in range(4):
        if not _layer_allows(spec, owner_mask):
            continue
        strip_options.append(_canonical_strips(spec, owner_mask))

    candidates: dict[int, list[Mounting]] = {
        mask: [Mounting(card=card, strips=strips)
               for card in card_options for strips in strip_options]
        for mask in _MASKS
    }

    assignment: dict[int, Mounting] = {}
    best_key: tuple | None = None
    best_plan: Plan | None = None

    def signature() -> tuple:
        return tuple((mask, assignment[mask].card, assignment[mask].strips) for mask in _MASKS)

    def visit(mask: int) -> None:
        nonlocal best_key, best_plan
        if mask == 4:
            plan = _build_plan(spec, assignment)
            if plan is None:
                return
            used_cards = len({cfg.card for cfg in assignment.values() if cfg.card != BASE_PID})
            used_strips = len({pid for cfg in assignment.values() for pid in cfg.strips})
            key = (used_cards, used_strips, signature())
            if best_key is None or key < best_key:
                best_key = key
                best_plan = plan
            return
        for candidate in candidates[mask]:
            if any(not _edge_compatible(candidate, assignment[neighbor])
                   for neighbor in _NEIGHBORS[mask] if neighbor in assignment):
                continue
            assignment[mask] = candidate
            visit(mask + 1)
            del assignment[mask]

    visit(0)
    return best_plan


def materialize(plan: Plan, kit_number: str) -> Plan:
    """把排印层的局部件号改写成套件专属件号（签出后固定）。"""
    mapping = {pid: f'{kit_number}-{pid}' for pid in plan.pieces}
    pieces = {
        pid: replace(piece, pid=mapping[pid])
        for pid, piece in plan.pieces.items()
    }
    order = tuple(mapping[pid] for pid in plan.order)
    mountings = {
        mask: Mounting(
            card=mapping[mounting.card],
            strips=tuple(mapping[pid] for pid in mounting.strips),
        )
        for mask, mounting in plan.mountings.items()
    }
    actions = {
        mask: tuple(
            Action(
                note_id=action.note_id,
                remove=mapping[action.remove] if action.remove else '',
                install=mapping[action.install] if action.install else '',
            )
            for action in mask_actions
        )
        for mask, mask_actions in plan.actions.items()
    }
    return Plan(
        pieces=pieces, order=order, mountings=mountings,
        actions=actions, faces=dict(plan.faces),
    )


def plan_to_dict(plan: Plan) -> dict:
    return {
        'pieces': [
            {
                'pid': piece.pid,
                'kind': piece.kind,
                'positions': list(piece.positions),
                'note_index': piece.note_index,
                'text': list(piece.text) if piece.text is not None else None,
                'start': piece.start,
                'cells': list(piece.cells) if piece.cells is not None else None,
            }
            for piece in plan.pieces.values()
        ],
        'order': list(plan.order),
        'mountings': {
            str(mask): {'card': mounting.card, 'strips': list(mounting.strips)}
            for mask, mounting in plan.mountings.items()
        },
        'actions': {
            str(mask): [
                {'note': action.note_id, 'remove': action.remove, 'install': action.install}
                for action in mask_actions
            ]
            for mask, mask_actions in plan.actions.items()
        },
        'faces': {str(mask): list(face) for mask, face in plan.faces.items()},
    }


def plan_from_dict(document: dict) -> Plan:
    pieces: dict[str, Piece] = {}
    for item in document['pieces']:
        pieces[item['pid']] = Piece(
            pid=item['pid'],
            kind=item['kind'],
            positions=tuple(item['positions']),
            note_index=item['note_index'],
            text=tuple(item['text']) if item['text'] is not None else None,
            start=item['start'],
            cells=tuple(item['cells']) if item['cells'] is not None else None,
        )
    order = tuple(document['order'])
    mountings = {
        int(mask): Mounting(card=value['card'], strips=tuple(value['strips']))
        for mask, value in document['mountings'].items()
    }
    actions = {
        int(mask): tuple(
            Action(note_id=item['note'], remove=item['remove'], install=item['install'])
            for item in items
        )
        for mask, items in document['actions'].items()
    }
    faces = {int(mask): tuple(face) for mask, face in document['faces'].items()}
    return Plan(pieces=pieces, order=order, mountings=mountings, actions=actions, faces=faces)

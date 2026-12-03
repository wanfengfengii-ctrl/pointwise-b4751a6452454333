"""勘误套件的 HTTP 契约、四态计划与持久化回归。

examples.kit_fixture.exercise 本身就是 KIT.md 示例的完整请求级核对，
这里把它纳入 unittest，并补充状态码矩阵、网页表单、打印与重开查回。
"""

import json
import re
import unittest
from contextlib import closing
from pathlib import Path
from tempfile import TemporaryDirectory

from certificates.lookup import collect_certificate
from examples import kit_fixture as kf
from kits.planner import solve_plan
from kits.spec import parse_spec
from tests.test_workday import Browser, BrowserTestCase, serve_database
from web.routing import connect_database


SPEC_A = ['东', '廊']
SPEC_B = ['厅', '签到']
BASE = ['北', '门', '集合']


def spec_document(a_id=1, b_id=2, **overrides):
    document = {
        'base': list(BASE),
        'notes': [
            {'id': a_id, 'start': 1, 'cells': list(SPEC_A)},
            {'id': b_id, 'start': 2, 'cells': list(SPEC_B)},
        ],
        'priority': b_id,
        'cards': 1,
        'strips': 1,
        'layers': 1,
    }
    document.update(overrides)
    return document


class KitFixtureOracleTests(BrowserTestCase):
    """直接运行 KIT.md 示例的八步往返、旧页/错件/额度/同文异号核对。"""

    def test_kit_fixture_exercise(self):
        receipt = kf.source(self.browser)
        number = receipt.rsplit('/', 1)[1]
        with closing(connect_database(self.db)) as db:
            collected = collect_certificate(db, number)
        notes = [note.note_id for note in collected.notes]
        self.assertEqual(notes, [1, 2])
        kit, current, first, pieces = kf.exercise(self.browser, receipt, notes)
        self.assertEqual(current['kit'], kit.rsplit('/', 1)[1])
        self.assertEqual(current['cells'], BASE)
        self.assertEqual(current['enabled'], [])
        self.assertTrue(current['report'].startswith('RPT-'))
        self.assertEqual(first['cells'], ['东', '廊', '集合'])
        self.assertTrue(all(piece in self.browser.get(kit + '/print').body for piece in pieces))


class KitPageContractTests(BrowserTestCase):
    def prepare_receipt(self):
        receipt = kf.source(self.browser)
        number = receipt.rsplit('/', 1)[1]
        with closing(connect_database(self.db)) as db:
            notes = [note.note_id for note in collect_certificate(db, number).notes]
        return receipt, notes

    def create_kit(self, document=None, status=303, path=None):
        document = spec_document(self._notes[0], self._notes[1]) if document is None else document
        target = path or (self._receipt + '/kits')
        page = self.browser.post(target, spec=json.dumps(document, ensure_ascii=False))
        self.assertEqual(page.status, status, page.body)
        if status == 303:
            self.assertRegex(page.location, r'^/kits/KIT-\d{6}$')
        return page

    def setUp(self):
        super().setUp()
        self._receipt, self._notes = self.prepare_receipt()

    def test_receipt_page_links_to_kit_workorder(self):
        page = self.browser.get(self._receipt)
        self.assertEqual(page.status, 200)
        self.assertIn(f'href="{self._receipt}/kits"', page.body)
        self.assertIn('东｜廊', page.body)
        self.assertIn('厅｜签到', page.body)

    def test_entry_page_lists_note_ids_and_existing_kits(self):
        page = self.browser.get(self._receipt + '/kits')
        self.assertEqual(page.status, 200)
        body = page.body
        self.assertIn('勘误套件工单', body)
        self.assertIn('<code class="kg-mono">1</code>', body)
        self.assertIn('<code class="kg-mono">2</code>', body)
        self.assertIn('东｜廊', body)
        self.assertIn('name="spec"', body)
        self.assertIn(f'action="{self._receipt}/kits/preview"', body)
        self.assertIn('还没有签出套件', body)

    def test_preview_shows_four_states_and_confirm_form_without_persisting(self):
        spec = spec_document(self._notes[0], self._notes[1])
        page = self.browser.post(self._receipt + '/kits/preview',
                                 spec=json.dumps(spec, ensure_ascii=False))
        self.assertEqual(page.status, 200, page.body)
        body = page.body
        for face in ('东｜廊｜集合', '东｜厅｜签到', '北｜厅｜签到', '北｜门｜集合'):
            self.assertIn(face, body)  # 动作表/状态名行内以｜连接纸面
        self.assertIn('确认无误，签出套件', body)
        self.assertIn(f'action="{self._receipt}/kits"', body)
        self.assertIn('KIT-000001', body)  # 件号规则说明
        # 预览不落库：工单页仍无已签套件
        entry = self.browser.get(self._receipt + '/kits')
        self.assertIn('还没有签出套件', entry.body)

    def test_preview_confirm_form_roundtrip_creates_kit(self):
        import html as html_module

        spec = spec_document(self._notes[0], self._notes[1])
        preview = self.browser.post(self._receipt + '/kits/preview',
                                    spec=json.dumps(spec, ensure_ascii=False))
        self.assertEqual(preview.status, 200, preview.body)
        match = re.search(
            r'<form method="post" action="([^"]+/kits)">\s*'
            r'<input type="hidden" name="spec" value="([^"]+)">',
            preview.body,
        )
        self.assertIsNotNone(match, '预览页缺少确认签出表单')
        action_url, escaped_spec = match.group(1), match.group(2)
        confirmed = self.browser.post(action_url, spec=html_module.unescape(escaped_spec))
        self.assertEqual(confirmed.status, 303, confirmed.body)
        self.assertRegex(confirmed.location, r'^/kits/KIT-\d{6}$')
        self.assertEqual(self.browser.get(confirmed.location).status, 200)

    def test_create_site_json_print_and_html_forms(self):
        spec = spec_document(self._notes[0], self._notes[1])
        created = self.browser.post(self._receipt + '/kits',
                                    spec=json.dumps(spec, ensure_ascii=False))
        self.assertEqual(created.status, 303, created.body)
        kit = created.location
        kit_no = kit.rsplit('/', 1)[1]
        self.assertEqual(kit_no, 'KIT-000001')

        site = self.browser.get(kit)
        self.assertEqual(site.status, 200)
        self.assertIn('现场实装', site.body)
        self.assertRegex(site.body, r'name="seen" value="[0-9]+"')
        self.assertIn(f'action="{kit}/move"', site.body)
        self.assertIn('KIT-000001-BASE', site.body)

        state = json.loads(self.browser.get(kit + '/state').body)
        self.assertEqual(set(state), {
            'kit', 'receipt', 'seen', 'enabled', 'card', 'strips', 'cells',
            'report', 'actions'})
        self.assertEqual(state['kit'], kit_no)
        self.assertEqual(state['receipt'], self._receipt.rsplit('/', 1)[1])
        self.assertEqual(state['seen'], str(int(state['seen'])))
        self.assertEqual(state['enabled'], [])
        self.assertIsNone(state['report'])
        self.assertEqual(state['card'], 'KIT-000001-BASE')
        self.assertEqual(state['strips'], [])
        self.assertEqual(state['cells'], BASE)
        self.assertEqual([a['note'] for a in state['actions']], self._notes)
        for action in state['actions']:
            self.assertEqual(set(action), {'note', 'remove', 'install'})
        # 浏览器 HTML 表单里的预填值可直接 scrap 并报办
        form = scrape_move_form(site.body, kit, self._notes[0])
        self.assertEqual(form['remove'], 'KIT-000001-BASE')
        self.assertEqual(form['install'], 'KIT-000001-C1')
        moved = self.browser.post(kit + '/move', **form)
        self.assertEqual(moved.status, 303, moved.body)
        self.assertEqual(moved.location, kit)
        after = json.loads(self.browser.get(kit + '/state').body)
        self.assertEqual(after['enabled'], [self._notes[0]])
        self.assertEqual(after['cells'], ['东', '廊', '集合'])
        self.assertTrue(after['report'].startswith('RPT-'))
        self.assertNotEqual(after['seen'], state['seen'])

        prior = json.loads(self.browser.get(kit + '/state', report=after['report']).body)
        self.assertEqual(prior['report'], after['report'])
        self.assertEqual(prior['cells'], ['东', '廊', '集合'])
        self.assertEqual(prior['card'], 'KIT-000001-C1')

        printed = self.browser.get(kit + '/print')
        self.assertEqual(printed.status, 200)
        for piece in ('KIT-000001-BASE', 'KIT-000001-C1', 'KIT-000001-S2'):
            self.assertIn(piece, printed.body)
        self.assertIn('动作表', printed.body)
        self.assertIn('东｜廊', printed.body)  # 说明原文随印件留存
        # 贴条印件只印本条所占格：S2 块不应出现第 1 格表头
        self.assertIn('仅印本条所占第 2–3 格', printed.body)

    def test_multiple_kits_have_distinct_numbers_and_piece_ids(self):
        spec = spec_document(self._notes[0], self._notes[1])
        first = self.browser.post(self._receipt + '/kits', spec=json.dumps(spec)).location
        second = self.browser.post(self._receipt + '/kits', spec=json.dumps(spec)).location
        self.assertEqual(first, '/kits/KIT-000001')
        self.assertEqual(second, '/kits/KIT-000002')
        s1 = json.loads(self.browser.get(first + '/state').body)
        s2 = json.loads(self.browser.get(second + '/state').body)
        self.assertNotEqual(s1['card'], s2['card'])
        self.assertTrue(s2['card'].startswith('KIT-000002-'))

    def test_422_for_malformed_spec_and_move_forms(self):
        preview = self._receipt + '/kits/preview'
        one_note = {
            'base': list(BASE),
            'notes': [{'id': 1, 'start': 1, 'cells': ['东', '廊']}],
            'priority': 1, 'cards': 1, 'strips': 1, 'layers': 1,
        }
        out_of_range = spec_document(notes=[
            {'id': 1, 'start': 1, 'cells': ['东', '廊']},
            {'id': 2, 'start': 3, 'cells': ['厅', '签到']},
        ])
        duplicate_ids = spec_document(notes=[
            {'id': 1, 'start': 1, 'cells': ['东']},
            {'id': 1, 'start': 2, 'cells': ['厅']},
        ])
        string_id = spec_document(notes=[
            {'id': '1', 'start': 1, 'cells': ['东']},
            {'id': 2, 'start': 2, 'cells': ['厅']},
        ])
        short_base = spec_document(base=['北', '门'])
        bad_specs = [
            'not-json',
            json.dumps(one_note, ensure_ascii=False),
            json.dumps(out_of_range, ensure_ascii=False),
            json.dumps(spec_document(priority=99), ensure_ascii=False),
            json.dumps(spec_document(layers=3), ensure_ascii=False),
            json.dumps(spec_document(cards=-1), ensure_ascii=False),
            json.dumps(spec_document(base=[]), ensure_ascii=False),
            json.dumps(duplicate_ids, ensure_ascii=False),
            json.dumps(string_id, ensure_ascii=False),
            json.dumps(short_base, ensure_ascii=False),
        ]
        for raw in bad_specs:
            page = self.browser.post(preview, spec=raw)
            self.assertEqual(page.status, 422, f'应 422，收到 {page.status}: {raw[:80]}')

        created = self.browser.post(self._receipt + '/kits',
                                    spec=json.dumps(spec_document(self._notes[0], self._notes[1])))
        kit = created.location
        state = json.loads(self.browser.get(kit + '/state').body)
        # 缺字段
        self.assertEqual(self.browser.post(kit + '/move', seen=state['seen'], note=str(self._notes[0])).status, 422)
        # 两项均空
        self.assertEqual(self.browser.post(kit + '/move', seen=state['seen'],
                                           note=str(self._notes[0]), remove='', install='').status, 422)
        # note 非整数
        self.assertEqual(self.browser.post(kit + '/move', seen=state['seen'], note='甲',
                                           remove=state['card'], install='').status, 422)
        # 422 后现装不变
        again = json.loads(self.browser.get(kit + '/state').body)
        self.assertEqual(again, state)

    def test_404_for_unknown_numbers_and_note(self):
        self.assertEqual(self.browser.get('/receipts/HY-999999/kits').status, 404)
        self.assertEqual(self.browser.get('/kits/KIT-999999').status, 404)
        self.assertEqual(self.browser.get('/kits/KIT-999999/state').status, 404)
        self.assertEqual(self.browser.get('/kits/BOGUS/state').status, 404)
        spec = spec_document(999, self._notes[1])
        page = self.browser.post(self._receipt + '/kits/preview', spec=json.dumps(spec))
        self.assertEqual(page.status, 404, page.body)
        page = self.browser.post(self._receipt + '/kits', spec=json.dumps(spec))
        self.assertEqual(page.status, 404, page.body)

        created = self.browser.post(self._receipt + '/kits',
                                    spec=json.dumps(spec_document(self._notes[0], self._notes[1])))
        kit = created.location
        self.assertEqual(self.browser.get(kit + '/state', report='RPT-999999').status, 404)
        self.assertEqual(self.browser.get(kit + '/state', report='NOPE').status, 404)
        # 回报号属于别的套件也 404
        other = self.browser.post(self._receipt + '/kits',
                                  spec=json.dumps(spec_document(self._notes[0], self._notes[1]))).location
        first_move = json.loads(self.browser.get(kit + '/state').body)
        action = first_move['actions'][0]
        self.browser.post(kit + '/move', seen=first_move['seen'], **action)
        moved = json.loads(self.browser.get(kit + '/state').body)
        self.assertEqual(self.browser.get(other + '/state', report=moved['report']).status, 404)

    def test_stale_seen_and_wrong_piece_conflict_keep_state(self):
        spec = spec_document(self._notes[0], self._notes[1])
        kit = self.browser.post(self._receipt + '/kits', spec=json.dumps(spec)).location
        initial = json.loads(self.browser.get(kit + '/state').body)
        action_a = next(a for a in initial['actions'] if a['note'] == self._notes[0])
        # 正确办理第一步
        ok = self.browser.post(kit + '/move', seen=initial['seen'], **action_a)
        self.assertEqual(ok.status, 303, ok.body)
        current = json.loads(self.browser.get(kit + '/state').body)
        # 旧页所见号（初始页）再报 → 409，现装与回报不变
        stale = self.browser.post(kit + '/move', seen=initial['seen'], **action_a)
        self.assertEqual(stale.status, 409)
        self.assertEqual(json.loads(self.browser.get(kit + '/state').body), current)
        # 错件：把动作里的装上件号换成另一套件的底卡 → 409
        other = self.browser.post(self._receipt + '/kits', spec=json.dumps(spec)).location
        other_card = json.loads(self.browser.get(other + '/state').body)['card']
        bad = dict(next(a for a in current['actions'] if a['note'] == self._notes[0]))
        bad['install'] = other_card
        conflict = self.browser.post(kit + '/move', seen=current['seen'], **bad)
        self.assertEqual(conflict.status, 409, conflict.body)
        self.assertEqual(json.loads(self.browser.get(kit + '/state').body), current)

    def test_infeasible_spec_returns_409_and_creates_nothing(self):
        shallow = spec_document(self._notes[0], self._notes[1], cards=0, strips=2, layers=1)
        page = self.browser.post(self._receipt + '/kits', spec=json.dumps(shallow))
        self.assertEqual(page.status, 409, page.body)
        entry = self.browser.get(self._receipt + '/kits')
        self.assertIn('还没有签出套件', entry.body)
        with closing(connect_database(self.db)) as db:
            count = db.execute('SELECT COUNT(*) FROM kit_kits').fetchone()[0]
            reports = db.execute('SELECT COUNT(*) FROM kit_reports').fetchone()[0]
        self.assertEqual((count, reports), (0, 0))
        # 放宽层数后可签出（KIT.md 示例的另一半）
        feasible = spec_document(self._notes[0], self._notes[1], cards=0, strips=2, layers=2)
        ok = self.browser.post(self._receipt + '/kits', spec=json.dumps(feasible))
        self.assertEqual(ok.status, 303, ok.body)
        kit = ok.location
        state = json.loads(self.browser.get(kit + '/state').body)
        self.assertEqual(state['card'], kit.rsplit('/', 1)[1] + '-BASE')
        self.assertEqual(state['strips'], [])


class KitReopenTests(unittest.TestCase):
    def test_reopen_reconstructs_state_report_and_print(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / 'kit.sqlite3'
            with serve_database(path) as base:
                browser = Browser(base)
                receipt = kf.source(browser)
                number = receipt.rsplit('/', 1)[1]
                with closing(connect_database(path)) as db:
                    notes = [n.note_id for n in collect_certificate(db, number).notes]
                spec = spec_document(notes[0], notes[1])
                kit = browser.post(receipt + '/kits', spec=json.dumps(spec)).location
                initial = json.loads(browser.get(kit + '/state').body)
                action = initial['actions'][0]
                moved = browser.post(kit + '/move', seen=initial['seen'], **action)
                self.assertEqual(moved.status, 303)
                current = json.loads(browser.get(kit + '/state').body)
                printed_before = browser.get(kit + '/print').body
            with serve_database(path) as base:
                reopened = Browser(base)
                self.assertEqual(reopened.get(receipt).status, 200)
                live = json.loads(reopened.get(kit + '/state').body)
                self.assertEqual(live, current)
                prior = json.loads(reopened.get(kit + '/state', report=current['report']).body)
                for field in ('kit', 'receipt', 'enabled', 'card', 'strips', 'cells', 'report'):
                    self.assertEqual(prior[field], current[field], field)
                printed_after = reopened.get(kit + '/print')
                self.assertEqual(printed_after.status, 200)
                self.assertEqual(printed_after.body, printed_before)


class PlannerUnitTests(unittest.TestCase):
    def test_disjoint_ranges_layers_zero_is_feasible(self):
        spec = parse_spec(json.dumps({
            'base': ['北', '门', '集', '合'],
            'notes': [{'id': 1, 'start': 1, 'cells': ['东', '廊']},
                      {'id': 2, 'start': 3, 'cells': ['厅', '签']}],
            'priority': 2, 'cards': 0, 'strips': 2, 'layers': 0}, ensure_ascii=False))
        plan = solve_plan(spec)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.faces[3], ('东', '廊', '厅', '签'))
        self.assertEqual(plan.mountings[3].strips, ('S1', 'S2'))

    def test_four_distinct_faces_need_three_new_cards(self):
        def build(cards):
            return parse_spec(json.dumps({
                'base': ['a', 'b', 'c', 'd'],
                'notes': [{'id': 1, 'start': 1, 'cells': ['A1', 'A2']},
                          {'id': 2, 'start': 3, 'cells': ['B3', 'B4']}],
                'priority': 2, 'cards': cards, 'strips': 0, 'layers': 1}, ensure_ascii=False))
        self.assertIsNotNone(solve_plan(build(3)))
        self.assertIsNone(solve_plan(build(2)))
        plan = solve_plan(build(4))
        self.assertEqual(len([p for p in plan.pieces.values() if p.kind == 'card']), 3)

    def test_empty_cell_is_paper_white(self):
        spec = parse_spec(json.dumps({
            'base': ['北', '', '集合'],
            'notes': [{'id': 1, 'start': 1, 'cells': ['东', '']},
                      {'id': 2, 'start': 2, 'cells': ['厅', '签到']}],
            'priority': 2, 'cards': 1, 'strips': 1, 'layers': 1}, ensure_ascii=False))
        plan = solve_plan(spec)
        self.assertIsNotNone(plan)
        self.assertEqual(plan.faces[0], ('北', '', '集合'))
        self.assertEqual(plan.faces[3], ('东', '厅', '签到'))


def scrape_move_form(html: str, kit_path: str, note_id: int) -> dict[str, str]:
    pattern = re.compile(r'<form class="kg-move" method="post" action="([^"]+/move)">(.*?)</form>',
                         re.S)
    for match in pattern.finditer(html):
        block = match.group(2)
        if f'name="note" value="{note_id}"' not in block:
            continue
        seen = re.search(r'name="seen" value="([0-9]+)"', block).group(1)
        remove = re.search(r'name="remove" value="([^"]*)"', block).group(1)
        install = re.search(r'name="install" value="([^"]*)"', block).group(1)
        return {'seen': seen, 'note': str(note_id), 'remove': remove, 'install': install}
    raise AssertionError(f'未找到说明 {note_id} 的动作表单')


if __name__ == '__main__':
    unittest.main()

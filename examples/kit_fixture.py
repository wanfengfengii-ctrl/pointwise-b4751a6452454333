import argparse
from contextlib import closing
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from certificates.lookup import collect_certificate
from tests.test_workday import Browser, seen_number, serve_database
from web.routing import connect_database


NOTES = ('东｜廊', '厅｜签到')
BASE = ['北', '门', '集合']


def require(page, status):
    if page.status != status:
        raise AssertionError(f'预期 HTTP {status}，收到 {page.status}\n{page.body}')
    return page


def source(browser):
    period = 'KIT-01'
    require(browser.post('/periods/open', period=period, start=0, end=60, groups='materials=材料组'), 303)
    require(browser.post('/roster/enroll', period=period, group='materials', person='P01', name='阿青'), 303)
    require(browser.post('/tickets/record', period=period, group='materials', station='材料站',
                         number='A', person='P01', start=0, end=30), 303)
    preview = require(browser.get('/review', period=period, person='P01'), 200)
    receipt = require(browser.post('/certificates/issue', period=period, person='P01',
                                   seen=seen_number(preview)), 303).location
    assert receipt and receipt.startswith('/receipts/')
    for note in NOTES:
        assert require(browser.post(receipt + '/notes', note=note), 303).location == receipt
    return receipt


def state(browser, kit, **query):
    return json.loads(require(browser.get(kit + '/state', **query), 200).body)


def action(frame, note):
    moves = [move for move in frame['actions'] if move['note'] == note]
    assert len(moves) == 1, (note, moves)
    return moves[0]


def mounted(frame):
    return {frame['card'], *frame['strips']}


def move(browser, kit, note, expected):
    before = state(browser, kit)
    change = action(before, note)
    reply = require(browser.post(kit + '/move', seen=before['seen'], **change), 303)
    assert reply.location == kit
    after = state(browser, kit)
    assert after['seen'] != before['seen'] and after['report'] != before['report'] and after['report']
    assert set(after['enabled']) == set(before['enabled']) ^ {note}
    assert after['cells'] == expected, after
    removed = {change['remove']} - {''}
    installed = {change['install']} - {''}
    assert mounted(before) - mounted(after) == removed
    assert mounted(after) - mounted(before) == installed
    return after


def exercise(browser, receipt, notes):
    a, b = notes
    issue = receipt + '/kits'
    spec = {'base': BASE, 'notes': [{'id': a, 'start': 1, 'cells': ['东', '廊']},
                                   {'id': b, 'start': 2, 'cells': ['厅', '签到']}],
            'priority': b, 'cards': 1, 'strips': 1, 'layers': 1}

    def order(document, status=303):
        reply = require(browser.post(issue, spec=json.dumps(document, ensure_ascii=False)), status)
        if status == 303:
            assert reply.location and reply.location.startswith('/kits/')
        else:
            assert reply.location is None
        return reply.location

    require(browser.post(issue + '/preview', spec=json.dumps(spec, ensure_ascii=False)), 200)
    kit = order(spec)
    assert kit
    require(browser.get(kit), 200)
    initial = state(browser, kit)
    assert initial['cells'] == BASE and initial['enabled'] == [] and initial['report'] is None
    old_form = {'seen': initial['seen'], **action(initial, a)}
    left = ['东', '廊', '集合']
    right = ['北', '厅', '签到']
    both = ['东', '厅', '签到']
    itinerary = [(a, left), (b, both), (a, right), (b, BASE),
                 (b, right), (a, both), (b, left), (a, BASE)]
    frames = [move(browser, kit, note, face) for note, face in itinerary]
    assert len({frame['report'] for frame in frames}) == len(frames)
    current = frames[-1]
    require(browser.post(kit + '/move', **old_form), 409)

    other = order(spec)
    assert other and other != kit
    different = dict(action(current, a))
    field = 'install' if different['install'] else 'remove'
    different[field] = state(browser, other)['card']
    require(browser.post(kit + '/move', seen=current['seen'], **different), 409)
    assert state(browser, kit) == current

    shallow = {**spec, 'cards': 0, 'strips': 2}
    order(shallow, 409)
    order({**shallow, 'layers': 2})

    same_text = {**spec, 'cards': 2, 'strips': 0,
                 'notes': [{'id': a, 'start': 1, 'cells': ['东', '门']},
                           {'id': b, 'start': 1, 'cells': ['东', '门', '集合']}]}
    same = order(same_text)
    assert same
    face = ['东', '门', '集合']
    first = move(browser, same, a, face)
    second = move(browser, same, b, face)
    assert first['card'] != second['card']
    order({**same_text, 'cards': 1}, 409)

    pieces = set().union(*(mounted(frame) for frame in [initial, *frames]))
    printed = require(browser.get(kit + '/print'), 200).body
    assert all(piece in printed for piece in pieces)
    return kit, current, frames[0], pieces


def main():
    parser = argparse.ArgumentParser(description='准备领取页的两条勘误样例')
    parser.add_argument('--exercise', action='store_true', help='办理并核验套件和实装回报')
    args = parser.parse_args()
    with TemporaryDirectory() as directory:
        path = Path(directory) / 'kit.sqlite3'
        with serve_database(path) as base:
            browser = Browser(base)
            receipt = source(browser)
            number = receipt.rsplit('/', 1)[1]
            with closing(connect_database(path)) as db:
                collected = collect_certificate(db, number)
            assert collected.certificate.basis.minutes == 30
            assert [note.text for note in collected.notes] == list(NOTES)
            notes = [note.note_id for note in collected.notes]
            result = exercise(browser, receipt, notes) if args.exercise else None
        with serve_database(path) as base:
            reopened = Browser(base)
            page = require(reopened.get(receipt), 200)
            assert all(text in page.body for text in ('30 分钟', *NOTES))
            print(json.dumps({'receipt': number, 'notes': notes, 'minutes': 30}, ensure_ascii=False))
            if result is not None:
                kit, current, previous, pieces = result
                assert state(reopened, kit) == current
                prior = state(reopened, kit, report=previous['report'])
                for field in ('kit', 'receipt', 'enabled', 'card', 'strips', 'cells', 'report'):
                    assert prior[field] == previous[field], (field, prior)
                printed = require(reopened.get(kit + '/print'), 200).body
                assert all(piece in printed for piece in pieces)
                print(json.dumps({'kit': current['kit'], 'paper': current['cells'],
                                  'earlier_report': prior['report'], 'earlier_paper': prior['cells']},
                                 ensure_ascii=False))


if __name__ == '__main__':
    main()

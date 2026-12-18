"""The event watcher's popup line was cut off before the options (desc up to 700 characters came first, then options with
trigger / tooltip text). fit_popup_line keeps options (index + short text) in front and shortens the body text first."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'tools'))
sys.path.insert(0, str(ROOT / 'mcp_server'))

import watch_events  # noqa: E402


def _popup(desc_len=700, tooltip_len=400):
    return {'type': 'event_popup', 'player_event_id': 5, 'event': 'x.1', 'repeat': False, 'title': 'Title', 'kind': 'decision',
            'desc': 'd' * desc_len,
            'options': [{'index': i, 'text': f'Option {i} ' + 'o' * 120, 'tooltip': 't' * tooltip_len,
                         'trigger': 'trg ' * 100, 'shown': True} for i in range(4)],
            'shown_known': True, 'shown_source': 'game'}


def test_options_come_before_the_body_and_survive_a_cut():
    line = json.dumps(watch_events.fit_popup_line(_popup()), ensure_ascii=False)
    assert len(line) <= watch_events.LINE_MAX
    cut = line[:watch_events.LINE_MAX // 2]
    for i in range(4):
        assert f'"index": {i}' in cut and f'Option {i}' in cut


def test_body_is_shortened_first_and_options_keep_their_text():
    out = watch_events.fit_popup_line(_popup(desc_len=3000, tooltip_len=0))
    assert len(json.dumps(out, ensure_ascii=False)) <= watch_events.LINE_MAX
    assert len(out['desc']) < 3000 and out['desc'].endswith('(run_action list_popups has the rest)')
    assert all(o['text'].startswith('Option') and len(o['text']) > 100 for o in out['options'])


def test_short_popup_is_unchanged_apart_from_key_order():
    p = _popup(desc_len=50, tooltip_len=10)
    for o in p['options']:
        o.pop('trigger')
    out = watch_events.fit_popup_line(p)
    assert out['desc'] == p['desc'] and out['options'] == p['options']


def test_many_options_with_long_text_are_shortened_but_all_listed():
    p = _popup()
    p['options'] = [{'index': i, 'text': 'x' * 400} for i in range(12)]
    out = watch_events.fit_popup_line(p)
    assert len(json.dumps(out, ensure_ascii=False)) <= watch_events.LINE_MAX
    assert [o['index'] for o in out['options']] == list(range(12))


def test_other_lines_pass_through():
    assert watch_events.fit_popup_line({'type': 'war', 'x': 1}) == {'type': 'war', 'x': 1}

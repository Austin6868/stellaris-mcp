"""Minister 2480.08: auto-research silently ran the dangerous tech_jump_drive_1 to 75%. get_research marks dangerous rows and
lists dangerous_now, tick warns + alerts, the watchlist kind dangerous_research checks it, and set_research / switch_research
refuse a dangerous pick unless allow_dangerous=true. Fake tech defs (conftest hides the game files)."""
import sys
from pathlib import Path

import pytest

from stellaris_mcp import actions_registry  # noqa: F401  (imported first: its first import reloads the parts, dropping patches)
from stellaris_mcp import actions_reports as ar
from stellaris_mcp import watchlist

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import tick_lib as T  # noqa: E402

DEFS = {'tech_jump_drive_1': {'dangerous': True}, 'tech_lasers_2': {}, 'tech_synthetic_workers': {'dangerous': True}}


def _research(auto_phys=True):
    return {'current': {'physics': [{'key': 'tech_jump_drive_1', 'progress_pct': 75}],
                        'society': [{'key': 'tech_genome_mapping'}],
                        'engineering': [{'kind': 'special_project', 'key': 'tech_synthetic_workers'},
                                        {'key': 'tech_lasers_2'}, {'key': 'tech_synthetic_workers'}]},
            'auto_research': {'physics': auto_phys}}


def test_dangerous_research_lists_positions_and_skips_special_projects():
    hits = ar.dangerous_research(_research(), DEFS)
    assert [(h['area'], h['tech'], h['position']) for h in hits] == [('physics', 'tech_jump_drive_1', 0),
                                                                    ('engineering', 'tech_synthetic_workers', 2)]
    assert hits[0]['auto_research'] is True and hits[0]['progress_pct'] == 75
    assert hits[1]['auto_research'] is False and 'progress_pct' not in hits[1]


def test_dangerous_flag_on_the_row_counts_without_defs():
    r = {'current': {'physics': [{'key': 'tech_unknown', 'dangerous': True}]}}
    assert [h['tech'] for h in ar.dangerous_research(r, {})] == ['tech_unknown']


def test_unknown_tech_is_not_dangerous():
    assert ar.is_dangerous_tech('tech_nobody_knows', DEFS) is False
    assert ar.is_dangerous_tech('tech_jump_drive_1', DEFS) is True


def test_pick_refusal_needs_allow_dangerous():
    r = ar.dangerous_pick_refusal('tech_jump_drive_1', defs=DEFS)
    assert r['accepted'] is False and r['refused_by_tool'] and 'allow_dangerous' in r['hint']
    assert ar.dangerous_pick_refusal('tech_jump_drive_1', allow_dangerous=True, defs=DEFS) is None
    assert ar.dangerous_pick_refusal('tech_lasers_2', defs=DEFS) is None


def test_switch_research_refuses_before_reading_the_game(monkeypatch):
    monkeypatch.setattr(ar, '_tech_defs', lambda: DEFS)

    class Ctx:
        def snapshot(self, *_):
            raise AssertionError('a refused dangerous pick must not touch the game')
    out = ar._switch_research(Ctx(), 'tech_jump_drive_1')
    assert out['refused_by_tool'] and out['ok'] is False


class _Snap:
    date = '2480.09.01'

    def __init__(self, research):
        self._r = research

    def player_country_id(self):
        return 0

    def research(self):
        return self._r


def _item(**c):
    return {'id': 356, 'note': 'no dangerous tech', 'check': dict({'check': 'dangerous_research'}, **c)}


def test_watchlist_dangerous_research_current_only_by_default():
    r = dict(_research(), dangerous_now=ar.dangerous_research(_research(), DEFS))
    out = watchlist.evaluate(_Snap(r), _item())
    assert out['triggered'] is True and 'tech_jump_drive_1' in out['status'] and 'tech_synthetic_workers' not in out['status']
    assert 'auto-research ON' in out['status']
    eng = watchlist.evaluate(_Snap(r), _item(area='engineering'))
    assert eng['triggered'] is False and 'no dangerous tech' in eng['status']
    assert watchlist.evaluate(_Snap(r), _item(area='engineering', queued=True))['triggered'] is True


def test_watchlist_dangerous_research_clean_queue():
    out = watchlist.evaluate(_Snap({'current': {'physics': [{'key': 'tech_lasers_2'}]}, 'dangerous_now': []}), _item())
    assert out['triggered'] is False


def test_watchlist_rejects_a_bad_area():
    with pytest.raises(ValueError, match='area'):
        watchlist._parse_check('x', {'check': 'dangerous_research', 'area': 'military'})
    assert watchlist._parse_check('x', {'check': 'dangerous_research', 'area': 'physics'})[1]['area'] == 'physics'


def test_tick_warns_and_alerts():
    data = {'research': {'current': {'physics': [{'key': 'tech_jump_drive_1'}], 'society': [{'key': 'a'}], 'engineering': [{'key': 'b'}]},
                         'options': {}, 'dangerous_now': [{'area': 'physics', 'tech': 'tech_jump_drive_1', 'position': 0,
                                                           'auto_research': True, 'progress_pct': 75}]}}
    lines = T._science(data)
    assert any(x.startswith('WARN DANGEROUS research in physics: tech_jump_drive_1') and '75%' in x for x in lines)
    keys = {a['key'] for a in T.alerts(data, {})}
    assert 'dangerous_research:physics:tech_jump_drive_1' in keys


def test_tick_falls_back_to_row_flags():
    data = {'research': {'current': {'physics': [{'key': 'tech_jump_drive_1', 'dangerous': True}]}, 'options': {}}}
    assert any('DANGEROUS' in x for x in T._science(data))

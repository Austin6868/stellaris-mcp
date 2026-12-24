"""Minister 2527.09: the game ran past galaxy.victory_year (2500.01.01, a crisis country alive keeps it going) and colonize
still refused a ship landing in 2529 as 'after the game end 2500.01.01'; victory_status said years_left -27.7. Past the
victory year there is no fixed end: late orders are not judged, years_left is None with years_past_victory_year."""
import sys
from pathlib import Path

import test_shipyard_cancel as sc

from stellaris_mcp import actions_expansion, actions_fleets, actions_reports

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'))

import tick_lib  # noqa: E402


class _LateSnap(sc._Snap):
    date = '2527.09.01'


def test_game_end_days_is_the_end_while_ahead_and_none_once_past():
    assert actions_fleets.game_end_days(sc._Snap()) == 2500 * 360
    assert actions_fleets.game_end_days(_LateSnap()) is None
    assert actions_fleets.victory_end_days(_LateSnap()) == 2500 * 360  # the save's victory year itself is unchanged


def test_queue_rows_past_the_victory_year_flag_nothing():
    rows = actions_fleets.shipyard_queue_rows(_LateSnap(), '3', parallel=2)
    assert len(rows) == 5 and not any(r.get('after_game_end') for r in rows)


def test_queue_action_says_there_is_no_end_any_more():
    out = actions_fleets._shipyard_queue_action(sc._Ctx(_LateSnap()))
    assert out['game_end'].startswith('none: the victory year 2500.01.01 has passed')
    assert not out['starbases'][0].get('after_game_end')


def test_colonize_past_the_victory_year_orders_a_far_landing(monkeypatch):
    monkeypatch.setattr(actions_expansion, '_colonizer_designs', lambda s: [77])
    monkeypatch.setattr(actions_fleets, 'colony_flight_rate', lambda s, tc=None: (2.0, 'test rate'))
    ctx = sc._Ctx(_LateSnap(lanes=sc.LANES))
    out = actions_expansion._colonize(ctx, planet_id=7000)  # 1160 days: refused before 2500, fine after it
    assert out['ok'] and not out.get('after_game_end') and 'warning' not in out
    assert ctx.p.calls and ctx.p.calls[0][0] == 'colonize'


def test_victory_years_before_and_after():
    assert actions_reports.victory_years(2500, '2482.04.01') == {'years_left': 17.8}
    past = actions_reports.victory_years(2500, '2527.09.01')
    assert past == {'years_left': None, 'years_past_victory_year': 27.7, 'past_victory_year': True}
    assert actions_reports.victory_years(2500, '2500.01.01')['years_left'] is None


def test_tick_victory_line_past_the_year():
    vs = {'snapshot_date': '2527.09.01', 'years_left': None, 'years_past_victory_year': 27.7, 'past_victory_year': True,
          'us': {'rank': 4, 'score': 44000.0}}
    line = tick_lib._victory_line(vs)
    assert 'past victory year +27.7y (game runs on)' in line and 'years_left' not in line
    assert 'past_victory_year' not in line.split('|', 1)[1]

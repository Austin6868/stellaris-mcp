"""fleet_orders takes an optional fleet_id (one id, a list or a comma-separated string) and returns just those rows;
a requested station is included even with include_stations false; ids that are not ours go to not_found."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_fleets  # noqa: E402


def _ctx():
    def row(i, cls='shipclass_military'):
        return {'fleet_id': str(i), 'name': f'F{i}', 'class': cls, 'order': None, 'sub_order': None, 'heading_to': None}

    def fleets_of(me, include_stations=False, **_kw):
        return [row(1), row(2)] + ([row(3, 'shipclass_starbase')] if include_stations else [])
    s = SimpleNamespace(date='2249.03.01', player_country_id=lambda: 0, fleets_of=fleets_of,
                        _section=lambda k: {}, __getattr__=None)
    return SimpleNamespace(snapshot=lambda *_a, **_k: s)


def _ids(res):
    return [r['fleet_id'] for r in res['fleets']]


def test_no_filter_is_unchanged():
    r = actions_fleets._fleet_orders(_ctx())
    assert _ids(r) == ['1', '2'] and 'not_found' not in r


def test_single_id_list_and_csv_forms():
    assert _ids(actions_fleets._fleet_orders(_ctx(), fleet_id=2)) == ['2']
    assert _ids(actions_fleets._fleet_orders(_ctx(), fleet_id=[1, '2'])) == ['1', '2']
    assert _ids(actions_fleets._fleet_orders(_ctx(), fleet_id='2, 1')) == ['1', '2']


def test_station_is_included_when_asked_for_by_id():
    r = actions_fleets._fleet_orders(_ctx(), fleet_id=3)
    assert _ids(r) == ['3'] and r['not_found'] == []


def test_ids_that_are_not_ours_are_listed_not_raised():
    r = actions_fleets._fleet_orders(_ctx(), fleet_id='1,99,x')
    assert _ids(r) == ['1'] and r['not_found'] == ['99', 'x']


def test_the_snapshot_age_can_be_chosen():
    """fleet_orders refused max_age_s while the tools used next to it accept it (minister, 2258.05.02)."""
    ctx, asked = _ctx(), []
    s = ctx.snapshot()
    ctx.snapshot = lambda age=None: asked.append(age) or s
    actions_fleets._fleet_orders(ctx)
    actions_fleets._fleet_orders(ctx, max_age_s=0)
    assert asked == [None, 0]
    from stellaris_mcp.actions_core import REGISTRY
    assert 'max_age_s' in REGISTRY['fleet_orders'].params

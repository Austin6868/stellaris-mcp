"""A construction ship's outpost / station order row carried no sign of whether the build had started (minister: outposts under
construction look stuck). The save's build_orbital_station_order has in_progress, progress, cost and (once paid) resources;
the order row passes them on and invents nothing (the save has no start date)."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import gamestate  # noqa: E402


def _row(node, name='build_orbital_station_order'):
    snap = SimpleNamespace(_section=lambda k: {'planets': {'planet': {}}}.get(k, {}), _system_name=lambda x: str(x))
    return gamestate.Snapshot._order_row(snap, name, node)


def test_order_not_started_says_so_and_has_no_progress_numbers():
    r = _row({'class': 'shipclass_starbase', 'in_progress': 'no', 'progress': '0', 'cost': '0', 'can_reach': 'yes'})
    assert r['building'] is False and r['can_reach'] is True
    assert 'progress' not in r and 'paid' not in r


def test_order_paid_and_building_reports_progress_and_payment():
    r = _row({'class': 'shipclass_starbase', 'in_progress': 'yes', 'progress': '37.5', 'cost': '90',
              'resources': {'alloys': '90', 'influence': '75'}})
    assert r['building'] is True and r['progress'] == 37.5 and r['cost'] == 90.0
    assert r['paid'] == {'alloys': 90.0, 'influence': 75.0}


def test_other_orders_get_no_build_fields():
    r = _row({'progress': '0.5'}, 'survey_planet_order')
    assert 'building' not in r and 'progress' not in r


def test_progress_counts_as_building_even_when_in_progress_says_no():
    """Live dumps (2247): orders at progress 13, 28 and 29 still had in_progress=no."""
    r = _row({'class': 'shipclass_starbase', 'in_progress': 'no', 'progress': '13', 'cost': '0', 'can_reach': 'yes'})
    assert r['building'] is True and r['progress'] == 13.0

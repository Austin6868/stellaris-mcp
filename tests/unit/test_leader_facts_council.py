"""assign_council reported confirmed:false although the seat was filled: the leaders fact looked at `location` only, while a
council seat is stored in the separate leader field `council_location` ({type: council_position, id})."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_core  # noqa: E402


def _snap(leader):
    sections = {'leaders': {'5': leader}}
    return SimpleNamespace(player_country_id=lambda: 0, country=lambda cid=None: ('0', {}),
                           _section=lambda k: sections.get(k, {}))


def _leaders_fact(leader):
    return actions_core._facts(_snap(leader), groups=('leaders',))['leaders']


def test_council_seat_change_shows_in_leaders_fact():
    base = {'country': '0', 'class': 'scientist'}
    seated = dict(base, council_location={'type': 'council_position', 'id': '33'})
    assert _leaders_fact(base) != _leaders_fact(seated)
    other = dict(base, council_location={'type': 'council_position', 'id': '34'})
    assert _leaders_fact(seated) != _leaders_fact(other)


def test_leader_without_seat_keeps_the_old_value():
    l = {'country': '0', 'location': {'type': 'ship', 'id': '12'}}
    assert _leaders_fact(l) == {'5': 'ship:12'}
    assert _leaders_fact({'country': '0'}) == {'5': 'None:None'}

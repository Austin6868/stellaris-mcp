"""Minister 2470.08: WAR GUARD fleet items (alert_when_stalled) kept alerting 'idle, retarget' after the status-quo peace. A stall
only triggers a fleet check while we are at war, unless the check sets stall_in_peace: true."""
import pytest

from stellaris_mcp import actions_registry  # noqa: F401  (imported first: its first import reloads the parts, dropping patches)
from stellaris_mcp import actions_alerts, watchlist
from stellaris_mcp.gamestate import Snapshot


class _GS:
    index = ()

    def __init__(self, data):
        self.data = data

    def section(self, key):
        if key not in self.data:
            raise KeyError(key)
        return self.data[key]

    def scalar(self, key):
        return self.data.get(key)


def _snap(at_war):
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    s.gs = _GS({'date': '2470.09.01', 'player': [{'name': 'x', 'country': '0'}],
                'galactic_object': {'7': {'name': {'key': 'Home'}}},
                'country': {'0': {'type': 'default', 'name': {'key': 'Us'}, 'fleets_manager': {'owned_fleets': [{'fleet': '727'}]}},
                            '5': {'type': 'default', 'name': {'key': 'CoM'}}},
                'war': {'1': {'attackers': [{'country': '0'}], 'defenders': [{'country': '5'}]}} if at_war else {},
                'fleet': {'727': {'military_power': 20000, 'movement_manager': {'coordinate': {'origin': '7'}}}}})
    return s


@pytest.fixture(autouse=True)
def _stalled(monkeypatch):
    monkeypatch.setattr(actions_alerts, 'track_positions', lambda s: {'727': {'since': '2470.01.01'}})


def _item(**extra):
    return {'id': 328, 'note': 'WAR GUARD', 'check': dict({'check': 'fleet', 'fleet_id': 727, 'power_below': 11000,
                                                           'alert_when_stalled': True}, **extra)}


def test_stall_triggers_at_war_and_not_at_peace():
    assert watchlist.evaluate(_snap(True), _item())['triggered'] is True
    r = watchlist.evaluate(_snap(False), _item())
    assert r['triggered'] is False and 'at peace: stall not alerted' in str(r)


def test_stall_in_peace_keeps_the_alert_and_power_below_still_counts_at_peace():
    assert watchlist.evaluate(_snap(False), _item(stall_in_peace=True))['triggered'] is True
    assert watchlist.evaluate(_snap(False), _item(power_below=30000))['triggered'] is True

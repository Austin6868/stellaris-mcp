"""Minister 2247.10.11: constructor 1636 ran fleet automation (current_order automate_fleet_order, sub_order
build_orbital_station_order). Outposts appended to it never started, a move was queued behind it, and automate_fleet had no
off switch. stop_fleet is the fleet panel's Stop button; orders appended behind automation are refused (a dry run warns)."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_alerts as A
from stellaris_mcp import actions_automation as AU
from stellaris_mcp import actions_expansion as E
from stellaris_mcp import actions_fleets as F

from test_outpost_distance_price import Snap

AUTO = {'automate_fleet_order': {'sub_order': {'build_orbital_station_order': {'order_id': '7'}}, 'settings': {}}}


@pytest.fixture(autouse=True)
def _files(monkeypatch, tmp_path):
    monkeypatch.setattr(A, 'CIV_ORDERS', tmp_path / 'civilian_orders.json')
    monkeypatch.setattr('time.sleep', lambda *_: None)


class AutoSnap(Snap):
    def __init__(self, automated=True, queued=()):
        super().__init__(queued=queued)
        if automated:
            self._data['fleet']['2']['current_order'] = dict(AUTO)

    def fleets_of(self, _cid, include_stations=True, _skip_fog=False):
        return [{'fleet_id': '2', 'class': 'shipclass_constructor', 'order': 'automate_fleet_order'}]


def ctx_for(snaps, calls):
    snaps = list(snaps)

    def request(op, **kw):
        calls.append((op, kw))
        return {'game_ok': True, 'output': 'ok'}

    pipe = SimpleNamespace(request=request, build_outpost=lambda *a, **k: calls.append(('build_outpost', a)) or {'game_ok': True})
    return SimpleNamespace(snapshot=lambda age=None: snaps.pop(0) if age == 0 and len(snaps) > 1 else snaps[0], pipe=lambda: pipe)


def test_automation_is_read_from_the_current_order():
    assert F.automation_of(AutoSnap(), 2) == {'sub_order': ['build_orbital_station_order']}
    assert F.automation_of(AutoSnap(automated=False), 2) is None
    text = F.automation_block_text(2, {'sub_order': ['build_orbital_station_order']})
    assert 'stop_fleet' in text and 'without append' in text


def test_outpost_appended_behind_automation_is_refused_and_a_dry_run_warns():
    calls = []
    out = E._outpost(ctx_for([AutoSnap()], calls), '2', '4', append=True)
    assert out['ok'] is False and out['refused_by_tool'] and out['automated'] and calls == []
    out = E._outpost(ctx_for([AutoSnap()], calls), '2', '4', append=True, dry_run=True)
    assert 'stop_fleet' in out['automation_warning'] and calls and calls[0][0] == 'fleet_target_order'


def test_an_unautomated_ship_appends_as_before():
    calls = []
    out = E._outpost(ctx_for([AutoSnap(automated=False)], calls), '2', '4', append=True)
    assert out['ok'] and 'automation_warning' not in out and calls[0][0] == 'fleet_target_order'


def test_build_station_and_move_appended_behind_automation_are_refused():
    calls = []
    out = E._build_station(ctx_for([AutoSnap()], calls), '2', '20', station='mining', append=True)
    assert out['ok'] is False and out['automated'] and calls == []
    out = F._move_fleet(ctx_for([AutoSnap()], calls), '2', planet_id='20', append=True)
    assert out['ok'] is False and out['automated'] and calls == []


def test_stop_fleet_sends_the_stop_and_reads_the_orders_back():
    calls = []
    out = F._stop_fleet(ctx_for([AutoSnap(), AutoSnap(), AutoSnap(automated=False)], calls), '2')
    assert calls == [('fleet_stop', {'fleet_ids': '2', 'dry_run': False})]
    assert out['orders_before']['2' if '2' in out['orders_before'] else 2]['automated'] is True
    assert out['stopped_confirmed'] is True and 'warning' not in out


def test_stop_fleet_warns_when_the_save_still_shows_the_automation():
    out = F._stop_fleet(ctx_for([AutoSnap()], []), '2')
    assert out['stopped_confirmed'] is False and 'still shows orders' in out['warning']


def test_stop_fleet_refuses_foreign_fleets_and_dry_run_sends_dry():
    with pytest.raises(ValueError, match='not our fleets'):
        F._stop_fleet(ctx_for([AutoSnap()], []), '99')
    calls = []
    out = F._stop_fleet(ctx_for([AutoSnap()], calls), [2], dry_run=True)
    assert calls == [('fleet_stop', {'fleet_ids': '2', 'dry_run': True})] and 'orders_after' not in out


def test_automate_fleet_off_is_the_stop_button():
    calls = []
    out = AU._automate_fleet(ctx_for([AutoSnap(), AutoSnap(automated=False)], calls), '2', off=True)
    assert calls[0][0] == 'fleet_stop' and out['stopped_confirmed'] is True

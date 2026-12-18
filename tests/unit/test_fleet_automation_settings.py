"""automate_fleet (minister, 2254.04): anomalies + digsites on a science ship was accepted, but the order kept explore + survey.
The tick boxes travel twice: as a list of names and as a bit field, and the bridge always sent the bits of explore + survey.
Save fact (2254.09 dump): current_order.automate_fleet_order writes out ten yes / no settings, one per tick box."""
import re
from pathlib import Path

import pytest
from stellaris_mcp import actions_automation as aa

ROOT = Path(__file__).resolve().parents[2]
NATIVE = ROOT / 'native' / 'src'
ALL = ['settings_explore', 'settings_survey', 'settings_anomalies', 'settings_astral_rifts', 'settings_digsites',
       'settings_gravity_snares', 'do_special_projects', 'construct_mining_stations', 'construct_research_stations',
       'construct_observation_posts']


def _native_bits():
    src = (NATIVE / 'actions.cpp').read_text(encoding='utf-8')
    return {n: int(b, 16) for n, b in re.findall(r'\{"(AUTOMATION_[A-Z_]+)",\s*(0x[0-9a-fA-F]+)\}', src)}


def test_every_option_has_its_own_bit_and_its_own_save_key():
    bits = _native_bits()
    offered = {v[0] for opts in aa._FLEET_AUTOMATION.values() for v in opts.values()}
    assert offered == set(bits) == set(aa._AUTOMATION_SAVE_KEYS)
    assert sorted(bits.values()) == [1 << i for i in range(10)]
    by_bit = [aa._AUTOMATION_SAVE_KEYS[n] for n in sorted(bits, key=bits.get)]
    assert by_bit == ALL          # bit order = order of the settings in the game's writer


def test_the_bridge_has_no_constant_flags():
    ipc = (NATIVE / 'ipc.cpp').read_text(encoding='utf-8')
    body = ipc[ipc.index('op->second.str == "automate_fleet"'):]
    body = body[:body.index('if (op->second.str == "build_outpost")')]
    assert 'flags' not in body


def test_gravity_snares_belong_to_the_science_ship():
    assert 'gravity_snares' in aa._FLEET_AUTOMATION['shipclass_science_ship']
    assert 'gravity_snares' not in aa._FLEET_AUTOMATION['shipclass_constructor']


class _Snap:
    def __init__(self, on=None):
        self.on = on

    def player_country_id(self):
        return 0

    def fleets_of(self, _cid, **_kw):
        return [{'fleet_id': '7', 'class': 'shipclass_science_ship', 'order': None}]

    def _section(self, name):
        if name != 'fleet':
            return {}
        cur = {} if self.on is None else {'automate_fleet_order': {k: 'yes' if k in self.on else 'no' for k in ALL}}
        return {'7': {'current_order': cur}}


class _Pipe:
    def __init__(self, ok=True):
        self.calls, self.ok = [], ok

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': self.ok, 'output': 'x'}


class _Ctx:
    def __init__(self, after, ok=True):
        self.after, self._pipe, self.fresh = after, _Pipe(ok), 0

    def snapshot(self, age=None):
        if age == 0:
            self.fresh += 1
            return _Snap(self.after)
        return _Snap()

    def pipe(self):
        return self._pipe


@pytest.fixture(autouse=True)
def _no_wait(monkeypatch):
    monkeypatch.setattr(aa.time, 'sleep', lambda _s: None)


def _run(ctx, **kw):
    return aa._automate_fleet(ctx, 7, **kw)


def test_matching_settings_are_read_back():
    ctx = _Ctx({'settings_anomalies', 'settings_digsites'})
    res = _run(ctx, options=['anomalies', 'digsites'])
    assert res['settings_now'] == ['anomalies', 'digsites'] and res['settings_confirmed'] is True
    assert 'anomalies' in res['read_back_confirmed'] and 'settings_warning' not in res


def test_settings_that_differ_from_the_choice_are_reported():
    res = _run(_Ctx({'settings_explore', 'settings_survey'}), options=['anomalies', 'digsites'])
    assert res['settings_confirmed'] is False and 'read_back_confirmed' not in res
    assert res['settings_now'] == ['explore', 'survey']
    assert 'anomalies' in res['settings_warning'] and 'explore' in res['settings_warning']


def test_no_automation_order_after_the_command_is_reported():
    res = _run(_Ctx(None), options=['survey'])
    assert res['settings_confirmed'] is False and res['settings_now'] is None and res['settings_warning']


def test_dry_run_and_refusal_read_nothing_back():
    for ctx, kw in ((_Ctx(None), {'dry_run': True}), (_Ctx(None, ok=False), {})):
        res = _run(ctx, options=['survey'], **kw)
        assert ctx.fresh == 0 and 'settings_confirmed' not in res

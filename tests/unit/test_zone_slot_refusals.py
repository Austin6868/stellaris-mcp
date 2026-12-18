"""An empty zone slot where nothing can be built says why, in the game's words (minister 2253: New Jamestown's second city slot
came back as can_build: [] and the reason, "Requires: Planetary Capital Upgrade", was thrown away)."""
from types import SimpleNamespace

from stellaris_mcp import actions_planets as A

REFUSED = 'game rejected the zone: '


def run(monkeypatch, answers):
    """answers: {zone type: (game_ok, output)}"""
    layout = [{'district_id': 7, 'district_type': 'district_city', 'level': '1',
               'slots': [{'slot_id': 345, 'slot_type': 'slot_city_01', 'zone_type': 'zone_factory'},
                         {'slot_id': 346, 'slot_type': 'slot_city_02', 'zone_type': None}]}]
    monkeypatch.setattr(A, '_planet_zone_layout', lambda s, pid: ({}, layout))
    monkeypatch.setattr(A, '_zone_keys', lambda d: list(answers))

    def request(op, **kw):
        assert op == 'build_zone' and kw['dry_run'] is True
        ok, out = answers[kw['type']]
        return {'game_ok': ok, 'output': out}

    ctx = SimpleNamespace(snapshot=lambda age: None, config=SimpleNamespace(GAME_DIR=None),
                          pipe=lambda: SimpleNamespace(request=request))
    return A._list_zone_slots(ctx, 320)['districts'][0]['slots']


def test_one_shared_reason(monkeypatch):
    why = 'Requires: Planetary Capital Upgrade'
    filled, empty = run(monkeypatch, {'zone_a': (False, REFUSED + why), 'zone_b': (False, REFUSED + why)})
    assert empty['can_build'] == []
    assert empty['why_empty'] == [{'reason': why, 'zones': 2}]
    assert 'why_empty' not in filled


def test_reasons_are_counted_most_common_first(monkeypatch):
    _, empty = run(monkeypatch, {'zone_a': (False, REFUSED + 'wrong district'), 'zone_b': (False, REFUSED + 'no tech'),
                                 'zone_c': (False, REFUSED + 'no tech'), 'zone_d': (False, None)})
    assert empty['why_empty'] == [{'reason': 'no tech', 'zones': 2}, {'reason': 'wrong district', 'zones': 1},
                                  {'reason': 'no reason given', 'zones': 1}]


def test_the_refusals_stay_short(monkeypatch):
    """Live on planet 320: 35 rows for one slot, some over 1000 characters, for one useful line."""
    answers = {f'zone_{i}': (False, REFUSED + 'Requires: Planetary Capital Upgrade') for i in range(5)}
    answers |= {f'zone_long_{i}': (False, REFUSED + f'{i} ' + 'x' * 1500) for i in range(6)}
    _, empty = run(monkeypatch, answers)
    assert empty['why_empty'][0] == {'reason': 'Requires: Planetary Capital Upgrade', 'zones': 5}
    assert len(empty['why_empty']) == 3 and empty['why_empty_other_zones'] == 4
    assert all(len(r['reason']) <= 203 for r in empty['why_empty'])


def test_no_reasons_when_something_can_be_built_or_is_queued(monkeypatch):
    _, empty = run(monkeypatch, {'zone_a': (False, REFUSED + 'no tech'), 'zone_b': (True, 'ok')})
    assert [o['zone'] for o in empty['can_build']] == ['zone_b'] and 'why_empty' not in empty
    _, queued = run(monkeypatch, {'zone_a': (False, REFUSED + 'the slot already has a queued construction')})
    assert queued['queued'] is True and 'why_empty' not in queued


def test_a_slot_behind_the_capital_upgrade_is_not_called_fillable(monkeypatch):
    """growth_report / upgrade_report counted the second city slot of every fresh colony as an empty slot to fill."""
    from stellaris_mcp import actions_reports as R
    monkeypatch.setattr(R, '_ZONE_SLOT_TECHS', {'slot_city_01': [], 'slot_city_02': [], 'slot_city_04': ['tech_x']})
    monkeypatch.setattr(R, '_ZONE_SLOT_CAPITAL', {'slot_city_02', 'slot_city_04'})
    defs = {'shelter': ({'capital_tier': '1'}, {}), 'capital': ({'capital_tier': '2'}, {}), 'lab': ({}, {})}

    def lock(slot, types, techs=()):
        return R._zone_slot_lock(slot, set(techs), types, defs)

    assert lock('slot_city_02', ['shelter', 'lab']) == 'capital_upgrade'
    assert lock('slot_city_02', ['capital', 'lab']) is None
    assert lock('slot_city_01', ['shelter']) is None
    assert lock('slot_city_02', ['lab', 'unknown']) is None  # no capital found: do not claim a lock
    assert lock('slot_city_04', ['shelter']) == 'tech_x'
    assert lock('slot_city_04', ['shelter'], ['tech_x']) == 'capital_upgrade'

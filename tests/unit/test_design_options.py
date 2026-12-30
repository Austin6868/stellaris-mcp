"""Minister 2392 (campaign 9): our energy weapons do x0.28 against shields and the Othari fleet is 60% shields; combat_assessment
says no decision in 600 days. It had no way to see which weapons our techs allow and how they rank against a target, nor how
far each shipyard is from the front (refitting at Sol is 478-663 days away)."""
import pytest

from stellaris_mcp import actions_combat, actions_design
from stellaris_mcp.gamestate import Snapshot

_COMPS = {
    'SMALL_LASER_1': {'kind': 'weapon_component_template', 'size': 'small', 'tags': ['weapon_type_energy', 's_slot'],
                      'prerequisites': ['tech_lasers_1'], 'upgrades_to': 'SMALL_LASER_2', 'modifier': {}},
    'SMALL_LASER_2': {'kind': 'weapon_component_template', 'size': 'small', 'tags': ['weapon_type_energy', 's_slot'],
                      'prerequisites': ['tech_lasers_2'], 'modifier': {}},
    'SMALL_MASS_DRIVER_1': {'kind': 'weapon_component_template', 'size': 'small', 'tags': ['weapon_type_kinetic', 's_slot'],
                            'prerequisites': ['tech_mass_drivers_1'], 'modifier': {}},
    'MEDIUM_MASS_DRIVER_1': {'kind': 'weapon_component_template', 'size': 'medium', 'tags': ['weapon_type_kinetic', 'm_slot'],
                             'prerequisites': ['tech_mass_drivers_1'], 'modifier': {}},
    'CRITTER_GUN': {'kind': 'weapon_component_template', 'size': 'small', 'tags': ['weapon_type_kinetic', 's_slot'], 'modifier': {}},
    'SMALL_ARMOR_1': {'kind': 'utility_component_template', 'size': 'small', 'tags': [], 'prerequisites': ['tech_ship_armor_1'],
                      'modifier': {'ship_armor_add': 30.0}},
    'SMALL_DEFLECTOR_1': {'kind': 'utility_component_template', 'size': 'small', 'tags': [], 'prerequisites': ['tech_shields_1'],
                          'modifier': {'ship_shield_add': 25.0}},
}
_W = {'SMALL_LASER_1': {'min_damage': 10, 'max_damage': 10, 'cooldown': 10, 'range': 50, 'shield_damage': 0.28, 'armor_damage': 1.5},
      'SMALL_LASER_2': {'min_damage': 12, 'max_damage': 12, 'cooldown': 10, 'range': 50, 'shield_damage': 0.28, 'armor_damage': 1.5},
      'SMALL_MASS_DRIVER_1': {'min_damage': 9, 'max_damage': 9, 'cooldown': 10, 'range': 60, 'shield_damage': 1.5, 'armor_damage': 0.5},
      'MEDIUM_MASS_DRIVER_1': {'min_damage': 20, 'max_damage': 20, 'cooldown': 10, 'range': 70, 'shield_damage': 1.5,
                               'armor_damage': 0.5},
      'CRITTER_GUN': {'min_damage': 99, 'max_damage': 99, 'cooldown': 10}}


@pytest.fixture(autouse=True)
def _game_data(monkeypatch):
    monkeypatch.setitem(actions_combat._CACHE, 'components', _COMPS)
    monkeypatch.setitem(actions_combat._CACHE, 'weapons', _W)


def test_kinetic_beats_energy_against_a_shield_heavy_target():
    mix = {'shields': 60, 'armor': 10, 'hull': 30}
    laser = actions_design.weapon_vs_mix(actions_combat._weapon_row('SMALL_LASER_2'), mix)
    md = actions_design.weapon_vs_mix(actions_combat._weapon_row('SMALL_MASS_DRIVER_1'), mix)
    assert md > laser
    # all hull: multipliers 1 -> 1
    assert actions_design.weapon_vs_mix(actions_combat._weapon_row('SMALL_LASER_2'), {'shields': 0, 'armor': 0, 'hull': 1}) == 1


def test_penetration_moves_damage_past_the_shields():
    row = dict(actions_combat._weapon_row('SMALL_LASER_2'))
    plain = actions_design.weapon_vs_mix(row, {'shields': 1, 'armor': 0, 'hull': 1})
    row['shield_penetration'] = 1.0
    assert actions_design.weapon_vs_mix(row, {'shields': 1, 'armor': 0, 'hull': 1}) > plain


def test_available_components_need_every_tech_and_skip_the_ones_without_any():
    have = actions_design.available_components({'tech_lasers_1', 'tech_lasers_2', 'tech_mass_drivers_1'})
    assert {'SMALL_LASER_1', 'SMALL_LASER_2', 'SMALL_MASS_DRIVER_1', 'MEDIUM_MASS_DRIVER_1'} <= have
    assert 'CRITTER_GUN' not in have and 'SMALL_ARMOR_1' not in have
    top = actions_design.top_tier(have)
    assert 'SMALL_LASER_1' not in top and 'SMALL_LASER_2' in top


def test_slot_of_reads_the_slot_tag():
    assert actions_design.slot_of('MEDIUM_MASS_DRIVER_1') == 'M'
    assert actions_design.slot_of('SMALL_ARMOR_1') is None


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


_SYS = {'1': {'name': {'key': 'Sol'}, 'hyperlane': [{'to': '2', 'length': 40}]},
        '2': {'name': {'key': 'Mid'}, 'hyperlane': [{'to': '1', 'length': 40}, {'to': '3', 'length': 60}]},
        '3': {'name': {'key': 'Front'}, 'hyperlane': [{'to': '2', 'length': 60}]}}


def _snap():
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    techs = ['tech_lasers_1', 'tech_lasers_2', 'tech_mass_drivers_1', 'tech_ship_armor_1', 'tech_shields_1']
    s.gs = _GS({'date': '2392.07.01', 'player': [{'name': 'x', 'country': '0'}], 'galactic_object': _SYS,
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'}, 'tech_status': {'technology': techs},
                                  'active_policies': [{'policy': 'weapon_preference', 'selected': 'weapon_preference_energy'},
                                                      {'policy': 'defense_preference', 'selected': 'shields_preference'}],
                                  'fleets_manager': {'owned_fleets': [{'fleet': '7'}, {'fleet': '8'}]}}},
                'war': {}, 'ships': {}, 'ship_design': {},
                'fleet': {'7': {'name': {'key': 'Home'}, 'movement_manager': {'coordinate': {'origin': '1'}, 'state': 'move_idle'}},
                          # moving 1 -> 3: 100 length in 50 days -> 0.5 days per length unit
                          '8': {'name': {'key': 'Front'}, 'movement_manager': {
                              'coordinate': {'origin': '1'}, 'state': 'move_galaxy', 'target_coordinate': {'origin': '3'},
                              'path': {'node': [{'coordinate': {'origin': '1'}}, {'coordinate': {'origin': '2'}},
                                                {'coordinate': {'origin': '3'}}], 'date': '2392.08.21'}}}}})
    return s


def test_hyperlane_length_sums_the_lanes_and_refuses_a_gap():
    s = _snap()
    assert actions_design.path_length(s, ['1', '2', '3']) == 100
    assert actions_design.path_length(s, ['1', '3']) is None


def test_days_per_length_is_calibrated_from_our_moving_fleets():
    rates = actions_design.days_per_length(_snap())
    assert rates['8'] == pytest.approx(0.5)
    assert '7' not in rates


def test_design_options_ranks_against_explicit_mix_and_gives_the_policy_calls():
    class Ctx:
        def snapshot(self, *_a, **_k):
            return _snap()
    r = actions_design._design_options(Ctx(), shields_pct=60, armor_pct=10, hull_pct=30)
    small = r['weapons_by_slot']['S']
    assert small[0]['component'] == 'SMALL_MASS_DRIVER_1'
    assert all(w['component'] != 'SMALL_LASER_1' for w in small)        # superseded by tier 2
    assert r['policies']['weapon_preference']['current'] == 'weapon_preference_energy'
    calls = ' '.join(r['policies']['switch_calls'])
    assert 'weapon_preference_kinetic' in calls and 'armor_preference' in calls
    assert {d['component'] for d in r['defenses']} == {'SMALL_ARMOR_1', 'SMALL_DEFLECTOR_1'}
    assert 'TODO(RE)' in r['custom_designs']


def test_list_shipyards_gives_jumps_length_and_days_estimate(monkeypatch):
    from stellaris_mcp import actions_alerts, actions_fleets
    s = _snap()
    monkeypatch.setattr(actions_fleets, '_our_starbases', lambda _s: {
        '0': {'system_id': '1', 'entry': {'shipyard_build_queue': 3, 'modules': {'0': 'shipyard', '1': 'shipyard'}}},
        '5': {'system_id': '2', 'entry': {'shipyard_build_queue': 4, 'modules': {'0': 'shipyard'}}},
        '6': {'system_id': '3', 'entry': {'shipyard_build_queue': 4294967295, 'modules': {}}}})
    monkeypatch.setattr(actions_alerts, '_system_controller', lambda _s, _sid: '0')

    class Ctx:
        def snapshot(self, *_a, **_k):
            return s
    r = actions_design._list_shipyards(Ctx(), fleet_ids=[8])
    ids = [y['starbase_id'] for y in r['shipyards']]
    assert ids == [0, 5]                                               # nearest to fleet 8 (at Sol) first; 6 has no shipyard
    route = r['shipyards'][1]['routes']['8']
    assert route['jumps'] == 1 and route['length'] == 40 and route['days_est'] == 74
    assert 'very rough' in route['days_basis']       # a 1-jump trip is no sample, the class is not in the save
    assert r['nearest']['8']['starbase_id'] == 0
    assert r['shipyards'][0]['shipyard_modules'] == 2
    assert 'list_fleet_upgrades' in r['next']


def test_parts_the_ui_would_not_offer_are_left_out(monkeypatch):
    """Live 2393.11: the list carried Biogenesis parts (country_uses_bio_ships) and galvanic-only armor; the designer hides them."""
    comps = dict(_COMPS)
    comps['BIO_SMALL_GUN'] = dict(_COMPS['SMALL_MASS_DRIVER_1'], potential={'is_arkship_ship': 'no',
                                                                            'from': {'country_uses_bio_ships': 'yes'}})
    comps['SMALL_LM_ARMOR_1'] = dict(_COMPS['SMALL_ARMOR_1'], potential={
        'from': {'is_galvanic_empire': 'yes', 'country_uses_bio_ships': 'no'}})
    comps['SMALL_ARMOR_1'] = dict(_COMPS['SMALL_ARMOR_1'], potential={'from': {'country_uses_bio_ships': 'no'}})
    monkeypatch.setitem(actions_combat._CACHE, 'components', comps)
    monkeypatch.setitem(actions_combat._CACHE, 'weapons', dict(_W, BIO_SMALL_GUN=_W['SMALL_MASS_DRIVER_1']))
    monkeypatch.setitem(actions_combat._CACHE, 'culture_ship_kinds', {'humanoid_01': ['military', 'civilian'],
                                                                      'bio_01': ['bio_ship']})
    s = _snap()
    s.gs.data['country']['0']['graphical_culture'] = 'humanoid_01'
    have = actions_design.usable_components(s, actions_design.available_components(
        {'tech_mass_drivers_1', 'tech_ship_armor_1'}))
    assert 'BIO_SMALL_GUN' not in have and 'SMALL_LM_ARMOR_1' not in have
    assert {'SMALL_MASS_DRIVER_1', 'SMALL_ARMOR_1'} <= have
    s.gs.data['country']['0']['graphical_culture'] = 'bio_01'
    have = actions_design.usable_components(s, actions_design.available_components({'tech_mass_drivers_1', 'tech_ship_armor_1'}))
    assert 'BIO_SMALL_GUN' in have and 'SMALL_ARMOR_1' not in have


def test_defenses_keep_the_strongest_part_per_size_and_kind(monkeypatch):
    comps = dict(_COMPS, SMALL_PLATE_WEAK=dict(_COMPS['SMALL_ARMOR_1'], modifier={'ship_armor_add': 10.0}))
    monkeypatch.setitem(actions_combat._CACHE, 'components', comps)

    class Ctx:
        def snapshot(self, *_a, **_k):
            return _snap()
    r = actions_design._design_options(Ctx())
    assert [d['component'] for d in r['defenses'] if d['adds'] == 'armor'] == ['SMALL_ARMOR_1']


def test_one_huge_x_slot_weapon_does_not_pick_the_weapon_type(monkeypatch):
    """Live 2394.06: the Tachyon Lance (X slot, 95/day) outweighed kinetic S+M+L (99 vs energy 37 without it) and the tool
    recommended energy. X / G / T slots are on few hulls: the type follows S / M / L. Extra-large utility parts (Grand
    Archive mutation carapaces) fit only tamed space fauna and are left out of defenses."""
    comps = dict(_COMPS, LANCE=dict(_COMPS['SMALL_LASER_2'], tags=['weapon_type_energy', 'x_slot'], prerequisites=['tech_lasers_2']),
                 FAUNA_CARAPACE_XL=dict(_COMPS['SMALL_ARMOR_1'], size='extra_large', modifier={'ship_armor_add': 999.0}))
    monkeypatch.setitem(actions_combat._CACHE, 'components', comps)
    monkeypatch.setitem(actions_combat._CACHE, 'weapons', dict(_W, LANCE=dict(_W['SMALL_LASER_2'], min_damage=500, max_damage=500)))

    class Ctx:
        def snapshot(self, *_a, **_k):
            return _snap()
    r = actions_design._design_options(Ctx(), shields_pct=60, armor_pct=10, hull_pct=30)
    assert r['policies']['recommended_weapon_option'] == 'weapon_preference_kinetic'
    assert 'FAUNA_CARAPACE_XL' not in {d['component'] for d in r['defenses']}

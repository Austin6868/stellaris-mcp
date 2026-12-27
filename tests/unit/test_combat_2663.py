"""Minister 2663.07 (campaign 9, Tendor siege):
1) combat_log crashed ('str' has no .get) when an enemy of the last battle was a destroyed fleet: the save keeps it as
   `<id> = none`.
2) combat_assessment gave the hostile starbase's modules but not its live hull / armor / shields or whether it is disabled.
   Health follows combat_log's rule (fighting one of our fleets, or military intel >= 2); the disabled state shows on the
   map, so it stays whenever the system is in sight."""
import pytest

from stellaris_mcp import actions_combat
from test_minister_gaps_2394 import _snap


class _Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, *_a, **_k):
        return self.s


def _siege(fighting: bool, disabled: bool = True):
    """Our fleet 7 at Saphiban (3) against the Othari station (ship 300, fleet 3000; the Othari control the system)."""
    s = _snap()
    d = s.gs.data
    d['country']['0']['fleets_manager']['owned_fleets'] = [{'fleet': '1000'}, {'fleet': '7'}]
    d['country']['5']['fleets_manager']['owned_fleets'] += [{'fleet': '3000'}]
    d['ships']['300'].update({'hitpoints': '6000', 'max_hitpoints': '20000', 'armor_hitpoints': '0', 'max_armor_hitpoints': '15000',
                              'shield_hitpoints': '500', 'max_shield_hitpoints': '10000'})
    if disabled:
        d['ships']['300']['disabled'] = 'yes'
    d['ships']['7'] = {'fleet': '7', 'hitpoints': '900', 'max_hitpoints': '1000'}
    d['fleet']['7'] = {'name': {'key': 'Seven'}, 'ship_class': 'shipclass_military', 'ships': ['7'],
                       'movement_manager': {'coordinate': {'origin': '3'}, 'state': 'move_idle'}}
    if fighting:
        d['fleet']['3000']['combat'] = {'in_combat_with': [{'fleet': '7'}, {'fleet': '4294967295'}]}
    return s


@pytest.fixture
def fogged(monkeypatch):
    monkeypatch.setattr(actions_combat, '_can_see_details', lambda s, owner: (False, 'military intel tier 0 (intel 10)'))
    monkeypatch.setattr(actions_combat, '_vision', lambda s: {'1', '2', '3'})


def test_system_defenses_reads_the_station_health_and_disabled_flag():
    sb = actions_combat.system_defenses(_siege(fighting=True), '3')['starbase']
    assert sb['station_disabled'] is True and sb['station_ship_id'] == 300 and sb['station_fleet_id'] == 3000
    h = sb['station_hp']
    assert (h['hull'], h['hull_max'], h['hull_pct']) == (6000, 20000, 30)
    assert (h['armor_pct'], h['shields_pct']) == (0, 5)
    assert sb['station_in_combat_with'] == [7]
    assert actions_combat.system_defenses(_siege(fighting=False, disabled=False), '3')['starbase']['station_disabled'] is False


def test_assessment_shows_station_health_while_it_fights_our_fleet(fogged):
    r = actions_combat._combat_assessment(_Ctx(_siege(fighting=True)), our_fleet_id='7', system_id='3')
    sb = r['system_defenses']['starbase']
    assert sb['station_hp']['hull_pct'] == 30 and sb['station_disabled'] is True
    assert sb['station_fighting_our_fleets'] is True and sb['station_hp_visibility'] == 'in combat with our fleet'


def test_assessment_hides_station_health_without_combat_or_intel_but_keeps_disabled(fogged):
    r = actions_combat._combat_assessment(_Ctx(_siege(fighting=False)), our_fleet_id='7', system_id='3')
    sb = r['system_defenses']['starbase']
    assert sb['station_hp'] == 'unknown' and 'station_in_combat_with' not in sb
    assert sb['station_disabled'] is True
    assert any('starbase health' in u for u in r.get('unknown') or [])
    # minister 2666.04: "not fighting" read as contradicting a recent last_combat_date - say it is a snapshot reading
    assert sb['station_hp_visibility'].startswith('not in combat with our fleets at this snapshot')
    assert 'starbase_engagement' in sb['station_hp_note'] and 'one-tick' in sb['station_hp_note']


def test_combat_log_skips_an_enemy_fleet_the_save_keeps_as_none(fogged):
    s = _siege(fighting=False)
    d = s.gs.data
    d['fleet']['666'] = 'none'  # destroyed in the battle
    d['fleet']['7']['fleet_stats'] = {'combat_stats': {'date': '2663.07.01', 'enemy': [
        {'fleet': '666', 'fleet_name': 'Gone', 'country_name': 'Othari', 'ship_size_key': ['cruiser'], 'ship_size_count': ['2'],
         'ship_size_count_lost': ['2']}],
        'damage_incoming': [{'fleet_index': '0', 'template': 'LARGE_LASER', 'damage_hitpoints': '100'}]}}
    r = actions_combat._combat_log(_Ctx(s), fleet_id='7')
    assert r['enemies'][0]['fleet_id'] == '666' and r['enemy_hp_now'] == {}
    assert r['damage_taken_by_enemy'][0]['total_damage_to_us'] == 100

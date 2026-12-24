"""Transport route danger (emperor 2458.12.23: TF21 / TF22 routed Rasalas -> Fuelia onto the CoM Werewolf, 6.3k)."""
from types import SimpleNamespace

import pytest

from stellaris_mcp import actions_alerts, actions_combat, actions_fleets, actions_war, gamestate

ME, NEUTRAL, ENEMY = '1', '5', '9'
# lane chain 1-2-3-4-5-6, 7 hangs off 6. Ours: 1, 2, 3, 4; 5 is a neutral's, 6 the enemy's.
LANES = {1: [2], 2: [1, 3], 3: [2, 4], 4: [3, 5], 5: [4, 6], 6: [5, 7], 7: [6]}
OWNERS = {'1': ME, '2': ME, '3': ME, '4': ME, '5': NEUTRAL, '6': ENEMY}


def fleet(at, power, dest=None, ship_class='shipclass_military'):
    mm = {'state': 'move_idle' if dest is None else 'move_galaxy', 'coordinate': {'origin': at},
          'target_coordinate': {'origin': 4294967295 if dest is None else dest}}
    if dest is not None:
        mm['path'] = {'date': '2460.01.01', 'node': [{'coordinate': {'origin': at}}, {'coordinate': {'origin': dest}}]}
    return {'ship_class': ship_class, 'military_power': power, 'movement_manager': mm}


def transport(at, dest=None):
    return fleet(at, 0, dest, ship_class='shipclass_transport')


def snap(fleets, enemy):
    F = dict(fleets, **enemy)
    countries = {ME: {'name': 'Us', 'fleets_manager': {'owned_fleets': [{'fleet': int(k)} for k in fleets]}},
                 NEUTRAL: {'name': 'Neutral'},
                 ENEMY: {'name': 'CoM', 'fleets_manager': {'owned_fleets': [{'fleet': int(k)} for k in enemy]}}}
    planets = {'planet': {str(100 + k): {'coordinate': {'origin': k}} for k in LANES}}
    sections = {'galactic_object': {str(k): {'hyperlane': [{'to': t} for t in v], 'planet': [100 + k]} for k, v in LANES.items()},
                'fleet': F, 'planets': planets}
    return SimpleNamespace(date='2458.12.23', player_country_id=lambda: 1, countries=lambda: countries,
                           country=lambda cid: (str(cid), countries.get(str(cid))),
                           _section=lambda k: sections.get(k, {}), _system_name=lambda x: f'Sys{x}')


@pytest.fixture(autouse=True)
def world(monkeypatch):
    holders = dict(OWNERS)
    monkeypatch.setattr(actions_war, '_system_owners', lambda s: dict(OWNERS))
    monkeypatch.setattr(actions_war, '_system_controllers', lambda s: dict(holders))
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {ENEMY})
    monkeypatch.setattr(actions_war, 'hostile_to_us', lambda s: {ENEMY})
    monkeypatch.setattr(actions_alerts, '_hostile_country_types', lambda: set())
    monkeypatch.setattr(actions_combat, '_vision', lambda s: {str(k) for k in LANES})
    monkeypatch.setattr(gamestate, 'move_stall', lambda s, fid: None)
    monkeypatch.setattr(actions_combat, '_starbase_docks', lambda s: {})
    return holders


WEREWOLF = {'21': fleet(5, 6300)}  # enemy warfleet in the neutral's system 5, next to our 4


def danger(fleets, fid, dst, enemy=WEREWOLF, **kw):
    return actions_war.transport_route_danger(snap(fleets, enemy), fid, dst, **kw)


def test_transport_into_or_next_to_a_hostile_fleet_is_refused_with_staging_and_escort():
    d = danger({'31': transport(1), '11': fleet(1, 8000)}, '31', 4)
    assert d and d['kind'] == 'transport'
    assert [x['system_id'] for x in d['danger']] == [4]
    assert d['danger'][0]['why'] == ['next to an enemy warfleet'] and d['danger'][0]['fleets'][0]['fleet_id'] == 21
    assert d['staging'] == {'system_id': 3, 'system': 'Sys3'}
    assert d['escort']['fleet_id'] == 11
    into = danger({'31': transport(1)}, '31', 5)
    assert 'hostile warfleet in the system' in into['danger'][-1]['why']
    txt = actions_war.route_danger_text(into)
    assert 'Sys5(5)' in txt and '21 (CoM, 6300)' in txt and 'stage at Sys3(3)' in txt
    assert 'no own warfleet >= 1000 power' in txt


def test_safe_route_and_strong_warfleets_and_civilians_are_not_checked():
    assert danger({'31': transport(1)}, '31', 2) is None
    assert danger({'11': fleet(1, 8000)}, '11', 5) is None
    assert danger({'41': fleet(1, 0, ship_class='shipclass_constructor')}, '41', 5) is None


def test_weak_warfleet_is_guarded_like_a_transport():
    d = danger({'12': fleet(1, 600)}, '12', 4)
    assert d and d['kind'] == 'weak warfleet'


def test_escort_with_the_same_destination_or_cover_at_the_neighbour_clears_it():
    assert danger({'31': transport(1, 4), '11': fleet(1, 8000, 4)}, '31', 4) is None   # escort moves with it
    assert danger({'31': transport(1), '11': fleet(4, 8000)}, '31', 4) is None          # 4 is covered (b)
    # cover weaker than the neighbour does not clear (b)
    assert danger({'31': transport(1), '11': fleet(4, 2000)}, '31', 4) is not None
    # (a) a hostile fleet in the system is not cleared by mere cover there
    assert danger({'31': transport(1), '11': fleet(5, 8000)}, '31', 5) is not None


def test_escape_from_a_danger_zone_drops_the_neighbour_rule():
    d = danger({'31': transport(4)}, '31', 3, enemy={'21': fleet(5, 6300)})
    assert d is None  # 4 -> 3 retreats; 3 is not next to 5
    d = danger({'31': transport(4)}, '31', 1, enemy={'21': fleet(5, 6300), '22': fleet(2, 3000)})
    assert d and d['escape'] and [x['system_id'] for x in d['danger']] == [2]


def test_enemy_held_system_on_the_route(world):
    world['2'] = ENEMY
    d = danger({'31': transport(1)}, '31', 3, enemy={})
    assert d and d['danger'][0]['system_id'] == 2 and 'controlled by CoM (at war with us)' in d['danger'][0]['why'][0]


def test_tf22_safe_start_routed_next_to_an_enemy_held_system_with_a_big_fleet(world):
    # TF22 at Rasalas (3, ours, safe) ordered on to Avar (4); Fuelia (5) is enemy-held with the 6.3k Werewolf
    world['5'] = ENEMY
    d = danger({'318769837': transport(3)}, '318769837', 4)
    assert d and not d['escape'] and d['danger'][0]['system_id'] == 4
    assert d['danger'][0]['fleets'][0]['power'] == 6300


class Ctx:
    def __init__(self, s):
        self.s = s
        self.calls = []

    def snapshot(self, _age):
        return self.s

    def pipe(self):
        raise AssertionError('refused before any pipe call')


def test_move_fleet_refuses_without_force_and_attack_fleet_ignores_a_weaker_target():
    ctx = Ctx(snap({'31': transport(1)}, WEREWOLF))
    r = actions_fleets._move_fleet(ctx, 31, system_id=4)
    assert r['ok'] is False and r['refused_by_tool'] and r['output'].startswith('refused: transport 31 route Sys1 -> Sys4')
    assert 'force=true' in r['output']
    # a weak warfleet attacking a weaker target in the danger zone: the target itself is not the danger
    ctx = Ctx(snap({'12': fleet(4, 600)}, {'21': fleet(5, 300)}))
    d = actions_war.transport_route_danger(ctx.s, 12, 5, follow_target=21, ignore_fleets={21})
    assert d is None


def test_war_map_alerts_a_transport_moving_into_danger(monkeypatch):
    s = snap({'31': transport(1, 4)}, WEREWOLF)
    d = actions_war.transport_route_danger(s, 31, 4, path=['1', '2', '2', '3', '3', '4', '4'])  # save nodes repeat systems
    assert d and [x['system_id'] for x in d['danger']] == [4] and d['path'] == ['Sys1', 'Sys2', 'Sys3', 'Sys4']
    line = 'ALERT TRANSPORT DANGER ' + actions_war.route_danger_text(d)
    assert line.startswith('ALERT TRANSPORT DANGER transport 31 route Sys1 -> Sys4 is dangerous: Sys4(4)')


# ---------------- minister 2459 (Entropy's Maw 276): hostile starbases and whatever fights our fleets ----------------
STARHOLD = {'61': fleet(6, 3972, ship_class='shipclass_starbase')}


def with_starbase(s, sid=6, fid='61', level='starbase_level_starhold'):
    """Wire starbase fleet fid into system sid the way the save does: galactic_object.starbases -> starbase_mgr -> ships."""
    s._section('galactic_object')[str(sid)]['starbases'] = [50]
    extra = {'starbase_mgr': {'starbases': {'50': {'station': 900, 'level': level}}}, 'ships': {'900': {'fleet': int(fid)}}}
    orig = s._section
    s._section = lambda k: extra[k] if k in extra else orig(k)
    return s


def sb_danger(fleets, fid, dst, enemy=STARHOLD, **kw):
    return actions_war.transport_route_danger(with_starbase(snap(fleets, enemy)), fid, dst, **kw)


def test_hostile_starbase_rows_name_the_controller_and_de_jure_owner(world):
    rows = actions_war._hostile_starbases(with_starbase(snap({}, STARHOLD)), {'6'})
    assert rows == [{'fleet_id': 61, 'name': '61', 'country_id': ENEMY, 'country': 'CoM', 'system': 'Sys6', 'system_id': 6,
                     'power': 3972, 'starbase': True, 'level': 'starhold'}]
    world['6'] = ME  # we took the system: no longer hostile
    assert actions_war._hostile_starbases(with_starbase(snap({}, STARHOLD)), {'6'}) == []
    world['6'], world['5'] = NEUTRAL, ENEMY  # the enemy occupies the neutral's 5 and its starbase there
    rows = actions_war._hostile_starbases(with_starbase(snap({}, STARHOLD), sid=5), {'5'})
    assert rows[0]['country'] == 'CoM' and rows[0]['de_jure_owner'] == 'Neutral'


def test_transport_into_a_hostile_starbase_system_is_refused_but_next_to_one_is_not():
    d = sb_danger({'31': transport(4)}, '31', 6)
    assert d and d['danger'][-1]['system_id'] == 6
    why = d['danger'][-1]['why']
    assert any(w.startswith('hostile starbase in the system (starhold, power 3972; system controlled by CoM') for w in why)
    assert 61 in [h['fleet_id'] for h in d['danger'][-1]['fleets']]
    assert sb_danger({'31': transport(4)}, '31', 5) is None  # 5 is next to the starbase in 6: a starbase does not move


def test_a_fleet_fighting_ours_is_danger_whoever_owns_it():
    ours = {'31': transport(4), '11': fleet(5, 500)}
    ours['11']['combat'] = {'in_combat_with': [{'fleet': 71}], 'start_date': '2458.12.01'}
    d = danger(ours, '31', 5, enemy={'71': fleet(5, 2000, ship_class='shipclass_starbase')})
    assert d and 'fighting our fleet(s) here' in d['danger'][-1]['why']
    row = [h for h in d['danger'][-1]['fleets'] if h['fleet_id'] == 71][0]
    assert row['country'] == 'CoM' and row['power'] == 2000
    foe = actions_war._foe_row(snap(ours, {'71': dict(fleet(5, 2000, ship_class='shipclass_starbase'),
                                                       combat={'start_date': '2458.12.01'})}), 71, 5)
    assert foe['fighting_us'] and foe['starbase'] and foe['combat_since'] == '2458.12.01'


def test_move_stall_is_none_in_transit_or_in_combat(monkeypatch):
    monkeypatch.undo()
    f = fleet(4, 500, dest=6)
    f['movement_manager']['path']['date'] = '2470.01.01'
    s = snap({'11': f}, {'21': fleet(4, 900)})
    assert gamestate.move_stall(s, '11') is not None  # 11 years left for 2 jumps: stalled
    f['combat'] = {'in_combat_with': [{'fleet': 21}]}
    assert gamestate.move_stall(s, '11') is None
    f.pop('combat')
    f['movement_manager']['coordinate']['origin'] = 4294967295
    assert gamestate.move_stall(s, '11') is None


# ---------------- move_fleet: target owner not at war (minister 2459) ----------------
def test_target_owner_note_names_a_neutral_only_in_wartime(monkeypatch):
    countries = {'5': {'name': 'Neutral'}, '9': {'name': 'CoM'}}
    s = SimpleNamespace(player_country_id=lambda: 1, countries=lambda: countries)
    monkeypatch.setattr(actions_fleets, '_system_controllers', lambda s: {'50': '5', '90': '9', '10': '1'})
    monkeypatch.setattr(actions_war, '_system_owners', lambda s: {'50': '5', '90': '9', '10': '1'})
    war = {'ship_class': 'shipclass_military'}
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {'9'})
    n = actions_fleets._target_owner_note(s, war, '50')
    assert n.startswith('target owner: Neutral (5) (not at war with us)')
    assert actions_fleets._target_owner_note(s, war, '90') is None      # the enemy's: a real target
    assert actions_fleets._target_owner_note(s, war, '10') is None      # ours
    assert actions_fleets._target_owner_note(s, {'ship_class': 'shipclass_transport'}, '50') is None
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: set())
    assert actions_fleets._target_owner_note(s, war, '50') is None      # peacetime moves get no note

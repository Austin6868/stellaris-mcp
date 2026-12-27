"""Minister 2667.07: move_fleet {planet_id} onto the enemy colony Gal'Karaska 5893 that 1st Fleet already orbited came back
confirmed and changed nothing (no orbit_planet_order, no bombardment since 2667.04.17). move_fleet now refuses a move onto the
planet the fleet already orbits (force overrides) and its post-check warns when such a fleet does not bombard."""
from stellaris_mcp import actions_fleets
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


ENEMY = '318767138'
_ORBITING = {'name': {'key': '1st Fleet'}, 'fleet_stance': 'aggressive',
             'current_order': {'aggressive_stance_fleet_order': {'target': '4294967295', 'bombard_target': '4294967295',
                                                                 'return_coordinate': {'target': {'type': '2', 'id': '5893'}}}},
             'movement_manager': {'coordinate': {'origin': '554'}, 'state': 'move_idle',
                                  'orbit': {'orbitable': {'planet': '5893'}}}}


def _snap(last_bombardment='2667.04.17', date='2667.08.01', fleet=None):
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    s.gs = _GS({'date': date, 'player': [{'name': 'x', 'country': '0'}],
                'galactic_object': {'554': {'name': {'key': 'Gozam'}, 'hyperlane': [], 'planet': ['5890', '5893']}},
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'},
                                  'fleets_manager': {'owned_fleets': [{'fleet': '100665484'}]}},
                            ENEMY: {'type': 'default', 'name': {'key': 'NEX'}}},
                'war': {'1': {'attackers': [{'country': '0'}], 'defenders': [{'country': ENEMY}]}},
                'planets': {'planet': {'5893': {'name': {'key': "Gal'Karaska"}, 'coordinate': {'origin': '554'},
                                                'owner': ENEMY, 'controller': ENEMY, 'colony': '69',
                                                'last_bombardment': last_bombardment},
                                       '5890': {'name': {'key': 'Gozam'}, 'coordinate': {'origin': '554'}}}},
                'fleet': {'100665484': fleet or _ORBITING}, 'ships': {}, 'army': {}})
    return s


class Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, _age):
        return self.s

    def pipe(self):
        raise AssertionError('refused before any pipe call')


def test_move_onto_the_orbited_planet_is_refused_with_the_bombardment_state():
    r = actions_fleets._move_fleet(Ctx(_snap()), 100665484, planet_id=5893)
    assert r['ok'] is False and r['refused_by_tool'] and r['already_in_orbit']
    assert r['current_order'] == 'aggressive_stance_fleet_order'
    assert r['bombardment'] == {'planet_id': 5893, 'planet': "Gal'Karaska", 'last_bombardment': '2667.04.17', 'bombarding': False}
    assert "already in orbit of Gal'Karaska (5893)" in r['output'] and 'force=true' in r['output']
    assert 'does NOT bombard' in r['output'] and 'TODO(RE)' in r['output']
    # a fresh bombardment: refused all the same, but it says the fleet bombards
    r = actions_fleets._move_fleet(Ctx(_snap(last_bombardment='2667.07.30')), 100665484, planet_id=5893, dry_run=True)
    assert r['ok'] is False and r['dry_run'] and r['bombardment']['bombarding'] and 'bombards' in r['output']
    assert 'does NOT' not in r['output']


def test_system_moves_append_and_force_are_not_refused_by_the_orbit_guard():
    for kw in ({'system_id': 554}, {'planet_id': 5893, 'append': True}, {'planet_id': 5893, 'force': True},
               {'planet_id': 5890}):
        try:
            r = actions_fleets._move_fleet(Ctx(_snap()), 100665484, dry_run=True, **kw)
        except AssertionError:
            continue  # reached the pipe: the guard let it through
        assert not r.get('already_in_orbit'), kw
    moving = dict(_ORBITING, movement_manager=dict(_ORBITING['movement_manager'], state='move_wind_up'))
    try:
        r = actions_fleets._move_fleet(Ctx(_snap(fleet=moving)), 100665484, planet_id=5893, dry_run=True)
    except AssertionError:
        r = {}
    assert not r.get('already_in_orbit')


def test_post_check_warns_when_the_orbited_enemy_colony_is_not_bombarded():
    r = actions_fleets.move_post_check(_snap(), fleet_id=100665484, dst='554', planet_id=5893)
    assert r['bombardment']['bombarding'] is False and 'does NOT bombard' in r['bombard_warning']
    assert not any(k.endswith('_dropped_warning') for k in r)
    assert 'bombard_warning' not in actions_fleets.move_post_check(_snap(last_bombardment='2667.07.30'),
                                                                     fleet_id=100665484, dst='554', planet_id=5893)
    # not given the planet (a system move): no bombardment read
    assert 'bombard_warning' not in actions_fleets.move_post_check(_snap(), fleet_id=100665484, dst='554')

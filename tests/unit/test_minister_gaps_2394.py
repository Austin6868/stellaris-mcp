"""Minister 2394.06 (campaign 9): in wartime the save's owned_fleets keeps the de-jure owner of an occupied starbase, so
1) combat_assessment / system_defenses said Saphiban (occupied by the Othari) was ours, 2) list_starbase_options missed Brius
and Twaxdar (we occupy them), 3) move_fleet's route checks used the same stale owner. The star's controller is the live one
(verified 2394.07.02 against list_fleets_live)."""
from stellaris_mcp import actions_combat, actions_core as core, actions_fleets, actions_war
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


# 1 Home (ours), 2 Brius (Othari's, we occupy it), 3 Saphiban (ours, the Othari occupy it); lanes 1-2-3
_SYS = {'1': {'name': {'key': 'Home'}, 'starbases': ['10'], 'planet': ['51'], 'hyperlane': [{'to': '2'}]},
        '2': {'name': {'key': 'Brius'}, 'starbases': ['20'], 'planet': ['52'], 'hyperlane': [{'to': '1'}, {'to': '3'}]},
        '3': {'name': {'key': 'Saphiban'}, 'starbases': ['30'], 'planet': ['53'], 'hyperlane': [{'to': '2'}]}}


def _sb_fleet(sid):
    return {'name': {'key': 'Starbase'}, 'ship_class': 'shipclass_starbase', 'ships': [str(int(sid) * 100)],
            'movement_manager': {'coordinate': {'origin': sid}, 'state': 'move_idle'}}


def _snap():
    s = Snapshot.__new__(Snapshot)
    s.fog = False
    s.gs = _GS({'date': '2394.07.02', 'player': [{'name': 'x', 'country': '0'}],
                'galactic_object': _SYS,
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'},
                                  'fleets_manager': {'owned_fleets': [{'fleet': '1000'}, {'fleet': '3000'}]}},
                            '5': {'type': 'default', 'name': {'key': 'Othari'},
                                  'fleets_manager': {'owned_fleets': [{'fleet': '2000'}]}}},
                'war': {'1': {'attackers': [{'country': '0'}], 'defenders': [{'country': '5'}]}},
                'starbase_mgr': {'starbases': {'10': {'station': '100', 'level': 'starbase_level_starport'},
                                               '20': {'station': '200', 'level': 'starbase_level_outpost'},
                                               '30': {'station': '300', 'level': 'starbase_level_outpost'}}},
                'ships': {'100': {'fleet': '1000'}, '200': {'fleet': '2000'}, '300': {'fleet': '3000'}},
                'fleet': {'1000': _sb_fleet('1'), '2000': _sb_fleet('2'), '3000': _sb_fleet('3')},
                'planets': {'planet': {'51': {'name': {'key': 'Home'}, 'controller': '0'},
                                       '52': {'name': {'key': 'Brius'}, 'controller': '0'},
                                       '53': {'name': {'key': 'Saphiban'}, 'controller': '5'}}},
                'army': {}})
    return s


def test_controllers_follow_the_star_not_the_starbase_fleet():
    s = _snap()
    assert core._system_owners(s) == {'1': '0', '2': '5', '3': '0'}  # de-jure (save owned_fleets)
    assert core._system_controllers(s) == {'1': '0', '2': '0', '3': '5'}  # who holds it now
    assert core._system_controller(s, '3') == '5'


def test_our_starbases_are_the_ones_we_control():
    sbs = actions_fleets._our_starbases(_snap())
    assert set(sbs) == {'10', '20'}
    assert sbs['20']['system_id'] == '2'


def test_system_defenses_names_the_occupier():
    d = actions_combat.system_defenses(_snap(), '3')
    assert d['starbase']['owner'] == '5'
    assert d['starbase']['save_owner'] == '0' and d['starbase']['occupied'] is True
    d = actions_combat.system_defenses(_snap(), '1')
    assert d['starbase']['owner'] == '0' and 'occupied' not in d['starbase']


def test_route_checks_use_the_controller():
    s = _snap()
    path, _, owners = actions_war._route(s, '1', '3')
    assert path == ['1', '2', '3']
    assert owners['3'] == '5' and owners['2'] == '0'
    reasons = actions_fleets._move_drop_reasons(s, {}, path)
    assert any('Saphiban' in r and 'Brius' not in r for r in reasons)


def _moving_snap(moving: bool):
    """Fleet 7 (speed 100) at Home; fleet 8 (speed 50) moving Home -> Saphiban (2 lanes of 50) arriving in 50 days, or idle."""
    s = _snap()
    d = s.gs.data
    d['country']['0']['fleets_manager']['owned_fleets'] += [{'fleet': '7'}, {'fleet': '8'}]
    d['starbase_mgr']['starbases']['10']['modules'] = {'0': 'shipyard'}
    d['starbase_mgr']['starbases']['10']['shipyard_build_queue'] = 3
    d['starbase_mgr']['starbases']['30']['modules'] = {'0': 'shipyard'}
    d['starbase_mgr']['starbases']['30']['shipyard_build_queue'] = 4
    for a, b in (('1', '2'), ('2', '1'), ('2', '3'), ('3', '2')):
        next(h for h in _SYS[a]['hyperlane'] if h['to'] == b)['length'] = 50
    d['ships'].update({'7': {'fleet': '7', 'speed': 100}, '8': {'fleet': '8', 'speed': 50}})
    mm8 = {'coordinate': {'origin': '1'}, 'state': 'move_idle'}
    if moving:
        mm8 = {'coordinate': {'origin': '1'}, 'state': 'move_galaxy', 'target_coordinate': {'origin': '3'},
               'path': {'node': [{'coordinate': {'origin': '1'}}, {'coordinate': {'origin': '2'}}, {'coordinate': {'origin': '3'}}],
                        'date': '2394.08.21'}}
    d['fleet'].update({'7': {'name': {'key': 'Seven'}, 'ship_class': 'shipclass_military', 'ships': ['7'],
                             'movement_manager': {'coordinate': {'origin': '1'}, 'state': 'move_idle'}},
                       '8': {'name': {'key': 'Eight'}, 'ship_class': 'shipclass_military', 'ships': ['8'], 'movement_manager': mm8}})
    return s


def test_shipyard_days_are_given_when_no_fleet_is_moving():
    from stellaris_mcp import actions_design

    class Ctx:
        def __init__(self, s):
            self.s = s

        def snapshot(self, *_a, **_k):
            return self.s
    r = actions_design._list_shipyards(Ctx(_moving_snap(True)), fleet_ids=[7])
    assert r['shipyards'][0]['routes']['7']['days_est'] is not None
    r = actions_design._list_shipyards(Ctx(_moving_snap(False)), fleet_ids=[7])
    yards = {y['system']: y for y in r['shipyards']}
    assert set(yards) == {'Home', 'Saphiban'}  # Brius has no shipyard; our occupied Saphiban stays listed
    assert yards['Saphiban']['occupied'] is True and r['nearest']['7']['system'] == 'Home'
    route = yards['Saphiban']['routes']['7']
    assert route['days_est'] is not None and 'usual rate of the class' in route['days_basis']  # a 2-jump trip is not stored

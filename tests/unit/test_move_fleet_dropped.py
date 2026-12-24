"""move_fleet into an enemy-held system: the game drops the order, so the result must be ok:false with a ready-to-use move to
the last non-enemy hop (player session 2459: fleet 727 Avar 2 -> Gutkow 553 via Navi 310), and a move to a system with an enemy
colony names the planets to bombard."""
from stellaris_mcp import actions_core as core, actions_fleets
from stellaris_mcp.gamestate import Snapshot

from test_minister_gaps_2392 import _GS, _Ctx

_SYS = {'2': {'name': {'key': 'Avar'}, 'hyperlane': [{'to': '310'}]},
        '310': {'name': {'key': 'Navi'}, 'hyperlane': [{'to': '2'}, {'to': '553'}]},
        '553': {'name': {'key': 'Gutkow'}, 'hyperlane': [{'to': '310'}], 'planet': ['70', '71', '72']}}
_IDLE = {'name': {'key': 'Fleet 727'}, 'ship_class': 'shipclass_military',
         'movement_manager': {'coordinate': {'origin': '2'}, 'state': 'move_idle'}}


def _snap(fleet=_IDLE):
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    s.gs = _GS({'date': '2459.01.01', 'player': [{'name': 'x', 'country': '0'}], 'galactic_object': _SYS,
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'}}, '9': {'type': 'default', 'name': {'key': 'Foe'}}},
                'war': {'1': {'attackers': [{'country': '0'}], 'defenders': [{'country': '9'}]}},
                'planets': {'planet': {'70': {'name': {'key': 'Gut I'}, 'owner': '9', 'colony': '1', 'coordinate': {'origin': '553'}},
                                       '71': {'name': {'key': 'Gut II'}, 'owner': '9', 'coordinate': {'origin': '553'}},
                                       '72': {'name': {'key': 'Gut III'}, 'owner': '5', 'colony': '2', 'coordinate': {'origin': '553'}}}},
                'fleet': {'727': fleet}})
    return s


def test_dropped_move_is_not_ok_and_suggests_last_free_hop(monkeypatch):
    s = _snap()
    monkeypatch.setattr(actions_fleets, '_system_controllers', lambda s: {'553': '9', '310': '0', '2': '0'})
    r = actions_fleets.move_post_check(s, fleet_id=727, dst='553', append=False, reasons=[], bfs=['2', '310', '553'])
    assert r['ok'] is False and 'game dropped the move' in r['error']
    assert r['suggested_move'] == 'move_fleet {fleet_id: 727, system_id: 310}' and r['suggested_move'] in r['error']
    assert 'attack_fleet' in r['order_dropped_warning']


def test_enemy_held_hop_is_skipped(monkeypatch):
    s = _snap()
    monkeypatch.setattr(actions_fleets, '_system_controllers', lambda s: {'553': '9', '310': '9'})
    r = actions_fleets.move_post_check(s, fleet_id=727, dst='553', append=False, reasons=[], bfs=['2', '310', '553'])
    assert r['ok'] is False and 'suggested_move' not in r


def test_kept_move_stays_ok():
    moving = dict(_IDLE, current_order={'move_order': {}},
                  movement_manager={'coordinate': {'origin': '2'}, 'state': 'move_wind_up', 'target_coordinate': {'origin': '553'}})
    r = actions_fleets.move_post_check(_snap(moving), fleet_id=727, dst='553', append=False, reasons=[], bfs=['2', '310', '553'])
    assert 'ok' not in r and 'error' not in r


def test_confirmation_layer_turns_ok_false(monkeypatch):
    s = _snap()
    monkeypatch.setattr(actions_fleets, '_system_controllers', lambda s: {'553': '9', '310': '0'})
    monkeypatch.setattr(core, '_before_snapshot', lambda ctx: (s, True))
    monkeypatch.setattr(core, '_mark_write', lambda age_dump=True: None)
    monkeypatch.setattr('time.sleep', lambda _t: None)

    def fn(ctx, **kw):
        return {'ok': True, 'output': 'moved', 'post_check': {'check': 'move', 'fleet_id': 727, 'dst': '553', 'append': False,
                                                              'reasons': [], 'bfs': ['2', '310', '553']}}
    res = core._with_confirmation(fn, 'move_fleet')(_Ctx(s))
    assert res['ok'] is False and res['confirmed'] is False and 'suggested_move' in res


def test_bombard_hint_names_visible_enemy_colonies(monkeypatch):
    from stellaris_mcp import actions_combat
    s = _snap()
    monkeypatch.setattr(actions_combat, '_vision', lambda s: {'553'})
    h = actions_fleets._bombard_hint(s, '553', 727)
    assert 'Gut I (70)' in h and 'Gut II' not in h and 'Gut III' not in h  # not a colony / not at war
    assert 'move_fleet {fleet_id: 727, planet_id: 70}' in h


def test_bombard_hint_respects_fog(monkeypatch):
    from stellaris_mcp import actions_combat
    s = _snap()
    monkeypatch.setattr(actions_combat, '_vision', lambda s: set())
    monkeypatch.setattr(Snapshot, 'known_system_ids', lambda self: set())
    assert actions_fleets._bombard_hint(s, '553', 727) is None


def test_dropped_move_is_remembered_and_a_kept_move_clears_it(monkeypatch):
    # minister 2468.05: 1st Fleet's moves to Uprfarvis dropped twice; enemy_targets must learn that
    monkeypatch.setattr(actions_fleets, '_system_controllers', lambda s: {'553': '9', '310': '0', '2': '0'})
    actions_fleets.move_post_check(_snap(), fleet_id=727, dst='553', append=False, reasons=[], bfs=['2', '310', '553'])
    r = actions_fleets.move_post_check(_snap(), fleet_id=727, dst='553', append=False, reasons=[], bfs=['2', '310', '553'])
    assert r['dropped_before']['count'] == 2 and 'ranks this target last' in r['error']
    assert set(actions_fleets.dropped_moves(727, '2459.01.01')) == {'553'}
    assert actions_fleets.dropped_moves(727, '2459.04.01') == {}  # older than MOVE_DROPPED_MEMORY_DAYS
    moving = dict(_IDLE, current_order={'move_order': {}},
                  movement_manager={'coordinate': {'origin': '2'}, 'state': 'move_wind_up', 'target_coordinate': {'origin': '553'}})
    actions_fleets.move_post_check(_snap(moving), fleet_id=727, dst='553', append=False, reasons=[], bfs=['2', '310', '553'])
    assert actions_fleets.dropped_moves(727, '2459.01.01') == {}

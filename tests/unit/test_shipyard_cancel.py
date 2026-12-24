"""Minister 2497.05: colonize without starbase_id put 15 colony ships on Sol (2 at a time, ~8 years, 2.5 years left), and
nothing could take one back. Save facts (dump 2497.06): colony ship items are buildable_colony_ship {ship_design_implementation,
orbitable {starbase}, colonization_data {species}}; the target planet is only in country.modules.standard_expansion_module.
expansion_list[{target_planet, construction_queue, construction_queue_item}]; queue_mgr.queues.<q>.simultaneous = items built
at once; galaxy.victory_year = years after 2200."""
import pytest

from stellaris_mcp import actions_expansion, actions_fleets

NO_YARD = '4294967295'


def _colony(q, done):
    return {'queue': q, 'progress': str(done), 'progress_needed': '360',
            'resources': {'alloys': '200', 'food': '200', 'consumer_goods': '200'},
            'buildable_colony_ship': {'ship_design_implementation': {'design': '77'}, 'orbitable': {'starbase': '0'},
                                      'colonization_data': {'species': '5'}}}


QUEUES = {'3': {'type': 'ships', 'simultaneous': '2', 'items': ['11', '12', '13', '14', '15']},
          '6856': {'type': 'ships', 'simultaneous': '4'},
          '19': {'type': 'ships'}}
ITEMS = {'11': _colony('3', 100), '12': _colony('3', 100), '13': _colony('3', 0), '14': _colony('3', 0), '15': _colony('3', 0),
         '50': {'queue': '99', 'progress': '1', 'progress_needed': '30', 'buildable_starbase_building': {'x': '1'}}}
STARBASES = {'0': {'level': 'starbase_level_citadel', 'shipyard_build_queue': '3',
                   'modules': {'0': 'shipyard', '1': 'shipyard', '2': 'anchorage'}},
             '28': {'level': 'starbase_level_citadel', 'shipyard_build_queue': '6856',
                    'modules': {'0': 'shipyard', '1': 'shipyard', '4': 'shipyard', '5': 'shipyard'}},
             '4': {'level': 'starbase_level_starport', 'shipyard_build_queue': '19',
                   'modules': {'0': 'shipyard', '2': 'shipyard', '3': 'anchorage'}},
             '8': {'level': 'starbase_level_outpost', 'shipyard_build_queue': NO_YARD}}
EXPANSION = [{'target_planet': str(6260 + i), 'construction_queue': '3', 'construction_queue_item': str(11 + i)} for i in range(5)]
COUNTRY = {'modules': {'standard_expansion_module': {'expansion_list': EXPANSION}}, 'founder_species_ref': '5'}


class _Snap:
    date = '2497.06.01'

    def __init__(self, items=None):
        self.items = ITEMS if items is None else items

    def _section(self, name):
        return {'construction': {'item_mgr': {'items': self.items}, 'queue_mgr': {'queues': QUEUES}},
                'galactic_object': {'1': {'starbases': ['0']}, '2': {'starbases': ['28']}, '3': {'starbases': ['4', '8']}},
                'starbase_mgr': {'starbases': STARBASES}, 'ship_design': {'77': {'name': 'Colony Ship'}},
                'galaxy': {'victory_year': '300'},
                'planets': {'planet': {str(6260 + i): {'name': f'Hab {i}', 'coordinate': {'origin': '1'}} for i in range(5)}},
                }.get(name)

    def countries(self):
        return {'0': COUNTRY}

    def country(self, _cid):
        return '0', COUNTRY

    def player_country_id(self):
        return '0'

    def owned_system_ids(self):
        return ['1', '2', '3']

    def _system_name(self, sysid):
        return f'System {sysid}'

    def fallen_empire_text(self, _sysid):
        return None


class _Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': True, 'output': 'ok'}

    def colonize(self, *a, dry_run=False):
        self.calls.append(('colonize', a, dry_run))
        return {'game_ok': True, 'output': 'ok'}


class _Ctx:
    def __init__(self, snap=None):
        self.snap = snap or _Snap()
        self.p = _Pipe()

    def snapshot(self, _age=None):
        return self.snap

    def pipe(self):
        return self.p


def test_colony_ship_rows_name_target_planet_and_flag_after_game_end():
    rows = actions_fleets.shipyard_queue_rows(_Snap(), '3', parallel=2)
    assert [r['kind'] for r in rows] == ['colony_ship'] * 5
    assert rows[0]['target_planet_id'] == 6260 and rows[0]['target_planet'] == 'Hab 0' and rows[0]['design'] == 'Colony Ship'
    assert rows[0]['species_id'] == '5'
    # 2 at a time: 260, 260, 620, 620, 980 days; the game ends 2500.01.01 = 930 days after 2497.06.01
    assert [r['eta_days'] for r in rows] == [260, 260, 620, 620, 980]
    assert [bool(r.get('after_game_end')) for r in rows] == [False, False, False, False, True]


def test_queue_action_shows_parallel_builds_and_empty_yards():
    out = actions_fleets._shipyard_queue_action(_Ctx())
    sol = out['starbases'][0]
    assert sol['starbase_id'] == 0 and sol['parallel_builds'] == 2 and sol['after_game_end'] == ['15']
    assert {r['starbase_id']: r['parallel_builds'] for r in out['empty_shipyards']} == {4: 2, 28: 4}  # 4: modules, no simultaneous
    assert out['game_end'] == '2500.01.01'


def test_cancel_removes_shipyard_item_and_points_at_recolonize():
    ctx = _Ctx()
    out = actions_fleets._shipyard_cancel(ctx, starbase_id=0, item_id='15', dry_run=True)
    assert ctx.p.calls == [('queue_item', {'item_id': 15, 'move': 'remove', 'dry_run': True})]
    assert out['ok'] and out['cancelled']['target_planet_id'] == 6264 and 'colonize' in out['next']


def test_cancel_refuses_item_of_another_queue_and_non_shipyards():
    with pytest.raises(ValueError, match='not in the shipyard queue'):
        actions_fleets._shipyard_cancel(_Ctx(), starbase_id=28, item_id='15')
    with pytest.raises(ValueError, match='no shipyard'):
        actions_fleets._shipyard_cancel(_Ctx(), starbase_id=8, item_id='15')
    with pytest.raises(ValueError, match='not ours'):
        actions_fleets._shipyard_cancel(_Ctx(), starbase_id=99, item_id='15')


def test_registered_as_write_action():
    from stellaris_mcp import actions_registry
    assert '会改动游戏' in actions_registry.REGISTRY['shipyard_cancel'].description


def test_colonize_default_picks_the_yard_that_finishes_first(monkeypatch):
    monkeypatch.setattr(actions_expansion, '_colonizer_designs', lambda s: [77])
    ctx = _Ctx()
    out = actions_expansion._colonize(ctx, planet_id=6260, dry_run=True)
    # Sol: next slot free in 620 days -> 980; Saphiban 28 and Twaxdar 4 are empty -> 360, the lower id wins the tie
    assert out['starbase_id'] == 4 and out['ship_ready_in_days'] == 360 and 'warning' not in out
    assert ctx.p.calls[0][1][3] == 4


def test_colonize_at_a_full_yard_warns_about_game_end(monkeypatch):
    monkeypatch.setattr(actions_expansion, '_colonizer_designs', lambda s: [77])
    out = actions_expansion._colonize(_Ctx(), planet_id=6260, starbase_id=0, dry_run=True)
    assert out['starbase_id'] == 0 and out['ship_ready_in_days'] == 980 and 'after the game end' in out['warning']


def test_colonize_tie_prefers_the_capital(monkeypatch):
    monkeypatch.setattr(actions_expansion, '_colonizer_designs', lambda s: [77])
    out = actions_expansion._colonize(_Ctx(_Snap(items={})), planet_id=6260, dry_run=True)
    assert out['starbase_id'] == 0

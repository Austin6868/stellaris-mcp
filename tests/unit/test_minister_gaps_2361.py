"""The minister's tool gap report of 2361.04: idle research areas, planned habitats, habitat cost and reach, hostiles on a route,
regeneration of space fauna, empty combat logs, unconfirmed pacts, monthly trade updates, build and refit costs, system names."""
import test_combat_2663 as combat
import test_minister_gaps_2377 as refit
import test_own_deposits_visible as habitat
import test_route_danger as route
from test_design_not_built import _run as design_details, s as designs  # noqa: F401 - fixture
from test_game_habitability import _Pipe as ColonyPipe, _planet, world as colony_world  # noqa: F401 - fixture
from test_monthly_trade_duplicate import _Ctx as TradeCtx, _run as trade
from test_propose_subjugation import Ctx as DiploCtx

import pytest

from stellaris_mcp import actions_combat as C
from stellaris_mcp import actions_expansion as X
from stellaris_mcp import actions_fleets, actions_market, actions_war, config
from stellaris_mcp.gamestate import Snapshot

COSTS = {'section': {}, 'component': {'NEW_PART': {'alloys': 12.5}}, 'unresolved': [], 'conditional': []}


@pytest.fixture
def game(tmp_path, monkeypatch):
    """A made-up game folder: game(folder, text) writes one script file."""
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    for k in ('part_costs', 'size_regen'):
        monkeypatch.delitem(C._CACHE, k, raising=False)
    monkeypatch.setattr(C, '_variables', lambda: {'@ratio': 0.5})

    def write(folder, text):
        d = tmp_path / 'common' / folder
        d.mkdir(parents=True, exist_ok=True)
        (d / 'x.txt').write_text(text, encoding='utf-8')
    yield write
    for k in ('part_costs', 'size_regen'):
        C._CACHE.pop(k, None)


# --- 1: research ---

def test_an_idle_research_area_is_an_empty_list():
    s = Snapshot.__new__(Snapshot)
    s.country = lambda _cid: ('0', {'tech_status': {'physics_queue': [{'technology': 'tech_x', 'progress': 10}]}})
    cur = s.research()['current']
    assert set(cur) == {'physics', 'society', 'engineering'}
    assert cur['physics'][0]['key'] == 'tech_x' and cur['society'] == [] and cur['engineering'] == []


# --- 2: colony targets ---

class _PlannedPipe(ColonyPipe):
    def build_dry_batch(self, kind, keys, **ids):
        r = super().build_dry_batch(kind, keys, **ids)
        for k, row in r['results'].items():
            row['msg'] = '' if row['ok'] else ('already in our expansion plan' if k == '11' else 'Not habitable')
        return r


def test_a_planet_in_the_expansion_plan_is_listed_apart(colony_world):  # noqa: F811
    pipe = _PlannedPipe({(10, 7): 80000, (10, 8): 80000}, colonizable=[10])
    r = X._list_colony_targets(colony_world({'10': _planet(), '11': _planet(), '12': _planet()}, pipe))
    assert [t['planet_id'] for t in r['targets']] == [10]
    assert [p['planet_id'] for p in r['already_in_expansion_plan']] == [11]
    r = X._list_colony_targets(colony_world({'10': _planet()}, pipe))
    assert 'already_in_expansion_plan' not in r


# --- 3: habitats ---

class _HabitatSnap(habitat.Snap):
    """Sol (5) has no lane to our constructor at 7; Sys 8 has one."""
    GO = {'5': dict(habitat.GO['5']), '7': {'hyperlane': [{'to': 8}]}, '8': {'planet': ['21'], 'starbases': ['3'], 'hyperlane': [{'to': 7}]}}
    PLANETS = dict(habitat.PLANETS, **{'21': dict(habitat.PLANETS['11'], coordinate={'origin': '8'})})

    def owned_system_ids(self):
        return {'5', '8'}

    def fleets_of(self, _cid):
        return [{'class': 'shipclass_constructor', 'fleet_id': 70}]

    def _section(self, name):
        return {'galactic_object': self.GO, 'planets': {'planet': self.PLANETS},
                'fleet': {'70': {'movement_manager': {'coordinate': {'origin': 7}}}}}.get(name) or super()._section(name)


def test_habitat_targets_mark_what_no_constructor_can_reach_and_call_the_cost_a_base_cost(monkeypatch):
    monkeypatch.setattr(X, '_deposit_defs', lambda: habitat.DEFS)
    monkeypatch.setattr(actions_war, '_passable', lambda s: lambda sid: True)
    r = X._habitat_targets(habitat.Ctx(_HabitatSnap()))
    assert [(str(x['system_id']), x.get('reachable')) for x in r['systems']] == [('8', None), ('5', False)]
    assert r['base_cost']['alloys'] and r['can_afford_base_cost'] is False and 'cost' not in r


# --- 4 and 10: routes ---

LOOP = {1: [2], 2: [1, 3, 8], 3: [2, 4], 4: [3, 9], 8: [2, 9], 9: [8, 4]}  # 1-2-3-4, and 2-8-9-4 around 3


@pytest.fixture
def lanes(monkeypatch):
    monkeypatch.setattr(route, 'LANES', LOOP)
    monkeypatch.setattr(route, 'OWNERS', {str(k): route.ME for k in LOOP})
    monkeypatch.setattr(actions_war, '_passable', lambda s: lambda sid: True)
    monkeypatch.setattr(actions_war, '_system_owners', lambda s: {str(k): route.ME for k in LOOP})
    monkeypatch.setattr(actions_war, '_hostile_starbases', lambda s, sids: [])
    foes = {'3'}
    monkeypatch.setattr(actions_war, '_enemy_warfleets', lambda s, sids: [
        {'system_id': int(x), 'system': f'Sys{x}', 'name': 'Void Cloud', 'power': 6300} for x in sorted(sids & foes)])
    s = route.snap({'11': route.fleet(1, 100)}, {})
    for k, g in s._section('galactic_object').items():
        g['name'] = f'Sys{k}'
    return s, foes


def _find(s, **kw):
    return actions_war._find_route(type('Ctx', (), {'snapshot': lambda self, *_a: s})(), **kw)


def test_find_route_names_the_hostiles_and_the_way_around(lanes):
    s, foes = lanes
    r = _find(s, from_system=1, to_system=4)
    assert [h['system_id'] for h in r['hostiles_on_path']] == [3]
    assert r['detour']['jumps'] == 4
    foes.clear()
    r = _find(s, from_system=1, to_system=4)
    assert 'hostiles_on_path' not in r and 'detour' not in r


def test_no_detour_is_offered_for_hostiles_at_the_destination(lanes):
    s, foes = lanes
    foes.clear()
    foes.add('4')
    r = _find(s, from_system=1, to_system=4)
    assert [h['system_id'] for h in r['hostiles_on_path']] == [4] and 'detour' not in r
    text = actions_war.route_hostiles_text(s, ['1', '2', '3', '4'], r['hostiles_on_path'])
    assert '[destination]' in text and 'way around' not in text


def test_the_warning_of_an_order_gives_the_way_around_or_says_there_is_none(lanes, monkeypatch):
    s, foes = lanes
    hostiles = actions_war.route_hostiles(s, ['1', '2', '3', '4'])
    text = actions_war.route_hostiles_text(s, ['1', '2', '3', '4'], hostiles)
    assert 'Void Cloud 6300' in text and 'takes 4 jumps' in text and 'Sys8(8)' in text
    s._section('galactic_object')['8']['hyperlane'] = [{'to': 2}]
    assert 'No lane route goes around' in actions_war.route_hostiles_text(s, ['1', '2', '3', '4'], hostiles)


def test_the_start_of_a_route_is_not_a_hostile_on_the_way(lanes):
    s, _ = lanes
    assert actions_war.route_hostiles(s, ['3', '4']) == [] and actions_war.route_hostiles(s, ['3']) == []


def test_find_route_takes_system_names(lanes):
    s, _ = lanes
    assert _find(s, from_system='sys1', to_system='Sys4')['jumps'] == _find(s, from_system=1, to_system=4)['jumps'] == 3
    assert actions_war.resolve_system(s, 'ys9') == '9'
    for bad, why in (('Nowhere', 'no system named'), ('Sys', 'fits 6 systems'), (77, 'no system with id')):
        with pytest.raises(ValueError, match=why):
            actions_war.resolve_system(s, bad)
    with pytest.raises(ValueError, match='hyperlane'):
        _find(s, from_system=4294967295, to_system=4)


# --- 5: combat ---

def test_regeneration_of_the_hull_itself_is_read_from_the_ship_size(game):
    game('ship_sizes', 'void_cloud = {\n\tmodifier = { ship_shield_regen_add_static = 20 }\n}\ncorvette = { max_speed = 1 }\n')
    assert C.size_regen()['void_cloud'] == {'shield': 20, 'armor': 0, 'hull': 0}
    assert C.size_regen()['corvette']['shield'] == 0


def test_an_empty_combat_log_does_not_read_as_no_battle():
    note = C._combat_log(combat._Ctx(combat._siege(fighting=False)), fleet_id='7')['note']
    assert note.startswith('NO COMBAT RECORD') and 'does not mean it never fought' in note


# --- 7: pacts ---

def test_a_sent_proposal_says_why_nothing_is_confirmed_yet():
    assert 'until they answer' in actions_war._propose_diplomacy(DiploCtx('posted', True), 'action_x', 5)['unconfirmed_hint']
    assert 'unconfirmed_hint' not in actions_war._propose_diplomacy(DiploCtx('ok', True), 'action_x', 5, dry_run=True)
    assert 'unconfirmed_hint' not in actions_war._propose_diplomacy(DiploCtx(), 'action_x', 5)


# --- 8: monthly trade ---

@pytest.mark.parametrize('kw,amount,price', [({'amount': 9}, 9, 30), ({'price': 40}, 5, 40), ({'amount': 9, 'price': 0}, 9, 0)])
def test_a_trade_update_keeps_what_was_not_given(monkeypatch, kw, amount, price):
    rows = [{'id': 4, 'side': 'buy', 'resource': 'exotic_gases', 'amount': 5.0, 'price': 30.0}]
    monkeypatch.setattr(actions_market, '_monthly_trades', lambda s: (rows, 5))
    monkeypatch.setattr(actions_market, '_price_push_warning', lambda *a: None)
    ctx = TradeCtx()
    trade(ctx, action='update', item_id=4, dry_run=True, **kw)
    sent = ctx.p.sent[-1][1]
    assert (sent['amount'], sent['price']) == (amount, price)


# --- 9: costs ---

def test_part_costs_apply_mult_and_leave_out_the_price_of_other_empires(game):
    game('component_templates', '''
@c = 40
utility_component_template = { key = "ARMOR" resources = {
    cost = { alloys = @c trigger = { country_uses_bio_ships = no } }
    cost = { food = @c mult = @ratio trigger = { country_uses_bio_ships = yes } }
    cost = { rare_crystals = 2 } } }
utility_component_template = { key = "FAUNA" resources = { cost = { food = 10 trigger = { from = { is_design_space_fauna = yes } } } } }
utility_component_template = { key = "SCALED" resources = { cost = { alloys = 10 mult = @ratio } } }
utility_component_template = { key = "ODD" resources = { cost = { alloys = @nowhere } } }
''')
    r = C.part_costs()
    assert r['component'] == {'ARMOR': {'alloys': 40, 'rare_crystals': 2}, 'FAUNA': {}, 'SCALED': {'alloys': 5}, 'ODD': {}}
    assert sorted(r['conditional']) == ['ARMOR', 'FAUNA'] and r['unresolved'] == ['ODD']


def test_ship_design_details_show_the_build_cost(designs, monkeypatch):  # noqa: F811
    monkeypatch.setitem(C._CACHE, 'part_costs', COSTS)
    row = design_details(designs, design_id=70)[1][70]
    assert row['build_cost_estimate'] == {'alloys': 12.5} and 'build_cost_note' not in row
    monkeypatch.setitem(C._CACHE, 'part_costs', dict(COSTS, conditional=['NEW_PART']))
    assert 'NEW_PART' in design_details(designs, design_id=70)[1][70]['build_cost_note']
    monkeypatch.setitem(C._CACHE, 'part_costs', dict(COSTS, component={}))
    assert design_details(designs, design_id=70)[1][70]['build_cost_parts_unknown'] == ['NEW_PART']


def test_upgrade_dry_run_shows_the_cost_of_the_refit(monkeypatch):
    monkeypatch.setitem(C._CACHE, 'part_costs', refit.COSTS)
    monkeypatch.setattr(actions_war, '_shipyard_queue', lambda s, sb: 3)
    r = actions_war._upgrade_fleet(refit._Ctx(refit._sections(), refit._Pipe([(True, 'ok')])), 727, starbase_id=0, dry_run=True)
    assert r['ok'] and r['refit_cost_total_estimate'] == {'alloys': 220.0}
    assert r['new_targets'][0]['ship_id'] == 11 and 'without an estimate' not in r['refit_cost_note']


def test_move_fleet_uses_the_route_warning():
    import inspect
    assert 'route_hostiles_text' in inspect.getsource(actions_fleets._move_fleet)

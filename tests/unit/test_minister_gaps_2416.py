"""Minister 2416 (campaign 9): our fleets crawled (~63 days a jump) and no tool said which ship slows them; the
"Planetary Deficits" budget line (632 trade a month) had no per-planet breakdown it could find (deficit_costs existed
but its description was Chinese only, so list_actions "planetary deficits" missed it)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_combat, actions_core, actions_design, config  # noqa: E402
from stellaris_mcp import actions_registry  # noqa: E402,F401  (registers every action)

VARS = '@speed_slow = 100\n@speed_fast = 140\n@speed_very_fast = 160\n'
SIZES = '''
corvette = { max_speed = @speed_very_fast modifier = { ship_evasion_add = 60 } }
destroyer = { max_speed = @speed_fast }
battleship = { max_speed = @speed_slow }
'''
COMPS = '''
utility_component_template = { key = "SHIP_THRUSTER_1" size = small modifier = { ship_base_speed_mult = 0.25 } }
utility_component_template = { key = "SHIP_THRUSTER_4" size = small modifier = { ship_base_speed_mult = 0.75 } }
utility_component_template = { key = "AFTERBURNER_2" size = small modifier = { ship_speed_mult = 0.20 } }
'''


@pytest.fixture
def game(tmp_path, monkeypatch):
    for folder, text in (('scripted_variables', VARS), ('ship_sizes', SIZES), ('component_templates', COMPS)):
        (tmp_path / 'common' / folder).mkdir(parents=True)
        (tmp_path / 'common' / folder / 'x.txt').write_text(text, encoding='utf-8')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    actions_combat._CACHE.clear()
    yield
    actions_combat._CACHE.clear()


def _design(size, *comps, name):
    return {'name': {'key': name}, 'growth_stages': [{'ship_size': size, 'section': [
        {'component': [{'template': c} for c in comps]}]}]}


class Snap:
    """Fleet 10: 4 corvettes (thruster 4) + 1 battleship (thruster 1) -> the battleship caps it. Fleet 11: corvettes and
    destroyers of nearly equal speed, MIA returning home. Ship 5 carries a refit (upgrade) to design 4."""
    date = '2416.01.01'

    def __init__(self):
        self.data = {
            'ship_design': {'1': _design('corvette', 'SHIP_THRUSTER_4', name='Adder'),
                            '2': _design('battleship', 'SHIP_THRUSTER_1', name='Actium'),
                            '3': _design('destroyer', 'SHIP_THRUSTER_4', 'AFTERBURNER_2', name='Swansea'),
                            '4': _design('battleship', 'SHIP_THRUSTER_4', 'AFTERBURNER_2', 'AFTERBURNER_2', name='Actium II')},
            'ships': {**{str(i): {'ship_design_implementation': {'design': 1, 'upgrade': 4294967295}} for i in (1, 2, 3, 4)},
                      '5': {'ship_design_implementation': {'design': 2, 'upgrade': 4294967295}, 'speed': 0.11},
                      '6': {'ship_design_implementation': {'design': 1}}, '7': {'ship_design_implementation': {'design': 3}},
                      '8': {'ship_design_implementation': {'design': 2, 'upgrade': 4}}},
            'fleet': {'10': {'name': {'key': 'Home Fleet'}, 'ships': [1, 2, 3, 4, 5]},
                      '11': {'name': {'key': '3rd Fleet'}, 'ships': [6, 7], 'mia_type': 'mia_return_home',
                             'return_date': '2417.03.01', 'movement_manager': {'coordinate': {'origin': 4294967295}}},
                      '12': {'name': {'key': 'Refit'}, 'ships': [8], 'mia_type': 'mia_return_home',  # stale: it is back
                             'movement_manager': {'coordinate': {'origin': 117}}}},
        }

    def _section(self, k):
        return self.data.get(k)

    def player_country_id(self):
        return 0

    def fleets_of(self, cid, include_stations=False, _skip_fog=False):
        return [{'fleet_id': int(f), 'class': 'shipclass_military'} for f in self.data['fleet']]


def test_slowest_design_caps_the_fleet(game):
    r = actions_design.fleet_speed_breakdown(Snap(), 10)
    by = {g['design']: g for g in r['groups']}
    assert by['Adder']['speed_est'] == 280.0 and by['Adder']['count'] == 4
    assert by['Actium']['speed_est'] == 125.0 and by['Actium']['save_speeds'] == [0.11]
    assert r['speed_est'] == 125.0 and [g['design'] for g in r['slowest']] == ['Actium']
    assert r['without_slowest'] == {'speed_est': 280.0, 'faster_by': 2.24, 'ships_left': 4}
    assert 'split_fleet' in r['levers'][0] and '[5]' in r['levers'][0]


def test_parts_are_counted_and_upgrade_design_used(game):
    r = actions_design.fleet_speed_breakdown(Snap(), 12)
    g = r['groups'][0]
    assert g['design'] == 'Actium II' and g['speed_parts']['AFTERBURNER_2']['count'] == 2
    assert g['speed_est'] == round(100 * 1.75 * 1.4, 1)
    assert 'every design' in r['verdict'] and 'mia' not in r  # mia_type stays in the save after the fleet is back


def test_near_equal_speeds_say_no_design_holds_it_back_and_mia_is_shown(game):
    r = actions_design.fleet_speed_breakdown(Snap(), 11)
    assert r['without_slowest']['faster_by'] < 1.1 and 'no design holds' in r['verdict'] and 'levers' not in r
    assert r['mia']['type'] == 'mia_return_home' and r['mia']['return_date'] == '2417.03.01'


def test_action_rejects_foreign_fleet_and_sorts_biggest_gain_first(game):
    class Ctx:
        def snapshot(self, _):
            return Snap()
    fn = actions_core.REGISTRY['fleet_speed'].fn
    assert 'error' in fn(Ctx(), fleet_id=99)
    rows = fn(Ctx())['fleets']
    assert rows[0]['fleet_id'] == 10


def test_list_actions_finds_deficit_costs_and_fleet_speed():
    from stellaris_mcp import actions_general
    names = [a['name'] for a in actions_general._list_actions(None, 'planetary deficits')['actions']]
    assert 'deficit_costs' in names
    names = [a['name'] for a in actions_general._list_actions(None, 'fleet speed slow')['actions']]
    assert 'fleet_speed' in names

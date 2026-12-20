"""A habitat takes five years and nothing said how far it was: the construction ship's order carries progress, the list showed none.
Order node copied from campaign 9, 2332.06.14."""
from stellaris_mcp import actions_expansion as E
from stellaris_mcp.gamestate import Snapshot

NODE = {'type': 'habitat_central_complex', 'coordinate': {'x': '-31.7', 'y': '84.2', 'origin': '121'}, 'planet': '1784',
        'resources': {'influence': '200', 'alloys': '1500'}, 'progress': '779', 'in_progress': 'yes', 'can_reach': 'yes', 'order_id': '70'}


class Snap(Snapshot):
    date = '2332.06.14'

    def __init__(self):
        pass

    def player_country_id(self):
        return '0'

    def _system_name(self, _sid):
        return 'Ysum'

    def fleets_of(self, _cid):
        return [{'fleet_id': 1574, 'name': 'UNS Mekong', 'class': 'shipclass_constructor'},
                {'fleet_id': 2, 'name': 'UNS Idle', 'class': 'shipclass_constructor'}]

    def _section(self, name):
        waiting = {**NODE, 'progress': '0', 'in_progress': 'no', 'planet': '1785', 'order_id': '71'}
        return {'planets': {'planet': {'1784': {'name': {'key': 'Ysum II'}, 'coordinate': {'origin': '121'}}}},
                'fleet': {'1574': {'current_order': {'build_megastructure_fleet_order': NODE},
                                   'order': {'build_megastructure_fleet_order': waiting}}, '2': {}}}.get(name, {})


def test_the_order_row_says_what_is_built_and_how_far(monkeypatch):
    row = Snap()._order_row('build_megastructure_fleet_order', NODE)
    assert row['type'] == 'habitat_central_complex' and row['building'] is True and row['progress'] == 779
    assert row['planet_id'] == 1784


def test_list_megastructures_shows_builds_under_way(monkeypatch):
    monkeypatch.setattr(E, '_mega_defs', lambda: {'habitat_central_complex': {'build_days': 1800.0}})
    a, b = E._megastructure_builds(Snap())
    assert (a['fleet_id'], a['fleet'], a['type'], a['planet_id'], a['system']) == (1574, 'UNS Mekong', 'habitat_central_complex', 1784, 'Ysum')
    assert a['state'] == 'building' and a['progress_days'] == 779 and a['base_build_days'] == 1800
    assert b['state'] == 'queued' and b['planet_id'] == 1785 and b['progress_days'] == 0

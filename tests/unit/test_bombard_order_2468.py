"""Minister 2468.01: fleet 727 sat in orbit of Nugaan II under aggressive_stance_fleet_order and list_invasion_targets
called it bombarding. Only an orbit_planet_order on the planet (or a set bombard_target) counts as bombarding."""
from stellaris_mcp import actions_alerts, actions_combat, actions_fleets


def test_bombard_order_planets_reads_nested_orbit_order_and_bombard_target():
    f = actions_alerts.bombard_order_planets
    assert f({'orbit_planet_order': {'orbitable': {'planet': 960}, 'star': {'planet': 957}}}) == {'960'}
    assert f({'follow_order': {'sub_order': {'orbit_planet_order': {'orbitable': {'planet': 6149}}}}}) == {'6149'}
    assert f({'aggressive_stance_fleet_order': {'bombard_target': 4294967295}}) == set()
    assert f({'x': {'bombard_target': 12}}) == {'12'}
    assert f({'aggressive_stance_fleet_order': {}}) == set()
    assert f(None) == set()


class _Snap:
    date = '2468.01.01'

    def __init__(self, order):
        self.order = order

    def player_country_id(self):
        return 0

    def country(self, cid):
        return cid, {'fleets_manager': {'owned_fleets': [{'fleet': 727}]}}

    def _system_name(self, sid):
        return 'Nugaan'

    def _section(self, name):
        if name == 'fleet':
            return {'727': {'ship_class': 'shipclass_military', 'current_order': self.order,
                            'movement_manager': {'orbit': {'orbitable': {'planet': 6149}}}}}
        if name == 'planets':
            return {'planet': {'6149': {'owner': '12', 'colony': '5', 'name': 'Nugaan II', 'coordinate': {'origin': '40'}}}}
        if name == 'army':
            return {'1': {'colony': '5', 'owner': '12', 'health': 300}}
        return {}


def _rows(monkeypatch, tmp_path, order):
    monkeypatch.setattr(actions_alerts, 'DEFENDERS', tmp_path / 'defenders.json')
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {'12'})
    monkeypatch.setattr(actions_combat, '_vision', lambda s: {'40'})
    monkeypatch.setattr('stellaris_mcp.localisation.render', lambda n: n)
    return actions_alerts.invasion_targets(_Snap(order))


def test_fleet_in_orbit_under_stance_order_is_not_bombarding(monkeypatch, tmp_path):
    rows = _rows(monkeypatch, tmp_path, {'aggressive_stance_fleet_order': {'bombard_target': 4294967295}})
    assert rows[0]['bombarded_by'] == [] and rows[0]['in_orbit_not_bombarding'] == [727]
    monkeypatch.setattr(actions_alerts, 'invasion_targets', lambda s: rows)
    text = actions_alerts.invasion_text(None)
    assert 'NOT bombarding: fleet(s) 727' in text and 'planet_id: 6149' in text


def test_fleet_with_orbit_planet_order_is_bombarding(monkeypatch, tmp_path):
    rows = _rows(monkeypatch, tmp_path, {'orbit_planet_order': {'orbitable': {'planet': 6149}}})
    assert rows[0]['bombarded_by'] == [727] and rows[0]['in_orbit_not_bombarding'] == []

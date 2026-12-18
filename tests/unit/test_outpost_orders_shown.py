"""Outpost target rows say when an outpost there is already under way or queued (minister: the lists offered systems a
constructor was already building in, without a word about it)."""
from stellaris_mcp import actions_alerts as A


def outpost(star, oid, **kw):
    return {'build_orbital_station_order': {'deposit_holder': {'type': '0', 'id': star}, 'order_id': oid,
                                            'class': 'shipclass_starbase', **kw}}


FLEETS = {'2': {'ship_class': 'shipclass_constructor', 'name': {'key': 'Nile'},
                'current_order': outpost('500', '1', progress='28', cost='0', can_reach='yes', resources={'influence': '75'}),
                'order': [outpost('600', '2'), {'build_orbital_station_order': {
                    'deposit_holder': {'type': '0', 'id': '700'}, 'order_id': '3', 'class': 'shipclass_mining_station'}}]}}


class Snap:
    def player_country_id(self):
        return 0

    def country(self, _cid):
        return '0', {'fleets_manager': {'owned_fleets': [{'fleet': '2'}]}}

    def _section(self, name):
        return {'fleet': FLEETS, 'planets': {'planet': {p: {'coordinate': {'origin': p[0]}} for p in ('500', '600', '700')}}}.get(name, {})


def test_outpost_orders_by_system():
    got = A.outpost_orders_by_system(Snap())
    assert set(got) == {'5', '6'}                            # a mining station is not an outpost
    assert got['5'] == {'fleet_id': '2', 'fleet': 'Nile', 'state': 'under way', 'order_id': '1', 'building': True,
                        'progress': 28.0, 'paid': {'influence': 75.0}, 'can_reach': True}
    assert got['6'] == {'fleet_id': '2', 'fleet': 'Nile', 'state': 'queued', 'order_id': '2', 'building': False}


def test_both_target_lists_use_it():
    import inspect

    from stellaris_mcp import actions_expansion, gamestate
    for f in (gamestate.Snapshot.outpost_targets, actions_expansion._rank_outpost_targets):
        assert "['outpost_ordered']" in inspect.getsource(f)

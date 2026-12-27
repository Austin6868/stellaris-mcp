"""Minister 2458.03: find_route said Avar's owner was UNE (we occupy its starbase) while list_invasion_targets said CoM
(the true owner). Both now show the true owner as owner and the occupier apart (controller / system_controller)."""
from stellaris_mcp import actions_fleets, actions_war


class _Snap:
    def _system_name(self, x):
        return {'2': 'Avar', '310': 'Navi'}.get(str(x), f'Sys{x}')

    def countries(self):
        return {'0': {'name': 'UNE'}, '12': {'name': 'CoM'}}

    def _section(self, name):
        return {}


class _Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, *_a, **_k):
        return self.s


def test_find_route_shows_true_owner_and_controller_apart(monkeypatch):
    monkeypatch.setattr(actions_war, '_route', lambda s, a, b: (['2', '310'], {}, {'2': '0', '310': '12'}))
    monkeypatch.setattr(actions_war, '_system_owners', lambda s: {'2': '12', '310': '12'})
    monkeypatch.setattr(actions_war, '_hostile_presence', lambda s, systems: [])
    monkeypatch.setattr(actions_war, '_hostile_owner_ids', lambda s: set())
    monkeypatch.setattr(actions_fleets, '_at_war_with', lambda s: {'12'})
    monkeypatch.setattr('stellaris_mcp.localisation.render', lambda n: n)
    r = actions_war._find_route(_Ctx(_Snap()), from_system=2, to_system=310)
    assert r['path'][0] == {'system_id': 2, 'system': 'Avar', 'owner': 'CoM', 'controller': 'UNE'}
    assert r['path'][1] == {'system_id': 310, 'system': 'Navi', 'owner': 'CoM'}  # no controller when it is the owner
    assert 'CoM' in r['destination']


class _InvSnap(_Snap):
    def player_country_id(self):
        return 0

    def country(self, cid):
        return cid, {'relations_manager': {'relation': [{'country': '12', 'wars': ['1']}]}}

    def fleets_of(self, me):
        return []

    def _section(self, name):
        if name == 'planets':
            return {'planet': {'63': {'owner': '12', 'controller': '12', 'colony': '5', 'name': 'P63',
                                      'coordinate': {'origin': '2'}},
                               '64': {'owner': '12', 'controller': '12', 'colony': '6', 'name': 'P64',
                                      'coordinate': {'origin': '310'}}}}
        return {}


class _InvCtx(_Ctx):
    def pipe(self):
        return None


def test_list_invasion_targets_names_the_occupier_of_the_system(monkeypatch):
    monkeypatch.setattr(actions_war, '_visible_systems', lambda s, n=1: {'2', '310'})
    monkeypatch.setattr(actions_war, '_system_owners', lambda s: {'2': '12', '310': '12'})
    monkeypatch.setattr(actions_war, '_system_controllers', lambda s: {'2': '0', '310': '12'})
    monkeypatch.setattr(actions_war, 'third_party_armies', lambda s, pid: [])
    monkeypatch.setattr(actions_war, 'third_party_controller', lambda s, pid: None)
    monkeypatch.setattr('stellaris_mcp.localisation.render', lambda n: n)
    rows = {r['planet_id']: r for r in actions_war._list_invasion_targets(_InvCtx(_InvSnap()))['targets']}
    assert rows[63]['system_owner'] == 'CoM' and rows[63]['system_controller'] == 'UNE'
    assert rows[64]['system_owner'] == 'CoM' and 'system_controller' not in rows[64]

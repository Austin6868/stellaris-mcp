"""Before communications are established (first contact still in progress) the game shows an empire only under its
pre-communications name; the tools must not know more than that (minister, campaign 9, 2224: a first-contact popup and
list_first_contacts named "Nharr Star Cooperative" while the game still called them "Werewolves")."""
import pytest

from stellaris_mcp import gamestate
from stellaris_mcp.gamestate import Snapshot
from stellaris_mcp.localisation import render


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


def _rel(cid, **kw):
    return {'owner': '0', 'country': str(cid), 'contact': 'yes', **kw}


def _snap(fog=True):
    """Relations as in the save of 2224.01.01: a default empire whose first contact is in progress (contact, no
    communications, pre_communications_name), a primitive (same fields - no first contact exists for it), a met empire."""
    s = Snapshot.__new__(Snapshot)
    s.fog = fog
    s.gs = _GS({'date': '2224.01.01', 'player': [{'name': 'x', 'country': '0'}], 'country': {
        '0': {'type': 'default', 'name': {'key': 'United Nations of Earth'}, 'military_power': '1000',
              'relations_manager': {'relation': [
                  _rel(3, communications='yes'),
                  _rel(9, pre_communications_name={'key': 'Werewolves'}),
                  _rel(12, pre_communications_name={'key': 'Haunters'}),
                  {'owner': '0', 'country': '20'}]}},
        '3': {'type': 'default', 'name': {'key': 'League Tendor'}, 'adjective': {'key': 'Tendor'}, 'military_power': '900'},
        '9': {'type': 'default', 'name': {'key': 'Nharr Star Cooperative'}, 'adjective': {'key': 'Nharr'},
              'military_power': '5000'},
        '12': {'type': 'primitive', 'name': {'key': 'Ijax Civilization'}},
        '20': {'type': 'default', 'name': {'key': 'Never Seen'}}}})
    return s


def test_an_empire_without_communications_is_not_known_and_has_only_its_alias():
    s = _snap()
    assert s.known_country_ids() == {'0', '3', '12'}
    assert s.pre_communications_ids() == {'9'}
    assert render(s.countries()['9']['name']) == 'Werewolves'
    assert render(s.countries()['9']['adjective']) == 'Werewolves'
    assert render(s._section('country')['9']['name']) == 'Werewolves'      # readers that skip countries()
    assert render(s.countries()['3']['name']) == 'League Tendor'
    assert render(s.countries()['12']['name']) == 'Ijax Civilization'      # primitives: no first contact, unchanged
    with pytest.raises(gamestate.FogError):
        s._require_known('9')


def test_country_list_and_diplomacy_show_the_alias_without_strength():
    s = _snap()
    rows = {r['country_id']: r for r in s.list_countries()}
    assert set(rows) == {'0', '3', '9'}
    assert rows['9'] == {'country_id': '9', 'name': 'Werewolves', 'type': 'default', 'is_player': False,
                         'communications': False, 'note': 'first contact in progress: only this name is known'}
    rel = {r['country_id']: r for r in s.diplomacy()['relations']}
    assert rel['9']['name'] == 'Werewolves' and rel['9']['communications'] is False
    assert rel['9']['military_power_vs_us'] is None and 'their_view_of_us' not in rel['9']
    assert rel['3']['military_power_vs_us'] is not None


def test_without_fog_the_real_name_stays():
    s = _snap(fog=False)
    assert render(s.countries()['9']['name']) == 'Nharr Star Cooperative'

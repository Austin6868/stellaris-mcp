"""Minister campaign 10, 2235.01: San Lucas 401 (Procyon, our system) fell to the abandoned-terraforming mutants (events
colony.105 / colony.113); the mutant faction country was gone and the planet kept colony 69 with no owner, no controller and
no pops. land_armies got the game's "Planet must be colonized before armies can land", colonize said "already colonized",
get_planet was fog-denied. Now get_planet shows such a planet in a system we own, and land_armies / colonize refuse it with
what the planet is, dry run too. Pre-sapient planets (which also keep an ownerless colony) are left alone."""
import pytest

from stellaris_mcp import actions_expansion, actions_war
from stellaris_mcp.gamestate import FogError, Snapshot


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


def _snap(owned=('153',), owner=None, flags=None, system='153'):
    pl = {'name': {'key': 'San Lucas'}, 'colony': '69', 'planet_class': 'pc_desert', 'planet_size': '22',
          'original_owner': '0', 'coordinate': {'origin': system},
          'flags': flags if flags is not None else {'abandoned_terraforming_planet': '1', 'terraforming_mutants_won': '1'}}
    if owner:
        pl['owner'] = owner
    s = Snapshot.__new__(Snapshot)
    s.fog = True
    s.gs = _GS({'date': '2235.07.26', 'player': [{'name': 'x', 'country': '0'}],
                'galactic_object': {'153': {'name': {'key': 'Procyon'}}, '9': {'name': {'key': 'Far'}}},
                'country': {'0': {'type': 'default', 'name': {'key': 'UNE'}}},
                'planets': {'planet': {'401': pl}},
                'colony': {'69': {'purge': 'purge_displacement', 'housing_usage': '0', 'final_designation': 'col_mining'}},
                'pop_groups': {}})
    s.owned_system_ids = lambda: set(owned)
    s.fleets_of = lambda *a, **k: [{'fleet_id': 1705, 'class': 'shipclass_transport'}]
    return s


class _Ctx:
    def __init__(self, s):
        self.s = s

    def snapshot(self, _age=None):
        return self.s

    def pipe(self):
        raise AssertionError('refused before any command reaches the game')


def test_get_planet_shows_an_ownerless_colony_in_our_system():
    r = _snap().planet_detail('401')
    assert r['ownerless_colony'] is True and r['owner'] is None and r['controller'] is None
    assert r['colony_id'] == '69' and r['pop_groups'] == 0 and r['purge'] == 'purge_displacement'
    assert r['original_owner_is_us'] is True
    assert 'terraforming_mutants_won' in r['planet_flags'] and 'colony.114' in r['text']
    assert 'Planet must be colonized before armies can land' in r['text']


def test_outside_our_systems_and_pre_sapients_stay_fogged():
    with pytest.raises(FogError):
        _snap(owned=()).planet_detail('401')
    with pytest.raises(FogError):
        _snap(flags={'pre_sapient_planet': '1'}).planet_detail('401')
    assert _snap(owner='5').ownerless_colony('401') is None


@pytest.mark.parametrize('dry', [True, False])
def test_land_armies_refuses_an_ownerless_colony_before_sending(dry):
    r = actions_war._land_armies(_Ctx(_snap()), 1705, 401, dry_run=dry)
    assert r['ok'] is False and r['refused_by_tool'] is True and r['dry_run'] is dry
    assert r['ownerless_colony']['planet_id'] == '401' and 'no owner' in r['output']


@pytest.mark.parametrize('dry', [True, False])
def test_colonize_refuses_an_ownerless_colony_before_sending(dry):
    r = actions_expansion._colonize(_Ctx(_snap()), 401, dry_run=dry)
    assert r['ok'] is False and r['refused_by_tool'] is True and r['dry_run'] is dry
    assert 'already' not in r['output'] and 'keeps colony 69' in r['output']

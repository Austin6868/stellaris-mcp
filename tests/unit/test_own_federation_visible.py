"""query_gamestate federation.<id> was refused as 'not our object' for our own federation (minister 2284.01)."""
import pytest

from stellaris_mcp.gamestate import FogError, Snapshot

FEDS = {'0': {'members': ['0', '7'], 'federation_progression': {'cohesion': '-35.45'}},
        '1': {'members': ['8', '9']}, '2': {'members': ['8', '9'], 'associates': ['0']}, '3': 'none'}


class Snap(Snapshot):
    def __init__(self):
        pass

    def player_country_id(self):
        return '0'

    def owned_system_ids(self):
        return set()

    def _section(self, name):
        return FEDS if name == 'federation' else {}


def test_our_own_federation_can_be_read():
    Snap()._check_query_fog(['federation', '0', 'federation_progression', 'cohesion'])


@pytest.mark.parametrize('fid', ['1', '2', '3', '99'])
def test_other_federations_stay_hidden(fid):
    with pytest.raises(FogError, match='not a federation we are a member of'):
        Snap()._check_query_fog(['federation', fid])


def test_the_whole_section_stays_refused():
    with pytest.raises(FogError):
        Snap()._check_query_fog(['federation'])

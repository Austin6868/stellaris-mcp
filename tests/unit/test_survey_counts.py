"""rank_outpost_targets said `unsurveyed_planets: 0` for Uzun (system 167) while the game refused the outpost ("The Uzun system is
not fully surveyed"). Live data (campaign 12, 2229.11): all 17 bodies of Uzun have `surveyed_by` = another empire (the save holds
only the FIRST surveyor), the game's survey dry-run for the system says "would accept a survey" (some body is still unsurveyed
for us) and our science ship holds queued survey orders there. Systems the game calls fully surveyed for us had `surveyed_by` = us
on every body (33 systems checked), systems with other-empire surveyors were never reported fully surveyed."""
from stellaris_mcp import actions_expansion
from stellaris_mcp.gamestate import Snapshot

ME = '0'


class _Snap:
    def __init__(self, planets):
        self._p = planets

    def _section(self, name):
        return {'planet': self._p} if name == 'planets' else None

    def player_country_id(self):
        return ME

    planet_surveyed_hint = Snapshot.planet_surveyed_hint
    planet_first_surveyed_by_other = Snapshot.planet_first_surveyed_by_other


def _bodies(*surveyors):
    return {str(i): ({'surveyed_by': v} if v is not None else {}) for i, v in enumerate(surveyors)}


def test_uzun_every_body_first_surveyed_by_another_empire_but_game_wants_a_survey():
    s = _Snap(_bodies(*['16777221'] * 17))
    c = actions_expansion._survey_counts(s, list(s._p), game_surveyed=False)
    assert c['unsurveyed_planets'] == 1 and c['unsurveyed_is_minimum'] is True      # not 0
    assert c['first_surveyed_by_other_empire'] == 17


def test_game_says_surveyed_overrides_everything():
    s = _Snap(_bodies('16777221', None, ME))
    c = actions_expansion._survey_counts(s, list(s._p), game_surveyed=True)
    assert c == {'unsurveyed_planets': 0, 'first_surveyed_by_other_empire': 0, 'unsurveyed_is_minimum': False}


def test_bodies_with_no_surveyor_are_counted_exactly():
    s = _Snap(_bodies(ME, None, None, '16777221'))
    c = actions_expansion._survey_counts(s, list(s._p), game_surveyed=False)
    assert c['unsurveyed_planets'] == 2 and c['unsurveyed_is_minimum'] is False and c['first_surveyed_by_other_empire'] == 1


def test_game_status_unknown_other_empire_bodies_are_flagged_not_counted():
    s = _Snap(_bodies('16777221', '16777221'))
    c = actions_expansion._survey_counts(s, list(s._p), game_surveyed=None)
    assert c['unsurveyed_planets'] == 0 and c['first_surveyed_by_other_empire'] == 2 and c['unsurveyed_is_minimum'] is False


def test_our_own_planet_counts_as_ours():
    s = _Snap({'1': {'surveyed_by': '16777221', 'owner': ME}})
    assert not s.planet_first_surveyed_by_other(s._p['1'])

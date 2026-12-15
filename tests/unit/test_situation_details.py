"""list_situations says where a situation is and what each approach costs / does (minister 2216.09: situation 16777217
"The Mysterious Labyrinth" listed four approaches with `modifier: null, detail: null` and no planet; the cost sits in the
approach's `resources` block, the monthly change in the situation's `monthly_progress`, the planet in the save's
`target`)."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_government as G  # noqa: E402
from stellaris_mcp import config, localisation  # noqa: E402

SITUATIONS = '''
situation_test_labyrinth = {
	monthly_progress = {
		base = 0
		modifier = {
			desc = string_current_approach
			current_situation_approach = approach_investigate # the comment = { must not parse
			add = 2.5
		}
		modifier = {
			desc = string_current_approach
			OR = {
				current_situation_approach = approach_observe
				current_situation_approach = approach_cordon_off
			}
			subtract = 2.5
		}
		modifier = {
			desc = something_else
			owner = { has_technology = tech_x }
			current_situation_approach = approach_investigate
			add = 1
		}
	}
	approach = {
		name = approach_investigate
		on_select = { custom_tooltip = approach_outcome_tooltip hidden_effect = { set_situation_flag = secret } }
		resources = {
			category = situations
			upkeep = { energy = 5 }
			upkeep = { trigger = { has_situation_flag = harder_to_study } unity = 10 }
			upkeep = { trigger = { has_situation_flag = cute_kittens } alloys = 3 }
			upkeep = { trigger = { owner = { is_gestalt = yes } } food = 2 }
		}
	}
	approach = {
		name = approach_observe
		on_select = { custom_tooltip = approach_outcome_tooltip }
		potential = { NOT = { has_situation_flag = observe_not_an_option } }
	}
	# approach = { name = approach_commented_out }
	approach = {
		name = approach_cordon_off
		potential = { has_situation_flag = observe_not_an_option }
	}
	on_fail = {
		custom_tooltip = situation_unknown_outcome_approach
		hidden_effect = { situation_event = { id = situation.20 } }
	}
	stages = {
		stage_1 = { end = 50 custom_tooltip = stage_unknown_effects on_first_enter = { situation_event = { id = secret.1 } } }
		stage_2 = { end = 100 custom_tooltip = stage_unknown_effects }
	}
}
'''
LOC = '''l_english:
 situation_test_labyrinth:0 "The Mysterious Labyrinth"
 approach_investigate:2 "Explore its Interior"
 approach_observe:0 "Observe"
 approach_cordon_off:0 "Cordon it off"
 approach_outcome_tooltip:0 "This Approach will advance the Situation towards a certain outcome."
 situation_unknown_outcome_approach:0 "We are unsure what the outcome will be."
 stage_unknown_effects:0 "We are not sure what will happen during this Stage."
'''
SAVE = {'7': {'country': '0', 'type': 'situation_test_labyrinth', 'progress': '87.5', 'last_month_progress': '2.5',
              'approach': 'approach_investigate', 'stage': '1', 'target': {'type': 'planet', 'id': '409'},
              'flags': {'harder_to_study': '62952000', 'labyrinth_timer': {'flag_date': '1', 'flag_days': '179'}}},
        '8': {'country': '5', 'type': 'situation_test_labyrinth', 'progress': '10', 'approach': 'approach_observe', 'stage': '0',
              'target': {'type': 'planet', 'id': '500'}}}
PLANETS = {'409': {'name': {'key': 'New Jerusalem'}, 'owner': '0', 'coordinate': {'origin': '355'}},
           '500': {'name': {'key': 'Elsewhere'}, 'owner': '5', 'coordinate': {'origin': '9'}}}


class Snap:
    date = '2216.12.02'

    def player_country_id(self):
        return 0

    def _system_name(self, sid):
        return {'355': 'Sirius'}.get(str(sid))

    def _section(self, name):
        return {'situations': {'situations': SAVE}, 'planets': {'planet': PLANETS}}.get(name, {})


class Pipe:
    asked = []

    def request(self, op, **kw):
        Pipe.asked.append(kw.get('approach'))
        return {'game_ok': True, 'output': 'ok'}  # the game's validator accepts an approach the window does not offer


class Ctx:
    def snapshot(self, max_age=0):
        return Snap()

    def pipe(self):
        return Pipe()


@pytest.fixture
def game(tmp_path, monkeypatch):
    (tmp_path / 'common' / 'situations').mkdir(parents=True)
    (tmp_path / 'common' / 'situations' / 'test.txt').write_text(SITUATIONS, encoding='utf-8')
    (tmp_path / 'localisation' / 'english').mkdir(parents=True)
    (tmp_path / 'localisation' / 'english' / 'test_l_english.yml').write_text(LOC, encoding='utf-8-sig')
    monkeypatch.setattr(config, 'GAME_DIR', tmp_path)
    monkeypatch.setattr(localisation, 'table', lambda language='english': {
        k.strip(): v for k, v in (ln.split(':', 1) for ln in LOC.splitlines()[1:])
        for v in [v.split('"')[1]]})
    G._SITUATION_DEFS.clear()
    Pipe.asked = []
    yield
    G._SITUATION_DEFS.clear()


def _one(game_=None):
    r = G._list_situations(Ctx())
    assert [s['situation_id'] for s in r['situations']] == [7], 'only the player\'s own situations'
    return r['situations'][0]


def test_situation_names_its_target_planet(game):
    assert _one()['target'] == {'type': 'planet', 'planet_id': 409, 'name': 'New Jerusalem', 'system_id': 355,
                                'system': 'Sirius', 'owner': 'ours'}


def test_comments_in_the_definition_are_not_data(game):
    names = [a['approach'] for a in _one()['approaches']]
    assert names == ['approach_investigate', 'approach_observe', 'approach_cordon_off']


def test_approach_shows_the_upkeep_that_applies_now(game):
    a = _one()['approaches'][0]
    # energy always, unity behind a flag the situation has; alloys behind a flag it has not: left out like in the window;
    # food behind a trigger this tool cannot read: named apart, not added
    assert a['upkeep'] == {'energy': 5.0, 'unity': 10.0}
    assert a['upkeep_unknown'] == [{'amounts': {'food': 2.0}, 'when': 'owner = { is_gestalt = yes }'}]
    assert 'alloys' not in str(a)
    b = _one()['approaches'][1]
    assert b['upkeep'] == {} and 'upkeep_unknown' not in b


def test_approach_shows_its_monthly_progress_and_tooltip(game):
    aps = {a['approach']: a for a in _one()['approaches']}
    assert aps['approach_investigate']['monthly_progress'] == 2.5
    assert aps['approach_investigate']['monthly_progress_other'] == 1  # one more modifier names it behind another condition
    assert aps['approach_observe']['monthly_progress'] == -2.5
    assert aps['approach_cordon_off']['monthly_progress'] == -2.5
    assert aps['approach_investigate']['tooltip'] == ['This Approach will advance the Situation towards a certain outcome.']
    assert 'secret' not in str(_one()), 'hidden effects stay hidden'


def test_approach_the_window_does_not_offer_is_marked_and_refused(game):
    aps = {a['approach']: a for a in _one()['approaches']}
    assert aps['approach_observe']['offered'] is True and aps['approach_observe']['available'] is True
    assert aps['approach_cordon_off']['offered'] is False and aps['approach_cordon_off']['available'] is False
    assert 'approach_cordon_off' not in Pipe.asked, 'no dry run for an approach the window hides'
    with pytest.raises(ValueError, match='not offered'):
        G._set_situation_approach(Ctx(), 7, 'approach_cordon_off', dry_run=True)


def test_stage_and_outcome_tooltips(game):
    s = _one()
    assert s['stage_tooltip'] == 'We are not sure what will happen during this Stage.'
    assert s['stage_ends_at'] == 100.0
    assert s['on_fail_tooltip'] == ['We are unsure what the outcome will be.']

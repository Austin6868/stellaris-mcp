"""A refused set_research says why when the snapshot can tell (minister, 2237.09: it wanted another society tech while one
was in progress, got the game's bare "cannot be researched now" and did not find switch_research)."""
import re
from pathlib import Path

from stellaris_mcp import actions_reports

SERVER = Path(__file__).resolve().parents[2] / 'mcp_server' / 'stellaris_mcp' / 'server.py'


def _research(current_society):
    return {'options': {'society': [{'key': 'tech_galactic_ambitions'}, {'key': 'tech_space_whale_weapon_1'}],
                        'physics': [{'key': 'tech_lasers_2'}]},
            'current': {'society': current_society, 'physics': []}}


def test_busy_area_names_the_current_tech_and_switch_research():
    hint = actions_reports.research_refusal_hint(_research([{'key': 'tech_space_whale_weapon_1'}]), 'tech_galactic_ambitions')
    assert 'switch_research' in hint and 'tech_space_whale_weapon_1' in hint and 'society' in hint
    assert 'tech_galactic_ambitions' in hint


def test_idle_area_gives_no_hint():
    # the area is free and the tech is listed: the refusal has another cause, do not invent one
    assert actions_reports.research_refusal_hint(_research([]), 'tech_galactic_ambitions') is None
    assert actions_reports.research_refusal_hint(_research(None), 'tech_lasers_2') is None


def test_already_researching_and_not_an_option():
    r = _research([{'key': 'tech_galactic_ambitions'}])
    assert 'already' in actions_reports.research_refusal_hint(r, 'tech_galactic_ambitions')
    hint = actions_reports.research_refusal_hint(r, 'tech_does_not_exist')
    assert 'not among' in hint and 'switch_research' not in hint


def test_missing_blocks_do_not_raise():
    assert actions_reports.research_refusal_hint({}, 'tech_x') is not None  # nothing listed: not an option
    assert actions_reports.research_refusal_hint({'options': {'society': [{'key': 'tech_x'}]}}, 'tech_x') is None


def test_server_set_research_adds_the_hint_only_on_refusal_and_never_masks_it():
    src = SERVER.read_text(encoding='utf-8')
    body = re.search(r'\ndef set_research\(.*?(?=\n\n\n)', src, re.S).group(0)
    assert 'research_refusal_hint' in body
    assert "globals()['actions_registry']" in body, 'reach the helper through the reloadable facade'
    assert "not out['accepted']" in body and 'except Exception' in body

"""A full zone has no new-slot build options, so list_build_options showed nothing for it while `build` with
replace_building_id was accepted (2026-12-18: Earth's government zone, 6 of 6 buildings, foundry replacing a luxury
residence). The listing now says which zones offer nothing new and lists the replacements for one building."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import actions_planets as ap  # noqa: E402
from stellaris_mcp import actions_registry  # noqa: E402

ACCEPT = 'game accepts this building order; cost: minerals 360.00 (have 6872.14)'
POOR = 'not enough resources: minerals 540.00 (have 100.00)'
REFUSE = "building not available in this district (the game's build list would not offer it)"
FLAGS = {'building_capital': {'can_demolish': False, 'capital': True},
         'building_luxury_residence': {'can_demolish': True, 'capital': False}}
BUILDINGS = [{'building_id': 0, 'type': 'building_capital', 'position': 0, 'zone_id': 171, 'zone_type': 'zone_default'},
             {'building_id': 33554697, 'type': 'building_luxury_residence', 'position': 4, 'zone_id': 171, 'zone_type': 'zone_default'},
             {'building_id': 16777370, 'type': 'building_research_lab_1', 'position': 0, 'zone_id': 172, 'zone_type': 'zone_research_unity'}]


class FakePipe:
    def __init__(self, answers):
        self.answers, self.calls = answers, []

    def build_building(self, planet_id, zone_id, building_type, dry_run=False, slot=-1):
        self.calls.append((planet_id, zone_id, building_type, dry_run, slot))
        return {'ok': True, 'output': self.answers.get(building_type, REFUSE)}


def test_replace_target_finds_zone_and_position():
    hit = ap._replace_target(BUILDINGS, FLAGS, 3, 33554697, None)
    assert (hit['zone_id'], hit['position']) == (171, 4)


def test_replace_target_refuses_capital_missing_and_wrong_zone():
    with pytest.raises(ValueError, match='can_demolish'):
        ap._replace_target(BUILDINGS, FLAGS, 3, 0, None)
    with pytest.raises(ValueError, match='list_planet_buildings'):
        ap._replace_target(BUILDINGS, FLAGS, 3, 999, None)
    with pytest.raises(ValueError, match='171'):
        ap._replace_target(BUILDINGS, FLAGS, 3, 33554697, 172)


def test_replacement_rows_are_dry_runs_on_the_buildings_own_slot():
    pipe = FakePipe({'building_foundry_1': ACCEPT, 'building_factory_1': POOR})
    hit = BUILDINGS[1]
    rows = ap._replacement_rows(pipe, 3, hit, ['building_foundry_1', 'building_factory_1', 'building_mine'], ('ok', 'unaffordable'))
    assert [(r['building'], r['status']) for r in rows] == [('building_foundry_1', 'ok'), ('building_factory_1', 'unaffordable')]
    assert all(c[:2] == (3, 171) and c[3] is True and c[4] == 4 for c in pipe.calls), pipe.calls
    assert len(pipe.calls) == 3
    only_ok = ap._replacement_rows(FakePipe({'building_factory_1': POOR}), 3, hit, ['building_factory_1'], ('ok',))
    assert only_ok == []


def test_replacement_rows_skip_the_type_already_standing():
    pipe = FakePipe({'building_luxury_residence': ACCEPT})
    assert ap._replacement_rows(pipe, 3, BUILDINGS[1], ['building_luxury_residence'], ('ok',)) == []
    assert pipe.calls == []


def test_zone_summary_flags_a_zone_with_buildings_and_no_new_option():
    zones = [(171, 'zone_default'), (172, 'zone_research_unity'), (173, 'zone_industrial')]
    new_rows = [{'zone_id': 172, 'building': 'building_research_lab_1'}, {'zone_id': 172, 'building': 'building_biolab_1'}]
    out = {z['zone_id']: z for z in ap._zone_summary(zones, BUILDINGS, new_rows, FLAGS)}
    assert out[171]['buildings_n'] == 2 and out[171]['new_options_n'] == 0
    assert 'replace_building_id' in out[171]['hint']
    assert out[171]['replaceable_building_ids'] == [33554697]  # the capital is not offered
    assert out[172]['new_options_n'] == 2 and 'hint' not in out[172]
    assert out[173]['buildings_n'] == 0 and 'hint' not in out[173]  # empty and nothing offered: not a full zone


def test_action_documents_the_replace_parameter():
    assert 'replace_building_id' in actions_registry.REGISTRY['list_build_options'].params

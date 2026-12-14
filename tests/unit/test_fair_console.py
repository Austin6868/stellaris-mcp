"""Fair-play console filter: which raw console lines the Python layer may send.

`trigger` can read through the fog of war, so it stays refused, except the leader-capacity probes on our own
country (2026-12-14: the cap is on the leaders screen but not in the save)."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import actions_leaders, console  # noqa: E402


def test_capacity_probes_pass_the_filter():
    mods = ['country_leader_cap_add', 'country_scientist_cap_add']
    zero = ' '.join(actions_leaders._cap_check(m, '>', 0) + ' ' + actions_leaders._cap_check(m, '<', 0) for m in mods)
    console.check_fair([actions_leaders._cap_trigger('NOR = { ' + zero + ' }'),
                        actions_leaders._cap_trigger(actions_leaders._cap_check(mods[0], '>', -99)),
                        actions_leaders._cap_trigger(actions_leaders._cap_check(mods[1], '>', 3))])


@pytest.mark.parametrize('line', [
    'trigger has_country_flag = x',
    'trigger check_modifier_value = { modifier = country_scientist_cap_add value > 0 }',   # no own-country guard
    'trigger AND = { is_scope_type = country is_ai = no check_modifier_value = { modifier = ship_fire_rate_mult value > 0 } }',
    'trigger AND = { is_scope_type = country is_ai = no NOR = { num_owned_leaders > 3 } }',
    'effect add_resource = { energy = 100 }',
    'effect if = { limit = { always = yes } log = "x" }',
])
def test_everything_else_stays_refused(line):
    with pytest.raises(console.FairPlayError):
        console.check_fair([line])


def test_only_cap_exempt_leaders_are_left_out():
    counts = actions_leaders._counts_towards_cap
    assert counts({'class': 'scientist', 'level': 1, 'traits': 'leader_trait_archaeologist'}, False)
    assert not counts({'class': 'envoy', 'level': 1}, False)
    assert not counts({'class': 'commander', 'level': 3, 'traits': ['leader_trait_eager']}, False)
    assert counts({'class': 'commander', 'level': 4, 'traits': ['leader_trait_eager']}, False)
    assert not counts({'class': 'commander', 'level': 5, 'tier': 'leader_tier_legendary'}, False)
    assert not counts({'class': 'official', 'level': 5, 'traits': ['leader_trait_ruler_hive_mind']}, True)
    assert not counts({'class': 'commander', 'level': 2, 'flags': {'hired_admiral_merc_leader': 62808}}, False)

"""Dangerous event options (emperor 2426: "别要外星人的药" - the machine fallen empire's inoculations wrecked stability)."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import events_db  # noqa: E402


def test_inoculation_option_is_dangerous():
    # shape of fallen_machine_empire.11 option a after parsing: the modifier sits inside if / else blocks
    opt = {'name': 'fallen_machine_empire.11.a',
           'if': {'limit': {'is_xenophobe': 'yes'}, 'add_modifier': {'modifier': 'machine_empire_inoculations_xenophobe', 'days': '-1'}},
           'else': {'add_modifier': {'modifier': 'machine_empire_inoculations', 'days': '-1'}}}
    assert len(events_db._option_dangers(opt)) == 2


def test_refuse_option_is_safe():
    opt = {'name': 'fallen_machine_empire.11.c', 'hidden_effect': {'add_opinion_modifier': {'modifier': 'opinion_refused_fallen_empire_request'}}}
    assert events_db._option_dangers(opt) == []

"""victory_blockers: why the game does not end at the victory year (game_rules can_win_timed_victory)."""
from types import SimpleNamespace

from stellaris_mcp import actions_reports as R


class _GS:
    def __init__(self, flags):
        self._flags = flags

    def section(self, key):
        return self._flags if key == 'flags' else None


def _snap(countries, flags=None):
    return SimpleNamespace(countries=lambda: countries, gs=_GS(flags if flags is not None else {}))


TYPES = {'extradimensional', 'swarm', 'ai_empire'}


def test_no_crisis_no_war_in_heaven_victory_possible():
    s = _snap({'0': {'type': 'default'}, '5': {'type': 'fallen_empire'}}, {'no_war_in_heaven': 1})
    out = R.victory_blockers(s, {'0', '5'}, TYPES)
    assert out['victory_possible'] is True
    assert out['victory_blocked_by'] == []


def test_contacted_crisis_named_uncontacted_only_counted():
    s = _snap({'0': {'type': 'default'}, '7': {'type': 'extradimensional', 'name': 'Unbidden'}, '9': {'type': 'swarm', 'name': 'Prethoryn'}})
    out = R.victory_blockers(s, {'0', '7'}, TYPES)
    assert out['victory_possible'] is False
    assert out['victory_blocked_by'] == ['crisis']
    assert [c['country_id'] for c in out['crisis_countries']] == [7]
    assert out['uncontacted_crisis_countries'] == 1
    assert 'Prethoryn' not in str(out)  # fog: an uncontacted crisis is not named


def test_war_in_heaven_flag_blocks():
    s = _snap({'0': {'type': 'default'}}, {'war_in_heaven_ongoing': 123})
    out = R.victory_blockers(s, {'0'}, TYPES)
    assert out['victory_blocked_by'] == ['war_in_heaven']
    assert out['war_in_heaven'] is True


def test_crisis_types_fallback_without_game_files():
    R._CRISIS_TYPES.clear()
    try:
        types = R._crisis_country_types()
        assert 'extradimensional' in types and 'awakened_marauders' not in types
    finally:
        R._CRISIS_TYPES.clear()

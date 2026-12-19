"""Minister 2256 (first contact greeting action.1): `answer_event` refused the friendly option because its `allow` asks the
contacted empire, not us: `event_target:contact_empire = { NOR = { has_opinion_modifier = { who = root modifier = X } ... } }`.
The opinion modifiers a met empire holds of us are on the diplomacy screen (get_diplomacy their_opinion_modifiers), so the
trigger is decided from them. An empire we have not met, or whose view of us was not read, stays undecided."""
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import events_db  # noqa: E402

BLOCK = {'custom_tooltip_fail': {'text': 'x', 'event_target:contact_empire': {'NOR': {
    'has_opinion_modifier': {'who': 'root', 'modifier': 'opinion_caught_hacking'},
    'AND': {'has_origin': 'origin_slavers', 'has_country_flag': 'special_intro_for@root'}}}}}


@pytest.fixture(autouse=True)
def no_scripted(monkeypatch):
    monkeypatch.setattr(events_db, '_scripted_triggers', dict)


class Snap:
    def __init__(self, modifier=None, relation=True, known=('0', '5'), pre=(), origin='origin_default'):
        rel = {'owner': '5', 'country': '0', 'relation_current': '10'}
        if modifier is not None:
            rel['modifier'] = modifier
        other = {'owner': '5', 'country': '9', 'modifier': {'modifier': 'opinion_caught_hacking', 'value': '-50'}}
        self.c = {'0': {'government': {'authority': 'auth_democratic', 'origin': 'origin_slavers'}, 'flags': {'ours': '1'}},
                  '5': {'government': {'authority': 'auth_imperial', 'origin': origin}, 'flags': {'theirs': '1'},
                        'relations_manager': {'relation': [other, rel] if relation else other}}}
        self.known, self.pre = set(known), set(pre)

    def player_country_id(self):
        return '0'

    def countries(self):
        return self.c

    def known_country_ids(self):
        return self.known

    def pre_communications_ids(self):
        return self.pre

    def _section(self, key):
        return {}

    def _section_any(self, key):
        return None


def facts(snap):
    scope = {'type': 'country', 'id': '0', 'saved_event_target': [
        {'type': 'country', 'id': '5', 'name': 'contact_empire'}, {'type': 'ship', 'id': '5', 'name': 'a_ship'}]}
    ours = events_db.our_facts(snap)
    return events_db.target_facts(ours, events_db.TextScope(snap, scope, ours, 'country_event', None))


def holds(block, snap, root_is_country=True):
    return events_db.trigger_holds(block, facts(snap), root_is_country, 'country_event' if root_is_country else 'ship_event')


def mod(name):
    return {'modifier': name, 'start_date': '2250.01.01', 'value': '-50', 'decay': 'yes'}


def test_no_grudge_means_enabled():
    assert holds(BLOCK, Snap()) is True                                      # no modifier at all; the one towards 9 is not ours
    assert holds(BLOCK, Snap(mod('opinion_friendly'))) is True               # one modifier = a dict
    assert holds(BLOCK, Snap([mod('a'), mod('b')])) is True                  # several = a list


def test_a_grudge_means_not_enabled():
    assert holds(BLOCK, Snap(mod('opinion_caught_hacking'))) is False
    assert holds(BLOCK, Snap([mod('a'), mod('opinion_caught_hacking')])) is False


def test_unmet_unread_or_unsaved_stays_undecided():
    assert holds(BLOCK, Snap(known=('0',))) is None
    assert holds(BLOCK, Snap(pre=('5',))) is None
    assert holds(BLOCK, Snap(relation=False)) is None
    assert holds({'event_target:nobody': {'always': 'yes'}}, Snap()) is None
    assert holds({'event_target:a_ship': {'has_origin': 'origin_default'}}, Snap()) is None
    assert events_db.trigger_holds(BLOCK, events_db.our_facts(Snap()), True, 'country_event') is None     # no popup scope


def test_a_flag_scoped_to_us_is_undecided():
    """special_intro_for@root was never seen in a save: its slavers branch stays open when the origin fits."""
    assert holds(BLOCK, Snap(origin='origin_slavers')) is None


def test_only_the_form_that_asks_about_us_is_decided():
    def ask(**kw):
        return {'event_target:contact_empire': {'has_opinion_modifier': {'modifier': 'm', **kw}}}
    s = Snap(mod('m'))
    assert holds(ask(who='root'), s) is True and holds(ask(who='ROOT'), s) is True
    assert holds(ask(), s) is None and holds(ask(who='from'), s) is None
    assert holds(ask(who='root', is_reverse='yes'), s) is None
    assert holds(ask(who='root'), s, root_is_country=False) is None          # root is a ship there, not our country
    assert holds({'has_opinion_modifier': {'who': 'root', 'modifier': 'm'}}, s) is None      # our own scope


def test_the_scope_does_not_leak():
    """Their facts inside the block, ours outside it; `owner = { }` means us only where the scope is not theirs."""
    s = Snap()
    assert holds({'event_target:contact_empire': {'has_country_flag': 'theirs'}, 'has_country_flag': 'ours'}, s) is True
    assert holds({'event_target:contact_empire': {'has_country_flag': 'ours'}}, s) is False
    assert holds({'event_target:contact_empire': {'OR': {'has_origin': 'origin_default'}}}, s) is True
    for k in ('owner', 'controller'):
        assert holds({'event_target:contact_empire': {k: {'has_country_flag': 'ours'}}}, s) is None

"""Minister 2701.02: the federation's war declaration law is unanimous and the vote failed; it asked for a tool to change the law
and for the date a war vote may be sent again. list_federation_laws / set_federation_law read the laws from the game files and
hide the laws whose potential fails (host_has_dlc = Federations without that DLC); declare_war gives resubmit_after_est."""
from types import SimpleNamespace

from stellaris_mcp import actions_registry  # noqa: F401  (imported first: its first import reloads the parts)
from stellaris_mcp import actions_federation as af
from stellaris_mcp import actions_war

CAT = 'law_category_war_declaration_vote'
DEFS = {'categories': {CAT: {'laws': ['declare_war_unanimous_vote', 'declare_war_majority_vote', 'declare_war_president_vote'],
                             'centralization': False, 'potential': None}},
        'laws': {'declare_war_unanimous_vote': {'potential': None},
                 'declare_war_majority_vote': {'potential': {'host_has_dlc': 'Federations'}, 'cooldown_modifier': 'war_law_cooldown',
                                               'cooldown_days': 3600.0},
                 'declare_war_president_vote': {'potential': {'host_has_dlc': 'Federations'}}}}
FED = {'0': {'name': {'key': 'Galactic Concord'}, 'members': ['0', '5'], 'leader': '0',
             'federation_progression': {'laws': {CAT: 'declare_war_unanimous_vote'}, 'federation_type': 'default_federation',
                                        'action_settings': {'action_declare_war': {'vote_type': 'unanimous_vote'}}},
             'proposed_law_votes_cooldowns': [{'token': '1', 'target': '7', 'start_date': '2700.11.01'}]}}


class _Pipe:
    def __init__(self):
        self.calls = []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return {'game_ok': True, 'output': 'rc=1 law vote started'}


def _ctx(monkeypatch, dlc=()):
    monkeypatch.setattr(af, '_FED_LAW_DEFS', DEFS)
    monkeypatch.setattr(af.actions_diplomacy, '_installed_dlc_folders', lambda: list(dlc))
    s = SimpleNamespace(country=lambda _c: ('0', {'federation': '0'}), _section=lambda k: FED if k == 'federation' else {},
                        _section_any=lambda k: None, countries=lambda: {'5': {'name': {'key': 'Bryll'}}})
    pipe = _Pipe()
    return SimpleNamespace(snapshot=lambda _a: s, pipe=lambda: pipe), pipe, s


def _fn(f):
    return getattr(f, '__wrapped__', f)


def test_laws_needing_a_missing_dlc_are_not_offered(monkeypatch):
    ctx, pipe, _ = _ctx(monkeypatch)
    r = _fn(af._list_federation_laws)(ctx)
    cat = r['categories'][0]
    assert cat['current'] == 'declare_war_unanimous_vote' and [o['law'] for o in cat['options']] == ['declare_war_unanimous_vote']
    assert {h['law'] for h in cat['not_offered']} == {'declare_war_majority_vote', 'declare_war_president_vote'}
    assert all('Federations DLC' in h['why'] for h in cat['not_offered'])
    assert pipe.calls == []  # nothing to dry-run
    ref = _fn(af._set_federation_law)(ctx, 'declare_war_majority_vote')
    assert ref['refused_by_tool'] and 'potential fails' in ref['output'] and pipe.calls == []


def test_with_the_dlc_the_laws_are_dry_run_and_proposed(monkeypatch):
    ctx, pipe, _ = _ctx(monkeypatch, dlc=['dlc_federations'])
    r = _fn(af._list_federation_laws)(ctx, category=CAT)
    opts = {o['law']: o for o in r['categories'][0]['options']}
    assert opts['declare_war_majority_vote']['can_propose'] and r['we_are_president']
    assert all(c[1]['dry_run'] for c in pipe.calls)
    out = _fn(af._set_federation_law)(ctx, 'declare_war_president_vote')
    assert out['ok'] and 'vote was started' in out['unconfirmed_hint'] and pipe.calls[-1][1]['dry_run'] is False
    assert _fn(af._set_federation_law)(ctx, 'declare_war_unanimous_vote')['refused_by_tool']  # already the law


def test_war_vote_gives_the_resubmit_date(monkeypatch):
    _, _, s = _ctx(monkeypatch)
    monkeypatch.setattr(actions_war, '_RESUBMIT_DELAY', [180.0])
    r = actions_war._federation_war_vote(s, '7')
    assert r['resubmit_after_est'] == '2701.05.01' and r['law_alternatives'] == []

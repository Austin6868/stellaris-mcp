"""Minister 2700.11: declare_war on the Jonan Continuity passed the dry run, the real send returned ok with no change and no war.
We lead a federation whose war declaration law is declare_war_unanimous_vote: the command starts a federation vote (bridge
log 'proposal sent'), the members decided 9 days later (one no, four abstained) and the vote failed. declare_war and
list_war_options now say so and give the last vote's result."""
from types import SimpleNamespace

from stellaris_mcp import actions_war

TARGET = '16777226'
FED = {'0': {'name': {'key': 'Galactic Concord'}, 'members': ['0', '5', '6'], 'leader': '0',
             'federation_progression': {'laws': {'law_category_war_declaration_vote': 'declare_war_unanimous_vote'},
                                        'action_settings': {'action_declare_war': {'vote_type': 'unanimous_vote'}}},
             'proposed_law_votes_cooldowns': [{'token': '1', 'target': TARGET, 'start_date': '2700.11.01'},
                                              {'token': '2', 'target': '99', 'start_date': '2691.02.05'}]}}
MSG = {'type': 'DIPLO_ACTION_DECLARE_WAR', 'localization': 'ACTION_DECLARE_WAR_VOTE_FAILED', 'receiver': '0', 'date': '2700.11.10',
       'vote': [{'country': '0', 'resolution': 'yes'}, {'country': '5', 'resolution': 'no'}, {'country': '6', 'resolution': 'neutral'}],
       'diplomatic_action_3rd_party': {'action_declare_war': {'actor': '0', 'recipient': TARGET,
                                                              'attacker_war_goal': {'type': 'wg_wipe_them_out'}}}}
NAMES = {'0': {'name': {'key': 'Us'}}, '5': {'name': {'key': 'Bryll'}}, '6': {'name': {'key': 'Thari'}}}


def _snap(fed=FED, msgs=(MSG,), federation='0'):
    return SimpleNamespace(country=lambda _cid: ('0', {'federation': federation}), _section=lambda k: fed if k == 'federation' else {},
                           _section_any=lambda k: list(msgs) if k == 'message' else None, countries=lambda: NAMES)


def test_unanimous_federation_vote_with_last_result():
    r = actions_war._federation_war_vote(_snap(), TARGET)
    assert r['vote_type'] == 'unanimous_vote' and r['we_are_president']
    assert [m['country_id'] for m in r['other_members']] == [5, 6]
    assert r['vote_cooldown_since'] == '2700.11.01'
    assert r['last_vote']['result'] == 'failed' and r['last_vote']['against_us'] == ['Bryll'] and r['last_vote']['abstained'] == ['Thari']
    assert 'federation vote' in r['text'] and 'failed on 2700.11.10, no: Bryll, abstained: Thari' in r['text']


def test_no_federation_no_vote():
    assert actions_war._federation_war_vote(_snap(federation=None), TARGET) is None


def test_vote_for_another_country_is_not_reported():
    r = actions_war._federation_war_vote(_snap(), '99')
    assert 'last_vote' not in r and r['vote_cooldown_since'] == '2691.02.05'


class _Pipe:
    def request(self, *_a, **_k):
        return {'game_ok': True, 'output': 'rc=1 proposal sent to country 16777226 (the other side decides)'}


def _ctx(s):
    s.known_country_ids = lambda: {TARGET}
    return SimpleNamespace(snapshot=lambda _age: s, pipe=lambda: _Pipe())


def test_declare_war_says_a_vote_started_not_a_war():
    fn = getattr(actions_war._declare_war, '__wrapped__', actions_war._declare_war)
    r = fn(_ctx(_snap()), TARGET, 'wg_wipe_them_out', dry_run=False)
    assert r['ok'] and 'federation war vote was started, not a war' in r['outcome'] and r['unconfirmed_hint'] == r['outcome']
    d = fn(_ctx(_snap()), TARGET, 'wg_wipe_them_out', dry_run=True)
    assert 'not a war' in d['outcome'] and 'unconfirmed_hint' not in d


def test_president_decides_and_we_lead_is_not_called_a_vote():
    fed = {'0': {**FED['0'], 'federation_progression': {'action_settings': {'action_declare_war': {'vote_type': 'leader'}}}}}
    fn = getattr(actions_war._declare_war, '__wrapped__', actions_war._declare_war)
    r = fn(_ctx(_snap(fed=fed, msgs=())), TARGET, 'wg_wipe_them_out')
    assert 'outcome' not in r and r['federation_vote']['vote_type'] == 'leader'

"""Minister 2470.08: a status-quo peace with CoM was only noticed 20 days later, through a false 'invasion of Euterpe FAILED: our
armies are gone'. war_loop stops on PEACE (a war we were in left war_status) before any ground / invasion verdict."""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import tick_lib as T  # noqa: E402

WS = {'wars': [{'war_id': 5, 'name': 'CoM War'}, {'war_id': 6, 'name': 'Other War'}]}


def test_war_names_and_unreadable():
    assert T.war_names(WS) == {'5': 'CoM War', '6': 'Other War'}
    assert T.war_names(None) == {} and T.war_names({'error': 'x'}) == {}


def test_a_war_gone_from_war_status_is_reported_with_the_recent_peace_message():
    msgs = [{'type': 'WAR_ENDED', 'date': '2470.08.10', 'text': 'The  CoM War\nended in a status quo'},
            {'type': 'WAR_ENDED', 'date': '2400.01.01', 'text': 'an old war'},          # too old
            {'type': 'SHIP_BUILT', 'date': '2470.08.10', 'text': 'not a peace message'}]
    lines = T.peace_lines(T.war_names(WS), {'wars': [{'war_id': 6, 'name': 'Other War'}]}, msgs, '2470.08.30')
    assert lines == ['PEACE: war CoM War (5) ended (2470.08.10: The CoM War ended in a status quo)']


def test_no_message_names_get_events_and_nothing_gone_or_unreadable_is_silent():
    assert T.peace_lines({'5': 'CoM War'}, {'wars': []}, [], '2470.08.30') == \
        ['PEACE: war CoM War (5) ended (outcome not in our messages - get_events)']
    assert T.peace_lines(T.war_names(WS), WS, [], '2470.08.30') == []
    assert T.peace_lines({'5': 'CoM War'}, None, [], '2470.08.30') == []           # war_status failed: no false peace
    assert T.peace_lines({'5': 'CoM War'}, {'error': 'pipe'}, [], '2470.08.30') == []


def test_war_loop_checks_peace_before_the_ground_report_and_on_the_live_war_check():
    src = (SCRIPTS / 'war_loop.py').read_text(encoding='utf-8')
    step = src[src.index('why = peace_stop(s, ws)'):]
    assert 'ground_report' in step  # peace comes first in the step
    assert src.index('why = peace_stop(s, ws)') < src.rindex('ground_report(')
    assert 'peace_stop(base)' in src and 'known_wars.update(war_names(ws0))' in src

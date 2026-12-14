"""Direction of a pending diplomatic proposal, and answer_proposal refusing what is not addressed to us."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))

from stellaris_mcp import actions_diplomacy as D  # noqa: E402


def row(lst='b', key=(5 << 32) | 0, state=1, a=1, b=0):
    return {'list': lst, 'key': str(key), 'key_low': key & 0xffffffff, 'state': state, 'vtbl_rva': '0x0', 'party_a': a, 'party_b': b}


class Pipe:
    def __init__(self, rows):
        self.rows, self.sent = rows, []

    def request(self, op, **kw):
        self.sent.append((op, kw))
        if op == 'diplo_pending':
            return {'ok': True, 'pending': [dict(r) for r in self.rows]}
        return {'ok': True, 'game_ok': True, 'output': 'posted: accept'}


class Snap:
    def player_country_id(self):
        return '0'

    def countries(self):
        return {}


class Ctx:
    def __init__(self, rows, snap=True):
        self.p, self.snap = Pipe(rows), snap

    def pipe(self):
        return self.p

    def snapshot(self, max_age_s=None):
        if not self.snap:
            raise RuntimeError('no snapshot')
        return Snap()


def test_incoming_row_waits_for_us():
    d = D._proposal_direction(row(), '0')
    assert d == {'proposer': 1, 'answerer': 0, 'direction': 'to_us', 'awaiting_us': True}
    assert D._proposal_direction(row(), None)['awaiting_us'] is True  # no snapshot: the table owner is the answerer


def test_answered_row_or_our_own_action_is_not_answerable():
    assert D._proposal_direction(row(state=2), '0')['awaiting_us'] is False
    # an action we sent (sender = us), wherever it sits
    assert D._proposal_direction(row(a=0, b=1), '0') == {'proposer': 0, 'answerer': 1, 'direction': 'from_us', 'awaiting_us': False}
    assert D._proposal_direction(row(lst='a', key=(6 << 32) | 0, a=0, b=1), '0')['direction'] == 'from_us'
    assert D._proposal_direction(row(lst='a'), '0')['awaiting_us'] is False
    # recipient does not match the key's low half, or the snapshot says we are somebody else
    assert D._proposal_direction(row(key=(5 << 32) | 3), '0')['direction'] == 'unknown'
    assert D._proposal_direction(row(), '7')['awaiting_us'] is False


def test_list_marks_direction():
    r = D._list_diplomatic_proposals(Ctx([row(), row(lst='a', key=(6 << 32), a=0, b=1)]))
    assert r['awaiting_us'] == 1
    assert [x['direction'] for x in r['pending']] == ['to_us', 'from_us']


def test_answer_refuses_unknown_and_foreign_keys_before_the_pipe():
    ctx = Ctx([row(), row(lst='a', key=(6 << 32), a=0, b=1)])
    with pytest.raises(ValueError, match='not ours to answer'):
        D._answer_proposal(ctx, str(6 << 32), True, dry_run=True)
    with pytest.raises(ValueError, match='no pending proposal'):
        D._answer_proposal(ctx, str((9 << 32) | 1), True)  # e.g. a key in another country's table
    assert [op for op, _ in ctx.p.sent if op == 'diplo_answer'] == []
    out = D._answer_proposal(ctx, str(5 << 32), True)
    assert out['ok'] and ctx.p.sent[-1] == ('diplo_answer', {'key': str(5 << 32), 'accept': True, 'dry_run': False})

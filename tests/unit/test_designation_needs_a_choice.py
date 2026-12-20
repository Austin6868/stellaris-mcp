"""set_designation without a designation silently put the colony back on automatic: a forgotten or misnamed parameter undid a
choice. Automatic now has to be asked for."""
import pytest

from stellaris_mcp import actions_planets as P


class Ctx:
    def __init__(self):
        self.sent = []

    def pipe(self):
        return self

    def request(self, op, **kw):
        self.sent.append((op, kw))
        return {'game_ok': True, 'output': 'ok'}


@pytest.mark.parametrize('kw', [{}, {'designation': ''}, {'designation': None}, {'designation': '  '}])
def test_no_designation_is_refused_before_anything_is_sent(kw):
    ctx = Ctx()
    with pytest.raises(ValueError) as e:
        P._set_designation(ctx, 7, **kw)
    assert 'auto' in str(e.value) and 'list_designations' in str(e.value)
    assert ctx.sent == []


def test_auto_resets_and_a_key_is_passed_on():
    ctx = Ctx()
    P._set_designation(ctx, 7, 'auto')
    P._set_designation(ctx, 7, 'col_mining', dry_run=True)
    assert [kw['designation'] for _, kw in ctx.sent] == ['', 'col_mining']
    assert [kw['dry_run'] for _, kw in ctx.sent] == [False, True]

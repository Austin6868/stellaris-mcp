"""2388.07: the minister added the monthly exotic gas buy twice; the game accepts a second identical order.
add now refuses a resource + side that already has an order unless allow_duplicate=true."""
import pytest

from stellaris_mcp import actions_market, actions_registry


class _Pipe:
    def __init__(self):
        self.sent = []

    def request(self, op, **kw):
        self.sent.append((op, kw))
        return {'game_ok': True, 'output': 'ok'}

    def market_trade(self, *a, **kw):
        return {'game_ok': True, 'output': ''}


class _Ctx:
    def __init__(self):
        self.p = _Pipe()

    def snapshot(self, _age=None):
        return object()

    def pipe(self):
        return self.p


@pytest.fixture
def ctx(monkeypatch):
    rows = [{'id': 4, 'side': 'buy', 'resource': 'exotic_gases', 'amount': 5.0, 'price': 0.0}]
    monkeypatch.setattr(actions_market, '_monthly_trades', lambda s: (rows, 5))
    monkeypatch.setattr(actions_market, '_price_push_warning', lambda *a: None)
    return _Ctx()


def _run(ctx, **kw):
    return actions_registry.REGISTRY['set_monthly_trade'].raw(ctx, **kw)


def test_second_identical_order_is_refused(ctx):
    with pytest.raises(ValueError) as e:
        _run(ctx, action='add', resource='exotic_gases', side='buy', amount=5, dry_run=True)
    assert 'item_id 4' in str(e.value) and 'update' in str(e.value) and not ctx.p.sent


def test_other_side_or_allow_duplicate_go_through(ctx):
    assert _run(ctx, action='add', resource='exotic_gases', side='sell', amount=5, dry_run=True)['ok']
    assert _run(ctx, action='add', resource='exotic_gases', side='buy', amount=5, dry_run=True, allow_duplicate=True)['ok']
    assert len(ctx.p.sent) == 2

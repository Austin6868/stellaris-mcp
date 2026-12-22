"""A wrong parameter name names itself, lists the real parameters and suggests the close one; the action never runs."""
import pytest

from stellaris_mcp import actions_fleets, actions_war  # noqa: F401  (registers the actions)
from stellaris_mcp import actions_core  # looked up at call time: other tests reload the module


def _err(name, **kw):
    with pytest.raises(ValueError) as e:
        actions_core.REGISTRY[name].fn(object(), **kw)
    return str(e.value)


def test_fleet_id_suggests_from_fleet():
    msg = _err('find_route', fleet_id=1)
    assert 'fleet_id' in msg and "did you mean 'from_fleet'?" in msg and 'to_system' in msg


def test_fleet_orders_lists_real_params():
    msg = _err('fleet_orders', stations=1)
    assert 'include_stations' in msg and '可用参数' in msg


def test_nothing_close_gives_no_suggestion_and_id_alone_is_weak():
    ran = []

    @actions_core.action('zz_hint_probe', 'read', params={'from_fleet': 'x', 'to_system': 'y'})
    def _impl(ctx, from_fleet=None, to_system=None):
        ran.append(1)
        return {}
    assert 'did you mean' not in _err('zz_hint_probe', banana=1)
    assert 'did you mean' not in _err('zz_hint_probe', id=1)
    assert "did you mean 'from_fleet'?" in _err('zz_hint_probe', fleet_id=1)
    assert not ran


def test_typeerror_inside_body_is_not_misreported():
    @actions_core.action('zz_body_typeerror', 'read', params={'x': 'x'})
    def _impl(ctx, x=1):
        return 1 + 'a'
    # 2408.04: a bug inside a tool body is reported as an internal tool error naming the exception (not as a bad parameter)
    with pytest.raises(ValueError) as e:
        actions_core.REGISTRY['zz_body_typeerror'].fn(object(), x=1)
    assert 'internal tool error in zz_body_typeerror' in str(e.value) and 'unsupported operand' in str(e.value)
    assert '参数不对' not in str(e.value) and isinstance(e.value.__cause__, TypeError)
    with pytest.raises(ValueError, match='internal tool error') as e:     # batch's path: the same message
        actions_core.REGISTRY['zz_body_typeerror'].raw(object())
    assert isinstance(e.value.__cause__, TypeError)

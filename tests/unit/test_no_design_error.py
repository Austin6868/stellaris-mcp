"""A ship size with no own design names the sizes there are (minister 2202.09: ship_size='colony', the size is 'colonizer')."""
from stellaris_mcp.actions_core import _no_design_error


def test_lists_own_sizes():
    e = _no_design_error('colony', [(1, 'science'), (2, 'colonizer'), (3, 'science'), (4, None)])
    assert isinstance(e, ValueError)
    assert "'colony'" in str(e) and 'own sizes: colonizer, science' in str(e)


def test_no_designs():
    assert 'own sizes: none' in str(_no_design_error('corvette', []))

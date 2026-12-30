"""budget.py names the month of each figure (minister 2282.01: -48 there, -30 in the tick, one month apart)."""
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))

import budget  # noqa: E402

DATA = {
    'last_month': {'income': {'country_base': 15.0, 'planet_artisans': 69.8}, 'expenses': {'planet_physicists': 133.2}},
    'current_month': {'income': {'country_base': 15.0, 'planet_artisans': 88.5},
                      'expenses': {'planet_physicists': 133.4, 'planet_bureaucrats': 0.96}},
}


def test_both_months_are_labelled():
    text = '\n'.join(budget.report('consumer_goods', '2282.02.05', DATA))
    assert 'consumer_goods at 2282.02.05' in text
    assert 'net this month -30.9' in text
    assert 'last month -48.4' in text


def test_changes_are_signed_by_their_effect_on_the_net():
    changed = budget.report('consumer_goods', '2282.02.05', DATA)[-1]
    assert changed.index('planet_artisans +18.7') < changed.index('planet_bureaucrats -1.0')
    assert 'planet_physicists' not in changed and 'country_base' not in changed


def test_resource_without_rows():
    empty = {m: {'income': {}, 'expenses': {}} for m in ('last_month', 'current_month')}
    text = '\n'.join(budget.report('sr_zro', '2282.02.05', empty))
    assert 'income this month: none' in text and 'nothing by 0.5 or more' in text

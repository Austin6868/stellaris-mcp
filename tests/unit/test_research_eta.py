"""research_advice: progress 3229 on a base cost of 2500 gave cost_estimate null and eta_months 0.0 (the real cost is above the
file cost and was not measured). Unknown must read as unknown."""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_reports  # noqa: E402

E = actions_reports.research_eta


def test_progress_past_file_cost_without_multiplier_is_unknown():
    r = E(base=2500, prog=3229.4, rate=100, mult=None)
    assert r['eta_months'] is None and r['cost_estimate'] is None
    assert r['cost_at_least'] == 3229 and 'note' in r


def test_below_file_cost_without_multiplier_is_a_lower_bound():
    r = E(base=2500, prog=1000, rate=100, mult=None)
    assert r['eta_months'] == 15.0 and r['eta_is_lower_bound'] is True and r['cost_estimate'] is None
    assert 'cost_at_least' not in r


def test_known_multiplier_gives_estimate_and_eta():
    r = E(base=2500, prog=1000, rate=100, mult=1.5)
    assert r['cost_estimate'] == 3750 and r['eta_months'] == 27.5 and 'eta_is_lower_bound' not in r


def test_estimate_below_progress_is_unknown_not_zero():
    r = E(base=2500, prog=3229, rate=100, mult=1.1)  # real = 2750 < progress
    assert r['eta_months'] is None and r['cost_at_least'] == 3229 and r['cost_estimate'] is None


def test_no_rate_or_no_base():
    assert E(base=2500, prog=10, rate=0, mult=None)['eta_months'] is None
    assert E(base=None, prog=10, rate=5, mult=None)['eta_months'] is None

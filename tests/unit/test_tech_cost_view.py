"""Minister 2472.08: research_advice showed the tech file cost (sentry array 24000) and get_research no cost at all, while the
real cost is ~4x the file cost (71k progress and not done). Estimate the real cost from recently completed techs, same tier
first, scaled to the empire size now; progress past the estimate stays 'unknown' (cost_at_least, no ETA)."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_registry  # noqa: E402,F401 - load the action modules the way the server does
from stellaris_mcp import actions_reports as ar  # noqa: E402
from stellaris_mcp import gamestate  # noqa: E402

T5 = {'tech': 'tech_science_nexus', 'tier': 5, 'base_cost': 20000, 'ratio_at_least': 4.141, 'seen': '2463.11.01',
      'completed_by': '2463.12.01', 'empire_size': 900.0}
T4 = {'tech': 'tech_cruiser_hull_2', 'tier': 4, 'base_cost': 12000, 'ratio_at_least': 3.862, 'seen': '2469.04.01',
      'completed_by': '2469.05.01'}
LOOSE = {'tech': 'tech_old', 'tier': 5, 'base_cost': 1000, 'ratio_at_least': 9.0, 'seen': '2400.01.01',
         'completed_by': '2470.01.01'}  # last progress seen 70 years before the completion: only a loose lower bound


def test_loose_samples_are_ignored_and_same_tier_wins():
    m = ar.cost_multiplier(5, samples=[T5, T4, LOOSE])
    assert m['mult'] == 4.141 and m['sample']['tech'] == 'tech_science_nexus'
    assert ar.cost_multiplier(3, samples=[LOOSE])['mult'] is None


def test_other_tier_is_used_and_said_when_no_same_tier_sample():
    m = ar.cost_multiplier(3, samples=[T5, T4])
    assert m['mult'] == 3.862 and 'no tier 3 sample' in m['basis']  # newest of any tier


def test_empire_size_scales_the_sample():
    m = ar.cost_multiplier(5, empire_size=1012, samples=[T5])
    assert m['mult'] == round(4.141 * (1 + 0.002 * 912) / (1 + 0.002 * 800), 3) and 'scaled' in m['basis']
    assert ar.cost_multiplier(5, empire_size=None, samples=[T5])['mult'] == 4.141  # one size unknown: no scaling


def test_view_gives_estimate_pct_and_eta():
    v = ar.tech_cost_view('tech_sentry_array', 71000, 1000, tier=5, base=24000, samples=[T5])
    assert v['cost_estimate'] == round(24000 * 4.141) and v['progress_pct'] == round(100 * 71000 / v['cost_estimate'], 1)
    assert v['eta_months'] == round((24000 * 4.141 - 71000) / 1000, 1) and v['base_cost'] == 24000


def test_progress_past_the_estimate_has_no_eta():
    v = ar.tech_cost_view('tech_x', 120000, 1000, tier=5, base=24000, samples=[T5])
    assert v['eta_months'] is None and v['cost_at_least'] == 120000 and v['progress_pct'] is None


def test_get_research_carries_the_estimate(monkeypatch):
    monkeypatch.setattr(ar, '_tech_defs', lambda: {'tech_a': {'cost': 24000, 'tier': 5}, 'tech_b': {'cost': 1000, 'tier': 5}})
    monkeypatch.setattr(ar, 'research_samples', lambda: [T5])
    monkeypatch.setattr(ar, 'research_track', lambda: {})  # nothing measured: the budget income is the rate
    c = {'empire_size': 900, 'tech_status': {'physics_queue': [{'technology': 'tech_a', 'progress': 50000, 'date': '2465.01.01'}],
                                             'alternatives': {'physics': ['tech_b', 'tech_a']}},
         'budget': {'current_month': {'income': {'planet_jobs': {'physics_research': 1000}}}}}
    out = gamestate.Snapshot.research(SimpleNamespace(country=lambda _: (None, c)))
    (cur,) = out['current']['physics']
    assert cur['cost_estimate'] == round(24000 * 4.141) and cur['points_per_month'] == 1000
    assert cur['eta_months'] == round((24000 * 4.141 - 50000) / 1000, 1)
    opt, again = out['options']['physics']
    assert opt['base_cost'] == 1000 and opt['eta_months'] == round(4141 / 1000, 1)
    assert again['key'] == 'tech_a' and again['eta_months'] == cur['eta_months']  # offered while researched: queue progress


def test_get_research_survives_an_estimate_failure(monkeypatch):
    def boom():
        raise OSError('no file')
    monkeypatch.setattr(ar, 'research_samples', boom)
    c = {'tech_status': {'physics_queue': [{'technology': 'tech_a', 'progress': 5}]}}
    out = gamestate.Snapshot.research(SimpleNamespace(country=lambda _: (None, c)))
    assert out['current']['physics'][0]['key'] == 'tech_a' and 'unavailable' in out['cost_note']


def test_repeatable_tech_gets_no_estimate(monkeypatch):
    monkeypatch.setattr(ar, '_tech_defs', lambda: {'tech_repeatable_x': {'cost': 50000, 'tier': 5, 'repeatable': True}})
    v = ar.tech_cost_view('tech_repeatable_x', 1000, 1000, samples=[T5])
    assert v['repeatable'] is True and v['cost_estimate'] is None and v['eta_is_lower_bound'] is True


# Minister 2473: budget research 455/month, but ~875/month went into the tech (research speed modifiers); the save writes
# progress in lumps (0 change for 3 months, then +756 in 2 days), so a rate is measured over >= 60 days only.
ANCHOR = {'anchor': {'physics': {'tech': 'tech_a', 'progress': 1000.0, 'date': '2470.01.01', 'budget_rate': 455.0}}}


def test_progress_rate_measured_from_the_anchor():
    r = ar.progress_rate('physics', 'tech_a', 4000.0, '2470.04.01', 455.0, ANCHOR)  # 90 days
    assert r['per_month'] == 1000.0 and r['basis'].startswith('measured')


def test_progress_rate_short_anchor_falls_back_to_speed_then_since_then_budget():
    track = {**ANCHOR, 'speed': {'physics': 1.9}}
    r = ar.progress_rate('physics', 'tech_a', 1500.0, '2470.02.01', 455.0, track)  # anchor only 30 days old
    assert r['per_month'] == round(455 * 1.9, 1) and 'x 1.9' in r['basis']
    r = ar.progress_rate('physics', 'tech_a', 1500.0, '2470.02.01', 455.0, ANCHOR, since='2469.11.01')  # 90 days queued
    assert r['per_month'] == 500.0 and 'since the tech was queued' in r['basis']
    r = ar.progress_rate('physics', 'tech_a', 1500.0, '2470.02.01', 455.0, ANCHOR)
    assert r['per_month'] == 455.0 and 'budget' in r['basis']
    r = ar.progress_rate('physics', 'tech_other', 9000.0, '2471.01.01', 455.0, ANCHOR)  # anchor of another tech
    assert r['per_month'] == 455.0


def test_track_research_anchors_and_measures_speed(monkeypatch, tmp_path):
    p = tmp_path / 'research_cost_track.json'
    monkeypatch.setattr(ar, '_research_track_path', lambda: p)
    monkeypatch.setattr(ar, '_tech_defs', lambda: {'tech_a': {'cost': 1000, 'tier': 1}, 'tech_b': {'cost': 2000, 'tier': 1}})

    def snap(date, tech, prog, have=()):
        c = {'empire_size': 150, 'tech_status': {'technology': list(have),
                                                 'physics_queue': [{'technology': tech, 'progress': prog}]},
             'budget': {'current_month': {'income': {'planet_jobs': {'physics_research': 500}}}}}
        return SimpleNamespace(date=date, country=lambda _: (None, c))
    ar.track_research(snap('2470.01.01', 'tech_a', 1000))
    ar.track_research(snap('2470.02.01', 'tech_a', 2000))
    t = ar.research_track()
    assert t['anchor']['physics'] == {'tech': 'tech_a', 'progress': 1000.0, 'date': '2470.01.01', 'budget_rate': 500.0}
    ar.track_research(snap('2470.04.01', 'tech_a', 4000))
    ar.track_research(snap('2470.04.11', 'tech_b', 0, have=['tech_a']))
    t = ar.research_track()
    assert t['speed']['physics'] == round(3000 / 3 / 500, 3)  # 3000 progress in 90 days on a 500 budget
    assert t['anchor']['physics']['tech'] == 'tech_b' and t['completed'][-1]['tech'] == 'tech_a'
    assert t['completed'][-1]['empire_size'] == 150
    ar.track_research(snap('2470.03.01', 'tech_b', 0, have=['tech_a']))  # an older cached snapshot: skipped
    assert ar.research_track()['date'] == '2470.04.11'
    ar.track_research(snap('2460.01.01', 'tech_x', 5, have=[]))  # a reload years back: progress state resets only
    t = ar.research_track()
    assert t['date'] == '2460.01.01' and t['anchor']['physics']['tech'] == 'tech_x'
    assert t['completed'][-1]['tech'] == 'tech_a' and t['speed']['physics'] == 2.0

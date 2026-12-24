"""Minister 2459: a recruitable founder-species official is named next to an empty council seat / governorship, and a
strategic monthly buy that mostly did not run while that stock is nearly empty is a HIGH alert."""
from stellaris_mcp import actions_advisor, actions_alerts

from test_governor_posts import Snap


def test_founder_official_named_for_an_empty_governorship(monkeypatch):
    monkeypatch.setattr(actions_advisor, '_stability_trend', lambda *_a: {})
    v = actions_advisor.leader_vacancies(Snap({12: 48}, pool=[21]))
    assert v['planets_without_governor']['count'] == 1
    o = v['founder_official_recruitable']
    assert o['leader_id'] == 21 and o['founder_species'] and o['class'] == 'official'
    line = next(x for x in actions_advisor.vacancy_lines(v) if x.startswith('founder-species official'))
    assert 'governorship' in line and '#21' in line and 'recruit_leader {leader_id: 21}' in line


def test_no_founder_official_line_without_an_empty_post(monkeypatch):
    monkeypatch.setattr(actions_advisor, '_stability_trend', lambda *_a: {})
    s = Snap({11: 2264924160, 12: 48}, pool=[21])
    v = actions_advisor.leader_vacancies(s)
    assert 'founder_official_recruitable' not in v


def test_no_founder_official_line_for_another_species(monkeypatch):
    monkeypatch.setattr(actions_advisor, '_stability_trend', lambda *_a: {})
    s = Snap({12: 48}, pool=[21])
    s.leaders['21']['species'] = '99'
    base = s._section
    sdb = {'7': {'name': 'Human'}, '99': {'name': 'Blorg'}}
    s._section = lambda name: sdb if name == 'species_db' else base(name)
    assert 'founder_official_recruitable' not in actions_advisor.leader_vacancies(s)


def _fill(res='rare_crystals', ordered=10.0, last=2.0, this=0.0, ids=(5,)):
    return {'ids': list(ids), 'resource': res, 'ordered': ordered, 'last_month': last, 'this_month': this,
            'filled_last_month': last >= 0.95 * ordered}


def test_strategic_buy_short_fires_under_half_fill_and_low_stock():
    t = actions_alerts.strategic_buy_short_text(_fill(), {'rare_crystals': 7, 'trade': 30}, set())
    assert t and t.startswith('rare_crystals: monthly buy +10 executed only +2') and 'stock is 7' in t


def test_strategic_buy_short_quiet_cases():
    stock = {'rare_crystals': 7, 'exotic_gases': 7, 'minerals': 0}
    assert actions_alerts.strategic_buy_short_text(_fill(last=5.0), stock, set()) is None          # half filled
    assert actions_alerts.strategic_buy_short_text(_fill(), {'rare_crystals': 20}, set()) is None  # stock 20+
    assert actions_alerts.strategic_buy_short_text(_fill(ordered=-10.0, last=0.0), stock, set()) is None  # a sell
    assert actions_alerts.strategic_buy_short_text(_fill(res='minerals'), stock, set()) is None   # not strategic
    assert actions_alerts.strategic_buy_short_text(_fill(), stock, {'5'}) is None                  # order is new


# ---- governor line stable text in the per-prompt hook (minister 2467) ----
def _vac(founder=False):
    v = {'planets_without_governor': {'count': 11, 'largest': ['New Jamestown #320 (6892 pops)', 'Theia #6218 (1448 pops)']},
         'pool': [{'leader_id': 11, 'name': 'L11', 'class': 'official', 'level': 1, 'species': 'X', 'unity_cost': 100}]}
    if founder:
        v['founder_official_recruitable'] = v['pool'][0]
    return v


def test_governor_line_has_no_pop_figures_without_founder_official():
    from stellaris_mcp.actions_advisor import stable_governor_line, vacancy_lines
    line = [x for x in vacancy_lines(stable_governor_line(_vac())) if x.startswith('planets without governor')][0]
    assert 'pops' not in line and 'New Jamestown #320' in line and ': 11 ' in line


def test_governor_line_text_stable_across_snapshots_so_the_watchlist_folds_it():
    from stellaris_mcp.actions_advisor import stable_governor_line, vacancy_lines
    later = _vac()
    later['planets_without_governor']['largest'] = ['New Jamestown #320 (6950 pops)', 'Theia #6218 (1460 pops)']
    assert vacancy_lines(stable_governor_line(_vac())) == vacancy_lines(stable_governor_line(later))


def test_governor_line_keeps_figures_with_founder_official():
    from stellaris_mcp.actions_advisor import stable_governor_line
    assert stable_governor_line(_vac(founder=True))['planets_without_governor']['largest'][0].endswith('(6892 pops)')

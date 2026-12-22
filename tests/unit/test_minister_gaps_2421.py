"""Minister gap 2421.03: combat_assessment said "we win, enemy destroyed ~day 103, keep ~80%" for fleets at 63% condition;
they lost ships and went mia_emergency_ftl by themselves ~34 days in. The verdict now models forced retreat (disengage below
SHIP_DISENGAGE_HEALTH_THRESHOLD, emergency FTL not before COMBAT_BASE_DAYS_UNTIL_EMERGENCY_FTL), flags slow / unrealistic
decisions, and pulls in the hostile starbase of the system the enemy fleets sit in."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
RULES = {'health': 0.5, 'min_days': 14.0}


def _grp(hull, armor, shields, dmg, can_retreat=True, regen=0.0):
    w = {'type': 'kinetic', 'per_day': dmg, 'accuracy': 1.0, 'tracking': 1.0, 'hull_damage': 1, 'shield_damage': 1,
         'armor_damage': 1, 'shield_penetration': 0, 'armor_penetration': 0, 'missile': False, 'range': 60}
    g = {'label': 'x', 'ships': 1, 'hull': hull, 'hull_max': hull, 'armor': armor, 'armor_max': armor,
         'shields': shields, 'shields_max': shields, 'evasion_avg': 0.0,
         'regen_per_day': {'shield': regen, 'armor': 0.0, 'hull': 0.0}, 'weapons_by_type': {}, '_weapons': [w]}
    if not can_retreat:
        g['can_retreat'] = False
    return g


def test_forced_retreat_comes_before_slow_win():
    from stellaris_mcp import actions_combat as ac
    ours = _grp(5000, 3000, 2000, dmg=120.0)
    enemy = _grp(12000, 4000, 4000, dmg=350.0, can_retreat=False)  # a starbase: never retreats
    sim = ac._layered_fight(ours, enemy, retreat=RULES)
    a = sim['attacker']
    assert a['disengage_from_day'] <= a['retreat_day'] and a['retreat_day'] >= 14
    assert 'retreat_day' not in sim['defender']
    v = ac._sim_verdict(sim)
    assert v.startswith('forced retreat') and 'emergency FTL' in v and f"day {a['retreat_day']}" in v


def test_retreat_never_before_min_days():
    from stellaris_mcp import actions_combat as ac
    ours = _grp(1000, 0, 0, dmg=1.0)
    ours['hull'] = 400  # already below 50% on day 1
    sim = ac._layered_fight(ours, _grp(10 ** 6, 0, 0, dmg=1.0, can_retreat=False), retreat=RULES)
    assert sim['attacker']['disengage_from_day'] == 1 and sim['attacker']['retreat_day'] == 14
    assert sim['attacker']['left_pct_at_retreat']['ours'] <= 100


def test_enemy_fleet_breaks_off_instead_of_dying():
    from stellaris_mcp import actions_combat as ac
    sim = ac._layered_fight(_grp(20000, 5000, 5000, dmg=200.0), _grp(4000, 1000, 1000, dmg=50.0), retreat=RULES)
    v = ac._sim_verdict(sim)
    assert v.startswith('enemy breaks off'), v


def test_no_retreat_rules_keeps_old_verdict():
    from stellaris_mcp import actions_combat as ac
    sim = ac._layered_fight(_grp(20000, 5000, 5000, dmg=600.0), _grp(4000, 1000, 1000, dmg=50.0))
    assert sim['retreat_modelled'] is False
    assert ac._sim_verdict(sim).startswith('we win')


def test_slow_and_unrealistic_flags():
    from stellaris_mcp import actions_combat as ac
    base = {'days_simulated': 600, 'attacker': {'left_pct': 80}, 'defender': {'left_pct': 0}}
    fast = ac._sim_verdict({**base, 'defender': {'left_pct': 0, 'destroyed_day': 12}})
    slow = ac._sim_verdict({**base, 'defender': {'left_pct': 0, 'destroyed_day': 45}})
    far = ac._sim_verdict({**base, 'defender': {'left_pct': 0, 'destroyed_day': 103}})
    assert fast.startswith('we win') and 'SLOW' not in fast and 'UNREALISTIC' not in fast
    assert slow.startswith('we win') and 'SLOW' in slow
    assert far.startswith('we win') and 'UNREALISTIC' in far


def test_repair_compare_passes_retreat_rules():
    from stellaris_mcp import actions_combat as ac
    ours = _grp(5000, 3000, 2000, dmg=120.0)
    ours.update(hull=2500, armor=500)
    rep = ac._repair_compare(ours, _grp(12000, 4000, 4000, dmg=350.0, can_retreat=False), RULES)
    assert rep is not None and rep['verdict_now'].startswith('forced retreat')


def test_assessment_auto_includes_hostile_starbase_and_marks_it_immobile():
    src = (ROOT / 'mcp_server' / 'stellaris_mcp' / 'actions_combat.py').read_text(encoding='utf-8')
    body = src.split('def _combat_assessment', 1)[1].split('\n@action', 1)[0]
    assert 'system_auto_included' in body and 'hostile_to_us' in body
    assert "g['can_retreat'] = False" in body
    assert 'retreat=retreat' in body and '_retreat_rules()' in body
    assert "'retreat_rules'" in body


def test_retreat_rules_come_from_defines(monkeypatch):
    from stellaris_mcp import actions_combat as ac
    from stellaris_mcp import actions_design as ad
    vals = {'SHIP_DISENGAGE_HEALTH_THRESHOLD': 0.5, 'COMBAT_BASE_DAYS_UNTIL_EMERGENCY_FTL': 14.0}
    monkeypatch.setattr(ad, '_game_define', lambda n: vals.get(n))
    assert ac._retreat_rules() == {'health': 0.5, 'min_days': 14.0}
    monkeypatch.setattr(ad, '_game_define', lambda n: None)
    assert ac._retreat_rules() is None

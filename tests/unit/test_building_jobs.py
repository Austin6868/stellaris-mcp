"""building_defs: jobs and upkeep of a building read from the game's own definition files (common/buildings,
common/inline_scripts, common/scripted_variables). Small definition texts in a tmp dir plus one pass over the real game dir."""
import pytest

from stellaris_mcp import building_defs, config


def _game(tmp_path, buildings, variables='', inline=None):
    c = tmp_path / 'common'
    (c / 'buildings').mkdir(parents=True)
    (c / 'scripted_variables').mkdir()
    (c / 'buildings' / '00_b.txt').write_text(buildings, encoding='utf-8')
    (c / 'scripted_variables' / '00_v.txt').write_text(variables, encoding='utf-8')
    for name, txt in (inline or {}).items():
        p = c / 'inline_scripts' / (name + '.txt')
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(txt, encoding='utf-8')
    return tmp_path


def _one(game, key):
    return building_defs.describe([key], game)[key]


def test_unconditional_job_and_upkeep(tmp_path):
    g = _game(tmp_path, '''
building_x = {
	resources = { category = planet_buildings
		cost = { minerals = 100 }
		upkeep = { energy = 2 }
	}
	planet_modifier = { job_clerk_add = 100 job_technician_add = 50 planet_clerks_trade_produces_add = 1 }
}''')
    r = _one(g, 'building_x')
    assert r['jobs_added'] == {'job_clerk': 100, 'job_technician': 50}
    assert r['upkeep'] == {'energy': 2}
    assert r['adds_jobs'] is True
    assert 'jobs_conditional' not in r and 'job_info_unresolved' not in r


def test_modifier_only_building(tmp_path):
    g = _game(tmp_path, 'building_m = { planet_modifier = { planet_farmers_food_produces_add = 0.5 } }')
    r = _one(g, 'building_m')
    assert r['jobs_added'] == {} and r['upkeep'] == {} and r['adds_jobs'] is False


def test_conditional_jobs_with_scripted_variable(tmp_path):
    g = _game(tmp_path, '''
@local_jobs = 2 
building_c = {
	triggered_planet_modifier = {
		potential = { exists = owner owner = { is_gestalt = yes } }
		modifier = { job_agri_drone_add = @local_jobs job_other_add = @global_jobs }
	}
}''', variables='@global_jobs = 300\n')
    r = _one(g, 'building_c')
    assert r['jobs_added'] == {}
    assert r['jobs_conditional'] == [{'jobs': {'job_agri_drone': 2, 'job_other': 300}, 'when': 'owner{is_gestalt=yes}'}]
    assert r['adds_jobs'] is True


def test_inline_script_jobs(tmp_path):
    g = _game(tmp_path, 'building_i = { inline_script = { script = jobs/farm AMOUNT = @n } }', variables='@n = 200\n',
              inline={'jobs/farm': '''
triggered_planet_modifier = { potential = { exists = owner owner = { is_gestalt = no } } modifier = { job_farmer_add = $AMOUNT$ } }
triggered_planet_modifier = { potential = { exists = owner owner = { is_gestalt = yes } } modifier = { job_agri_drone_add = $AMOUNT$ } }
'''})
    r = _one(g, 'building_i')
    assert r['jobs_conditional'] == [
        {'jobs': {'job_farmer': 200}, 'when': 'owner{is_gestalt=no}'},
        {'jobs': {'job_agri_drone': 200}, 'when': 'owner{is_gestalt=yes}'}]
    assert r['jobs_added'] == {}


def test_inline_script_unconditional_and_nested_upkeep(tmp_path):
    g = _game(tmp_path, '''
building_u = { resources = { category = planet_buildings
	inline_script = { script = up/e AMOUNT = 3 }
	upkeep = { trigger = { has_x = yes } alloys = 1 }
	upkeep = { trigger = { has_x = no } alloys = 2 }
} }''', inline={'up/e': 'upkeep = { energy = $AMOUNT$ }\n'})
    r = _one(g, 'building_u')
    assert r['upkeep'] == {'energy': 3}
    assert r['upkeep_conditional'] == [{'upkeep': {'alloys': 1}, 'when': 'has_x=yes'}, {'upkeep': {'alloys': 2}, 'when': 'has_x=no'}]


def test_unresolvable_cases(tmp_path):
    g = _game(tmp_path, '''
building_a = { planet_modifier = { job_clerk_add = @missing } }
building_b = { inline_script = { script = nowhere/none AMOUNT = 1 } }
building_c = { planet_modifier = { job_clerk_add = @[ a * 2 ] } }''')
    for k in ('building_a', 'building_b', 'building_c'):
        r = _one(g, k)
        assert r['job_info_unresolved'], k
        assert 'jobs_added' not in r and 'adds_jobs' not in r, k
    assert 'missing' in _one(g, 'building_a')['job_info_unresolved']
    assert 'nowhere/none' in _one(g, 'building_b')['job_info_unresolved']


def test_missing_building_and_bad_dir(tmp_path):
    g = _game(tmp_path, 'building_x = { }')
    assert _one(g, 'building_nope')['job_info_unresolved']
    assert building_defs.describe(['building_x'], tmp_path / 'nonexistent')['building_x']['job_info_unresolved']


def test_cache_follows_mtime(tmp_path):
    import os
    g = _game(tmp_path, 'building_x = { planet_modifier = { job_clerk_add = 100 } }')
    assert _one(g, 'building_x')['jobs_added'] == {'job_clerk': 100}
    f = g / 'common' / 'buildings' / '00_b.txt'
    f.write_text('building_x = { planet_modifier = { job_clerk_add = 300 } }', encoding='utf-8')
    os.utime(f, (f.stat().st_atime, f.stat().st_mtime + 5))
    assert _one(g, 'building_x')['jobs_added'] == {'job_clerk': 300}


def test_unit_note_exists():
    assert building_defs.JOBS_UNIT_NOTE


@pytest.mark.skipif(not (config.GAME_DIR / 'common' / 'buildings').is_dir(), reason='game dir not present')
def test_real_game_files():
    gd = config.GAME_DIR
    res = building_defs.describe(['building_research_lab_1', 'building_hydroponics_farm', 'building_food_processing_facility'], gd)
    lab = res['building_research_lab_1']
    assert lab['adds_jobs'] is True and 'job_info_unresolved' not in lab
    # job_physicist_add / biologist / engineer = @building_static_jobs_3 (60 in 100_scripted_variables_zones.txt), behind an owner trigger
    assert any(c['jobs'].get('job_physicist') == 60 for c in lab['jobs_conditional'])
    assert lab['upkeep'].get('energy') == 2
    farm = res['building_food_processing_facility']
    assert farm['adds_jobs'] is False and farm['jobs_added'] == {} and farm['upkeep'] == {'energy': 2}


# ---- evaluation of the empire-type triggers against the player's empire ----
_LAB = '''
building_lab = { inline_script = { script = jobs/lab AMOUNT = 60 } resources = { upkeep = { energy = 2 } } }
building_farm = { inline_script = { script = jobs/farm AMOUNT = 200 } }'''
_INL = {
    'jobs/lab': '''
triggered_planet_modifier = { potential = { exists = owner owner = { is_regular_empire = yes NOT = { has_country_flag = fallen_empire_1 } } }
    modifier = { job_physicist_add = $AMOUNT$ job_engineer_add = $AMOUNT$ } }
triggered_planet_modifier = { potential = { exists = owner owner = { is_hive_empire = yes } } job_calculator_physicist_add = $AMOUNT$ }
triggered_planet_modifier = { potential = { exists = owner owner = { is_machine_empire = yes } } job_calculator_engineer_add = $AMOUNT$ }
triggered_planet_modifier = { potential = { exists = owner owner = { has_country_flag = fallen_empire_1 } } job_fe_archivist_add = 180 }
''',
    'jobs/farm': '''
triggered_planet_modifier = { potential = { exists = owner owner = { is_regular_empire = yes is_fallen_empire_spiritualist = no is_gestalt = no } } modifier = { job_farmer_add = $AMOUNT$ } }
triggered_planet_modifier = { potential = { exists = owner owner = { is_fallen_empire_spiritualist = yes } } modifier = { job_fe_acolyte_farm_add = $AMOUNT$ } }
triggered_planet_modifier = { potential = { exists = owner owner = { is_gestalt = yes } } modifier = { job_agri_drone_add = $AMOUNT$ } }
'''}
REG = {'authority': 'auth_democratic', 'ethics': ['ethic_egalitarian', 'ethic_materialist']}
HIVE = {'authority': 'auth_hive_mind', 'ethics': ['ethic_gestalt_consciousness']}
MACH = {'authority': 'auth_machine_intelligence', 'ethics': ['ethic_gestalt_consciousness']}


def _ev(tmp_path, key, empire):
    g = tmp_path / 'g'
    if not g.exists():
        g = _game(g, _LAB, inline=_INL)
    return building_defs.describe([key], g, empire)[key]


def test_regular_empire_gets_one_answer(tmp_path):
    r = _ev(tmp_path, 'building_lab', REG)
    assert r['jobs_added'] == {'job_physicist': 60, 'job_engineer': 60}
    assert 'jobs_conditional' not in r and r['adds_jobs'] is True and r['upkeep'] == {'energy': 2}
    assert _ev(tmp_path, 'building_farm', REG)['jobs_added'] == {'job_farmer': 200}


def test_hive_and_machine_empires(tmp_path):
    assert _ev(tmp_path, 'building_lab', HIVE)['jobs_added'] == {'job_calculator_physicist': 60}
    assert _ev(tmp_path, 'building_lab', MACH)['jobs_added'] == {'job_calculator_engineer': 60}
    assert _ev(tmp_path, 'building_farm', HIVE)['jobs_added'] == {'job_agri_drone': 200}


def test_no_empire_keeps_old_shape(tmp_path):
    r = _ev(tmp_path, 'building_lab', None)
    assert r['jobs_added'] == {} and len(r['jobs_conditional']) == 4 and r['adds_jobs'] is True
    r = _ev(tmp_path, 'building_lab', {})
    assert len(r['jobs_conditional']) == 4


def test_unknown_atom_stays_conditional(tmp_path):
    g = _game(tmp_path, '''
building_q = { triggered_planet_modifier = { potential = { owner = { is_regular_empire = yes has_tradition = tr_x } } job_clerk_add = 100 }
  triggered_planet_modifier = { potential = { owner = { is_gestalt = yes } } job_drone_add = 100 }
  planet_modifier = { job_a_add = 100 } }''')
    r = building_defs.describe(['building_q'], g, REG)['building_q']
    assert r['jobs_added'] == {'job_a': 100}
    assert [c['jobs'] for c in r['jobs_conditional']] == [{'job_clerk': 100}]
    assert r['jobs_conditional'][0]['when'].startswith('owner{')
    only = _game(tmp_path / 'o', 'building_o = { triggered_planet_modifier = { potential = { has_tradition = tr_x } job_clerk_add = 100 } }')
    assert building_defs.describe(['building_o'], only, REG)['building_o']['adds_jobs'] == 'conditional'
    none = _game(tmp_path / 'n', 'building_n = { planet_modifier = { planet_x_add = 1 } }')
    assert building_defs.describe(['building_n'], none, REG)['building_n']['adds_jobs'] is False


def test_conditional_upkeep_evaluated(tmp_path):
    g = _game(tmp_path, '''building_u = { resources = { upkeep = { energy = 1 }
 upkeep = { trigger = { owner = { is_gestalt = yes } } alloys = 5 }
 upkeep = { trigger = { owner = { is_gestalt = no } } alloys = 2 } } }''')
    assert building_defs.describe(['building_u'], g, REG)['building_u']['upkeep'] == {'energy': 1, 'alloys': 2}
    assert building_defs.describe(['building_u'], g, HIVE)['building_u']['upkeep'] == {'energy': 1, 'alloys': 5}


def _t(text, empire=None):
    from stellaris_mcp import clausewitz
    return building_defs.evaluate(clausewitz.parse_script(text), empire or REG)


def test_truth_tables_with_unknown_operand():
    T, F, U = 'is_gestalt = no', 'is_gestalt = yes', 'mystery = yes'
    assert _t(f'NOT = {{ {T} }}') is False and _t(f'NOT = {{ {F} }}') is True and _t(f'NOT = {{ {U} }}') is None
    assert _t(f'OR = {{ {T} {U} }}') is True and _t(f'OR = {{ {F} {U} }}') is None and _t(f'OR = {{ {F} {F} }}') is False
    assert _t(f'AND = {{ {F} {U} }}') is False and _t(f'AND = {{ {T} {U} }}') is None and _t(f'{T} {T}') is True
    assert _t(f'NOR = {{ {T} {U} }}') is False and _t(f'NOR = {{ {F} {U} }}') is None and _t(f'NOR = {{ {F} {F} }}') is True
    assert _t(f'NAND = {{ {F} {U} }}') is True and _t(f'NAND = {{ {T} {U} }}') is None and _t(f'NAND = {{ {T} {T} }}') is False
    # NOT with several children: NOR or NAND, only decided when both readings agree
    assert _t(f'NOT = {{ {T} {T} }}') is False and _t(f'NOT = {{ {F} {F} }}') is True and _t(f'NOT = {{ {T} {F} }}') is None


def test_atoms_and_missing_fields():
    assert _t('owner = { is_hive_empire = yes }', HIVE) is True and _t('owner = { is_hive_empire = yes }') is False
    assert _t('has_authority = auth_democratic') is True and _t('has_authority = auth_oligarchic') is False
    assert _t('is_fallen_empire = yes') is False and _t('is_fallen_empire_materialist = no') is True
    assert _t('is_wilderness_empire = no') is None and _t('is_wilderness_empire = no', {**REG, 'origin': 'origin_default'}) is True
    assert _t('is_gestalt = yes', {'authority': 'auth_democratic'}) is None
    assert _t('has_authority = auth_hive_mind', {'ethics': ['ethic_x']}) is None


def test_empire_label():
    assert building_defs.empire_label(REG) == 'regular (auth_democratic)'
    assert building_defs.empire_label(HIVE).startswith('hive')
    assert building_defs.empire_label(MACH).startswith('machine')
    assert 'not evaluated' in building_defs.empire_label(None)


@pytest.mark.skipif(not (config.GAME_DIR / 'common' / 'buildings').is_dir(), reason='game dir not present')
def test_real_files_regular_empire_one_answer():
    r = building_defs.describe(['building_research_lab_1', 'building_hydroponics_farm'], config.GAME_DIR, REG)
    assert r['building_research_lab_1']['jobs_added'] == {'job_physicist': 60, 'job_biologist': 60, 'job_engineer': 60}
    assert r['building_hydroponics_farm']['jobs_added'] == {'job_farmer': 200}
    assert 'jobs_conditional' not in r['building_hydroponics_farm']


def test_civic_the_empire_does_not_have_is_false():
    """has_valid_civic = has the civic AND it is valid (game trigger doc): without the civic it is false, with it the
    validity is still unknown; with no civics list nothing is decided."""
    emp = {'authority': 'auth_democratic', 'ethics': ['ethic_egalitarian'], 'civics': ['civic_beacon_of_liberty']}
    assert _t('has_valid_civic = civic_dystopian_society', emp) is False
    assert _t('NOT = { has_valid_civic = civic_dystopian_society }', emp) is True
    assert _t('has_valid_civic = civic_beacon_of_liberty', emp) is None
    assert _t('has_civic = civic_beacon_of_liberty', emp) is True and _t('has_civic = civic_machine_assimilator', emp) is False
    assert _t('has_civic = civic_beacon_of_liberty') is None
    assert _t('has_valid_civic = civic_dystopian_society', {'authority': 'auth_democratic', 'ethics': ['ethic_egalitarian']}) is None
    assert _t('owner = { is_regular_empire = yes NOT = { has_valid_civic = civic_dystopian_society } }', emp) is True
    assert _t('owner = { is_regular_empire = yes has_valid_civic = civic_dystopian_society }', emp) is False

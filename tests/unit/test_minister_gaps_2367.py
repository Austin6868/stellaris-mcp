"""Minister gap 2367.11 (Twax Prime): captured hive-mind species 103 was being purged (its own species_rights entry:
citizenship_purge), yet set_citizenship full said "already has citizenship_full" because the core read only the
category default. Without BioGenesis a lonely hive-mind pop may only be purged (game rule, fail texts
lonely_hive_mind_pops_kill_themselves_*), and list_species_right_options could not say so: it did not expand scripted
triggers such as is_lonely_hive_mind_pop."""
import pytest

from stellaris_mcp import actions_government, actions_species
from stellaris_mcp.clausewitz import Repeated

ME, FOUNDER, HIVE = '0', '1', '103'


class _Snap:
    def __init__(self, entry='species_rights', ctype='default', hive_rights=None):
        rights = {'species_index': int(HIVE), **(hive_rights or {'citizenship': 'citizenship_purge',
                                                                  'purge': 'purge_normal'})}
        module = {'default': {'citizenship': 'citizenship_full'},
                  'primary': {'species_index': int(FOUNDER), 'citizenship': 'citizenship_full'}}
        if entry == 'species_rights':
            module['species_rights'] = [rights]
        self.c = {'type': ctype, 'founder_species_ref': int(FOUNDER), 'owned_species_refs': [int(FOUNDER), int(HIVE)],
                  'government': {'authority': 'auth_democratic', 'civics': []}, 'ethos': {'ethics': []},
                  'modules': {'standard_species_rights_module': module}}
        self.species = {FOUNDER: {'class': 'MAM', 'traits': {'trait': ['trait_intelligent']}},
                        HIVE: {'class': 'ART', 'traits': {'trait': ['trait_hive_mind']}}}

    def country(self, _cid):
        return ME, self.c

    def player_country_id(self):
        return int(ME)

    def _section(self, name):
        return {'species_db': self.species}.get(name, {})


class _Pipe:
    def __init__(self, replies):
        self.replies, self.calls = list(replies), []

    def request(self, op, **kw):
        self.calls.append((op, kw))
        return self.replies.pop(0)


class _Ctx:
    def __init__(self, snap, pipe=None):
        self.snap, self._pipe = snap, pipe

    def snapshot(self, *_a):
        return self.snap

    def pipe(self):
        return self._pipe


SCRIPTED = {'is_lonely_hive_mind_pop': {'has_trait': 'trait_hive_mind', 'from': {'is_hive_empire': 'no'}},
            'has_biogenesis_dlc': {'always': 'no'},
            'needs_param': {'has_trait': '$T$'}}


def test_expansion_yes_is_and_no_is_nand_and_dlc_triggers_stay():
    out = actions_species._expand_scripted({'is_lonely_hive_mind_pop': 'no', 'has_biogenesis_dlc': 'yes',
                                            'needs_param': 'yes'}, SCRIPTED)
    assert out['NAND'] == SCRIPTED['is_lonely_hive_mind_pop']
    assert out['has_biogenesis_dlc'] == 'yes' and out['needs_param'] == 'yes'
    two = actions_species._expand_scripted({'is_lonely_hive_mind_pop': 'yes', 'AND': {'has_trait': 'x'}}, SCRIPTED)
    assert isinstance(two['AND'], Repeated) and len(two['AND']) == 2  # duplicate keys keep both bodies


def test_country_scope_bodies_are_not_expanded():
    out = actions_species._expand_scripted({'from': {'is_lonely_hive_mind_pop': 'yes'}}, SCRIPTED)
    assert out['from'] == {'is_lonely_hive_mind_pop': 'yes'}


def test_lonely_hive_mind_pop_gets_the_games_fail_text():
    t = actions_species._SpeciesTriggers(_Snap(), HIVE)
    allow = actions_species._expand_scripted({'custom_tooltip': {
        'fail_text': 'lonely_hive_mind_pops_kill_themselves_citizenship',
        'NOT': {'is_lonely_hive_mind_pop': 'yes'}}}, SCRIPTED)
    assert t.block(allow) is False
    assert t.fails == ['lonely_hive_mind_pops_kill_themselves_citizenship']
    assert actions_species._SpeciesTriggers(_Snap(), FOUNDER).block(allow) is True


def test_if_else_if_else_chain():
    t = actions_species._SpeciesTriggers(_Snap(), HIVE)
    chain = {'if': {'limit': {'has_trait': 'trait_intelligent'}, 'always': 'no'},
             'else_if': {'limit': {'has_trait': 'trait_hive_mind'}, 'always': 'yes'}, 'else': {'always': 'no'}}
    assert t.block(chain) is True
    assert actions_species._SpeciesTriggers(_Snap(), FOUNDER).block(chain) is False
    t.unknown.clear()
    assert t.block({'if': {'limit': {'has_trait': 'trait_nobody'}, 'always': 'yes'}, 'else': {'always': 'no'}}) is False
    two_ifs = {'if': Repeated([{'limit': {'always': 'yes'}}, {'limit': {'always': 'no'}}]), 'else': {'always': 'no'}}
    assert t.block(two_ifs) is None  # the parsed dict lost which if the else belongs to


@pytest.mark.parametrize('ctype,want_default,want_fe', [('default', True, False), ('fallen_empire', False, True),
                                                       ('awakened_fallen_empire', False, True)])
def test_country_type_atoms(ctype, want_default, want_fe):
    ct = actions_government._CountryTriggers(_Snap(ctype=ctype))
    assert ct.atom('is_country_type', 'default') is want_default
    assert ct.atom('is_fallen_empire', 'yes') is want_fe


def test_own_entry_wins_over_default():
    rights, src = actions_species._rights_of(_Snap().c, HIVE)
    assert src == 'species_rights' and rights['citizenship'] == 'citizenship_purge'
    rights, src = actions_species._rights_of(_Snap(entry='default').c, HIVE)
    assert src == 'default' and rights['citizenship'] == 'citizenship_full'


def test_old_core_is_refused_for_a_species_with_its_own_entry():
    pipe = _Pipe([{'game_ok': False, 'output': 'species 103 already has citizenship_full'}])
    out = actions_species._send_right(_Ctx(_Snap(), pipe), HIVE, 'citizenship_full', 'species_rights',
                                      'citizenship_purge', dry_run=False)
    assert out['ok'] is False and 'core reload' in out['output']
    assert [kw['dry_run'] for _, kw in pipe.calls] == [True]  # only the probe went out


def test_new_core_probe_then_apply():
    pipe = _Pipe([{'game_ok': True, 'output': 'game accepts species right purge_displacement for species 103 '
                   '(slot +0x30, own settings)'},
                  {'game_ok': True, 'output': 'posted species right purge_displacement for species 103 (slot +0x30, own settings)'}])
    out = actions_species._send_right(_Ctx(_Snap(), pipe), HIVE, 'purge_displacement', 'species_rights',
                                      'purge_normal', dry_run=False)
    assert out['ok'] is True and [kw['dry_run'] for _, kw in pipe.calls] == [True, False]


def test_default_reading_core_with_own_entry_sends_nothing():
    pipe = _Pipe([{'game_ok': True, 'output': 'game accepts species right x for species 103 (slot +0x30, default settings)'}])
    out = actions_species._send_right(_Ctx(_Snap(), pipe), HIVE, 'purge_displacement', 'species_rights',
                                      'purge_normal', dry_run=False)
    assert out['ok'] is False and len(pipe.calls) == 1


def test_already_has_while_save_differs_is_a_readback_conflict():
    pipe = _Pipe([{'game_ok': False, 'output': 'species 103 already has citizenship_full'}])
    out = actions_species._send_right(_Ctx(_Snap(entry='default'), pipe), HIVE, 'citizenship_full', 'default',
                                      'citizenship_purge', dry_run=True)
    assert 'readback_conflict' in out and 'core reload' in out['readback_conflict']


def test_set_citizenship_already_in_state_from_the_save(monkeypatch):
    monkeypatch.setattr(actions_species, '_right_defs', lambda: {'citizenship': {
        'citizenship_purge': {'potential': None, 'allow': None, 'dlc_ok': True, 'requires_dlc': None}}})
    out = actions_species._set_citizenship(_Ctx(_Snap(), _Pipe([])), HIVE, 'purge', dry_run=True)
    assert out['ok'] is True and out['already_in_state'] is True


def test_set_citizenship_reports_the_game_files_refusal(monkeypatch):
    allow = actions_species._expand_scripted({'custom_tooltip': {
        'fail_text': 'lonely_hive_mind_pops_kill_themselves_citizenship', 'NOT': {'is_lonely_hive_mind_pop': 'yes'}}},
        SCRIPTED)
    monkeypatch.setattr(actions_species, '_right_defs', lambda: {'citizenship': {
        'citizenship_full': {'potential': None, 'allow': allow, 'dlc_ok': True, 'requires_dlc': None}}})
    out = actions_species._set_citizenship(_Ctx(_Snap(), _Pipe([])), HIVE, 'full', dry_run=True)
    assert out['ok'] is False and 'lonely_hive_mind_pops_kill_themselves_citizenship' in out['output']

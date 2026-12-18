"""Localisation lines with a trailing `# comment` were dropped by the loader (1261 English keys, 2026-12-17), so
names built from them showed the raw key: 'Inari Society_Name' instead of 'Inari Society'."""
import pytest

from stellaris_mcp import localisation as L


@pytest.mark.parametrize('line, key, text', [
    (' Civilization:0 "Civilization"', 'Civilization', 'Civilization'),
    (' Society_Name:0 "Society" #Like a group of people, not the research', 'Society_Name', 'Society'),
    (' APOCALYPSE_TITLE: "Apocalypse" # Do not translate', 'APOCALYPSE_TITLE', 'Apocalypse'),
    (' x.desc:1 "He said "no" # twice"', 'x.desc', 'He said "no" # twice'),
    (' y:0 "Hash # inside" # and a comment', 'y', 'Hash # inside'),
    (' z:0 "ends here"   ', 'z', 'ends here'),
    (" NAME_Jackson's_Planet:0 \"Jackson's Planet\" #planet", "NAME_Jackson's_Planet", "Jackson's Planet"),
])
def test_line_is_parsed(line, key, text):
    m = L._LINE.match(line)
    assert m and (m.group(1), m.group(2)) == (key, text)


@pytest.mark.parametrize('line', ['l_english:', ' # Society_Name:0 "Society"', '', ' key_without_text:0'])
def test_non_entries_are_skipped(line):
    assert not L._LINE.match(line)


def test_name_part_with_a_commented_line_renders(monkeypatch):
    monkeypatch.setattr(L, 'table', lambda language=None: {
        k: t for k, t in (L._LINE.match(s).groups() for s in (
            ' Society_Name:0 "Society" #Like a group of people, not the research', ' Inari:0 "Inari"'))})
    name = {'key': '%ADJECTIVE%', 'variables': [{'key': 'adjective', 'value': {'key': 'Inari'}},
                                                {'key': '1', 'value': {'key': 'Society_Name'}}]}
    assert L.render(name) == 'Inari Society'


def test_text_that_points_at_another_key_is_followed(monkeypatch):
    """NAME_Lone_Defender_country:0 "$NAME_Lone_Defender_planet$": the country showed the raw reference."""
    tab = {'A_country': '$A_planet$', 'A_planet': 'Baloryz', 'loop_a': '$loop_b$', 'loop_b': '$loop_a$',
           'with_var': '$who$ of $A_planet$'}
    monkeypatch.setattr(L, 'table', lambda language=None: tab)
    assert L.render({'key': 'A_country'}) == 'Baloryz'
    assert L.render({'key': 'with_var', 'variables': [{'key': 'who', 'value': {'key': 'A_planet'}}]}) == 'Baloryz of Baloryz'
    assert L.render({'key': 'missing', 'variables': []}) == 'missing'
    assert '$' in L.render({'key': 'loop_a'})  # a reference cycle ends, it does not hang


_SEQ_TABLE = {
    'HUMAN1_FLEET': '$ORD$ Fleet', 'SHIP_R': 'Unit $R$', 'PAD': 'Wing $CC$', 'ZERO': '$ORD0$ Guard', 'HEXN': 'Node $HEX$',
    # the game's own number rules (name_system_l_english.yml): never text to paste into a name
    'C': '(100?:(0 1 2 3 4 5 6 7 8 9); 10?:(0 1 2 3 4 5 6 7 8 9); 1:(0 1 2 3 4 5 6 7 8 9))',
    'CC': '(100?:(0 1 2 3 4 5 6 7 8 9); 10:(0 1 2 3 4 5 6 7 8 9); 1:(0 1 2 3 4 5 6 7 8 9))',
    'R': '(100?:(| C CC CCC CD D DC DCC DCCC CM); 10?:(| X XX XXX XL L LX LXX LXXX XC); 1:(| I II III IV V VI VII VIII IX))',
    'HEX': '-1, (256:(0 1 2 3 4 5 6 7 8 9 a b c d e f); 16:(0 1 2 3 4 5 6 7 8 9 a b c d e f); 1:(0 1 2 3 4 5 6 7 8 9 a b c d e f))',
    'ORD': 'n100+10+(0-9):$C$th, n10+1:$C$st, n10+2:$C$nd, n10+3:$C$rd, def:$C$th',
    'ORD0': '-1, n100+10+(0-9):$C$th, n10+1:$C$st, n10+2:$C$nd, n10+3:$C$rd, def:$C$th',
}


def _seq(fmt, num):
    return {'key': '%SEQ%', 'variables': [{'key': 'fmt', 'value': {'key': fmt}}, {'key': 'num', 'value': {'key': str(num)}}]}


@pytest.mark.parametrize(('fmt', 'num', 'text'), [
    ('HUMAN1_FLEET', 3, '3rd Fleet'), ('HUMAN1_FLEET', 12, '12th Fleet'), ('HUMAN1_FLEET', 21, '21st Fleet'),
    ('SHIP_R', 14, 'Unit XIV'), ('PAD', 7, 'Wing 07'), ('ZERO', 2, '1st Guard'), ('HEXN', 27, 'Node 01a'),
])
def test_numbered_name_gets_its_number_not_the_games_number_rule(monkeypatch, fmt, num, text):
    """Minister 2227.12: the vacancy hook printed "n100+10+(0-9):(100?:(0 1 2 ...th Fleet" for the 3rd Fleet. `$ORD$` in
    a fleet's name format is a number placeholder, but ORD / C / R are also localisation keys (the number rules), and
    the pass that follows `$OTHER_KEY$` references pasted the rule in before the number was."""
    monkeypatch.setattr(L, 'table', lambda language=None: _SEQ_TABLE)
    assert L.render(_seq(fmt, num)) == text

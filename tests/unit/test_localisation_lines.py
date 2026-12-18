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

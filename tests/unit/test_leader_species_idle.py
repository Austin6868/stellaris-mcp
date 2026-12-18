"""list_leaders: rows carry the leader's species (id, readable name, class); the ruler (no location, no council_location
in the save) is never reported idle."""
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))

from stellaris_mcp import actions_leaders, config, localisation  # noqa: E402


def _snap(species_db=None):
    sections = {'species_db': species_db or {}, 'planets': {'planet': {}}}
    return SimpleNamespace(_section=lambda k: sections.get(k, {}))


def test_the_installed_game_is_hidden_from_the_unit_tests():
    """CI has no game: a test that read the installed localisation passed here and failed there for seven pushes."""
    assert not config.GAME_DIR.exists()


def test_leader_row_has_species_name_and_class(monkeypatch):
    monkeypatch.setattr(localisation, 'table', lambda *a: {'PRESCRIPTED_species_name_humans1': 'Human'})
    s = _snap({'77': {'name': {'key': 'PRESCRIPTED_species_name_humans1'}, 'class': 'HUM'}})
    row = actions_leaders._leader_row(s, '5', {'class': 'scientist', 'level': '3', 'species': '77'})
    assert row['species_id'] == 77 and row['species'] == 'Human' and row['species_class'] == 'HUM'


def test_unknown_species_gives_id_and_none():
    row = actions_leaders._leader_row(_snap(), '5', {'class': 'official', 'species': '999'})
    assert row['species_id'] == 999 and row['species'] is None and row['species_class'] is None


def test_leader_without_species_field():
    row = actions_leaders._leader_row(_snap(), '5', {'class': 'official'})
    assert row['species_id'] is None and row['species'] is None


def test_ruler_is_never_idle():
    s = _snap()
    bare = {'class': 'scientist'}  # no location, no council_location: the ruler as stored
    assert actions_leaders._is_idle(s, bare, None, True) is False
    assert actions_leaders._is_idle(s, bare, None, False) is True
    assert actions_leaders._is_idle(s, bare, '33', False) is False

"""watchlist_add: a free-text `check` used to be refused with a Chinese-only message (minister report, 2026-12-17).
It is now kept as a plain reminder and the result says it is not evaluated; a malformed dict gets an English error."""
import pytest

from stellaris_mcp import watchlist


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist, 'STORE', tmp_path / 'watchlist.json')
    return tmp_path / 'watchlist.json'


def test_free_text_check_becomes_a_plain_reminder(store):
    item = watchlist.add('Fareen observation post', 'when the Fareen reach the atomic age', None, '2225.05.01')
    assert item['check'] is None
    assert 'when the Fareen reach the atomic age' in item['note'] and 'Fareen observation post' in item['note']
    assert 'not evaluated' in item['not_evaluated']
    assert watchlist.load()[0]['note'] == item['note']


def test_structured_check_is_kept(store):
    item = watchlist.add('alloys', {'check': 'stockpile', 'resource': 'alloys', 'below': 100})
    assert item['check']['check'] == 'stockpile' and 'not_evaluated' not in item


def test_unknown_kind_is_refused_in_english(store):
    with pytest.raises(ValueError) as e:
        watchlist.add('x', {'check': 'vibes'})
    msg = str(e.value)
    assert msg.isascii() and 'runway' in msg and 'vibes' in msg
    assert not store.exists()


def test_dict_without_kind_is_refused_in_english(store):
    with pytest.raises(ValueError) as e:
        watchlist.add('x', {'resource': 'alloys'})
    assert str(e.value).isascii() and "'check'" in str(e.value)

"""A watchlist entry could only be deleted and added again, which lost its id and its start date."""
import pytest

from stellaris_mcp import watchlist


@pytest.fixture
def store(tmp_path, monkeypatch):
    monkeypatch.setattr(watchlist, 'STORE', tmp_path / 'watchlist.json')
    watchlist.add('alloys', {'check': 'stockpile', 'resource': 'alloys', 'below': 100}, '2300.01.01', '2290.01.01')
    watchlist.add('other', None, None, '2291.01.01')


def test_only_the_given_fields_change(store):
    it = watchlist.edit(1, until='2310.01.01')
    assert (it['id'], it['note'], it['check']['below'], it['until'], it['added_date']) == (1, 'alloys', 100, '2310.01.01', '2290.01.01')
    it = watchlist.edit(1, note='alloys low', check={'check': 'stockpile', 'resource': 'alloys', 'below': 500})
    assert it['note'] == 'alloys low' and it['check']['below'] == 500 and it['until'] == '2310.01.01'
    assert [i['id'] for i in watchlist.load()] == [1, 2] and watchlist.load()[0] == it


def test_none_clears_the_date_or_the_check(store):
    it = watchlist.edit(1, until='none', check='none')
    assert it['until'] is None and it['check'] is None and it['note'] == 'alloys'


def test_a_bad_check_an_unknown_id_and_an_empty_edit_change_nothing(store):
    before = watchlist.load()
    for kw in ({'item_id': 1, 'check': {'check': 'vibes'}}, {'item_id': 9, 'note': 'x'}, {'item_id': 1}):
        with pytest.raises(ValueError):
            watchlist.edit(**kw)
    assert watchlist.load() == before


def test_a_free_text_check_is_kept_as_a_reminder(store):
    it = watchlist.edit(1, check='when it feels low')
    assert it['check'] is None and 'when it feels low' in it['note'] and 'not evaluated' in it['not_evaluated']
    it = watchlist.edit(1, check={'check': 'stockpile', 'resource': 'alloys', 'below': 1})
    assert 'not_evaluated' not in it

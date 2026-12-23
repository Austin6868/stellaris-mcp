"""2385: watch ids were max+1, so removing the newest entry and adding one handed out the same id again;
an older instruction about that id then removed the new rule. Ids are never reused now."""
import json

import pytest

from stellaris_mcp import watchlist


@pytest.fixture
def store(tmp_path, monkeypatch):
    p = tmp_path / 'watchlist.json'
    monkeypatch.setattr(watchlist, 'STORE', p)
    return p


def test_removed_newest_id_is_not_reused(store):
    a = watchlist.add('a')
    b = watchlist.add('b')
    assert watchlist.remove(b['id'])
    c = watchlist.add('c')
    assert (a['id'], b['id'], c['id']) == (1, 2, 3)


def test_old_file_without_counter_retires_its_max_id(store):
    store.write_text(json.dumps({'items': [{'id': 307, 'note': 'x'}, {'id': 308, 'note': 'y'}]}), encoding='utf-8')
    assert watchlist.remove(308)
    assert watchlist.add('unity rule')['id'] == 309
    assert json.loads(store.read_text('utf-8'))['next_id'] == 310


def test_edit_keeps_the_counter(store):
    watchlist.add('a')
    b = watchlist.add('b')
    watchlist.remove(b['id'])
    watchlist.edit(1, note='a2')
    assert watchlist.add('c')['id'] == 3

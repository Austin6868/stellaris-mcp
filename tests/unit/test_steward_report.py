"""steward_report: add / show / peek / all, summary line, cap, corrupt file."""
import json
import sys
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[2] / '.claude' / 'skills' / 'stellaris-minister' / 'scripts'
sys.path.insert(0, str(SCRIPTS))
import steward_report as SR  # noqa: E402


def point(monkeypatch, tmp_path):
    monkeypatch.setattr(SR, 'REPORT_FILE', tmp_path / 'steward_report.json')
    monkeypatch.setattr(SR, 'STATE_FILE', tmp_path / 'tick_state.json')
    return tmp_path


def run(*argv):
    return SR.main(list(argv))


def test_add_defaults_date_from_newest_snapshot(monkeypatch, tmp_path):
    point(monkeypatch, tmp_path)
    (tmp_path / 'tick_state.json').write_text(json.dumps({'history': [{'date': '2231.01.01'}, {'date': '2231.03.01'}]}), encoding='utf-8')
    run('add', 'order', 'built station', '--result', 'accepted')
    e = SR.load()[0]
    assert e['date'] == '2231.03.01' and e['kind'] == 'order' and e['result'] == 'accepted' and e['time'] and e['read'] is False
    run('add', 'note', 'x', '--date', '2231.05.05', '--who', 'sub1')
    assert SR.load()[1]['date'] == '2231.05.05' and SR.load()[1]['who'] == 'sub1'


def test_add_without_state_file_has_empty_date(monkeypatch, tmp_path):
    point(monkeypatch, tmp_path)
    run('add', 'note', 'hi')
    assert SR.load()[0]['date'] == ''


def test_show_groups_marks_read_and_peek_does_not(monkeypatch, tmp_path, capsys):
    point(monkeypatch, tmp_path)
    run('add', 'note', 'a note', '--date', '2231.01.01')
    run('add', 'order', 'ok order', '--result', 'accepted', '--date', '2231.01.02')
    run('add', 'order', 'bad order', '--result', 'refused', '--date', '2231.01.03')
    run('add', 'escalation', 'help', '--date', '2231.01.04')
    capsys.readouterr()
    run('show', '--peek')
    out = capsys.readouterr().out
    assert out.index('ESCALATIONS') < out.index('ORDERS refused') < out.index('ORDERS accepted') < out.index('NOTES')
    assert all(not e['read'] for e in SR.load())
    run('show')
    capsys.readouterr()
    assert all(e['read'] for e in SR.load())
    run('show')
    assert 'nothing to show' in capsys.readouterr().out
    run('show', '--all')
    assert 'a note' in capsys.readouterr().out


def test_summary_line_counts(monkeypatch, tmp_path):
    point(monkeypatch, tmp_path)
    assert SR.summary_line([]) is None
    es = []
    for d, kind, res in [('2231.02.03', 'order', 'accepted')] * 5 + [('2231.11.02', 'order', 'refused'), ('2231.05.05', 'escalation', None),
                                                                  ('2231.06.06', 'note', None), ('2231.06.07', 'note', None)]:
        es = SR.add_entry(es, kind, 't', res, d)
    assert SR.summary_line(es) == ('STEWARD REPORT unread: 2231.02.03..2231.11.02, 6 orders (1 refused), 1 escalation, 2 notes '
                                   '-> steward_report.py show')
    for e in es:
        e['read'] = True
    assert SR.summary_line(es) is None


def test_cap_drops_oldest_read_first():
    es = []
    for i in range(SR.CAP + 5):
        es = SR.add_entry(es, 'note', f'n{i}')
        if i < 3:
            es[-1]['read'] = True
    assert len(es) == SR.CAP
    texts = [e['text'] for e in es]
    # the three read ones went first, then the oldest unread
    assert 'n0' not in texts and 'n1' not in texts and 'n2' not in texts and 'n3' not in texts and 'n4' not in texts and 'n5' in texts


def test_corrupt_file_is_tolerated(monkeypatch, tmp_path):
    point(monkeypatch, tmp_path)
    (tmp_path / 'steward_report.json').write_text('[{oops', encoding='utf-8')
    assert SR.load() == []
    run('add', 'note', 'fresh')
    assert len(SR.load()) == 1
    assert not list(tmp_path.glob('*.tmp'))

"""Minister 2264 (campaign 9): a subject of a neighbour pledged secret fealty to us in an Ok-only diplomacy window. The event
watcher never said so, list_diplo_windows gave -1 for both parties (the action was already freed), the war options never
tried the allegiance war goal and no tool showed who had pledged to us. The pledge was withdrawn before anyone noticed."""
import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(ROOT / 'tools'))

from stellaris_mcp import actions_diplomacy, actions_lifecycle, actions_war  # noqa: E402


def win(seq, open_=1, frm=5, to=0, status=-1, key=0):
    return {'seq': seq, 'open': open_, 'from': frm, 'to': to, 'status': status, 'key': key, 'action_vtbl_rva': 0x10}


class Snap:
    """We are 0. Country 5 is a subject of 6 and pledged to us; 7 is a subject of 6 without a pledge; 8 pledged to 7
    (none of our business: never shown)."""
    date = '2264.07.01'
    path = None

    def __init__(self, pledged=True, our_overlord=None):
        def rel(to, **kw):
            return {'relation': [{'country': to, 'contact': 'yes', **kw}]}
        self.C = {'0': {'name': {'key': 'Us'}, 'relations_manager': rel(5)},
                  '5': {'name': {'key': 'Jess'}, 'overlord': 6,
                        'relations_manager': rel(0, **({'secret_fealty': 'yes'} if pledged else {}))},
                  '6': {'name': {'key': 'Thari'}, 'subjects': [5, 7], 'relations_manager': rel(0)},
                  '7': {'name': {'key': 'Other'}, 'overlord': 6, 'relations_manager': rel(0)},
                  '8': {'name': {'key': 'Far'}, 'overlord': 6, 'relations_manager': rel(7, secret_fealty='yes')}}
        if our_overlord is not None:
            self.C['0']['overlord'] = our_overlord

    def countries(self):
        return self.C

    def country(self, cid):
        cid = '0' if cid is None else str(cid)
        return cid, self.C[cid]

    def player_country_id(self):
        return '0'

    def known_country_ids(self):
        return {'0', '5', '6', '7', '8'}

    def _section(self, name):
        return {}

    def _military_power(self, x):
        return 1.0


class Pipe:
    def __init__(self, windows=(), ok_goals=()):
        self.windows, self.ok_goals, self.tried = list(windows), set(ok_goals), []

    def request(self, op, **kw):
        if op == 'diplo_windows':
            return {'ok': True, 'windows': [dict(w) for w in self.windows]}
        if op == 'lifecycle_status':
            return {'ok': True, 'output': json.dumps({'state': 'in_game', 'paused': True})}
        if op == 'declare_war':
            assert kw['dry_run'] is True
            self.tried.append(kw['war_goal'])
            ok = kw['war_goal'] in self.ok_goals
            why = {'wg_a': 'Never', 'wg_b': 'Truce until 2270.01.01'}.get(kw['war_goal'], '(no reason text)')
            return {'game_ok': ok, 'output': '' if ok else 'game rejected the proposal: ' + why}
        raise AssertionError(op)


class Ctx:
    def __init__(self, pipe, snap=None):
        self._p, self._s = pipe, snap or Snap()

    def pipe(self):
        return self._p

    def snapshot(self, max_age_s=0):
        return self._s


@pytest.fixture(autouse=True)
def names(monkeypatch):
    monkeypatch.setattr(actions_diplomacy, 'action_vtbl_names', lambda: {'0x10': 'Pledge Secret Fealty'})


# ---- the window list names both sides ----

def test_window_rows_name_the_countries():
    r = actions_diplomacy._list_diplo_windows(Ctx(Pipe([win(1)])))['windows'][0]
    assert r['action'] == 'Pledge Secret Fealty' and r['from_name'] == 'Jess' and r['to_name'] == 'Us'
    assert r['pending_answer'] is False


def test_window_without_parties_is_not_given_a_name():
    r = actions_diplomacy._list_diplo_windows(Ctx(Pipe([win(1, frm=-1, to=-1)])))['windows'][0]
    assert r['from_name'] is None and r['to_name'] is None


def test_the_hook_keeps_the_fields_it_saw_when_the_window_opened():
    """The game frees the action of an Ok-only window: reading it when the list is asked for gives nothing."""
    cpp = (ROOT / 'native/src/diplo_view.cpp').read_text(encoding='utf-8')
    det = cpp[cpp.index('__fastcall open_detour('):]
    det = det[:det.index('\n}\n')]
    assert det.index('read_fields(') < det.index('g_orig('), 'the action has to be read before the game may free it'
    assert re.search(r'live\s*\?', cpp[cpp.index('std::string list_json()'):]), 'the list falls back to the kept fields'


# ---- the watcher ----

def seen_lines(monkeypatch, capsys, rounds, argv=(), kind='diplo_window', pipe=Pipe):
    """Run the watcher over a list of (boot, windows); returns the diplo lines per round."""
    import watch_events
    monkeypatch.setattr(sys, 'argv', ['watch_events.py', *argv])
    monkeypatch.setattr(watch_events, 'our_snapshot', lambda: Snap())
    monkeypatch.setattr(watch_events, 'load_cursor', lambda: None)
    monkeypatch.setattr(watch_events, 'save_cursor', lambda *a: None)
    out = []

    class Client(pipe):
        def __init__(self, **kw):
            super().__init__()
            self.n = -1

        def wait_events(self, after, timeout_ms=0):
            lines = [json.loads(x) for x in capsys.readouterr().out.splitlines()]
            if self.n >= 0:
                out.append([x for x in lines if x['type'] == kind])
            self.n += 1
            if self.n >= len(rounds):
                raise KeyboardInterrupt
            self.boot, self.windows = rounds[self.n]
            return {'boot': self.boot, 'last_seq': 0, 'events': []}

        def request(self, op, **kw):
            if op in ('list_popups', 'empire_stats', 'research_queues'):
                return {}
            return super().request(op, **kw)

    monkeypatch.setattr(watch_events, 'PipeClient', Client)
    with pytest.raises(KeyboardInterrupt):
        watch_events.main()
    return out


def test_watcher_reports_a_new_window_once(monkeypatch, capsys):
    r = seen_lines(monkeypatch, capsys, [(1, []), (1, [win(1)]), (1, [win(1)]), (1, [win(1, 0), win(2, status=1, key=99)])])
    assert [len(x) for x in r] == [0, 1, 0, 1]
    a, b = r[1][0], r[3][0]
    assert a['action'] == 'Pledge Secret Fealty' and a['from'] == 5 and a['from_name'] == 'Jess' and a['open'] is True
    assert 'close_diplo_window' in a['note'] and 'list_war_options' in a['note']
    assert b['pending_answer'] is True and 'answer_proposal' in b['note'] and b['key'] == 99


def test_watcher_reports_a_window_that_closed_between_two_looks(monkeypatch, capsys):
    """The user may click Ok first; the minister still has to hear of it."""
    r = seen_lines(monkeypatch, capsys, [(1, []), (1, [win(1, 0)])])
    assert len(r[1]) == 1 and r[1][0]['open'] is False


def test_watcher_start_tells_only_what_is_still_open(monkeypatch, capsys):
    """Old closed windows are history; one still open blocks the game and is always worth a line."""
    assert [x['seq'] for x in seen_lines(monkeypatch, capsys, [(1, [win(1, 0), win(2)])])[0]] == [2]


class Pending(Pipe):
    """One proposal from 5 to us (key 88) waits for an answer, one of ours (key 89) waits for theirs."""
    def request(self, op, **kw):
        if op == 'diplo_pending':
            return {'pending': [{'key': 88, 'vtbl_rva': '0x10'}, {'key': 89, 'vtbl_rva': '0x10'}]}
        return super().request(op, **kw)


@pytest.fixture
def directions(monkeypatch):
    monkeypatch.setattr(actions_diplomacy, '_proposal_direction',
                        lambda row, me: {'awaiting_us': row['key'] == 88, 'proposer': 5 if row['key'] == 88 else 0})


def test_a_proposal_without_a_window_is_listed(directions):
    """Minister 2265: an embassy proposal waited for an answer, no window ever opened for it and nothing said so."""
    r = actions_diplomacy._list_diplo_windows(Ctx(Pending([win(1, 0, key=88), win(2)])))
    assert [(p['key'], p['proposer']) for p in r['pending_without_window']] == [(88, 5)]
    assert actions_diplomacy._list_diplo_windows(Ctx(Pending([win(1, status=1, key=88)])))['pending_without_window'] == []
    assert actions_diplomacy._list_diplo_windows(Ctx(Pipe([win(1)])))['pending_without_window'] == []     # table unreadable


def test_watcher_tells_of_a_proposal_without_a_window_once(directions, monkeypatch, capsys):
    here = (1, [win(1, status=1, key=88)])
    kw = {'kind': 'diplo_proposal', 'pipe': Pending}
    r = seen_lines(monkeypatch, capsys, [(1, []), (1, []), (1, []), (1, [])], **kw)
    assert [len(x) for x in r] == [0, 1, 0, 0]
    assert r[1][0]['key'] == 88 and r[1][0]['proposer'] == 5 and 'answer_proposal' in r[1][0]['note']
    # its window opens a moment later: the window's own line is enough
    assert [len(x) for x in seen_lines(monkeypatch, capsys, [(1, []), here, here], **kw)] == [0, 0, 0]


def test_watcher_counts_from_one_again_after_a_core_reload(monkeypatch, capsys):
    r = seen_lines(monkeypatch, capsys, [(1, [win(1, 0), win(2, 0)]), (2, []), (2, [win(1)])])
    assert [len(x) for x in r] == [0, 0, 1]


# ---- the month wait ----

def test_status_lists_the_open_windows():
    st = actions_lifecycle._lifecycle_status(Ctx(Pipe([win(1, 0), win(2)])))
    assert [(w['seq'], w['action'], w['from_name']) for w in st['open_diplo_windows']] == [(2, 'Pledge Secret Fealty', 'Jess')]
    assert actions_lifecycle._lifecycle_status(Ctx(Pipe()))['open_diplo_windows'] == []


def test_status_does_not_guess_the_windows():
    class Old(Pipe):
        def request(self, op, **kw):
            if op == 'diplo_windows':
                raise RuntimeError('unknown op')
            return super().request(op, **kw)
    assert actions_lifecycle._lifecycle_status(Ctx(Old()))['open_diplo_windows'] is None


def test_month_wait_names_the_open_windows():
    p = ROOT / '.claude/skills/stellaris-minister/scripts/wait_month.py'
    spec = importlib.util.spec_from_file_location('wm_diplo', p)
    wm = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(wm)
    w = [{'seq': 2, 'action': 'Pledge Secret Fealty', 'from_name': 'Jess', 'pending_answer': False}]
    line = wm.end_line('2250.1.2', '2250.4.3', '', 0, w)
    assert 'Pledge Secret Fealty' in line and 'Jess' in line and 'list_diplo_windows' in line
    assert wm.end_line('2250.1.2', '2250.4.3', '', 0, None) == 'paused 2250.1.2 -> 2250.4.3'
    assert re.search(r'end_line\([^\n]*windows', p.read_text(encoding='utf-8').split('async def main')[1])


# ---- who pledged to us ----

def test_pledges_to_us_and_nobody_elses():
    assert actions_diplomacy.fealty_to_us(Snap()) == [
        {'country_id': 5, 'name': 'Jess', 'overlord_id': 6, 'overlord': 'Thari'}]
    assert actions_diplomacy.fealty_to_us(Snap(pledged=False)) == []


def test_standing_shows_the_pledge():
    r = actions_diplomacy._list_diplomatic_standing(Ctx(Pipe()))
    assert [x['country_id'] for x in r['secret_fealty_to_us']] == [5]


# ---- war options ----

DEFS = {g: {'requires_dlc': None, 'dlc_ok': True} for g in ('wg_a', 'wg_b', 'wg_c', 'wg_allegiance')}
DEFS['wg_dlc'] = {'requires_dlc': ['x'], 'dlc_ok': False}


def test_war_options_try_every_goal_of_the_game_files(monkeypatch):
    monkeypatch.setattr(actions_war, '_war_goal_defs', lambda: DEFS)
    p = Pipe(ok_goals=['wg_allegiance'])
    r = actions_war._list_war_options(Ctx(p), 6)
    assert set(p.tried) == {'wg_a', 'wg_b', 'wg_c', 'wg_allegiance'}
    assert r['can_declare_with'] == ['wg_allegiance']
    assert r['cannot'] == {'Truce until 2270.01.01': ['wg_b']}       # only refusals that say something
    assert r['refused_without_reason_n'] == 2
    assert [x['country_id'] for x in r['subjects_pledged_to_us']] == [5]


def test_war_options_say_when_no_goal_could_be_read(monkeypatch):
    monkeypatch.setattr(actions_war, '_war_goal_defs', dict)
    with pytest.raises(ValueError, match='war_goals'):
        actions_war._list_war_options(Ctx(Pipe()), 6)


@pytest.mark.game_files
def test_the_game_files_have_the_allegiance_goal():
    assert 'wg_allegiance' in actions_war._war_goal_defs()


def test_war_options_group_one_reason_and_cut_a_trigger_tree(monkeypatch):
    pact = 'We must break our Defensive Pact before we can declare war on them.'
    tree = 'All must be true ' * 60
    says = {'wg_a': pact, 'wg_b': pact + ' Never', 'wg_c': tree, 'wg_allegiance': 'Never'}

    class P(Pipe):
        def request(self, op, **kw):
            if op == 'declare_war':
                return {'game_ok': False, 'output': 'game rejected the proposal: ' + says[kw['war_goal']]}
            return super().request(op, **kw)
    monkeypatch.setattr(actions_war, '_war_goal_defs', lambda: DEFS)
    r = actions_war._list_war_options(Ctx(P()), 6)
    assert r['cannot'][pact] == ['wg_a', 'wg_b']
    assert all(len(k) < 170 for k in r['cannot']) and len(r['cannot']) == 2
    assert r['refused_without_reason_n'] == 1
    says.update(wg_c=pact + ' ' + tree, wg_allegiance=pact)
    assert actions_war._list_war_options(Ctx(P()), 6)['cannot'] == {pact: 'every war goal'}

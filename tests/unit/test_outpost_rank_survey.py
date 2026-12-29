"""rank_outpost_targets ranked Dultauri (system 373) 2nd with reachable true, and the real order came back "The Dultauri system is
not fully surveyed" (minister, campaign 10, 2216.04). Systems still unsurveyed for us leave `targets` for `needs_survey`, and
the next system fills the place."""
from stellaris_mcp import actions_expansion as X


class _Pipe:
    def __init__(self, answers):
        self.answers, self.asked = answers, []

    def build_outpost(self, fid, sid, dry_run=False):
        assert dry_run
        self.asked.append(sid)
        return self.answers.get(sid, {'game_ok': True, 'output': 'ok'})


def _row(sid, score, **kw):
    return {'system_id': sid, 'system': f'S{sid}', 'jumps': 1, 'value_score': score, 'unsurveyed_planets': 0,
            'unsurveyed_is_minimum': False, 'first_surveyed_by_other_empire': 0, 'survey_complete_per_game': None,
            'survey_in_progress': [], **kw}


def test_dry_run_survey_refusal_moves_the_row_and_the_next_fills_in():
    pipe = _Pipe({373: {'game_ok': False, 'output': 'The Dultauri system is not fully surveyed.'}})
    rows = [_row(100, 9), _row(373, 8), _row(485, 7), _row(600, 6)]
    targets, needs = X.split_unsurveyed_targets(pipe, None, rows, 2, fleet_id=2)
    assert [r['system_id'] for r in targets] == [100, 485]
    assert [r['system_id'] for r in needs] == [373] and needs[0]['surveyed'] is False
    assert 'not fully surveyed' in needs[0]['why']
    assert 600 not in pipe.asked                                   # top reached: no more dry runs
    assert targets[0]['game_ok'] is True and targets[0]['reachable'] is True


def test_save_or_survey_check_blocks_without_a_dry_run():
    pipe = _Pipe({})
    rows = [_row(1, 9, unsurveyed_planets=2), _row(2, 8, survey_complete_per_game=False), _row(3, 7, survey_complete_per_game=True)]
    targets, needs = X.split_unsurveyed_targets(pipe, None, rows, 5, fleet_id=2)
    assert [r['system_id'] for r in targets] == [3] and targets[0]['surveyed'] is True
    assert {r['system_id'] for r in needs} == {1, 2}
    assert pipe.asked == [3]


def test_other_refusals_stay_in_targets_with_game_ok_false():
    pipe = _Pipe({5: {'game_ok': False, 'output': 'no route'}})
    targets, needs = X.split_unsurveyed_targets(pipe, None, [_row(5, 1)], 3, fleet_id=2)
    assert needs == [] and targets[0]['game_ok'] is False and targets[0]['reachable'] is False


def test_rank_outpost_targets_uses_the_split():
    import inspect
    src = inspect.getsource(X._rank_outpost_targets)
    assert 'split_unsurveyed_targets(' in src and "'needs_survey'" in src


def test_rank_outpost_targets_takes_ordered_systems_out_before_top():
    # minister 2217.02: Stratal / Borrbo, already under way, sat in targets with game_ok false and took top places
    import inspect
    src = inspect.getsource(X._rank_outpost_targets)
    assert "'already_ordered'" in src
    assert src.index("not r.get('outpost_ordered')") < src.index('split_unsurveyed_targets(')

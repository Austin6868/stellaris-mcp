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


class _FeSnap:
    """fallen_empire_border stub: 306 borders a clear-borders xenophobe, 50 a fallen empire without that demand."""
    FE = {'306': [{'name': 'Onotach Remnant', 'fe_system': 'Wezen', 'demands_clear_borders': True}],
          '50': [{'name': 'Holy Guardians', 'fe_system': 'Sol', 'demands_clear_borders': False}]}

    def fallen_empire_border(self, sid):
        return self.FE.get(sid, [])

    def fallen_empire_text(self, sid):
        return f'FALLEN EMPIRE: borders {sid}' if self.FE.get(sid) else None


def test_clear_borders_neighbours_leave_targets_and_are_flagged():
    # minister 2219.05: Bintu 306 (next to Onotach Remnant's Wezen 274) was ranked and ordered; fallen_empires.7 followed
    rows = [_row(306, 9), _row(50, 8), _row(7, 7), _row(306, 6, outpost_ordered={'fleet_id': '383'})]
    risk = X.split_fallen_empire_risk(_FeSnap(), rows)
    assert [r['system_id'] for r in risk] == [306] and 'FALLEN EMPIRE' in risk[0]['fallen_empire_border']
    assert rows[1]['fallen_empire_border'] and not rows[1].get('fallen_empire_demands_clear_borders')
    assert 'fallen_empire_border' not in rows[2]
    assert rows[3]['fallen_empire_demands_clear_borders'] is True      # already ordered: flagged, kept in already_ordered


def test_rank_outpost_targets_drops_fallen_empire_risk_before_top():
    import inspect
    src = inspect.getsource(X._rank_outpost_targets)
    assert "'fallen_empire_risk'" in src and "'fallen_empire_border'" in src
    assert src.index('split_fallen_empire_risk(') < src.index('split_unsurveyed_targets(')
    assert "not r.get('fallen_empire_demands_clear_borders')" in src


def test_outpost_order_carries_fallen_empire_border_key():
    import inspect
    assert "out['fallen_empire_border'] = fe_text" in inspect.getsource(X._outpost)

"""Minister 2220.12: the Dultauri outpost, ordered before the ranking flagged fallen empire neighbours, was finished and Onotach
Remnant sent fallen_empires.7 a third time. An outpost order next to a clear-borders fallen empire is an important alert."""
from stellaris_mcp import actions_alerts as A


class _S:
    def fallen_empire_border(self, sid):
        return {'373': [{'demands_clear_borders': True}], '50': [{'demands_clear_borders': False}]}.get(sid, [])

    def fallen_empire_text(self, sid):
        return f'FALLEN EMPIRE: {sid}'


def test_only_clear_borders_neighbours_alert(monkeypatch):
    monkeypatch.setattr(A, 'outpost_orders_by_system', lambda s: {
        '373': {'fleet_id': '383', 'fleet': 'Con', 'state': 'under way'},
        '50': {'fleet_id': '2', 'fleet': 'Con2', 'state': 'queued'},
        '9': {'fleet_id': '2', 'fleet': 'Con2', 'state': 'queued'}})
    rows = A.fallen_empire_outpost_orders(_S())
    assert [(r['system_id'], r['fleet_id']) for r in rows] == [('373', '383')]
    assert 'FALLEN EMPIRE: 373' in rows[0]['text'] and 'under way' in rows[0]['text']


def test_alert_is_important_and_collected():
    import inspect
    assert 'outpost_fallen_empire' in A.IMPORTANT
    assert 'fallen_empire_outpost_orders(s)' in inspect.getsource(A._collect)

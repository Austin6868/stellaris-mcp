"""Two constructors queued for the same target: the advice must not predict which one the game keeps.
Campaign 9: fleets 1574 and 409 both queued an outpost for Paraggir; the text named one as the survivor and the game kept the other."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mcp_server'))
from stellaris_mcp import actions_alerts as A  # noqa: E402


def _snap(fleets):
    def order(pid, oid):
        return {'build_orbital_station_order': {'deposit_holder': {'type': '0', 'id': pid}, 'order_id': oid,
                                                'class': 'shipclass_mining_station'}}
    F = {}
    for fid, (key, pid) in fleets.items():
        F[fid] = {'ship_class': 'shipclass_constructor', 'name': {'key': 'S' + fid}, key: [order(pid, '1')]}

    class Snap:
        date = '2229.10.01'

        def player_country_id(self):
            return 0

        def country(self, _c):
            return '0', {'fleets_manager': {'owned_fleets': [{'fleet': f} for f in fleets]}}

        def _section(self, name):
            return F if name == 'fleet' else {}
    return Snap()


def test_two_queued_orders_name_both_and_predict_no_survivor():
    rows = A.stale_build_orders(_snap({'1574': ('order', '575'), '409': ('order', '575')}))
    assert rows, 'the duplicate must still be reported'
    text = rows[0]['text']
    assert 'S1574' in text and 'S409' in text and 'fleet 1574' in text and 'fleet 409' in text, text
    assert 'only one' in text and 'list_fleets' in text, text
    assert 'earlier' not in text, text


def test_building_order_is_still_named_as_the_one_in_progress():
    rows = A.stale_build_orders(_snap({'1574': ('current_order', '575'), '409': ('order', '575')}))
    assert rows and 'building' in rows[0]['text'] and 'S1574' in rows[0]['text'], rows

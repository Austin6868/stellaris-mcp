"""list_build_options drops districts of another district set (2201.10: Earth was offered district_hab_mining as a capped
district and the minister took it for the mining district)."""
from stellaris_mcp import actions_planets as ap

CLASSES = """
pc_continental = {
	district_set = standard  # comment
	colonizable = yes
	modifier = { district_set = not_this_one }
}
pc_habitat = {
	inner = { a = b }
	district_set = habitat
}
pc_gas_giant = {
	colonizable = no
}
"""


def _game(tmp_path):
    d = tmp_path / 'common' / 'planet_classes'
    d.mkdir(parents=True)
    (d / '00_planet_classes.txt').write_text(CLASSES, encoding='utf-8')
    return tmp_path


def test_district_sets_reads_top_level_only(tmp_path):
    sets = ap._district_sets(_game(tmp_path))
    assert sets == {'pc_continental': 'standard', 'pc_habitat': 'habitat'}


def test_other_set_detected():
    msg = ('game rejected the district: |1 Mechanized Mining Uses district set habitat '
           'This Colony can only support 0 District(s) of this type')
    assert ap._other_district_set(msg, 'standard') == 'habitat'
    assert ap._other_district_set(msg, 'habitat') is None   # the planet's own set: a real cap
    assert ap._other_district_set(msg, None) is None        # unknown planet class: no filtering
    assert ap._other_district_set('game rejected the district: This Colony can only support 0', 'standard') is None

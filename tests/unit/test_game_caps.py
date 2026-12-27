"""Minister 2638.02: consumer goods clipped at 45,000 under a 50,000 estimate, and nothing learned it (the stock fell, the
market buys fit). The real cap is strategic_resources max + our country_resource_max_add (+ per-resource add) modifiers,
read with the leader-capacity probe (`trigger check_modifier_value` on our own country). Live 2638.02: common add 30000."""
import re

from stellaris_mcp import actions_registry  # noqa: F401  (imported first: its first import reloads the parts, dropping patches)
from stellaris_mcp import actions_alerts as aa
from stellaris_mcp import actions_economy as ae
from stellaris_mcp import console

_CHECK = re.compile(r'check_modifier_value = \{ modifier = (\w+) value ([<>=]) (-?\d+) \}')


class _Console:
    """Evaluates the probe lines against `mods`; `ours` False = the console scope is not our country."""

    def __init__(self, mods, ours=True):
        self.mods, self.ours, self.lines = mods, ours, []

    def exec_lines(self, lines):
        console.check_fair(lines)
        self.lines += lines

        def ok(m, op, n):
            v = self.mods.get(m, 0)
            return v > n if op == '>' else v < n if op == '<' else v == n

        outs = []
        for ln in lines:
            body = ln[len('trigger AND = { is_scope_type = country is_ai = no '):-2]
            checks = [ok(m, op, int(n)) for m, op, n in _CHECK.findall(body)]
            res = (not any(checks)) if body.startswith('NOR') else all(checks)
            outs.append('Trigger returned: ' + ('TRUE' if res and self.ours else 'FALSE'))
        return type('R', (), {'outputs': outs})()


class _Ctx:
    def __init__(self, mods, ours=True):
        self.console = _Console(mods, ours)


class _S:
    def __init__(self, date):
        self.date = date


def _patch(monkeypatch, tmp_path):
    monkeypatch.setattr(aa, '_GAME_CAPS', {})
    monkeypatch.setattr(aa, '_res_cap_hint_path', lambda: tmp_path / 'resource_cap_hint.json')
    monkeypatch.setattr(aa, '_cap_bases', lambda: ({'consumer_goods': 15000.0, 'energy': 15000.0, 'influence': 1000.0},
                                                   {'influence'}))


def test_reads_the_real_cap_and_remembers_the_values(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    ctx = _Ctx({'country_resource_max_add': 30000, 'country_resource_max_energy_add': 5000})
    caps = aa.read_game_caps(ctx, _S('2638.02.01'))
    assert caps == {'consumer_goods': 45000.0, 'energy': 50000.0, 'influence': 1000.0}
    n = len(ctx.console.lines)
    assert aa.read_game_caps(ctx, _S('2638.02.01')) is caps and len(ctx.console.lines) == n  # cached for the date
    ctx2 = _Ctx(ctx.console.mods)
    assert aa.read_game_caps(ctx2, _S('2638.02.02')) == caps
    assert len(ctx2.console.lines) == 1  # the hint file: one probe when nothing changed


def test_a_changed_modifier_is_bisected_again(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    aa.read_game_caps(_Ctx({'country_resource_max_add': 30000}), _S('2638.02.01'))
    caps = aa.read_game_caps(_Ctx({'country_resource_max_add': 35000, 'country_resource_max_consumer_goods_add': -2500}),
                             _S('2638.03.01'))
    assert caps['consumer_goods'] == 47500.0 and caps['energy'] == 50000.0


def test_not_our_scope_falls_back_to_the_estimate(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    s = _S('2638.02.01')
    assert aa.read_game_caps(_Ctx({'country_resource_max_add': 30000}, ours=False), s) is None
    assert aa.game_caps_now(s) is None
    assert aa.read_game_caps(object(), s) is None  # no console at all


def test_cap_estimates_use_the_game_caps_and_near_cap_says_so(monkeypatch, tmp_path):
    _patch(monkeypatch, tmp_path)
    s = _S('2638.02.01')
    monkeypatch.setattr(ae, 'economy_state', lambda s: {'stock': {'consumer_goods': 44713.0, 'energy': 20000.0},
                                                        'net': {'consumer_goods': -143.0}, 'monthly_trades_effect': {}})
    game = aa.read_game_caps(_Ctx({'country_resource_max_add': 30000}), s)
    caps = aa.cap_estimates(s, ledger=[])
    assert caps['consumer_goods'] == (44713.0, 45000.0)
    rows = aa.near_caps(caps, {}, game)
    assert [(r['resource'], r['cap_estimate'], r['cap_source']) for r in rows] == [('consumer_goods', 45000, 'game')]


def test_resource_cap_probes_pass_the_fair_play_filter():
    from stellaris_mcp import actions_leaders as L
    console.check_fair([L._cap_trigger(L._cap_check('country_resource_max_add', '>', 30000)),
                        L._cap_trigger('NOR = { ' + L._cap_check('country_resource_max_consumer_goods_add', '>', 0) + ' '
                                       + L._cap_check('country_resource_max_consumer_goods_add', '<', 0) + ' }')])


def test_stockpile_caps_lists_falling_stocks_too(monkeypatch, tmp_path):
    """Minister 2638.04: near_cap had CG / food but 'resources' left them out (only rising stocks were listed)."""
    _patch(monkeypatch, tmp_path)
    monkeypatch.setattr(aa, 'LEARNED_CAPS', tmp_path / 'learned_caps.json')
    monkeypatch.setattr(ae, 'STOCK_LEDGER', tmp_path / 'stock_ledger.json')
    monkeypatch.setattr(ae, 'paid_items', lambda s: {})
    monkeypatch.setattr(ae, 'economy_state', lambda s: {'stock': {'consumer_goods': 44782.0, 'energy': 20000.0},
                                                        'net': {'consumer_goods': -143.0, 'energy': 1000.0},
                                                        'monthly_trades_effect': {}})
    ctx = _Ctx({'country_resource_max_add': 30000})
    ctx.snapshot = lambda _age: _S('2638.04.02')
    r = aa._stockpile_caps(ctx)
    rows = {x['resource']: x for x in r['resources']}
    assert rows['consumer_goods'] == {'resource': 'consumer_goods', 'stock': 44782, 'cap_estimate': 45000,
                                      'net_per_month': -143.0, 'at_cap': False, 'months_to_cap': None, 'cap_source': 'game'}
    assert rows['energy']['months_to_cap'] == 25.0 and rows['energy']['cap_source'] == 'game'
    assert r['resources'][0]['resource'] == 'energy'  # rising stocks first, by months_to_cap

"""桥接健康检查（确定性）：每一项都有固定期望值，只判 PASS / FAIL / SKIP，退出码 0 = 全部通过。

全部是只读或"必然被游戏拒绝"的操作，不改动游戏局面（唯一副作用：往 game.log 写一行 "mcp_health_check"）。
在主菜单里跑时，需要"在游戏中"的项会 SKIP（不算失败）。

用法：.venv\\Scripts\\python tools\\health_check.py [--json]
"""
from __future__ import annotations

import json
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
from stellaris_mcp.pipe import BridgeError, PipeClient  # noqa: E402

# 不存在的 ID（u32 最大值附近），用来走一遍各条玩家指令的构造 + 游戏合法性检查，必然被拒，不改动游戏
NO_SUCH_ID = 4294967290
HELP_PROBE = 'help effect'  # v4.6.2 answers 'Unknown command' to 'help run'; 'help effect' still prints its help text
HELP_EXPECT = 'execute effect'


class Checker:
    def __init__(self):
        self.c = PipeClient(connect_timeout=5.0)
        self.results: list[dict] = []
        self.in_game = False

    def record(self, name: str, ok: bool | None, detail: str = '') -> None:
        status = 'SKIP' if ok is None else ('PASS' if ok else 'FAIL')
        self.results.append({'check': name, 'status': status, 'detail': detail})

    def run(self) -> int:
        # 1. 管道 + 核心版本
        try:
            p = self.c.ping()
        except (BridgeError, OSError) as e:
            self.record('pipe reachable', False, str(e))
            return self.finish()
        self.record('pipe reachable', p.get('ok') is True, json.dumps(p, ensure_ascii=False))
        self.record('bridge is M4 (reloadable)', p.get('bridge') == 'M4' and p.get('reloadable') is True,
                    f"bridge={p.get('bridge')} reloadable={p.get('reloadable')} core_build={p.get('core_build')}")
        self.record('main-thread dispatcher ready', p.get('dispatcher_ready') is True)

        # 2. 核心各部件就绪
        st = self.c.status().get('status', {})
        for k in ('console_hook', 'command_recorder', 'actions', 'event_hook'):
            self.record(f'core component: {k}', st.get(k) is True, f'{k}={st.get(k)}')
        # 事件长轮询：timeout 0 必须立刻返回固定结构（不依赖当前有没有事件）
        t0 = time.time()
        w = self.c.wait_events(after_seq=2**53, timeout_ms=0)
        self.record('wait_events returns immediately with fixed shape',
                    w.get('ok') is True and isinstance(w.get('boot'), int) and w.get('events') == []
                    and w.get('stopping') is False and time.time() - t0 < 2.0, json.dumps(w))

        # 3. 控制台：固定文本
        r = self.c.exec_console(HELP_PROBE)
        self.record('console: help effect text', r.get('ok') and r.get('game_ok') and HELP_EXPECT in (r.get('output') or ''),
                    repr(r.get('output')))
        r = self.c.exec_console('mcp_health_check_no_such_command')
        self.record('console: unknown command rejected',
                    r.get('ok') and r.get('game_ok') is False and r.get('output') == 'Unknown command', repr(r.get('output')))
        if r.get('tid') != p.get('main_tid'):
            self.record('console runs on main thread', False, f"tid={r.get('tid')} main={p.get('main_tid')}")
        else:
            self.record('console runs on main thread', True, f"tid={r.get('tid')}")

        # 4. 是否在游戏中：核心的只读探测 game_info（玩家国家能否在国家表里查到）。
        #    不能用 effect 探测——主菜单里执行 effect 会在游戏内部触发访问冲突（被 SEH 兜住，但不该去碰）；
        #    cash 0 也不行（先校验数额，两边都是 "No valid Resource"）。
        r = self.c.game_info()
        out = str(r.get('output', ''))
        self.in_game = r.get('game_ok') is True
        self.record('game_info probe gives a known answer',
                    r.get('ok') and ((self.in_game and out.startswith('in game (player country ')) or
                                     (not self.in_game and out == 'no game')), repr(out))
        # 4b. 生命周期状态（只读）：在局里 = in_game，主菜单 = front_end；存档 / 回主菜单 / 开新局的特征码都解析到了
        r = self.c.request('lifecycle_status')
        try:
            ls = json.loads(r.get('output') or '{}')
        except ValueError:
            ls = {}
        self.record('lifecycle_status matches game_info',
                    ls.get('state') == ('in_game' if self.in_game else 'front_end') and ls.get('save') and ls.get('exit') and ls.get('launch'),
                    repr(r.get('output')))
        if self.in_game:
            r = self.c.exec_console('effect log = "mcp_health_check"')
            self.record('effect script executes', r.get('ok') and r.get('output') == 'Executing effect script.',
                        repr(r.get('output')))
        else:
            self.record('effect script executes', None, 'not in game')

        # 5. 玩家指令：走一遍构造 + 游戏检查，必然被拒（不改动游戏）
        if self.in_game:
            r = self.c.research('tech_mcp_health_check_nonexistent')
            self.record('research: unknown tech rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == 'unknown technology', repr(r.get('output')))
            r = self.c.build_outpost(NO_SUCH_ID, NO_SUCH_ID)
            self.record('build_outpost: bogus fleet rejected', r.get('ok') and r.get('game_ok') is False
                        and str(r.get('output', '')).startswith('game rejected the outpost order'), repr(r.get('output')))
            r = self.c.adopt_tradition('tr_mcp_health_check_nonexistent', dry_run=True)
            self.record('adopt_tradition: unknown tradition rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == 'unknown tradition', repr(r.get('output')))
            r = self.c.tradition_cost()
            u = r.get('cost', {}).get('unity', {})
            self.record('tradition_cost returns unity cost/have', r.get('ok') is True and isinstance(u.get('cost'), (int, float))
                        and u['cost'] > 0 and isinstance(u.get('have'), (int, float)), json.dumps(r))
            r = self.c.build_district(NO_SUCH_ID, 'district_city', dry_run=True)
            self.record('build_district: bogus planet rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such planet {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.demolish_district(NO_SUCH_ID, 'district_city', dry_run=True)
            self.record('demolish_district: bogus planet rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such planet {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.build_ship(0, NO_SUCH_ID, dry_run=True)
            self.record('build_ship: bogus design rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') in (f'no such ship design {NO_SUCH_ID}', 'no such starbase 0'), repr(r.get('output')))
            r = self.c.request('build_dry_batch', kind='building', keys='building_mcp_health_check_nonexistent',
                               planet_id=NO_SUCH_ID, zone_id=NO_SUCH_ID)
            res = (r.get('results') or {}).get('building_mcp_health_check_nonexistent', {})
            self.record('build_dry_batch answers per key', r.get('ok') is True and res.get('ok') is False
                        and res.get('msg') == f'no such planet {NO_SUCH_ID}', json.dumps(r)[:200])
            r = self.c.habitability([(NO_SUCH_ID, 0)])
            res = (r.get('results') or {}).get(f'{NO_SUCH_ID}:0', {})
            self.record('habitability: bogus planet rejected', r.get('ok') is True and res.get('ok') is False
                        and res.get('msg') == 'no such planet', json.dumps(r)[:200])
            r = self.c.market_trade('mcp_health_check_nonexistent', 1, dry_run=True)
            self.record('market: unknown resource rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == 'unknown resource', repr(r.get('output')))
            r = self.c.answer_event(NO_SUCH_ID, 0)
            self.record('answer_event: bogus popup rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no open popup with player_event_id {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.list_popups()
            pops = r.get('popups')
            self.record('list_popups returns well-formed list', r.get('ok') is True and isinstance(pops, list) and all(
                isinstance(p.get('player_event_id'), int) and isinstance(p.get('n_options'), int) and p['n_options'] >= 0
                and isinstance(p.get('key'), str) and p['key'] for p in pops), json.dumps(r)[:300])
            r = self.c.automate_fleet(NO_SUCH_ID)
            self.record('automate_fleet: bogus fleet rejected', r.get('ok') and r.get('game_ok') is False
                        and str(r.get('output', '')).startswith('game rejected the automation order'), repr(r.get('output')))
            r = self.c.request('fleet_move', fleet_id=NO_SUCH_ID, target_id=0, dry_run=True)
            self.record('fleet_move: bogus fleet rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such fleet {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.request('starbase_build', kind='module', starbase_id=NO_SUCH_ID, type='shipyard', slot=0, dry_run=True)
            self.record('starbase_build: bogus starbase rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such starbase {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.request('starbase_downgrade', starbase_id=NO_SUCH_ID, dry_run=True)
            self.record('starbase_downgrade: bogus starbase rejected', r.get('ok') and r.get('game_ok') is False
                        and 'rejected' in str(r.get('output')), repr(r.get('output')))
            r = self.c.request('building_downgrade', colony_id=NO_SUCH_ID, building_id=NO_SUCH_ID, dry_run=True)
            self.record('building_downgrade: bogus building rejected', r.get('ok') and r.get('game_ok') is False
                        and 'rejected' in str(r.get('output')), repr(r.get('output')))
            r = self.c.request('diplo_windows')
            self.record('diplo_windows: list readable', r.get('ok') and isinstance(r.get('windows'), list), repr(r)[:200])
            r = self.c.request('agenda_state')
            self.record('agenda_state: progress / cost / ready readable', r.get('ok') and '"ready":-1' not in str(r.get('output'))
                        and '"cost":' in str(r.get('output')), repr(r.get('output')))
            r = self.c.request('pick_perk', perk='ap_no_such_perk_xyz', dry_run=True)
            self.record('pick_perk: unknown perk rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == 'unknown ascension perk', repr(r.get('output')))
            r = self.c.request('edict', edict='no_such_edict_xyz', activate=True, dry_run=True)
            self.record('edict: unknown edict rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == 'unknown edict', repr(r.get('output')))
            r = self.c.request('recruit_leader', leader_id=NO_SUCH_ID, dry_run=True)
            self.record('recruit_leader: bogus leader rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such leader {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.request('assign_leader', leader_id=NO_SUCH_ID, type=2, target=0, dry_run=True)
            self.record('assign_leader: bogus leader rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such leader {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.request('set_designation', planet_id=NO_SUCH_ID, designation='col_mining', dry_run=True)
            self.record('set_designation: bogus planet rejected', r.get('ok') and r.get('game_ok') is False
                        and 'no such planet' in str(r.get('output')), repr(r.get('output')))
            r = self.c.request('queue_item', item_id=NO_SUCH_ID, move='up', dry_run=True)
            self.record('queue_item: bogus item rejected', r.get('ok') and r.get('game_ok') is False
                        and 'exception' not in str(r.get('output')), repr(r.get('output')))
            r = self.c.request('fleet_target_order', order='survey', fleet_id=NO_SUCH_ID, target_type=3, target_id=-1,
                               system_id=0, dry_run=True)
            self.record('fleet_target_order: bogus fleet rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such fleet {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.request('diplo_pending')
            self.record('diplo_pending returns a list', r.get('ok') and isinstance(r.get('pending'), list), json.dumps(r)[:200])
            r = self.c.request('diplo_answer', key='1', accept=False, dry_run=True)
            self.record('diplo_answer: bogus key rejected', r.get('ok') and r.get('game_ok') is False, repr(r.get('output')))
            r = self.c.request('fleet_merge', fleet_ids=f'{NO_SUCH_ID},{NO_SUCH_ID - 1}', dry_run=True)
            self.record('fleet_merge: bogus fleets rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such fleet {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.request('fleet_stop', fleet_ids=str(NO_SUCH_ID), dry_run=True)
            self.record('fleet_stop: bogus fleet rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such fleet {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.request('fleet_research_anomaly', fleet_id=NO_SUCH_ID, planet_id=NO_SUCH_ID, append=False, dry_run=True)
            self.record('fleet_research_anomaly: bogus fleet rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such fleet {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.request('fleet_excavate_site', fleet_id=NO_SUCH_ID, site_id=NO_SUCH_ID, append=False, dry_run=True)
            self.record('fleet_excavate_site: bogus fleet rejected', r.get('ok') and r.get('game_ok') is False
                        and r.get('output') == f'no such fleet {NO_SUCH_ID}', repr(r.get('output')))
            r = self.c.request('start_special_project', project_id=NO_SUCH_ID, dry_run=True)
            self.record('start_special_project: bogus project rejected', r.get('ok') and r.get('game_ok') is False
                        and str(r.get('output')).startswith('game rejected'), repr(r.get('output')))
        else:
            for n in ('research: unknown tech rejected', 'build_outpost: bogus fleet rejected',
                      'adopt_tradition: unknown tradition rejected', 'tradition_cost returns unity cost/have',
                      'build_district: bogus planet rejected', 'build_ship: bogus design rejected',
                      'build_dry_batch answers per key', 'market: unknown resource rejected',
                      'answer_event: bogus popup rejected', 'list_popups returns well-formed list',
                      'automate_fleet: bogus fleet rejected', 'fleet_move: bogus fleet rejected',
                      'fleet_merge: bogus fleets rejected', 'fleet_stop: bogus fleet rejected',
                      'fleet_research_anomaly: bogus fleet rejected',
                      'fleet_excavate_site: bogus fleet rejected',
                      'start_special_project: bogus project rejected',
                      'starbase_build: bogus starbase rejected',
                      'pick_perk: unknown perk rejected', 'edict: unknown edict rejected',
                      'recruit_leader: bogus leader rejected', 'assign_leader: bogus leader rejected',
                      'set_designation: bogus planet rejected', 'fleet_target_order: bogus fleet rejected',
                      'queue_item: bogus item rejected',
                      'diplo_pending returns a list', 'diplo_answer: bogus key rejected'):
                self.record(n, None, 'not in game')

        # 6. 录制器开关
        on = self.c.request('record_commands', on=True, max=1)
        off = self.c.request('record_commands', on=False)
        self.record('command recorder toggles', on.get('recording') is True and off.get('recording') is False)

        # 7. 并发：4 个客户端各 5 次 help effect，全部包含帮助文本
        outs, errs = [], []

        def worker():
            try:
                cl = PipeClient()
                for _ in range(5):
                    outs.append(cl.exec_console(HELP_PROBE).get('output'))
            except Exception as e:  # noqa: BLE001
                errs.append(str(e))

        ts = [threading.Thread(target=worker) for _ in range(4)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        bad = sorted({repr(o)[:80] for o in outs if HELP_EXPECT not in (o or '')})
        self.record('concurrent clients (4x5)', not errs and len(outs) == 20 and not bad,
                    f'{len(outs)} replies, {len(errs)} errors, {len(outs) - sum(HELP_EXPECT in (o or '') for o in outs)} wrong text'
                    + (f'; wrong: {bad}' if bad else '') + (f'; errors: {errs[:2]}' if errs else ''))
        return self.finish()

    def finish(self) -> int:
        failed = [r for r in self.results if r['status'] == 'FAIL']
        if '--json' in sys.argv:
            print(json.dumps({'ok': not failed, 'in_game': self.in_game, 'results': self.results}, ensure_ascii=False))
        else:
            for r in self.results:
                print(f"[{r['status']}] {r['check']}" + (f"  — {r['detail']}" if r['detail'] and r['status'] != 'PASS' else ''))
            print(f"\nHEALTH: {'OK' if not failed else 'FAILED'}  "
                  f"({sum(r['status'] == 'PASS' for r in self.results)} pass, {len(failed)} fail, "
                  f"{sum(r['status'] == 'SKIP' for r in self.results)} skip)")
        return 0 if not failed else 1


if __name__ == '__main__':
    sys.stdout.reconfigure(encoding='utf-8', errors='replace')
    raise SystemExit(Checker().run())

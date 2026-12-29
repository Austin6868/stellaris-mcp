"""M3 命名管道客户端：\\\\.\\pipe\\stellaris_mcp_bridge，JSON lines，一问一答。"""
from __future__ import annotations

import itertools
import json
import threading
import time

PIPE_NAME = r'\\.\pipe\stellaris_mcp_bridge'


class BridgeError(RuntimeError):
    pass


# Ops the fixed MCP tools of server.py (set_research, build_outpost, automate_science_ship) send straight through
# server._player_cmd, outside the actions' write wrapper, so nothing recorded the write (minister 2212.02: set_research at
# 08:36:50, a tick at 08:36:55 reused the dump exported at 08:36:44 and reported physics idle; the game was paused, so the
# date did not move either). An accepted one now records the write as the wrapper does: the dump gets old and every
# process exports again. Here rather than in server.py because this module is hot-reloaded and PipeClient re-bound.
# tests/unit/test_static_pitfalls.py checks that every op server._player_cmd sends is listed.
DIRECT_WRITE_OPS = frozenset(('research', 'build_outpost', 'automate_fleet'))


def _mark_game_changed() -> None:
    try:
        from . import actions_core
        actions_core._mark_write()
    except Exception:  # noqa: BLE001 - the order went through; a missing marker only costs a stale read
        pass


class PipeClient:
    def __init__(self, name: str = PIPE_NAME, connect_timeout: float = 5.0):
        self.name = name
        self.connect_timeout = connect_timeout
        self._f = None
        self._ids = itertools.count(1)
        self._lock = threading.Lock()

    def _connect(self) -> None:
        deadline = time.time() + self.connect_timeout
        last = None
        while time.time() < deadline:
            try:
                self._f = open(self.name, 'r+b', buffering=0)
                return
            except OSError as e:  # 管道不存在（游戏没开 / DLL 没装）或正忙（只允许 1 个客户端）
                last = e
                time.sleep(0.1)
        raise BridgeError(f'连不上 {self.name}：游戏没开、DLL 没装，或另一个客户端正占着管道（{last}）')

    def close(self) -> None:
        if self._f:
            try:
                self._f.close()
            finally:
                self._f = None

    def request(self, op: str, **fields) -> dict:
        """每次请求单独连接、用完即断：旧版 DLL 只允许 1 个客户端，长连接会把别的会话（另一个 MCP 服务器、测试脚本）挡在外面。"""
        with self._lock:
            self._connect()
            try:
                rid = next(self._ids)
                msg = json.dumps({'id': rid, 'op': op, **fields}, ensure_ascii=True) + '\n'
                self._f.write(msg.encode('ascii'))
                resp = json.loads(self._readline())
            finally:
                self.close()
            if resp.get('id') != rid:
                raise BridgeError(f'响应 id 不匹配：{resp}')
            # A native error ({"ok":false,"error":...}: unknown op on an old core, bad field, ...) has no 'output'.
            # Most actions return r.get('output') as the refusal text, so copy the error there (minister 2205.05:
            # colonize fleet_id answered ok:false, output:null on a core without the op).
            if resp.get('error') and not resp.get('output'):
                resp['output'] = f"bridge error: {resp['error']}"
            if op in DIRECT_WRITE_OPS and resp.get('game_ok') and not fields.get('dry_run'):
                _mark_game_changed()
            return resp

    def _readline(self) -> str:
        buf = bytearray()
        while True:
            b = self._f.read(4096)
            if not b:
                raise OSError('pipe closed')
            buf += b
            if buf.endswith(b'\n'):
                return buf.decode('utf-8')

    # ---- 便捷封装 ----
    def ping(self) -> dict:
        return self.request('ping')

    def exec_console(self, line: str, timeout_ms: int = 15000) -> dict:
        return self.request('exec_console', line=line, timeout_ms=timeout_ms)

    # ---- M4 热更换 / 状态 ----
    def status(self) -> dict:
        return self.request('status')

    def game_info(self) -> dict:
        """只读：game_ok=true 表示在一局游戏里（output "in game (player country N)"），主菜单为 "no game"。"""
        return self.request('game_info')

    def wait_events(self, after_seq: int = 0, timeout_ms: int = 25000) -> dict:
        """长轮询事件弹窗：返回 {boot, last_seq, stopping, events:[{seq, player_event_id, key, repeat, readable, tick_ms}]}。
        boot 变了（核心热更换过）就把 after_seq 归零。"""
        return self.request('wait_events', after_seq=int(after_seq), timeout_ms=int(timeout_ms))

    def adopt_tradition(self, tradition: str, dry_run: bool = False) -> dict:
        """采纳传统（和界面点"采纳"一样，游戏检查 + 扣凝聚力）。tr_xxx_adopt = 采纳整棵树；树里单项同理。
        dry_run=True 只问游戏能不能采纳（game_ok），不投递、不改动游戏。"""
        return self.request('adopt_tradition', tradition=tradition, dry_run=bool(dry_run))

    def tradition_cost(self) -> dict:
        """只读：下一项传统的花费和当前库存（直接读游戏内存）：{cost: {"unity": {cost, have}}}。同一时刻所有传统花费相同。"""
        return self.request('tradition_cost')

    def can_adopt_traditions(self, keys: list[str]) -> dict:
        """只读批量：{results: {key: {can, reason}}}（游戏自己的"能否采纳"判断，和界面采纳按钮是否可点同一个函数）。"""
        return self.request('can_adopt_traditions', keys=','.join(keys))

    # ---- 星球建造 / 造船（CAddBuildableToQueueCommand；dry_run=True 只让游戏校验，返回花费，不投递） ----
    def build_district(self, planet_id: int, district_type: str, dry_run: bool = False) -> dict:
        return self.request('build_district', planet_id=int(planet_id), type=district_type, dry_run=bool(dry_run))

    def demolish_district(self, planet_id: int, district_type: str, dry_run: bool = False) -> dict:
        """Remove one level of a district of this type (the planet view's demolish button). The bridge checks ownership."""
        return self.request('demolish_district', planet_id=int(planet_id), type=district_type, dry_run=bool(dry_run))

    def build_building(self, planet_id: int, district_id: int, building_type: str, dry_run: bool = False, slot: int = -1) -> dict:
        """district_id = 建筑所在区域（zone）ID。slot = -1 建在空槽；>= 0 替换该区域里这个位置的现有建筑（界面点已有建筑换建）。"""
        return self.request('build_building', planet_id=int(planet_id), zone_id=int(district_id), type=building_type,
                            dry_run=bool(dry_run), slot=int(slot))

    def build_ship(self, starbase_id: int, design_id: int, dry_run: bool = False) -> dict:
        return self.request('build_ship', starbase_id=int(starbase_id), design_id=int(design_id), dry_run=bool(dry_run))

    def build_dry_batch(self, kind: str, keys: list, **ids) -> dict:
        """只读批量校验：kind = district / building / ship；ids：planet_id / zone_id / starbase_id。"""
        return self.request('build_dry_batch', kind=kind, keys=','.join(str(k) for k in keys),
                            **{k: int(v) for k, v in ids.items()})

    def habitability(self, pairs: list) -> dict:
        """Read only: the habitability the planet view shows, for (planet_id, species_id) pairs (colonised or not).
        {ok, results: {"planet:species": {ok, raw, msg}}}, raw 100000 = 100%. The bridge takes 1000 pairs per call.
        It does not check what we surveyed: the caller must (fog of war)."""
        out = {'ok': True, 'results': {}}
        for i in range(0, len(pairs), 1000):
            r = self.request('habitability', pairs=','.join(f'{int(p)}:{int(sp)}' for p, sp in pairs[i:i + 1000]))
            if not r.get('ok'):
                return r
            out['results'].update(r.get('results') or {})
        return out

    def build_army(self, planet_id: int, army_type: str, species_id: int, dry_run: bool = False) -> dict:
        """招募陆军（和星球界面陆军页点招募一样：进建造队列、扣矿物）。"""
        return self.request('build_army', planet_id=int(planet_id), type=army_type, species_id=int(species_id), dry_run=bool(dry_run))

    def market_trade(self, resource: str, lots: int, sell: bool = False, dry_run: bool = False) -> dict:
        """市场买卖（和市场界面点按钮一样，花 / 得贸易值）。lots = 手数（每手：矿物 100、合金 25、消费品 50 已核对；食物 / 能量 100 来自记录未逐一核对；其它资源 unverified，看返回的 units）。"""
        return self.request('market_trade', resource=resource, lots=int(lots), sell=bool(sell), dry_run=bool(dry_run))

    def colonize(self, planet_id: int, species_id: int, design_id: int, starbase_id: int = 0, designation: str = '',
                 dry_run: bool = False) -> dict:
        """殖民（扩张规划同款：在 starbase 船坞排殖民船，造好后自动去殖民）。designation 空 = 自动规划。"""
        return self.request('colonize', planet_id=int(planet_id), species_id=int(species_id), design_id=int(design_id),
                            starbase_id=int(starbase_id), designation=designation, dry_run=bool(dry_run))

    def camera_frame(self, x: float | None = None, y: float | None = None, height: float | None = None) -> dict:
        """Galaxy-map camera (not game state). No arguments = report only; x, y, height (camera units = 2 x save
        coordinates) = set the camera's target, the game glides there. output = JSON {galaxy_map, busy, x, y,
        height, step, wrote, reason, steps}; refuses (wrote false) outside the galaxy map or while the camera is busy."""
        if x is None or y is None or height is None:
            return self.request('camera_frame')
        return self.request('camera_frame', x=float(x), y=float(y), height=float(height))

    def list_popups(self) -> dict:
        """当前开着的事件弹窗（读游戏内存，只读）：popups=[{player_event_id, n_options, key, shown_options|null}]。
        shown_options = 游戏界面实际显示的选项序号（本核心钩到过它开窗才有，否则 null）。"""
        return self.request('list_popups')

    def answer_event(self, player_event_id: int, option_index: int, force: bool = False) -> dict:
        """替玩家点事件选项（游戏自己的函数，和界面点按钮一样）。option_index = 事件定义里全部选项的绝对序号。
        game_ok=true 表示选项命令已入队。【会改动游戏】"""
        return self.request('answer_event', player_event_id=int(player_event_id), option_index=int(option_index),
                            force=bool(force))

    def reload_core(self) -> dict:
        """异步：加载器停掉当前核心、加载 bridge_core.dll 的新副本。管道会短暂断开（约 1 秒）。"""
        return self.request('reload_core')

    # ---- 玩家命令（命令层回放，DLL M3.2）：game_ok = 游戏自己的合法性检查是否通过 ----
    def research(self, tech: str) -> dict:
        return self.request('research', tech=tech)

    def build_outpost(self, fleet_id: int, system_id: int, dry_run: bool = False) -> dict:
        return self.request('build_outpost', fleet_id=int(fleet_id), system_id=int(system_id), dry_run=bool(dry_run))

    def automate_fleet(self, fleet_id: int, **kw) -> dict:
        return self.request('automate_fleet', fleet_id=int(fleet_id), **kw)

"""M0 控制台执行器：写命令文件 → 键盘触发 `run` → 用 game.log 回执确认执行 → 收集 error.log 新增行。

回执原理【已验证 2026-11-29】：
    命令文件最后追加一行 `effect log = "mcp_ack_<nonce>"`，游戏会往 game.log 写
    `[...][effect_impl.cpp:...]: [2200.1.6] Log effect, file:  line: 1. mcp_ack_<nonce>`
    看到这行就说明整份文件执行完了，顺便拿到当前游戏日期。
    `run` 在一帧里同步执行文件中所有行，所以回执之前的错误都属于这一批。
"""
from __future__ import annotations

import re
import secrets
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from . import config, keyboard, save_guard

GAME_LOG = config.USER_DIR / 'logs' / 'game.log'
_LOG_EFFECT = re.compile(r'Log effect, file:.*?line: \d+\. (.*)$')
_DATE = re.compile(r'\]: \[(\d+\.\d+\.\d+)\] Log effect')

# 公平模式（2026-11-30，皇帝定的规矩："按规则打赢"）：默认开。只放行不改变游戏结果的控制台命令——暂停 / 调速 / 帮助 /
# 导出快照 / 纯 log 求值；exec_effect、加资源、play、trigger（能读到迷雾外的信息）一律拒绝。
# 关掉：环境变量 STELLARIS_FAIR_PLAY=0（只给改动游戏的测试用，如 tests/e2e_stdio.py）。
import os as _os  # noqa: E402

FAIR_PLAY = _os.environ.get('STELLARIS_FAIR_PLAY', '1') != '0'
_FAIR_OK = [re.compile(x) for x in (r'^game_paused (true|false)$', r'^(game_)?speed [1-5]$', r'^help( [a-z_]+)?$',
                                     r'^debug_dumpgamestate [A-Za-z0-9_]*$', r'^effect log = "[^"]*"$')]
# Leader capacity (2026-12-14): the cap is not in the save, and the leaders screen shows it. The only `trigger` lines
# let through read our own country's country_<class>_cap_add modifiers, behind `is_scope_type = country is_ai = no`
# (the console scope is whatever is selected in the game; is_ai = no pins it to the player's country).
# Stockpile caps (2026-12-26): country_resource_max_add / country_resource_max_<resource>_add, same guard (the cap is in the
# resource bar tooltip; the save does not keep it).
_CAP_CHECK = (r'check_modifier_value = \{ modifier = (?:country_[a-z]+_cap_add|country_resource_max_(?:[a-z_]+_)?add) '
              r'value [<>=] -?\d+ \}')
_FAIR_OK.append(re.compile(r'^trigger AND = \{ is_scope_type = country is_ai = no (NOR = \{ (' + _CAP_CHECK + r' )+\}|'
                           + _CAP_CHECK + r') \}$'))


# Date probes (2026-12-14): every `effect` / `trigger` console command holds the game's main thread for about 0.33 s in
# a loaded game (0.26 s at best, measured over 30k calls; `game_paused` takes 0.4 ms). A caller that only wants the
# date used to pay that twice (its own `effect log` + the acknowledgement); the acknowledgement alone carries the date.
_DATE_PROBE = re.compile(r'^effect log = "(?:mcp_[a-z_]*probe|war_loop_probe)"$')
_PROBE_OUT = '(date probe: answered by the acknowledgement line)'


class FairPlayError(ValueError):
    pass


def check_fair(cmds: list[str]) -> None:
    if not FAIR_PLAY:
        return
    for c in cmds:
        if c.strip() == 'game_paused':  # 2026-12-18: the minister sent it to READ the pause state and started the game
            raise FairPlayError('game_paused without an argument toggles the pause, it does not report it. Read the state with '
                                'run_action lifecycle_status (field `paused`); set it with "game_paused true" or "game_paused false"')
        if not any(r.match(c) for r in _FAIR_OK):
            raise FairPlayError(f'公平模式：不允许执行 "{c}"。只允许 game_paused true|false / speed / help / 导出快照；'
                                '改动游戏请用 run_action 里和界面操作等价的命令（会正常扣资源、受游戏规则约束）')


class ConsoleError(RuntimeError):
    pass


@dataclass
class ExecResult:
    ok: bool
    game_date: str | None
    errors: list[str] = field(default_factory=list)
    logs: list[str] = field(default_factory=list)   # 本批次 `log` 效果输出的文本（不含回执）
    outputs: list[str] = field(default_factory=list)  # 每条命令的控制台结果文本（仅 pipe 模式有）
    elapsed_s: float = 0.0

    def as_dict(self) -> dict:
        d = {'ok': self.ok, 'game_date': self.game_date, 'errors': self.errors,
             'logs': self.logs, 'elapsed_s': round(self.elapsed_s, 2)}
        if self.outputs:
            d['outputs'] = self.outputs
        return d


_COLOR = re.compile('\x11.')


def strip_colors(s: str) -> str:
    """去掉游戏文本里的颜色控制符（\\x11 + 一个字母，如 '\\x11HEnergy Credits\\x11!'）。"""
    return _COLOR.sub('', s)


_pipe_client = None


def _pipe():
    global _pipe_client
    if _pipe_client is None:
        from .pipe import PipeClient
        _pipe_client = PipeClient()
    return _pipe_client


def _size(p: Path) -> int:
    try:
        return p.stat().st_size
    except FileNotFoundError:
        return 0


def _read_from(p: Path, offset: int) -> str:
    try:
        with p.open('rb') as f:
            f.seek(offset)
            return f.read().decode('utf-8', 'replace')
    except FileNotFoundError:
        return ''


def _sanitize(line: str) -> str:
    """一行一条命令：把换行/制表符压成空格，因为 run 按行切命令。"""
    line = re.sub(r'\s+', ' ', line).strip()
    if not line:
        raise ValueError('空命令')
    if not line.isascii():
        raise ValueError('命令里有非 ASCII 字符（M0 的文件编码/游戏解析未验证）：' + line)
    return line


class GameConsole:
    def __init__(self) -> None:
        self._lock = threading.Lock()

    def exec_lines(self, lines: list[str], timeout: float | None = None,
                   refresh_snapshot: bool = False) -> ExecResult:
        """执行一批控制台命令。refresh_snapshot=True 时在同一批末尾追加 `debug_dumpgamestate`，
        这样一次触发就同时完成执行和刷新快照（manual 模式下少按一次键）。"""
        timeout = config.ACK_TIMEOUT if timeout is None else timeout
        cmds = [_sanitize(l) for l in lines]
        check_fair(cmds)
        # 【已验证】play/observe 是延迟到之后的帧才生效的：同一批里 `play 2` 后面的 effect 仍作用于旧国家，
        # 再跟一个 `play 0` 也不会生效。所以切换国家的命令必须单独成批。
        switching = [c for c in cmds if c.split()[0].lower() in ('play', 'observe')]
        if switching and len(cmds) > 1:
            raise ValueError('play / observe 必须单独执行（单独调用一次），不能和其他命令放在同一批')
        if refresh_snapshot:
            cmds.append(f'debug_dumpgamestate {config.DUMP_SUFFIX}')
        if any(c.split()[:1] == ['debug_dumpgamestate'] for c in cmds):
            save_guard.wait_clear()  # a dump right after a save makes the game drop the save
        nonce = secrets.token_hex(4)
        ack = f'mcp_ack_{nonce}'
        ack_cmd = f'effect log = "{ack}"'
        outputs: list[str] = []
        game_errors: list[str] = []
        with self._lock:
            cmd_file = config.USER_DIR / config.CMD_FILE_NAME
            dump_before = _stat(dump_path())
            g0, e0 = _size(GAME_LOG), _size(config.ERROR_LOG)
            t0 = time.time()
            if config.TRIGGER == 'pipe':
                # M3：经注入 DLL 的命名管道在游戏主线程上同步执行，直接拿到控制台输出
                for c in cmds + [ack_cmd]:
                    if c is not ack_cmd and _DATE_PROBE.match(c):
                        outputs.append(_PROBE_OUT)
                        continue
                    r = _pipe().exec_console(c, timeout_ms=int(timeout * 1000))
                    if not r.get('ok'):
                        raise ConsoleError(f'桥接没有执行这条命令：{r.get("error")}（命令：{c}；'
                                           f'之前的 {len(outputs)} 条已执行）')
                    if c is ack_cmd:
                        continue
                    out = strip_colors(r.get('output', ''))
                    outputs.append(out)
                    if not r.get('game_ok'):
                        game_errors.append(f'{c} -> {out}')
                gl = ''
                t_ack = time.time()
                while time.time() - t_ack < 3.0:  # game.log 刷盘略有延迟，等回执行拿日期和 log 输出（拿不到也不算失败）
                    gl = _read_from(GAME_LOG, g0)
                    if ack in gl:
                        break
                    time.sleep(0.05)
                time.sleep(0.05)
                el = _read_from(config.ERROR_LOG, e0)
                if refresh_snapshot:
                    _wait_dump_written(dump_before, 60.0)
                return self._finish(gl, el, ack, t0, outputs, game_errors)
            # 末尾不留换行：否则 run 会把空行当成一条命令，回显 "Unknown command"
            cmd_file.write_text('\n'.join(cmds + [ack_cmd]), encoding='ascii')
            try:
                if config.TRIGGER == 'keyboard':
                    try:
                        keyboard.run_console_line('run ' + config.CMD_FILE_NAME)
                    except keyboard.FocusLost as e:
                        raise ConsoleError(f'{e}。命令没有执行；游戏控制台可能停在打开状态，请在游戏里按 ` 关掉后重试。') from e
                else:
                    _ding()
                gl = ''
                while time.time() - t0 < timeout:
                    gl = _read_from(GAME_LOG, g0)
                    if ack in gl:
                        break
                    time.sleep(0.1)
                else:
                    if config.TRIGGER == 'manual':
                        raise ConsoleError(
                            f'{timeout:.0f} 秒内没等到触发。请确认 F9 触发器（tools/trigger_hotkey.py）在运行，'
                            '切到游戏、确认控制台关着、没有输入框拿着焦点，再按 F9'
                            '（或手动按 ` 输入 run mcp_cmd.txt 回车再按 `），然后重新下旨。'
                            '这一批已作废，迟按不会再执行。')
                    raise ConsoleError(
                        f'{timeout:.0f} 秒内没收到回执。常见原因：控制台原本是开着的（按键把它关了），'
                        '或者游戏窗口没切到前台。请在游戏里确认控制台已关闭后重试。'
                        '注意：失败时敲进去的字符可能被当成快捷键（空格=暂停/继续）。')
            finally:
                # 不管成功、超时还是出错，都把命令文件换成无害的空操作：
                # 否则 manual 模式下迟按 / 多按一次触发键，会把上一批（比如加资源）再执行一遍。
                cmd_file.write_text(f'effect log = "{_IDLE}"', encoding='ascii')
            time.sleep(0.1)  # 给 error.log 一点刷盘时间
            el = _read_from(config.ERROR_LOG, e0)
            if refresh_snapshot:
                _wait_dump_written(dump_before, 60.0)
        return self._finish(gl, el, ack, t0, outputs, game_errors)

    @staticmethod
    def _finish(gl: str, el: str, ack: str, t0: float, outputs: list[str], game_errors: list[str]) -> ExecResult:
        date = None
        logs: list[str] = []
        for ln in gl.splitlines():
            m = _LOG_EFFECT.search(ln)
            if not m:
                continue
            text = m.group(1).rstrip()
            if text == ack:
                d = _DATE.search(ln)
                date = d.group(1) if d else None
            else:
                logs.append(text)
        errors = [ln for ln in el.splitlines() if ln.strip()] + game_errors
        return ExecResult(ok=not errors, game_date=date, errors=errors, logs=logs, outputs=outputs,
                          elapsed_s=time.time() - t0)

    # ---- 便捷封装 ----
    def exec_effect(self, script: str, refresh_snapshot: bool = False) -> ExecResult:
        """走 `effect_file <一次性文件>`，而不是 `effect <一行>`。【已验证】原因：
        - error.log 会对完全相同的错误去重，`effect` 的报错里文件名为空，同样的错第二次就不记了；
          effect_file 的报错带文件名（`in file: "mcp_eff_xxx.txt" near line: 3`），每次唯一。
        - 支持多行脚本，报错行号也对得上。"""
        if FAIR_PLAY:
            raise FairPlayError('公平模式：不允许执行效果脚本（exec_effect）。改动游戏请用 run_action 里和界面操作等价的命令')
        if not script.strip():
            raise ValueError('空脚本')
        if not script.isascii():
            raise ValueError('脚本里有非 ASCII 字符（M0 的文件编码/游戏解析未验证）')
        name = f'mcp_eff_{secrets.token_hex(4)}.txt'
        path = config.USER_DIR / name
        path.write_text(script.strip(), encoding='ascii')
        try:
            return self.exec_lines([f'effect_file {name}'], refresh_snapshot=refresh_snapshot)
        finally:
            path.unlink(missing_ok=True)

    def eval_text(self, text: str) -> ExecResult:
        """用 `log` 效果求值本地化命令，例如 "[This.GetName]"，结果在 logs 里。"""
        if '"' in text:
            raise ValueError('文本里不能有双引号')
        # 【已验证】game.log 也会对完全相同的行去重，所以加一次性前缀，读回来再去掉
        tag = f'mcp_eval_{secrets.token_hex(3)}|'
        res = self.exec_lines([f'effect log = "{tag}{text}"'])
        res.logs = [l[len(tag):] if l.startswith(tag) else l for l in res.logs]
        return res

    def set_paused(self, paused: bool, refresh_snapshot: bool = False) -> ExecResult:
        return self.exec_lines([f'game_paused {"true" if paused else "false"}'], refresh_snapshot=refresh_snapshot)

    def dump_gamestate(self) -> Path:
        """单独触发一次 debug_dumpgamestate，等文件写完后返回路径。
        不先删旧文件：导出失败时旧快照还能用。"""
        self.exec_lines([], refresh_snapshot=True)
        return dump_path()


_IDLE = 'mcp_idle'


def dump_path() -> Path:
    return config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt'


def _stat(p: Path) -> tuple[int, int] | None:
    try:
        st = p.stat()
        return (st.st_mtime_ns, st.st_size)
    except FileNotFoundError:
        return None


def _wait_dump_written(before: tuple[int, int] | None, timeout: float) -> None:
    """等 dump 文件相对 before 发生变化，并且大小连续两次不变（文件没有结束标记，只能这样判断）。"""
    out = dump_path()
    t0, last = time.time(), None
    while time.time() - t0 < timeout:
        cur = _stat(out)
        # _mark_write (any process) sets the mtime an hour back: a step backwards at the same size is not an export
        if cur is not None and cur[1] > 0 and (before is None or cur[0] > before[0] or cur[1] != before[1]):
            if cur == last:
                return
            last = cur
        time.sleep(0.3)
    raise ConsoleError(f'{timeout:.0f} 秒内 dump 文件没有更新完：{out}（旧快照仍保留）')


def _ding() -> None:
    """manual 模式：提示音，告诉皇帝"有一批旨意等着按触发键"。"""
    try:
        import winsound
        winsound.MessageBeep(winsound.MB_ICONASTERISK)
    except Exception:
        pass

"""Game lifecycle: saves, load, exit to menu, new game.

Split out of actions_registry.py (2026-12-02); see actions_registry.py for how the parts are loaded."""
from __future__ import annotations

from . import actions_advisor, actions_alerts, actions_diplomacy, actions_economy, actions_fleets, actions_reports
from .actions_core import action


# ---------------- 游戏生命周期：存档 / 读档 / 回主菜单 / 开新局（2026-11-30） ----------------

def _lifecycle(pipe) -> dict:
    import json as _json
    return _json.loads(pipe.request('lifecycle_status').get('output') or '{}')


def _save_meta(path) -> dict:
    import zipfile
    out = {}
    try:
        with zipfile.ZipFile(path) as z:
            text = z.read('meta').decode('utf-8', 'replace')
        for line in text.splitlines():
            if '=' in line and line[:1] not in ' \t{}':
                k, v = line.split('=', 1)
                if k in ('name', 'date', 'version'):
                    out[k] = v.strip().strip('"')
    except Exception as e:  # 云存档占位 / 写到一半
        out['error'] = str(e)
    return out


def _all_saves() -> list:
    from . import config
    rows = []
    for p in config.SAVE_DIR.glob('*/*.sav'):
        st = p.stat()
        rows.append({'save': f'{p.parent.name}/{p.name}', 'mtime': st.st_mtime, 'size_kb': st.st_size // 1024, '_path': p})
    rows.sort(key=lambda r: r['mtime'], reverse=True)
    return rows


@action('lifecycle_status', 'Read-only: where the game is. state = in_game / front_end (main menu) / other (loading), and '
        'in_game = true when a campaign is running (session setup check); paused = the game\'s own flag; '
        'open_popups = how many event popups are open (null when unknown); open_diplo_windows = incoming diplomacy windows '
        'that are open, which list_popups does not show (null when unknown)')
def _lifecycle_status(ctx) -> dict:
    st = _lifecycle(ctx.pipe())
    state = st.get('state') or 'unknown'
    paused = st.get('paused')  # read from the game's own flag; None outside a game or on a core without the signature
    return {'state': state, 'in_game': state == 'in_game', 'paused': paused if isinstance(paused, bool) else None,
            'open_popups': _open_popups(ctx.pipe()) if state == 'in_game' else None,
            'open_diplo_windows': _open_diplo_windows(ctx) if state == 'in_game' else None}


def _open_diplo_windows(ctx):
    """The open incoming diplomacy windows, named; None when they cannot be read. They stop the game like a popup."""
    try:
        rows = actions_diplomacy.diplo_window_rows(ctx.pipe(), lambda: ctx.snapshot(86400), open_only=True)
    except Exception:  # noqa: BLE001 - the status stays readable without them
        return None
    keep = ('seq', 'action', 'from', 'from_name', 'pending_answer')
    return None if rows is None else [{k: x.get(k) for k in keep} for x in rows]


def _open_popups(pipe):
    """How many event popups are open (a memory read, no export); None when that cannot be read. Popups that do not
    pause the game leave no other trace for a script that only waits on the date."""
    lister = getattr(pipe, 'list_popups', None)
    if lister is None:
        return None
    try:
        r = lister()
    except Exception:  # noqa: BLE001 - the status stays readable without the count
        return None
    if not isinstance(r, dict) or not r.get('ok') or not isinstance(r.get('popups'), list):
        return None
    return len(r['popups'])


@action('list_saves', '本地存档列表（只读）：最新的在前，带存档名、帝国名、游戏日期。云存档不在本地，列不出来',
        params={'limit': '最多列多少个，默认 20', 'folder': '只看这个帝国文件夹（save 字段斜杠前那段）'})
def _list_saves(ctx, limit: int = 20, folder: str | None = None) -> dict:
    import time as _t
    rows = [r for r in _all_saves() if not folder or r['save'].split('/')[0] == folder][: int(limit)]
    out = []
    for r in rows:
        m = _save_meta(r['_path'])
        out.append({'save': r['save'], 'empire': m.get('name'), 'game_date': m.get('date'),
                    'saved_at': _t.strftime('%Y-%m-%d %H:%M', _t.localtime(r['mtime'])), 'size_kb': r['size_kb']})
    return {'saves': out, 'note': '读档：run_action load_game {save, confirm:true}（会重启游戏）'}


_SAVE_ATTEMPTS = 3    # the game drops a save without a word when a state dump follows it within ~0.3 s (save_guard)
_SAVE_RETRY_S = 8.0   # a save that was not dropped is on disk in under a second
_SAVE_SETTLE_S = 1.0  # after the file shows up, before it is read and before dumps may run again


@action('save_game', '【会写存档文件】存一个本地存档（不走云存档），放在当前帝国的存档文件夹里，和界面"存档"一样',
        params={'name': '存档名（不含 .sav；不能有 \\ / : * ? " < > |）', 'overwrite': '同名存档已存在时覆盖，默认 false'})
def _save_game(ctx, name: str, overwrite: bool = False) -> dict:
    import time as _t

    from . import save_guard
    pipe = ctx.pipe()
    before = {r['save']: r['mtime'] for r in _all_saves()}
    out = ''
    try:
        for attempt in range(1, _SAVE_ATTEMPTS + 1):
            save_guard.begin()  # dumps from any process wait from here on (console.exec_lines)
            r = pipe.request('save_game', name=str(name), overwrite=bool(overwrite))
            out = r.get('output') or ''
            if not r.get('game_ok'):
                return {'ok': False, 'output': out}
            if out.endswith('returned 1)') and attempt == 1:
                # 1 = the name is taken and the game started no save; its "save requested" text would contradict that
                now = {r['save']: r['mtime'] for r in _all_saves()}
                written = any(k.endswith('/' + str(name) + '.sav') and v != before.get(k) for k, v in now.items())
                return {'ok': False, 'file_written': written,
                        'error': f'{name}.sav already exists, the game did not save; pass overwrite=true to replace it'}
            t0 = _t.time()
            while _t.time() - t0 < _SAVE_RETRY_S:  # the game's background task writes the file
                _t.sleep(0.1)
                for row in _all_saves():
                    if row['save'].endswith('/' + str(name) + '.sav') and row['mtime'] != before.get(row['save']):
                        _t.sleep(_SAVE_SETTLE_S)
                        return {'ok': True, 'save': row['save'], 'meta': _save_meta(row['_path']), 'attempts': attempt}
        return {'ok': False, 'output': out, 'attempts': _SAVE_ATTEMPTS,
                'error': f'no save file after {_SAVE_ATTEMPTS} requests, {_SAVE_RETRY_S:.0f} s each (the game accepted '
                         'every request; a save is dropped when a state dump follows it within ~0.3 s)'}
    finally:
        save_guard.end()


@action('exit_to_menu', '【会改动游戏】退出当前这局回到主菜单（= 界面 Resign → Exit to Menu）。不会自动存档，先 save_game',
        params={'confirm': '必须为 true（防误调）'})
def _exit_to_menu(ctx, confirm: bool = False) -> dict:
    import time as _t
    if not confirm:
        return {'ok': False, 'error': '会离开当前这局；先 save_game，再带 confirm=true 调用'}
    pipe = ctx.pipe()
    r = pipe.request('exit_to_menu')
    if not r.get('game_ok'):
        return {'ok': False, 'output': r.get('output')}
    for _ in range(30):
        _t.sleep(1)
        if _lifecycle(pipe).get('state') == 'front_end':
            return {'ok': True, 'state': 'front_end'}
    return {'ok': False, 'error': '30 秒内没回到主菜单', 'state': _lifecycle(pipe).get('state')}


@action('set_game_speed', '【会改动游戏】Changes the game speed (UI-equivalent: the game\'s own numpad + / - speed keys, posted to the '
        'game window without taking the focus). speed 1..5 = Slowest, Slow, Normal speed, Fast, Fastest. Does not '
        'pause or unpause. While the game runs it measures game days per real second before and after (about 13 s) '
        'and says whether the rate changed; while paused the keys are sent unverified',
        params={'speed': '1..5 (5 = Fastest)', 'measure': 'measure the rate when unpaused (default true)'})
def _set_game_speed(ctx, speed: int, measure: bool = True) -> dict:
    from . import game_speed, keyboard
    pipe = ctx.pipe()
    if _lifecycle(pipe).get('state') != 'in_game':
        return {'ok': False, 'error': 'not in a game (the speed keys only work in a running campaign)'}
    try:
        game_speed.key_plan(int(speed))
    except (TypeError, ValueError) as e:
        return {'ok': False, 'error': str(e)}
    hwnd = keyboard.find_game_window()
    if not hwnd:
        return {'ok': False, 'error': 'game window not found'}

    def post(k: str) -> None:
        if k == '+':
            keyboard.post_key(hwnd, game_speed.VK_ADD, game_speed.SC_ADD)
        else:
            keyboard.post_key(hwnd, game_speed.VK_SUBTRACT, game_speed.SC_SUBTRACT)

    def paused():
        flag = _lifecycle(pipe).get('paused')      # the game's own flag; None on a core without the signature
        return flag if isinstance(flag, bool) else None

    def read_date():
        """The game date from an `effect log` receipt (a log line only; in_game was checked above)."""
        from .console import GameConsole
        try:
            return game_speed.normalize_date(GameConsole().exec_lines(['effect log = "set_game_speed_probe"'],
                                                                      timeout=10).game_date)
        except Exception:  # noqa: BLE001 - bridge reloading or game loading: no rate, the keys still go out
            return None

    return game_speed.set_speed(int(speed), post=post, read_date=read_date if measure else None,
                                paused=paused if measure else None)


@action('new_game','【会改动游戏】在主菜单开新局：点 New Game → 选帝国列表第一行（联合国 UNE，开局后核对帝国名）→ Select→ Play。'
        '难度 / 铁人 / 星系大小 / 胜利年份沿用游戏记住的上次设置（现在：ensign、非铁人、medium、victory_year 300），开局后读出来给你核对。'
        '不抢焦点（按键和点击都是投递给游戏窗口的消息）；鼠标指针会两次跳到游戏窗口上各约半秒再回来（点 New Game、点帝国列表第一行）。窗口被拉伸（大小 ≠ 渲染分辨率）时拒绝执行。在局里时先 save_game + exit_to_menu',
        params={})
def _new_game(ctx) -> dict:
    import re as _re
    import time as _t
    from . import game_ui
    from .localisation import render
    pipe = ctx.pipe()
    st = _lifecycle(pipe).get('state')
    if st != 'front_end':
        return {'ok': False, 'error': f'不在主菜单（state={st}）；先 save_game + exit_to_menu'}
    res = game_ui.new_game_from_menu(pipe)
    if not res.get('ok'):
        return res
    _t.sleep(2)
    # 开局介绍窗口（"<Origin> … BEGIN!"，interface/start_screen.gui，BEGIN = shortCut RETURN）以前每局都没关（2026-12-01 皇帝发现）。
    # 刚进局时最上层就是它，往游戏窗口投递一次 RETURN 关掉（PostMessage，不抢焦点）
    try:
        from . import keyboard
        hwnd = keyboard.find_game_window()
        if hwnd:
            _t.sleep(1.5)
            keyboard.post_key(hwnd, 0x0D, 0x1C)
            res.setdefault('steps', []).append('closed the origin intro window (posted RETURN)')
    except Exception as e:  # noqa: BLE001
        res.setdefault('steps', []).append(f'could not close the intro window: {e}')
    s = ctx.snapshot(0)
    me = s.player_country_id()
    settings = {}
    try:
        text = s.path.read_text('utf-8', errors='replace')
        i = text.find('victory_year=')
        blk = text[max(0, i - 2500): i + 40]
        for k in ('difficulty', 'ironman', 'victory_year', 'aggressiveness'):
            m = _re.search(r'\b' + k + r'=(\S+)', blk)
            if m:
                settings[k] = m.group(1)
    except Exception as e:
        settings['error'] = str(e)
    if me is None:
        res.update({'ok': False, 'error': '开局了但没有玩家国家（观察者局）：选帝国那一下可能没点中'})
        return res
    _, c = s.country(me)
    res.update({'date': s.date, 'player_country': me, 'empire': render(c.get('name')), 'settings': settings})
    if 'United Nations of Earth' not in str(res['empire']) and '联合国' not in str(res['empire']):
        res['warning'] = (f"the empire is {res['empire']!r}, not the United Nations of Earth: the first row of the "
                          'empire list was something else. exit_to_menu and report it to the tool maker')
    return res


@action('load_game', '【会改动游戏，重启游戏】读一个本地存档：退回主菜单 → 关游戏 → 带 -quick=存档 重新启动游戏直接读档（实测约 40 秒进局）。'
        '当前这局没存的进度会丢，先 save_game。公平：只用于崩溃 / 换局恢复，不用来悔棋。'
        'No need to start the game first: with no game running it just launches; a game at the main menu or still '
        'starting is force-closed if WM_CLOSE does not close it within 45 s',
        params={'save': 'list_saves 里的 save 字段（文件夹/文件名.sav）', 'confirm': '必须为 true'})
def _load_game(ctx, save: str, confirm: bool = False) -> dict:
    import os
    import time as _t
    if not confirm:
        return {'ok': False, 'error': '会关掉并重启游戏；当前进度先 save_game，再带 confirm=true 调用'}
    target = next((r for r in _all_saves() if r['save'] == str(save).replace('\\', '/')), None)
    if not target:
        return {'ok': False, 'error': f'没有这个本地存档：{save}（看 list_saves）'}
    meta = _save_meta(target['_path'])
    # 防并发：2026-11-30 大臣和我同时调 load_game，起了两个游戏进程，两个都开着管道、请求随机落到其中一个。
    import tempfile
    lock = os.path.join(tempfile.gettempdir(), 'stellaris_mcp_load_game.lock')
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    except FileExistsError:
        # Stale lock: its owner process is gone (minister 2417: the game crashed during a load, the caller was killed, the lock
        # stayed and every retry was refused for 10 minutes). Take it over when the owner pid is dead and no game is running.
        try:
            owner = int(open(lock, encoding='utf-8').read().strip() or 0)
        except (OSError, ValueError):
            owner = 0
        if _pid_alive(owner) and _t.time() - os.path.getmtime(lock) < 600:
            return {'ok': False, 'error': f'另一个 load_game 正在进行（进程 {owner}，最多 4 分钟；游戏崩溃时它会马上返回）；等它结束'}
        os.remove(lock)
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.write(fd, str(os.getpid()).encode())
        os.close(fd)
    try:
        return _load_game_locked(ctx, target, meta)
    finally:
        try:
            os.remove(lock)
        except OSError:
            pass


def _pid_alive(pid: int) -> bool:
    """Is a process with this pid still running (Windows: OpenProcess + GetExitCodeProcess == STILL_ACTIVE)?"""
    if not pid:
        return False
    import ctypes
    k32 = ctypes.windll.kernel32
    h = k32.OpenProcess(0x1000, False, int(pid))  # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return False
    try:
        code = ctypes.c_ulong()
        return bool(k32.GetExitCodeProcess(h, ctypes.byref(code))) and code.value == 259
    finally:
        k32.CloseHandle(h)


def _write_shortcut(path: str, target: str, arguments: str, cwd: str, show: int = 7) -> None:
    """Write a .lnk (IShellLink through pywin32, which the mcp package already requires on Windows).
    show: 1 normal, 3 maximised, 7 minimised and not activated - the only three values a shortcut can hold."""
    import pythoncom
    from win32com.shell import shell
    pythoncom.CoInitialize()
    try:
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        link.SetPath(target)
        link.SetArguments(arguments)
        link.SetWorkingDirectory(cwd)
        link.SetShowCmd(show)
        link.QueryInterface(pythoncom.IID_IPersistFile).Save(path, 0)
    finally:
        pythoncom.CoUninitialize()


def _launch_detached(argv: list, cwd: str, name: str = 'stellaris_mcp_launch') -> str:
    """在我们的进程树 / 作业对象之外启动游戏。
    【根因，2026-12-02】大臣 2410–2411 两次 load_game 后游戏 1–2 分钟内消失（桥接日志没有 detached、没有崩溃转储 = 被 TerminateProcess）：
    mcp Python SDK（mcp/os/win32/utilities.py）把 stdio 服务器放进 KILL_ON_JOB_CLOSE、不许脱离的作业对象，服务器 Popen 出来的游戏也在里面；
    大臣用 mcpcall.py 一次一个服务器，调用结束 → 作业关闭 → 游戏被一起杀掉（时间点正好是 load_game 返回后）。
    办法：写个快捷方式（最初是 .bat）交给 explorer.exe 打开（真正启动发生在资源管理器外壳进程里，不在我们的作业里）。"""
    import os
    import subprocess
    import tempfile
    # 【实测 2026-12-02】CREATE_BREAKAWAY_FROM_JOB 在嵌套作业里"成功"但孙进程照样被杀，所以直接走 explorer（实测作业关闭后存活）
    # A shortcut, not a .bat: explorer ran the .bat in a visible console that took the foreground for a moment (the
    # user, 2026-12-14: "focus is stolen a lot"). A .lnk starts the program itself, with show command 7
    # (SW_SHOWMINNOACTIVE): no console, and a window that honours the startup show command opens minimised without
    # being activated (load_game un-minimises the game with show_no_activate).
    lnk = os.path.join(tempfile.gettempdir(), name + '.lnk')
    _write_shortcut(lnk, argv[0], subprocess.list2cmdline(argv[1:]), cwd)
    subprocess.Popen(['explorer.exe', lnk], close_fds=True)
    return 'launched via explorer.exe (outside our job object)'


def _restore_layout() -> str:
    """Side layout after a relaunch: strip the game's caption, tile the chat window, start the dock - exactly
    `tools/launch_game.py --place-only`. 2026-12-14: load_game left a captioned, undocked game (the user: "window
    does not look docked"); the dock had died with the Claude app's self-update, and only launch_game.py started
    it. Runs through explorer like the game: a dock started inside our job object dies with the server."""
    import sys
    from pathlib import Path
    script = Path(__file__).resolve().parents[2] / 'tools' / 'launch_game.py'
    if not script.exists():
        return f'layout not restored: {script} is missing'
    exe = Path(sys.executable).with_name('pythonw.exe')
    _launch_detached([str(exe if exe.exists() else sys.executable), str(script), '--place-only'], str(script.parent.parent),
                     name='stellaris_mcp_layout')
    return 'window layout + dock restored (tools/launch_game.py --place-only, detached)'


def _crash_folder_since(t0: float, root=None) -> str | None:
    """Name of the newest crash folder (`<user dir>/crashes/stellaris_*`) written at or after t0 (epoch seconds), None when
    there is none. Campaign 9, 2214.12: a failed load answered with the newest folder of any age, eleven days old, and
    called an outside close a crash."""
    from . import config
    best = None
    try:
        for d in (root or config.USER_DIR / 'crashes').glob('stellaris_*'):
            m = d.stat().st_mtime
            if m >= t0 and (best is None or m > best[0]):
                best = (m, d.name)
    except OSError:
        return None
    return best[1] if best else None


def _game_processes() -> int:
    import subprocess
    out = subprocess.run(['tasklist', '/FI', 'IMAGENAME eq stellaris.exe', '/NH'], capture_output=True, text=True,
                         creationflags=subprocess.CREATE_NO_WINDOW).stdout  # no console flash
    return (out or '').lower().count('stellaris.exe')


def _kill_game() -> str:
    import subprocess
    r = subprocess.run(['taskkill', '/F', '/IM', 'stellaris.exe'], capture_output=True, text=True,
                       creationflags=subprocess.CREATE_NO_WINDOW)
    return f'force-closed stellaris.exe (taskkill exit {r.returncode})'


def _close_game(steps: list, *, allow_kill: bool, find_window, processes, post_close, kill, sleep, clock,
                repost_s: float = 10, kill_after_s: float = 45, give_up_s: float = 150) -> str | None:
    """Close the running game; None when no window and no stellaris.exe are left, else the error text.
    Minister 2710.01 (2026-12-29): launch_game.py had just started a game, load_game posted WM_CLOSE once to the window
    it found, and 90 s later the game was still at the main menu ('90 秒内游戏没退出'). The game re-creates its window
    while starting (bridge log: two handles within a second), so a handle found early can be dead by the time the close
    lands. Cause not verified. So: re-find the window and re-post WM_CLOSE every repost_s; when nothing can be lost
    (allow_kill: the game was not in a campaign) force-close it after kill_after_s; with no game running this is a no-op."""
    t0 = clock()
    last_post = None
    posts = 0
    killed = False
    while True:
        hwnd = find_window()
        if not hwnd and not processes():
            if posts or killed:
                steps.append(f'game gone after {clock() - t0:.0f}s ({posts} WM_CLOSE)')
            return None
        el = clock() - t0
        if hwnd and (last_post is None or el - last_post >= repost_s):
            post_close(hwnd)
            posts += 1
            last_post = el
            if posts == 1:
                steps.append('sent WM_CLOSE')
        if allow_kill and not killed and el >= kill_after_s:
            steps.append(kill())
            killed = True
        if el >= give_up_s:
            if hwnd:
                return (f'the game window was still open {give_up_s:.0f} s after {posts} WM_CLOSE'
                        + (' and a force close' if killed else
                           '; it was in a campaign, so it was not force-closed (a confirmation dialog may be open)'))
            return 'the game window closed but stellaris.exe is still running; not launching a second game'
        sleep(1)


def _load_game_locked(ctx, target, meta) -> dict:
    import os
    import time as _t
    from . import config, keyboard
    pipe = ctx.pipe()
    steps = []
    try:
        if _lifecycle(pipe).get('state') == 'in_game':
            pipe.request('exit_to_menu')
            for _ in range(30):
                _t.sleep(1)
                if _lifecycle(pipe).get('state') == 'front_end':
                    break
            steps.append('exited to menu')
    except Exception as e:
        steps.append(f'exit skipped: {e}')
    try:
        before = _lifecycle(pipe).get('state') or 'unknown'
    except Exception:  # noqa: BLE001 - no pipe yet: a game that is still starting, or none
        before = 'no pipe'
    err = _close_game(steps, allow_kill=before != 'in_game',
                      find_window=keyboard.find_game_window, processes=_game_processes,
                      post_close=lambda h: keyboard.user32.PostMessageW(h, 0x0010, 0, 0),  # WM_CLOSE
                      kill=_kill_game, sleep=_t.sleep, clock=_t.time)
    if err:
        return {'ok': False, 'steps': steps, 'state_before_close': before, 'error': err}
    steps.append('game closed')
    _t.sleep(3)
    # 启动参数 -quick=<存档目录下的相对路径>：命令行解析 sub_166920 把它写进"待读存档"全局（0x2a29bc0），前端每帧更新 sub_9cc410 读到后直接读档。
    # （-continuelastsave 读 continue_game.json，那个文件平时被 debug_dumpgamestate 改成 dump_mcp.sav.txt，实测不读档。）
    exe = config.GAME_DIR / 'stellaris.exe'
    # 【根因，2026-12-02】前端更新 sub_9cc410 在 0x9cccf8 一带：全局开关 0x2a296d8 为真时读 continue_game.json（sub_a7f700，解析出 title / desc / date
    # 就置"有继续"），然后**用它的 title 覆盖 -quick 的待读存档路径**（0x9cce74 → 0x2a29bc0）。我们每次 debug_dumpgamestate 都会把 continue_game.json
    # 改成 save games/dump_mcp.sav.txt，所以 -quick 读的其实是最近一次导出（大臣 2412 报：怎么读都回到 2412.02.24 = 当时的导出）。
    # 这个开关当时是 1（运行中的游戏命令行里没有 -continuelastsave，开关含义未查清）。办法：启动前把 continue_game.json 指向要读的存档，两条路都读它。
    try:
        import json as _json
        cg = config.USER_DIR / 'continue_game.json' if hasattr(config, 'USER_DIR') else None
        if cg is None:
            from pathlib import Path as _P
            cg = _P.home() / 'Documents' / 'Paradox Interactive' / 'Stellaris' / 'continue_game.json'
        cg.write_text(_json.dumps({'title': 'save games/' + target['save'], 'desc': meta.get('name') or '', 'date': meta.get('date') or ''},
                                  ensure_ascii=False, indent='	'), 'utf-8')
        steps.append('continue_game.json -> ' + target['save'])
        # Leashes / escorts refer to fleets of the timeline we are leaving; stale entries would drag fleets around after the load
        for pth in (actions_fleets._leash_path(), actions_fleets._escort_path(), actions_fleets._merge_moves_path(),
                    actions_fleets._ground_seen_path(), actions_alerts.ROSTER, actions_alerts.SEEN, actions_alerts.POSITIONS,
                    actions_alerts.SIGHTINGS, actions_alerts.DEFENDERS,
                    actions_advisor.UPGRADE_CACHE, actions_advisor.STABILITY_HISTORY,
                    actions_alerts.COMBAT_SEEN, actions_alerts.CAPPED_SINCE, actions_alerts.COLONY_ROSTER,
                    actions_alerts.TRADE_ORDERS_SEEN, actions_alerts.TRADE_ORDER_AMOUNTS, actions_alerts.CIV_ORDERS,
                    actions_alerts.TRADE_ORDER_PRICES, actions_economy.STOCK_LEDGER, actions_alerts.LEARNED_CAPS, actions_reports._econ_track_path(),
                    actions_reports._research_track_path()):
            if pth.exists():
                pth.write_text('{}', 'utf-8')
        steps.append('cleared pursuit leashes and escorts')
    except Exception as e:  # noqa: BLE001
        steps.append(f'could not rewrite continue_game.json: {e}')
    # Root cause found by the minister (2026-12-02, verified): the game loads the most recently modified .sav of the empire
    # folder, whatever -quick / continue_game.json say (history: keep_2412 newest -> 2412.02.24; autosave 2411.01 newest
    # -> 2411.01.01 even with a read-only continue_game.json pointing at war2410; after touching war2410.sav -> 2410.01.01).
    # So make the target the newest file. Only its mtime changes; the content is untouched.
    try:
        os.utime(target['_path'], None)
        steps.append('touched target save (newest .sav in its folder)')
    except OSError as e:
        steps.append(f'could not touch target save: {e}')
    steps.append(_launch_detached([str(exe), '-gdpr-compliant', '-quick=' + target['save']], str(config.GAME_DIR)))
    steps.append('launched with -quick=' + target['save'])
    t0 = _t.time()
    state = None
    while _t.time() - t0 < 240:
        _t.sleep(3)
        # The game can crash while loading (minister 2417: divide by zero ~45 s after launch). Without this check the call
        # waited the full 4 minutes holding the load lock, and retries were refused meanwhile.
        if _t.time() - t0 > 20 and not _game_processes():
            crash = _crash_folder_since(t0)
            return {'ok': False, 'steps': steps, 'crash_dump': crash,
                    'error': ('the game process exited while loading the save. '
                              + (f'It wrote crash folder {crash}: a crash. ' if crash else
                                 'No crash folder was written for this launch, so it is not a crash the game caught: the '
                                 'process was closed or killed from outside, or died without a report (2026-12-14: closed '
                                 'from outside while its window was not responding in the loading screen). ')
                              + 'load_game can be retried as it is')}
        try:
            state = _lifecycle(pipe).get('state')
            if state == 'in_game':
                break
        except Exception:
            pass
    else:
        return {'ok': False, 'steps': steps, 'error': f'4 分钟内没进局（state={state}）'}
    steps.append(f'in game after {_t.time() - t0:.0f}s')
    hwnd = keyboard.find_game_window()
    if hwnd:  # 后台启动的游戏会最小化
        keyboard.show_no_activate(hwnd)
    try:
        steps.append(_restore_layout())
    except Exception as e:  # noqa: BLE001
        steps.append(f'layout not restored: {e}')
    s = None
    for _ in range(5):  # 刚进局时导出存档偶尔访问冲突（被 SEH 兜住），稍等重试
        _t.sleep(4)
        try:
            s = ctx.snapshot(0)
            break
        except Exception as e:
            steps.append(f'snapshot retry: {e}')
    if s is None:
        return {'ok': False, 'steps': steps, 'error': '进局了但读不到游戏状态'}
    ok = s.date == meta.get('date')
    return {'ok': ok, 'steps': steps, 'loaded_date': s.date, 'expected_date': meta.get('date'), 'save': target['save'],
            'note': None if ok else '日期对不上：游戏读的可能不是这个存档'}

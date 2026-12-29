"""Timelapse of the game window for demo clips: passive screenshots as game time passes, then a video and a GIF.

Capture: the client area is copied with PrintWindow (PW_CLIENTONLY | PW_RENDERFULLCONTENT) into a memory bitmap,
scaled down with StretchBlt (HALFTONE) and written as a PNG. Nothing is posted to the game and no window is
activated, moved, resized or shown, so the user keeps the focus and the game state is untouched.

Trigger: by game date (a frame each time the date has advanced --every-days days since the last frame; a paused
game writes nothing) or by wall clock (--every-seconds). The game date comes from an `effect log` receipt
(console.py; the game's main thread is busy ~0.3 s per read, so the date is polled at most every 15 s). When the
bridge cannot be reached the recorder falls back to a wall-clock frame every FALLBACK_S seconds with no date.

View: a frame that is due waits until the galaxy map shows at least MIN_SHARE of our systems (camera_frame read plus
the newest gamestate dump); the recorder only looks, tools/camera_home.py is what moves the camera.

Usage (.venv\\Scripts\\python tools\\timelapse.py ...):
  record [--out DIR] [--every-days N] [--every-seconds S] [--width PX] [--max-frames N] [--poll S]
  stop                      end the running recorder
  status                    is a recorder running, where it writes, how many frames so far
  render --frames DIR --out FILE.mp4|FILE.webm [--gif FILE.gif] [--fps 12] [--gif-width 480] [--gif-fps 8]
         [--no-caption]     turn the frames into a video (and a GIF) with app/timelapse_render.js (Electron)
Frames go to %LOCALAPPDATA%\\stellaris_mcp\\timelapse\\<YYYYmmdd_HHMMSS>\\ by default: f_000001.png ... plus
frames.jsonl, one line {"seq", "file", "wall", "date", "in_view"} per frame (in_view = share of our systems, or null).
"""
import argparse
import ctypes
import json
import os
import re
import struct
import subprocess
import sys
import time
import zlib
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'mcp_server'))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import camera_home  # noqa: E402
from stellaris_mcp import keyboard  # noqa: E402

MUTEX_NAME = 'Local\\stellaris_mcp_timelapse'
STOP_EVENT_NAME = 'Local\\stellaris_mcp_timelapse_stop'
ERROR_ALREADY_EXISTS = 183
EVENT_MODIFY_STATE = 0x0002
SYNCHRONIZE = 0x00100000
WAIT_OBJECT_0 = 0
PW_CLIENTONLY = 1
PW_RENDERFULLCONTENT = 2
HALFTONE = 4
SRCCOPY = 0x00CC0020
CREATE_NO_WINDOW = 0x08000000
MIN_DATE_POLL_S = 15.0       # one date read holds the game's main thread ~0.3 s
FALLBACK_S = 60.0            # frame interval when the date cannot be read and --every-seconds is not given
MIN_SHARE = 0.6              # a view with fewer of our systems than this is not a picture of the empire
MIN_CLIENT = 200             # a smaller client area is a minimised or collapsed window
DAYS_PER_MONTH, MONTHS_PER_YEAR = 30, 12
_DATE_RE = re.compile(r'^(\d+)\.(\d{1,2})\.(\d{1,2})$')

user32 = ctypes.WinDLL('user32', use_last_error=True)
gdi32 = ctypes.WinDLL('gdi32', use_last_error=True)
kernel32 = ctypes.WinDLL('kernel32', use_last_error=True)
for _f in (kernel32.CreateMutexW, kernel32.CreateEventW, kernel32.OpenEventW, kernel32.OpenMutexW):
    _f.restype = ctypes.c_void_p
kernel32.SetEvent.argtypes = [ctypes.c_void_p]
kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
kernel32.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, wintypes.UINT]
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsIconic.argtypes = [wintypes.HWND]
user32.GetClientRect.argtypes = [wintypes.HWND, ctypes.c_void_p]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SetStretchBltMode.argtypes = [wintypes.HDC, ctypes.c_int]
gdi32.SetBrushOrgEx.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
gdi32.StretchBlt.argtypes = [wintypes.HDC] + [ctypes.c_int] * 4 + [wintypes.HDC] + [ctypes.c_int] * 4 + [wintypes.DWORD]
gdi32.GetDIBits.argtypes = [wintypes.HDC, wintypes.HBITMAP, wintypes.UINT, wintypes.UINT, ctypes.c_void_p,
                            ctypes.c_void_p, wintypes.UINT]
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteDC.argtypes = [wintypes.HDC]


# ---- pure helpers (no Windows needed) ----

def parse_date(text) -> tuple[int, int, int] | None:
    """'2215.08.09' -> (2215, 8, 9); None for anything that is not a Stellaris date."""
    m = _DATE_RE.match(str(text or '').strip())
    if not m:
        return None
    y, mo, d = (int(g) for g in m.groups())
    if not (1 <= mo <= MONTHS_PER_YEAR and 1 <= d <= DAYS_PER_MONTH):
        return None
    return y, mo, d


def format_date(date: str | None) -> str | None:
    """'2243.4.3' (as the game logs it) -> '2243.04.03'; None when it is not a date."""
    p = parse_date(date)
    return None if p is None else f'{p[0]}.{p[1]:02d}.{p[2]:02d}'


def date_to_days(date: tuple[int, int, int]) -> int:
    """Days since year 0 in the game calendar: 12 months of 30 days."""
    y, mo, d = date
    return (y * MONTHS_PER_YEAR + (mo - 1)) * DAYS_PER_MONTH + (d - 1)


def days_between(a: str, b: str) -> int | None:
    """Game days from date a to date b (negative when b is earlier); None when either is not a date."""
    pa, pb = parse_date(a), parse_date(b)
    if pa is None or pb is None:
        return None
    return date_to_days(pb) - date_to_days(pa)


def should_capture(last_date: str | None, date: str | None, every_days: int) -> bool:
    """True for the first frame, and when the date advanced at least every_days days since the last frame.
    A date that went backwards (another save was loaded) starts a new series. No date, no frame."""
    if parse_date(date) is None:
        return False
    if parse_date(last_date) is None:
        return True
    delta = days_between(last_date, date)
    return delta < 0 or delta >= max(1, every_days)


def seconds_due(now: float, last_wall: float, every_seconds: float, paused: bool | None) -> bool:
    """--every-seconds mode: a frame is due when the interval has passed and the game is not known to be paused (a
    paused game repeats one picture; None = the flag could not be read, so the frame is taken)."""
    return paused is not True and now - last_wall >= every_seconds


def scaled_size(w: int, h: int, width: int) -> tuple[int, int]:
    """Size after scaling to `width` pixels wide, aspect kept, never enlarged."""
    if width <= 0 or width >= w:
        return w, h
    return width, max(1, round(h * width / w))


def bgra_to_rgb(bgra: bytes | bytearray) -> bytes:
    out = bytearray(len(bgra) // 4 * 3)
    out[0::3] = bgra[2::4]
    out[1::3] = bgra[1::4]
    out[2::3] = bgra[0::4]
    return bytes(out)


def _chunk(tag: bytes, data: bytes) -> bytes:
    return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag + data) & 0xFFFFFFFF)


def png_encode(w: int, h: int, rgb: bytes, level: int = 6) -> bytes:
    """8-bit RGB PNG, filter type 0 on every row."""
    stride = w * 3
    if len(rgb) != stride * h:
        raise ValueError(f'{len(rgb)} bytes is not a {w}x{h} RGB image')
    rows = bytearray(h * (stride + 1))
    for y in range(h):
        o = y * (stride + 1)
        rows[o + 1:o + 1 + stride] = rgb[y * stride:(y + 1) * stride]
    return (b'\x89PNG\r\n\x1a\n' + _chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + _chunk(b'IDAT', zlib.compress(bytes(rows), level)) + _chunk(b'IEND', b''))


def frame_name(seq: int) -> str:
    return f'f_{seq:06d}.png'


def frame_line(seq: int, wall: float, date: str | None, in_view: float | None = None) -> str:
    return json.dumps({'seq': seq, 'file': frame_name(seq), 'wall': round(wall, 3), 'date': date,
                       'in_view': None if in_view is None else round(in_view, 2)}) + '\n'


def view_problem(view: dict | None, share: float | None) -> str:
    """Why this view is no picture of the empire ('' = record it). Unknown (no bridge, no dump yet) records."""
    if not view:
        return ''
    if view.get('galaxy_map') is False:
        return 'the game is inside a system view'
    if share is not None and share < MIN_SHARE:
        return 'the empire is out of view'
    return ''


def default_out_dir(now: float | None = None, env=None) -> Path:
    env = os.environ if env is None else env
    base = env.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), 'AppData', 'Local')
    return Path(base) / 'stellaris_mcp' / 'timelapse' / time.strftime('%Y%m%d_%H%M%S', time.localtime(now))


def current_file(env=None) -> Path:
    return default_out_dir(0, env).parent / 'current.json'


# ---- capture ----

class _BitmapInfo(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('width', ctypes.c_long), ('height', ctypes.c_long),
                ('planes', wintypes.WORD), ('bits', wintypes.WORD), ('compression', wintypes.DWORD),
                ('size_image', wintypes.DWORD), ('xppm', ctypes.c_long), ('yppm', ctypes.c_long),
                ('used', wintypes.DWORD), ('important', wintypes.DWORD)]


def window_ready(hwnd: int | None) -> tuple[bool, str]:
    """(capturable, why not): a shown, not minimised window with a client area of a usable size."""
    if not hwnd:
        return False, 'no game window'
    if user32.IsIconic(hwnd):
        return False, 'the game window is minimised'
    if not user32.IsWindowVisible(hwnd):
        return False, 'the game window is hidden'
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    if rc.right < MIN_CLIENT or rc.bottom < MIN_CLIENT:
        return False, f'the game window is too small ({rc.right}x{rc.bottom})'
    return True, ''


def grab_rgb(hwnd: int, width: int) -> tuple[int, int, bytes] | None:
    """The client area scaled to `width` pixels, as (w, h, RGB bytes); None when the window cannot be copied.
    No activation, no focus change: PrintWindow asks the window to paint itself into our bitmap."""
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    sw, sh = rc.right, rc.bottom
    tw, th = scaled_size(sw, sh, width)
    dc = user32.GetDC(hwnd)
    if not dc:
        return None
    src = gdi32.CreateCompatibleDC(dc)
    dst = gdi32.CreateCompatibleDC(dc)
    bmp_src = gdi32.CreateCompatibleBitmap(dc, sw, sh)
    bmp_dst = gdi32.CreateCompatibleBitmap(dc, tw, th)
    old_src, old_dst = gdi32.SelectObject(src, bmp_src), gdi32.SelectObject(dst, bmp_dst)
    try:
        if not user32.PrintWindow(hwnd, src, PW_CLIENTONLY | PW_RENDERFULLCONTENT):
            return None
        if (tw, th) == (sw, sh):
            gdi32.StretchBlt(dst, 0, 0, tw, th, src, 0, 0, sw, sh, SRCCOPY)
        else:
            gdi32.SetStretchBltMode(dst, HALFTONE)
            gdi32.SetBrushOrgEx(dst, 0, 0, None)
            if not gdi32.StretchBlt(dst, 0, 0, tw, th, src, 0, 0, sw, sh, SRCCOPY):
                return None
        info = _BitmapInfo(ctypes.sizeof(_BitmapInfo), tw, -th, 1, 32, 0, 0, 0, 0, 0, 0)
        buf = ctypes.create_string_buffer(tw * th * 4)
        if gdi32.GetDIBits(dst, bmp_dst, 0, th, buf, ctypes.byref(info), 0) != th:
            return None
        return tw, th, bgra_to_rgb(buf.raw)
    finally:
        gdi32.SelectObject(src, old_src)
        gdi32.SelectObject(dst, old_dst)
        gdi32.DeleteObject(bmp_src)
        gdi32.DeleteObject(bmp_dst)
        gdi32.DeleteDC(src)
        gdi32.DeleteDC(dst)
        user32.ReleaseDC(hwnd, dc)


def read_game_date() -> str | None:
    """The game date from an `effect log` receipt (read-only: a log line, no game state). None when the bridge is
    not reachable or the game is not in a game."""
    if read_state() != 'in_game':        # at the main menu an effect faults in the game (0xC0000005, 2026-12-29)
        return None
    try:
        from stellaris_mcp.console import GameConsole
        res = GameConsole().exec_lines(['effect log = "timelapse_date_probe"'], timeout=10)
        return format_date(res.game_date)
    except Exception:  # bridge reloading, game loading, no game
        return None


def read_state() -> str | None:
    """The bridge's lifecycle state (front_end, loading, in_game, ...; one memory read). None when not reachable."""
    try:
        from stellaris_mcp import pipe
        state = json.loads(pipe.PipeClient().request('lifecycle_status').get('output') or '{}').get('state')
        return state if isinstance(state, str) else None
    except Exception:  # bridge reloading, game loading, no game
        return None


def read_paused() -> bool | None:
    """The game's own paused flag (one memory read in the core, nothing changes, under a millisecond). The console
    line `game_paused` is NOT a read: without an argument it toggles the pause."""
    try:
        from stellaris_mcp import pipe
        flag = json.loads(pipe.PipeClient().request('lifecycle_status').get('output') or '{}').get('paused')
        return flag if isinstance(flag, bool) else None
    except Exception:  # bridge reloading, game loading, no game
        return None


_systems: tuple[float, list[tuple[float, float]]] = (0.0, [])     # (dump mtime, our systems): reading takes ~0.5 s


def our_systems() -> list[tuple[float, float]]:
    global _systems
    from stellaris_mcp import config
    try:
        mtime = (config.SAVE_DIR / f'dump_{config.DUMP_SUFFIX}.sav.txt').stat().st_mtime
    except OSError:
        return _systems[1]
    if mtime != _systems[0]:
        points = list(camera_home.owned_systems().values())
        if points:                       # empty = the dump is being written: keep the last answer, read again later
            _systems = (mtime, points)
    return _systems[1]


def check_view(hwnd: int) -> tuple[str, float | None]:
    """(why the view is not worth a frame or '', share of our systems in it). One camera read; nothing is moved."""
    try:
        from stellaris_mcp import pipe
        view = json.loads(pipe.PipeClient().camera_frame().get('output') or '{}')
        rc = wintypes.RECT()
        user32.GetClientRect(hwnd, ctypes.byref(rc))
        share = camera_home.share_in_view(our_systems(), view['x'], view['y'], view['height'], rc.right, rc.bottom)
    except Exception:  # bridge reloading, game loading, no game
        return '', None
    return view_problem(view, share), share


# ---- recorder ----

def stop_running() -> bool:
    h = kernel32.OpenEventW(EVENT_MODIFY_STATE, False, STOP_EVENT_NAME)
    if not h:
        return False
    kernel32.SetEvent(h)
    kernel32.CloseHandle(h)
    return True


def recorder_running() -> bool:
    h = kernel32.OpenMutexW(SYNCHRONIZE, False, MUTEX_NAME)
    if not h:
        return False
    kernel32.CloseHandle(h)
    return True


def count_frames(out: Path) -> int:
    try:
        with (out / 'frames.jsonl').open('rb') as f:
            return sum(1 for ln in f if ln.strip())
    except OSError:
        return 0


def status() -> int:
    running = recorder_running()
    try:
        info = json.loads(current_file().read_text(encoding='utf-8'))
    except (OSError, ValueError):
        info = None
    if not info:
        print('recorder running (output unknown)' if running else 'no recorder running, no earlier recording')
        return 0
    out = Path(info['out'])
    print(f'{"recorder running" if running else "no recorder running; the last one wrote"}: {out}, '
          f'{count_frames(out)} frame(s), started {info.get("started", "?")}')
    return 0


def record(args) -> int:
    kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.get_last_error() == ERROR_ALREADY_EXISTS:
        print('a recorder is already running (timelapse.py stop ends it)')
        return 1
    stop = kernel32.CreateEventW(None, True, False, STOP_EVENT_NAME)
    out = Path(args.out) if args.out else default_out_dir()
    out.mkdir(parents=True, exist_ok=True)
    cur = current_file()
    cur.parent.mkdir(parents=True, exist_ok=True)
    cur.write_text(json.dumps({'out': str(out), 'pid': os.getpid(), 'started': time.strftime('%Y-%m-%d %H:%M:%S')}),
                   encoding='utf-8')
    seq = count_frames(out)
    index = (out / 'frames.jsonl').open('a', encoding='utf-8')
    by_date = args.every_seconds is None
    poll = max(args.poll, MIN_DATE_POLL_S) if by_date else args.poll
    last_date, last_wall, warned, skipped_why = None, 0.0, set(), ''
    date_retry_at, bad_view = 0.0, ''
    print(f'recording to {out}', flush=True)
    try:
        while True:
            now = time.time()
            ok, why = window_ready(keyboard.find_game_window())
            if not ok:
                if why != skipped_why:
                    print(f'waiting: {why}', flush=True)
                skipped_why = why
            else:
                skipped_why = ''
                date, due = None, False
                if by_date:
                    if now >= date_retry_at:
                        date = read_game_date()
                    if date is None:
                        if 'nopipe' not in warned:
                            print(f'no game date from the bridge: one frame every {FALLBACK_S:.0f} s', flush=True)
                            warned.add('nopipe')
                        date_retry_at = now + poll
                        due = now - last_wall >= FALLBACK_S
                    else:
                        warned.discard('nopipe')
                        due = should_capture(last_date, date, args.every_days)
                else:
                    due = seconds_due(now, last_wall, args.every_seconds, read_paused())
                    if due and now >= date_retry_at:     # a date read holds the game ~0.3 s: not on every frame
                        date = read_game_date()
                        date_retry_at = now + (MIN_DATE_POLL_S if date else 30.0)
                    if due and date is None:
                        date = last_date                 # the caption shows the date as last read
                share = None
                if due:
                    why, share = check_view(keyboard.find_game_window() or 0)
                    if why != bad_view:
                        print(f'not recording at {date}: {why}' if why else f'recording again at {date}', flush=True)
                    bad_view = why
                    due = not why                        # last_date stays: the frame is taken when the view is back
                if due:
                    t0 = time.time()
                    shot = grab_rgb(keyboard.find_game_window() or 0, args.width)
                    if shot is None or not shot[2].strip(b'\x00'):
                        print('capture failed or came back black, skipped', flush=True)
                    else:
                        w, h, rgb = shot
                        seq += 1
                        (out / frame_name(seq)).write_bytes(png_encode(w, h, rgb))
                        index.write(frame_line(seq, time.time(), date, share))
                        index.flush()
                        if date:
                            last_date = date
                        last_wall = time.time()
                        print(f'frame {seq} {w}x{h} date={date} ({last_wall - t0:.2f} s)', flush=True)
                        if args.max_frames and seq >= args.max_frames:
                            break
            wait = poll if by_date else min(poll, args.every_seconds)
            wait = max(0.1, wait - (time.time() - now))
            if kernel32.WaitForSingleObject(stop, int(wait * 1000)) == WAIT_OBJECT_0:
                break
    finally:
        index.close()
    print(f'recorder ended: {seq} frame(s) in {out}', flush=True)
    return 0


# ---- render ----

def electron_exe() -> Path | None:
    env = os.environ.get('STELLARIS_ELECTRON')
    for p in ([Path(env)] if env else []) + [ROOT / 'app' / 'node_modules' / 'electron' / 'dist' / 'electron.exe']:
        if p.is_file():
            return p
    return None


def render(args) -> int:
    exe = electron_exe()
    if exe is None:
        print('electron.exe not found (app/node_modules/electron; run npm install in app/ or set STELLARIS_ELECTRON)')
        return 2
    cmd = [str(exe), str(ROOT / 'app' / 'timelapse_render.js'), '--frames', str(Path(args.frames).resolve()),
           '--out', str(Path(args.out).resolve()), '--fps', str(args.fps), '--gif-width', str(args.gif_width),
           '--gif-fps', str(args.gif_fps)]
    if args.gif:
        cmd += ['--gif', str(Path(args.gif).resolve())]
    if args.no_caption:
        cmd.append('--no-caption')
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding='utf-8',
                            errors='replace', creationflags=CREATE_NO_WINDOW)
    for line in proc.stdout:
        print(line.rstrip(), flush=True)
    return proc.wait()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    r = sub.add_parser('record')
    r.add_argument('--out')
    r.add_argument('--every-days', type=int, default=30)
    r.add_argument('--every-seconds', type=float)
    r.add_argument('--width', type=int, default=1280)
    r.add_argument('--max-frames', type=int, default=0)
    r.add_argument('--poll', type=float, default=2.0)
    sub.add_parser('stop')
    sub.add_parser('status')
    v = sub.add_parser('render')
    v.add_argument('--frames', required=True)
    v.add_argument('--out', required=True)
    v.add_argument('--gif')
    v.add_argument('--fps', type=float, default=12)
    v.add_argument('--gif-width', type=int, default=480)
    v.add_argument('--gif-fps', type=float, default=8)
    v.add_argument('--no-caption', action='store_true')
    args = ap.parse_args()
    if args.cmd == 'stop':
        print('stop signalled' if stop_running() else 'no recorder running')
        return 0
    if args.cmd == 'status':
        return status()
    if args.cmd == 'render':
        return render(args)
    return record(args)


if __name__ == '__main__':
    sys.exit(main())

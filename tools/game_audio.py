"""Mute or unmute the game in the Windows volume mixer (a per-program mute: nothing in the game's own settings or
in the campaign changes, and no window is touched).

  game_audio.py status | mute | unmute | toggle     ->  one JSON line: {"found": bool, "muted": bool | null}

`found` is false while the game has no audio session (not running, or it has not opened its sound device yet).
Core Audio through ctypes only (documented interfaces, vtable order from mmdeviceapi.h / audiopolicy.h /
audioclient.h), so the venv needs no extra package.
"""
from __future__ import annotations

import ctypes
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'mcp_server'))
from stellaris_mcp import keyboard  # noqa: E402

GAME_EXE = 'stellaris.exe'
ACTIONS = ('status', 'mute', 'unmute', 'toggle')
E_RENDER, DEVICE_STATE_ACTIVE, CLSCTX_ALL, COINIT_MULTITHREADED = 0, 1, 23, 0
# vtable slots (0-2 = IUnknown)
QUERY_INTERFACE, RELEASE = 0, 2
ENUM_AUDIO_ENDPOINTS = 3                        # IMMDeviceEnumerator
COLLECTION_COUNT, COLLECTION_ITEM = 3, 4        # IMMDeviceCollection
DEVICE_ACTIVATE = 3                             # IMMDevice
GET_SESSION_ENUMERATOR = 5                      # IAudioSessionManager2
SESSIONS_COUNT, SESSIONS_GET = 3, 4             # IAudioSessionEnumerator
GET_PROCESS_ID = 14                             # IAudioSessionControl2
SET_MUTE, GET_MUTE = 5, 6                       # ISimpleAudioVolume


def next_mute(action: str, states: list[bool]) -> bool | None:
    """The mute state an action asks for (None = leave it): toggle mutes unless every session is muted already."""
    if action == 'mute':
        return True
    if action == 'unmute':
        return False
    if action == 'toggle':
        return not (bool(states) and all(states))
    return None


class GUID(ctypes.Structure):
    _fields_ = [('d1', ctypes.c_uint32), ('d2', ctypes.c_uint16), ('d3', ctypes.c_uint16), ('d4', ctypes.c_ubyte * 8)]


def _guid(text: str) -> GUID:
    g = GUID()
    if ctypes.windll.ole32.CLSIDFromString(ctypes.c_wchar_p(text), ctypes.byref(g)) != 0:
        raise ValueError(text)
    return g


def _method(ptr: ctypes.c_void_p, slot: int, *argtypes, restype=ctypes.HRESULT):
    """Bound COM method: a failed HRESULT raises OSError."""
    vtable = ctypes.cast(ptr, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))[0]
    fn = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)(vtable[slot])
    return lambda *args: fn(ptr, *args)


def _release(ptr: ctypes.c_void_p) -> None:
    if ptr:
        _method(ptr, RELEASE, restype=ctypes.c_ulong)()


def _query(ptr: ctypes.c_void_p, iid: GUID) -> ctypes.c_void_p:
    out = ctypes.c_void_p()
    _method(ptr, QUERY_INTERFACE, ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p))(
        ctypes.byref(iid), ctypes.byref(out))
    return out


def game_volumes(exe: str = GAME_EXE) -> list[ctypes.c_void_p]:
    """ISimpleAudioVolume of every audio session of the game, on every active output device. The caller releases."""
    ole32 = ctypes.windll.ole32
    ole32.CoCreateInstance.argtypes = [ctypes.POINTER(GUID), ctypes.c_void_p, ctypes.c_uint32,
                                       ctypes.POINTER(GUID), ctypes.POINTER(ctypes.c_void_p)]
    ole32.CoCreateInstance.restype = ctypes.HRESULT
    iid_manager = _guid('{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}')       # IAudioSessionManager2
    iid_control2 = _guid('{BFB7FF88-7239-4FC9-8FA2-07C950BE9C6D}')      # IAudioSessionControl2
    iid_volume = _guid('{87CE5498-68D6-44E5-9215-6DA47EF883D8}')        # ISimpleAudioVolume
    out: list[ctypes.c_void_p] = []
    enumerator, devices = ctypes.c_void_p(), ctypes.c_void_p()
    ole32.CoCreateInstance(ctypes.byref(_guid('{BCDE0395-E52F-467C-8E3D-C4579291692E}')), None, CLSCTX_ALL,
                           ctypes.byref(_guid('{A95664D2-9614-4F35-A746-DE8DB63617E6}')), ctypes.byref(enumerator))
    try:
        _method(enumerator, ENUM_AUDIO_ENDPOINTS, ctypes.c_int, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))(
            E_RENDER, DEVICE_STATE_ACTIVE, ctypes.byref(devices))
        n_devices = ctypes.c_uint32()
        _method(devices, COLLECTION_COUNT, ctypes.POINTER(ctypes.c_uint32))(ctypes.byref(n_devices))
        for d in range(n_devices.value):
            device, manager, sessions = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
            try:
                _method(devices, COLLECTION_ITEM, ctypes.c_uint32, ctypes.POINTER(ctypes.c_void_p))(
                    d, ctypes.byref(device))
                _method(device, DEVICE_ACTIVATE, ctypes.POINTER(GUID), ctypes.c_uint32, ctypes.c_void_p,
                        ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(iid_manager), CLSCTX_ALL, None,
                                                         ctypes.byref(manager))
                _method(manager, GET_SESSION_ENUMERATOR, ctypes.POINTER(ctypes.c_void_p))(ctypes.byref(sessions))
                n_sessions = ctypes.c_int()
                _method(sessions, SESSIONS_COUNT, ctypes.POINTER(ctypes.c_int))(ctypes.byref(n_sessions))
                for s in range(n_sessions.value):
                    control, control2 = ctypes.c_void_p(), ctypes.c_void_p()
                    try:
                        _method(sessions, SESSIONS_GET, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p))(
                            s, ctypes.byref(control))
                        control2 = _query(control, iid_control2)
                        pid = ctypes.c_uint32()
                        _method(control2, GET_PROCESS_ID, ctypes.POINTER(ctypes.c_uint32))(ctypes.byref(pid))
                        if pid.value and keyboard._process_name(pid.value) == exe:
                            out.append(_query(control, iid_volume))
                    except OSError:
                        pass                                    # a session that just ended: skip it
                    finally:
                        _release(control2)
                        _release(control)
            except OSError:
                pass                                            # a device without session support: skip it
            finally:
                _release(sessions)
                _release(manager)
                _release(device)
    finally:
        _release(devices)
        _release(enumerator)
    return out


def run(action: str) -> dict:
    ole32 = ctypes.windll.ole32
    ole32.CoInitializeEx(None, COINIT_MULTITHREADED)
    try:
        volumes = game_volumes()
        try:
            states = []
            for v in volumes:
                muted = ctypes.c_int()
                _method(v, GET_MUTE, ctypes.POINTER(ctypes.c_int))(ctypes.byref(muted))
                states.append(bool(muted.value))
            want = next_mute(action, states)
            if want is not None:
                for v in volumes:
                    _method(v, SET_MUTE, ctypes.c_int, ctypes.c_void_p)(int(want), None)
                states = [want] * len(volumes)
            return {'found': bool(volumes), 'muted': (all(states) if volumes else None)}
        finally:
            for v in volumes:
                _release(v)
    finally:
        ole32.CoUninitialize()


def main() -> int:
    action = sys.argv[1] if len(sys.argv) > 1 else 'status'
    if action not in ACTIONS:
        print(__doc__)
        return 2
    try:
        print(json.dumps(run(action)))
    except OSError as err:
        print(json.dumps({'found': False, 'muted': None, 'error': str(err)}))
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())

"""Windows CoreAudio COM backend: master volume, real-time peak meter, and per-app audio mixer."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import comtypes
from comtypes import CLSCTX_ALL, COMMETHOD, GUID, IUnknown
from ctypes import POINTER, HRESULT, c_float, c_int, c_uint32, c_void_p
from ctypes.wintypes import BOOL, DWORD, LPCWSTR, LPWSTR
import psutil

from win_utils import friendly_app_name

CLSID_MMDeviceEnumerator = GUID("{BCDE0395-E52F-467C-8E3D-C4579291692E}")


class IMMDevice(IUnknown):
    _iid_ = GUID("{D666063F-1587-4E43-81F1-B948E807363F}")
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            "Activate",
            (["in"], POINTER(GUID), "iid"),
            (["in"], DWORD, "dwClsCtx"),
            (["in"], POINTER(c_uint32), "pActivationParams"),
            (["out"], POINTER(POINTER(IUnknown)), "ppInterface"),
        ),
        COMMETHOD(
            [],
            HRESULT,
            "OpenPropertyStore",
            (["in"], DWORD, "stgmAccess"),
            (["out"], POINTER(POINTER(IUnknown)), "ppProperties"),
        ),
        COMMETHOD([], HRESULT, "GetId", (["out"], POINTER(LPWSTR), "ppstrId")),
        COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(DWORD), "pdwState")),
    ]


class IMMDeviceEnumerator(IUnknown):
    _iid_ = GUID("{A95664D2-9614-4F35-A746-DE8DB63617E6}")
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            "EnumAudioEndpoints",
            (["in"], c_int, "dataFlow"),
            (["in"], DWORD, "dwStateMask"),
            (["out"], POINTER(POINTER(IUnknown)), "ppDevices"),
        ),
        COMMETHOD(
            [],
            HRESULT,
            "GetDefaultAudioEndpoint",
            (["in"], c_int, "dataFlow"),
            (["in"], c_int, "role"),
            (["out"], POINTER(POINTER(IMMDevice)), "ppEndpoint"),
        ),
    ]


class IAudioMeterInformation(IUnknown):
    _iid_ = GUID("{C02216F6-8C67-4B5B-9D00-D008E73E0064}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetPeakValue", (["out"], POINTER(c_float), "pfPeak")),
    ]


class IAudioEndpointVolume(IUnknown):
    _iid_ = GUID("{5CDF2C82-841E-4546-9722-0CF74078229A}")
    _methods_ = [
        COMMETHOD([], HRESULT, "RegisterControlChangeNotify", (["in"], c_void_p, "pNotify")),
        COMMETHOD([], HRESULT, "UnregisterControlChangeNotify", (["in"], c_void_p, "pNotify")),
        COMMETHOD([], HRESULT, "GetChannelCount", (["out"], POINTER(c_uint32), "pnChannelCount")),
        COMMETHOD(
            [],
            HRESULT,
            "SetMasterVolumeLevel",
            (["in"], c_float, "fLevelDB"),
            (["in"], POINTER(GUID), "pguidEventContext"),
        ),
        COMMETHOD(
            [],
            HRESULT,
            "SetMasterVolumeLevelScalar",
            (["in"], c_float, "fLevel"),
            (["in"], POINTER(GUID), "pguidEventContext"),
        ),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevel", (["out"], POINTER(c_float), "pfLevelDB")),
        COMMETHOD([], HRESULT, "GetMasterVolumeLevelScalar", (["out"], POINTER(c_float), "pfLevel")),
        COMMETHOD(
            [],
            HRESULT,
            "SetChannelVolumeLevel",
            (["in"], c_uint32, "nChannel"),
            (["in"], c_float, "fLevelDB"),
            (["in"], POINTER(GUID), "pguidEventContext"),
        ),
        COMMETHOD(
            [],
            HRESULT,
            "SetChannelVolumeLevelScalar",
            (["in"], c_uint32, "nChannel"),
            (["in"], c_float, "fLevel"),
            (["in"], POINTER(GUID), "pguidEventContext"),
        ),
        COMMETHOD(
            [],
            HRESULT,
            "GetChannelVolumeLevel",
            (["in"], c_uint32, "nChannel"),
            (["out"], POINTER(c_float), "pfLevelDB"),
        ),
        COMMETHOD(
            [],
            HRESULT,
            "GetChannelVolumeLevelScalar",
            (["in"], c_uint32, "nChannel"),
            (["out"], POINTER(c_float), "pfLevel"),
        ),
        COMMETHOD(
            [],
            HRESULT,
            "SetMute",
            (["in"], BOOL, "bMute"),
            (["in"], POINTER(GUID), "pguidEventContext"),
        ),
        COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(BOOL), "pbMute")),
    ]


class ISimpleAudioVolume(IUnknown):
    _iid_ = GUID("{87CE5498-68D6-44E5-9215-6DA47EF883D8}")
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            "SetMasterVolume",
            (["in"], c_float, "fLevel"),
            (["in"], POINTER(GUID), "EventContext"),
        ),
        COMMETHOD([], HRESULT, "GetMasterVolume", (["out"], POINTER(c_float), "pfLevel")),
        COMMETHOD(
            [],
            HRESULT,
            "SetMute",
            (["in"], BOOL, "bMute"),
            (["in"], POINTER(GUID), "EventContext"),
        ),
        COMMETHOD([], HRESULT, "GetMute", (["out"], POINTER(BOOL), "pbMute")),
    ]


class IAudioSessionControl(IUnknown):
    _iid_ = GUID("{F4B1A599-7266-4319-A8CA-E70ACB11E8CD}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetState", (["out"], POINTER(c_int), "pRetVal")),
        COMMETHOD([], HRESULT, "GetDisplayName", (["out"], POINTER(LPWSTR), "pRetVal")),
        COMMETHOD(
            [],
            HRESULT,
            "SetDisplayName",
            (["in"], LPCWSTR, "Value"),
            (["in"], POINTER(GUID), "EventContext"),
        ),
        COMMETHOD([], HRESULT, "GetIconPath", (["out"], POINTER(LPWSTR), "pRetVal")),
        COMMETHOD(
            [],
            HRESULT,
            "SetIconPath",
            (["in"], LPCWSTR, "Value"),
            (["in"], POINTER(GUID), "EventContext"),
        ),
        COMMETHOD([], HRESULT, "GetGroupingParam", (["out"], POINTER(GUID), "pRetVal")),
        COMMETHOD(
            [],
            HRESULT,
            "SetGroupingParam",
            (["in"], POINTER(GUID), "Override"),
            (["in"], POINTER(GUID), "EventContext"),
        ),
        COMMETHOD([], HRESULT, "RegisterAudioSessionNotification", (["in"], c_void_p, "NewNotifications")),
        COMMETHOD([], HRESULT, "UnregisterAudioSessionNotification", (["in"], c_void_p, "NewNotifications")),
    ]


class IAudioSessionControl2(IAudioSessionControl):
    _iid_ = GUID("{bfb7ff88-7239-4fc9-8fa2-07c950be9c6d}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetSessionIdentifier", (["out"], POINTER(LPWSTR), "pRetVal")),
        COMMETHOD([], HRESULT, "GetSessionInstanceIdentifier", (["out"], POINTER(LPWSTR), "pRetVal")),
        COMMETHOD([], HRESULT, "GetProcessId", (["out"], POINTER(DWORD), "pRetVal")),
        COMMETHOD([], HRESULT, "IsSystemSoundsSession"),
        COMMETHOD([], HRESULT, "SetDuckingPreference", (["in"], BOOL, "optOut")),
    ]


class IAudioSessionEnumerator(IUnknown):
    _iid_ = GUID("{E2F5BB11-0570-40CA-ACDD-3AA01277DEE8}")
    _methods_ = [
        COMMETHOD([], HRESULT, "GetCount", (["out"], POINTER(c_int), "SessionCount")),
        COMMETHOD(
            [],
            HRESULT,
            "GetSession",
            (["in"], c_int, "SessionCount"),
            (["out"], POINTER(POINTER(IAudioSessionControl)), "Session"),
        ),
    ]


class IAudioSessionManager(IUnknown):
    _iid_ = GUID("{BFA971F1-4D5E-40BB-935E-967039BFBEE4}")
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            "GetAudioSessionControl",
            (["in"], POINTER(GUID), "AudioSessionGuid"),
            (["in"], DWORD, "StreamFlags"),
            (["out"], POINTER(POINTER(IAudioSessionControl)), "SessionControl"),
        ),
        COMMETHOD(
            [],
            HRESULT,
            "GetSimpleAudioVolume",
            (["in"], POINTER(GUID), "AudioSessionGuid"),
            (["in"], DWORD, "StreamFlags"),
            (["out"], POINTER(POINTER(ISimpleAudioVolume)), "AudioVolume"),
        ),
    ]


class IAudioSessionManager2(IAudioSessionManager):
    _iid_ = GUID("{77AA99A0-1BD6-484F-8BC7-2C654C9A9B6F}")
    _methods_ = [
        COMMETHOD(
            [],
            HRESULT,
            "GetSessionEnumerator",
            (["out"], POINTER(POINTER(IAudioSessionEnumerator)), "SessionEnum"),
        ),
        COMMETHOD([], HRESULT, "RegisterSessionNotification", (["in"], c_void_p, "SessionNotification")),
        COMMETHOD([], HRESULT, "UnregisterSessionNotification", (["in"], c_void_p, "SessionNotification")),
        COMMETHOD(
            [],
            HRESULT,
            "RegisterDuckNotification",
            (["in"], LPCWSTR, "sessionID"),
            (["in"], c_void_p, "duckNotification"),
        ),
        COMMETHOD([], HRESULT, "UnregisterDuckNotification", (["in"], c_void_p, "duckNotification")),
    ]


@dataclass(slots=True)
class AppAudioSession:
    pid: int
    exe_name: str
    exe_path: str
    name: str
    volume: float
    muted: bool
    is_active: bool


class AudioBackend:
    """Thread-affine CoreAudio interface with lazy endpoint refresh on device hot-swap."""

    def __init__(self) -> None:
        self._initialized = False
        self._enum: Any = None
        self._endpoint_vol: Any = None
        self._meter: Any = None
        self._session_mgr: Any = None
        self._pid_cache: dict[int, tuple[str, str]] = {}

    def _ensure_ready(self) -> bool:
        if not self._initialized:
            try:
                comtypes.CoInitialize()
            except Exception:
                pass
            self._initialized = True
        if self._endpoint_vol is not None and self._meter is not None and self._session_mgr is not None:
            return True
        return self.refresh_device()

    def refresh_device(self) -> bool:
        try:
            if self._enum is None:
                self._enum = comtypes.CoCreateInstance(
                    CLSID_MMDeviceEnumerator, IMMDeviceEnumerator, CLSCTX_ALL
                )
            dev = self._enum.GetDefaultAudioEndpoint(0, 1)
            self._endpoint_vol = dev.Activate(
                comtypes.pointer(IAudioEndpointVolume._iid_), CLSCTX_ALL, None
            ).QueryInterface(IAudioEndpointVolume)
            self._meter = dev.Activate(
                comtypes.pointer(IAudioMeterInformation._iid_), CLSCTX_ALL, None
            ).QueryInterface(IAudioMeterInformation)
            self._session_mgr = dev.Activate(
                comtypes.pointer(IAudioSessionManager2._iid_), CLSCTX_ALL, None
            ).QueryInterface(IAudioSessionManager2)
            return True
        except Exception:
            self._endpoint_vol = None
            self._meter = None
            self._session_mgr = None
            return False

    def _reset(self) -> None:
        self._endpoint_vol = None
        self._meter = None
        self._session_mgr = None

    def get_master_volume(self) -> tuple[float, bool]:
        if not self._ensure_ready():
            return (0.5, False)
        try:
            lvl = float(self._endpoint_vol.GetMasterVolumeLevelScalar())
            muted = bool(self._endpoint_vol.GetMute())
            return (max(0.0, min(1.0, lvl)), muted)
        except Exception:
            self._reset()
            return (0.5, False)

    def set_master_volume(self, level: float) -> None:
        if not self._ensure_ready():
            return
        lvl = max(0.0, min(1.0, float(level)))
        try:
            self._endpoint_vol.SetMasterVolumeLevelScalar(lvl, None)
            if lvl > 0.0 and self._endpoint_vol.GetMute():
                self._endpoint_vol.SetMute(False, None)
        except Exception:
            self._reset()

    def toggle_master_mute(self) -> bool:
        if not self._ensure_ready():
            return False
        try:
            cur = bool(self._endpoint_vol.GetMute())
            self._endpoint_vol.SetMute(not cur, None)
            return not cur
        except Exception:
            self._reset()
            return False

    def get_peak(self) -> float:
        if not self._ensure_ready():
            return 0.0
        try:
            val = float(self._meter.GetPeakValue())
            return max(0.0, min(1.0, val))
        except Exception:
            self._reset()
            return 0.0

    def _resolve_pid(self, pid: int) -> tuple[str, str]:
        if pid in self._pid_cache:
            return self._pid_cache[pid]
        try:
            p = psutil.Process(pid)
            exe_path = p.exe() or ""
            exe_name = Path(exe_path).name if exe_path else p.name()
            res = (exe_name, exe_path)
        except Exception:
            res = ("", "")
        if len(self._pid_cache) > 256:
            self._pid_cache.clear()
        self._pid_cache[pid] = res
        return res

    def _iter_sessions(self, own_pid: int):
        if not self._ensure_ready():
            return
        try:
            senum = self._session_mgr.GetSessionEnumerator()
            cnt = senum.GetCount()
            for i in range(cnt):
                try:
                    ctl = senum.GetSession(i)
                    ctl2 = ctl.QueryInterface(IAudioSessionControl2)
                    pid = int(ctl2.GetProcessId())
                    if pid <= 0 or pid == own_pid:
                        continue
                    state = int(ctl2.GetState())  # 0=Inactive, 1=Active, 2=Expired
                    if state == 2:
                        continue
                    exe_name, exe_path = self._resolve_pid(pid)
                    if not exe_name:
                        continue
                    vol_iface = ctl.QueryInterface(ISimpleAudioVolume)
                    yield pid, exe_name, exe_path, state == 1, vol_iface
                except Exception:
                    continue
        except Exception:
            self._reset()

    def get_app_sessions(self, own_pid: int) -> list[AppAudioSession]:
        merged: dict[str, AppAudioSession] = {}
        for pid, exe_name, exe_path, is_active, vol_iface in self._iter_sessions(own_pid):
            try:
                v = max(0.0, min(1.0, float(vol_iface.GetMasterVolume())))
                m = bool(vol_iface.GetMute())
            except Exception:
                continue
            key = exe_name.lower()
            if key not in merged:
                merged[key] = AppAudioSession(
                    pid=pid,
                    exe_name=exe_name,
                    exe_path=exe_path,
                    name=friendly_app_name(exe_name, exe_path),
                    volume=v,
                    muted=m,
                    is_active=is_active,
                )
            else:
                if is_active:
                    merged[key].is_active = True
                    merged[key].volume = v
                    merged[key].muted = m

        items = list(merged.values())
        items.sort(key=lambda s: (not s.is_active, s.name.lower()))
        return items

    def get_app_volume(self, exe_name: str, own_pid: int) -> tuple[float, bool] | None:
        target = exe_name.lower()
        if not target:
            return None
        fallback = None
        for _pid, e_name, _e_path, is_active, vol_iface in self._iter_sessions(own_pid):
            if e_name.lower() == target:
                try:
                    res = (
                        max(0.0, min(1.0, float(vol_iface.GetMasterVolume()))),
                        bool(vol_iface.GetMute()),
                    )
                    if is_active:
                        return res
                    fallback = res
                except Exception:
                    pass
        return fallback

    def set_app_volume(self, exe_name: str, level: float, own_pid: int) -> None:
        target = exe_name.lower()
        if not target:
            return
        lvl = max(0.0, min(1.0, float(level)))
        for _pid, e_name, _e_path, _is_active, vol_iface in self._iter_sessions(own_pid):
            if e_name.lower() == target:
                try:
                    vol_iface.SetMasterVolume(lvl, None)
                    if lvl > 0.0 and vol_iface.GetMute():
                        vol_iface.SetMute(False, None)
                except Exception:
                    pass

    def toggle_app_mute(self, exe_name: str, own_pid: int) -> bool | None:
        target = exe_name.lower()
        if not target:
            return None
        cur = self.get_app_volume(exe_name, own_pid)
        if cur is None:
            return None
        new_mute = not cur[1]
        for _pid, e_name, _e_path, _is_active, vol_iface in self._iter_sessions(own_pid):
            if e_name.lower() == target:
                try:
                    vol_iface.SetMute(new_mute, None)
                except Exception:
                    pass
        return new_mute

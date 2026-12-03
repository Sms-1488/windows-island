"""Win32 utilities, window management, icon/color caching, fullscreen check, and hotkeys."""

from __future__ import annotations

import ctypes
from ctypes import wintypes
import os
from pathlib import Path
import subprocess
import sys
import winreg
from typing import Any

import psutil
import win32api
import win32con
import win32gui
import win32process

from PySide6.QtCore import QAbstractNativeEventFilter, QFileInfo, QObject, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import QFileIconProvider

user32 = ctypes.windll.user32
dwmapi = ctypes.windll.dwmapi
shell32 = ctypes.windll.shell32

GWL_EXSTYLE = -20
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_TOPMOST = 0x00000008
WS_EX_NOACTIVATE = 0x08000000
DWMWA_CLOAKED = 14
QUNS_RUNNING_D3D_FULL_SCREEN = 3
QUNS_PRESENTATION_MODE = 4

SHELL_CLASSES = frozenset(
    {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd", "TaskListThumbnailWnd"}
)

IGNORED_EXES = frozenset(
    {
        "applicationframehost.exe",
        "searchhost.exe",
        "shellexperiencehost.exe",
        "startmenuexperiencehost.exe",
        "textinputhost.exe",
        "lockapp.exe",
        "systemsettings.exe",
    }
)

RUN_REG_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE_NAME = "AuraIsland"

# 64-bit safe Get/SetWindowLongPtr
if ctypes.sizeof(ctypes.c_void_p) == 8:
    _get_window_long = user32.GetWindowLongPtrW
    _set_window_long = user32.SetWindowLongPtrW
    _get_window_long.restype = ctypes.c_ssize_t
    _set_window_long.restype = ctypes.c_ssize_t
    _set_window_long.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_ssize_t]
else:
    _get_window_long = user32.GetWindowLongW
    _set_window_long = user32.SetWindowLongW


def configure_overlay_window(hwnd: int) -> None:
    """Make overlay topmost, toolwindow (no taskbar icon), and non-activating."""
    if not hwnd:
        return
    try:
        ex_style = _get_window_long(hwnd, GWL_EXSTYLE)
        new_style = ex_style | WS_EX_TOOLWINDOW | WS_EX_TOPMOST | WS_EX_NOACTIVATE
        _set_window_long(hwnd, GWL_EXSTYLE, new_style)
        user32.SetWindowPos(
            hwnd,
            win32con.HWND_TOPMOST,
            0,
            0,
            0,
            0,
            win32con.SWP_NOMOVE | win32con.SWP_NOSIZE | win32con.SWP_NOACTIVATE,
        )
    except Exception:
        pass


def _is_window_cloaked(hwnd: int) -> bool:
    cloaked = ctypes.c_int(0)
    try:
        hr = dwmapi.DwmGetWindowAttribute(
            wintypes.HWND(hwnd),
            DWMWA_CLOAKED,
            ctypes.byref(cloaked),
            ctypes.sizeof(cloaked),
        )
        return hr == 0 and cloaked.value != 0
    except Exception:
        return False


def _get_exe_for_pid(pid: int, cache: dict[int, tuple[str, str]]) -> tuple[str, str]:
    if pid in cache:
        return cache[pid]
    try:
        proc = psutil.Process(pid)
        exe_path = proc.exe() or ""
        exe_name = Path(exe_path).name if exe_path else proc.name()
        res = (exe_name, exe_path)
    except Exception:
        res = ("", "")
    if len(cache) > 256:
        cache.clear()
    cache[pid] = res
    return res


_PID_EXE_CACHE: dict[int, tuple[str, str]] = {}


def friendly_app_name(exe_name: str, exe_path: str = "") -> str:
    stem = Path(exe_name).stem if exe_name else ""
    if not stem:
        return "App"
    known = {
        "chrome": "Google Chrome",
        "msedge": "Microsoft Edge",
        "firefox": "Firefox",
        "opera": "Opera",
        "yandex": "Yandex Browser",
        "telegram": "Telegram",
        "discord": "Discord",
        "spotify": "Spotify",
        "yandexmusic": "Yandex Music",
        "yandex music": "Yandex Music",
        "code": "VS Code",
        "cursor": "Cursor",
        "steam": "Steam",
        "obs64": "OBS Studio",
        "vlc": "VLC Media Player",
        "aimp": "AIMP",
        "explorer": "Explorer",
        "windowsterminal": "Terminal",
        "powershell": "PowerShell",
    }
    low = stem.lower()
    if low in known:
        return known[low]
    return stem[:1].upper() + stem[1:]


def get_foreground_window_info(own_pid: int) -> dict[str, Any] | None:
    """Return metadata for the active foreground desktop window, or None."""
    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or not win32gui.IsWindowVisible(hwnd):
            return None
        cls_name = win32gui.GetClassName(hwnd)
        if cls_name in SHELL_CLASSES:
            return None
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if not pid or pid == own_pid:
            return None
        exe_name, exe_path = _get_exe_for_pid(pid, _PID_EXE_CACHE)
        if not exe_name or exe_name.lower() in IGNORED_EXES:
            return None
        title = win32gui.GetWindowText(hwnd) or friendly_app_name(exe_name, exe_path)
        return {
            "hwnd": hwnd,
            "pid": pid,
            "exe_name": exe_name,
            "exe_path": exe_path,
            "name": friendly_app_name(exe_name, exe_path),
            "title": title,
            "minimized": bool(win32gui.IsIconic(hwnd)),
        }
    except Exception:
        return None


def enumerate_desktop_apps(own_pid: int) -> list[dict[str, Any]]:
    """Enumerate visible non-cloaked desktop app windows grouped by exe_name."""
    by_exe: dict[str, dict[str, Any]] = {}

    def _callback(hwnd: int, _extra: Any) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            ex_style = _get_window_long(hwnd, GWL_EXSTYLE)
            if ex_style & WS_EX_TOOLWINDOW:
                return True
            title = win32gui.GetWindowText(hwnd)
            if not title:
                return True
            cls_name = win32gui.GetClassName(hwnd)
            if cls_name in SHELL_CLASSES:
                return True
            if _is_window_cloaked(hwnd):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if not pid or pid == own_pid:
                return True
            exe_name, exe_path = _get_exe_for_pid(pid, _PID_EXE_CACHE)
            if not exe_name or exe_name.lower() in IGNORED_EXES:
                return True
            key = exe_name.lower()
            if key not in by_exe:
                by_exe[key] = {
                    "id": key,
                    "hwnd": hwnd,
                    "pid": pid,
                    "exe_name": exe_name,
                    "exe": exe_path,
                    "name": friendly_app_name(exe_name, exe_path),
                    "title": title,
                    "minimized": bool(win32gui.IsIconic(hwnd)),
                }
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_callback, None)
    except Exception:
        pass
    return list(by_exe.values())


def find_app_window(exe_name: str, own_pid: int) -> dict[str, Any] | None:
    """Find the primary window for a specific exe_name (case-insensitive)."""
    target = exe_name.lower()
    if not target:
        return None
    fg_hwnd = win32gui.GetForegroundWindow()
    found: list[dict[str, Any]] = []

    def _cb(hwnd: int, _extra: Any) -> bool:
        try:
            if not win32gui.IsWindowVisible(hwnd):
                return True
            ex_style = _get_window_long(hwnd, GWL_EXSTYLE)
            if ex_style & WS_EX_TOOLWINDOW:
                return True
            title = win32gui.GetWindowText(hwnd)
            if not title:
                return True
            if _is_window_cloaked(hwnd):
                return True
            _, pid = win32process.GetWindowThreadProcessId(hwnd)
            if not pid or pid == own_pid:
                return True
            e_name, e_path = _get_exe_for_pid(pid, _PID_EXE_CACHE)
            if e_name.lower() == target:
                found.append(
                    {
                        "hwnd": hwnd,
                        "pid": pid,
                        "exe_name": e_name,
                        "exe_path": e_path,
                        "title": title,
                        "minimized": bool(win32gui.IsIconic(hwnd)),
                        "active": hwnd == fg_hwnd,
                    }
                )
        except Exception:
            pass
        return True

    try:
        win32gui.EnumWindows(_cb, None)
    except Exception:
        pass

    if not found:
        return None
    for item in found:
        if item["active"]:
            return item
    for item in found:
        if not item["minimized"]:
            return item
    return found[0]


def focus_window(hwnd: int) -> bool:
    """Bring target window to foreground reliably across Windows thread lock."""
    if not hwnd or not win32gui.IsWindow(hwnd):
        return False
    try:
        if win32gui.IsIconic(hwnd):
            win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
        fg_hwnd = win32gui.GetForegroundWindow()
        cur_tid = win32api.GetCurrentThreadId()
        fg_tid = win32process.GetWindowThreadProcessId(fg_hwnd)[0] if fg_hwnd else 0
        target_tid = win32process.GetWindowThreadProcessId(hwnd)[0]

        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                user32.AttachThreadInput(cur_tid, fg_tid, True)
                attached_fg = True
            if target_tid and target_tid != cur_tid and target_tid != fg_tid:
                user32.AttachThreadInput(cur_tid, target_tid, True)
                attached_tgt = True
            win32gui.BringWindowToTop(hwnd)
            win32gui.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, target_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
        return True
    except Exception:
        try:
            win32gui.SetForegroundWindow(hwnd)
            return True
        except Exception:
            return False


def launch_or_focus_app(exe_name: str, exe_path: str, own_pid: int) -> bool:
    """Focus existing app window if open, else launch executable."""
    info = find_app_window(exe_name, own_pid)
    if info and info.get("hwnd"):
        return focus_window(info["hwnd"])
    if exe_path and Path(exe_path).exists():
        try:
            os.startfile(exe_path)  # noqa: S606
            return True
        except Exception:
            try:
                subprocess.Popen([exe_path], creationflags=subprocess.DETACHED_PROCESS)
                return True
            except Exception:
                return False
    return False


def minimize_window(hwnd: int) -> bool:
    if not hwnd or not win32gui.IsWindow(hwnd):
        return False
    try:
        win32gui.ShowWindow(hwnd, win32con.SW_MINIMIZE)
        return True
    except Exception:
        return False


def is_foreground_fullscreen(own_pid: int) -> bool:
    """Detect D3D exclusive fullscreen or borderless fullscreen apps."""
    try:
        state = ctypes.c_int(0)
        if shell32.SHQueryUserNotificationState(ctypes.byref(state)) == 0:
            if state.value in (QUNS_RUNNING_D3D_FULL_SCREEN, QUNS_PRESENTATION_MODE):
                return True
    except Exception:
        pass

    try:
        hwnd = win32gui.GetForegroundWindow()
        if not hwnd or not win32gui.IsWindowVisible(hwnd):
            return False
        cls_name = win32gui.GetClassName(hwnd)
        if cls_name in SHELL_CLASSES:
            return False
        _, pid = win32process.GetWindowThreadProcessId(hwnd)
        if pid == own_pid:
            return False

        style = win32api.GetWindowLong(hwnd, win32con.GWL_STYLE)
        if style & win32con.WS_CAPTION:
            # Standard captioned maximized window is not true fullscreen
            return False

        rect = win32gui.GetWindowRect(hwnd)
        mon = win32api.MonitorFromWindow(hwnd, win32con.MONITOR_DEFAULTTONEAREST)
        mon_info = win32api.GetMonitorInfo(mon)
        mrc = mon_info["Monitor"]
        return (
            rect[0] <= mrc[0]
            and rect[1] <= mrc[1]
            and rect[2] >= mrc[2]
            and rect[3] >= mrc[3]
        )
    except Exception:
        return False


class AppAssetCache:
    """Caches application icons, rounded thumbnails, and extracted vibrant colors."""

    def __init__(self) -> None:
        self._provider = QFileIconProvider()
        self._icons: dict[str, QPixmap] = {}
        self._colors: dict[str, QColor] = {}
        self._palettes: dict[str, tuple[QColor, QColor]] = {}
        self._rounded: dict[tuple[str, int, int], QPixmap] = {}

    def get_icon(self, exe_path: str, size: int = 64) -> QPixmap:
        if not exe_path:
            return QPixmap()
        key = f"{exe_path.lower()}:{size}"
        if key in self._icons:
            return self._icons[key]
        pm = QPixmap()
        if Path(exe_path).exists():
            icon = self._provider.icon(QFileInfo(exe_path))
            pm = icon.pixmap(size, size)
        if len(self._icons) > 128:
            self._icons.clear()
        self._icons[key] = pm
        return pm

    def extract_dominant_color(self, key: str, pixmap: QPixmap, fallback: QColor) -> QColor:
        if key in self._colors:
            return self._colors[key]
        if pixmap.isNull():
            return fallback

        img = pixmap.toImage().scaled(
            18, 18, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation
        ).convertToFormat(QImage.Format.Format_ARGB32)

        best_score = -1.0
        best_col = fallback
        sum_r = sum_g = sum_b = count = 0

        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                if c.alpha() < 110:
                    continue
                h, s, v, _ = c.getHsvF()
                if v < 0.14:
                    continue
                sum_r += c.red()
                sum_g += c.green()
                sum_b += c.blue()
                count += 1
                # Prefer saturated vibrant hues over dark/white edges
                score = (s * 1.4) + (v * 0.5) - abs(v - 0.65) * 0.3
                if s > 0.22 and score > best_score:
                    best_score = score
                    best_col = QColor(c.red(), c.green(), c.blue())

        if best_score < 0.25 and count > 0:
            best_col = QColor(sum_r // count, sum_g // count, sum_b // count)

        # Ensure good contrast luminance for UI accent use
        h, s, l, _ = best_col.getHslF()
        if l < 0.45:
            best_col.setHslF(max(0.0, h), min(1.0, max(s, 0.55)), 0.58)
        elif l > 0.80:
            best_col.setHslF(max(0.0, h), s, 0.68)

        if len(self._colors) > 128:
            self._colors.clear()
        self._colors[key] = best_col
        return best_col

    def extract_track_palette(
        self, key: str, pixmap: QPixmap, fallback: QColor
    ) -> tuple[QColor, QColor]:
        """Extract primary and secondary vibrant colors from album artwork."""
        if key in self._palettes:
            return self._palettes[key]
        if pixmap.isNull():
            c2 = QColor(fallback).darker(135)
            return (fallback, c2)

        img = pixmap.toImage().scaled(
            24, 24, Qt.AspectRatioMode.IgnoreAspectRatio, Qt.TransformationMode.FastTransformation
        ).convertToFormat(QImage.Format.Format_ARGB32)

        buckets: dict[int, list[float]] = {}  # sector -> [weight, r_sum, g_sum, b_sum]
        all_r = all_g = all_b = all_n = 0

        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                if c.alpha() < 110:
                    continue
                h, s, v, _ = c.getHsvF()
                if v < 0.10:
                    continue
                all_r += c.red()
                all_g += c.green()
                all_b += c.blue()
                all_n += 1
                if s < 0.16:
                    continue
                sector = int((max(0.0, h) * 360.0) // 24.0) % 15
                w = (0.35 + s * 1.45) * (0.4 + v * 0.7)
                acc = buckets.get(sector)
                if acc is None:
                    buckets[sector] = [w, c.red() * w, c.green() * w, c.blue() * w]
                else:
                    acc[0] += w
                    acc[1] += c.red() * w
                    acc[2] += c.green() * w
                    acc[3] += c.blue() * w

        if buckets:
            ranked = sorted(buckets.items(), key=lambda kv: kv[1][0], reverse=True)
            s1, d1 = ranked[0]
            c1 = QColor(int(d1[1] / d1[0]), int(d1[2] / d1[0]), int(d1[3] / d1[0]))

            c2 = None
            w1 = d1[0]
            for s2, d2 in ranked[1:]:
                diff = min(abs(s1 - s2), 15 - abs(s1 - s2))
                if diff >= 2 and d2[0] >= w1 * 0.28:
                    cand = QColor(int(d2[1] / d2[0]), int(d2[2] / d2[0]), int(d2[3] / d2[0]))
                    ch, cs, cv, _ = cand.getHsvF()
                    hue_deg = max(0.0, ch) * 360.0
                    # Avoid muddy dark-orange/brown tints unless truly vivid gold/amber
                    if 12.0 <= hue_deg <= 46.0 and (cs < 0.65 or cv < 0.55):
                        continue
                    c2 = cand
                    break
            if c2 is None:
                h1, sat1, l1, _ = c1.getHslF()
                c2 = QColor()
                c2.setHslF((h1 + 0.08) % 1.0, min(1.0, sat1 * 0.95), max(0.28, l1 * 0.72))
        elif all_n > 0:
            c1 = QColor(all_r // all_n, all_g // all_n, all_b // all_n)
            c2 = QColor(c1).darker(140)
        else:
            c1 = QColor(fallback)
            c2 = QColor(fallback).darker(135)

        # Tune c1 (accent/UI) for readable contrast & vividness
        h1, sat1, l1, _ = c1.getHslF()
        c1.setHslF(max(0.0, h1), min(1.0, max(sat1, 0.60)), max(0.48, min(0.66, l1)))

        h2, sat2, l2, _ = c2.getHslF()
        c2.setHslF(max(0.0, h2), min(1.0, max(sat2, 0.52)), max(0.34, min(0.56, l2)))

        if len(self._palettes) > 128:
            self._palettes.clear()
        self._palettes[key] = (c1, c2)
        return (c1, c2)

    def get_rounded(self, key: str, src: QPixmap, size: int, radius: int) -> QPixmap:
        if src.isNull():
            return QPixmap()
        ckey = (key, size, radius)
        if ckey in self._rounded:
            return self._rounded[ckey]

        # Render at 2x for crisp HiDPI edges
        scale = 2
        px = size * scale
        out = QPixmap(px, px)
        out.fill(Qt.GlobalColor.transparent)
        out.setDevicePixelRatio(scale)

        painter = QPainter(out)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        path = QPainterPath()
        path.addRoundedRect(0, 0, size, size, radius, radius)
        painter.setClipPath(path)

        scaled = src.scaled(
            px,
            px,
            Qt.AspectRatioMode.KeepAspectRatioByExpanding,
            Qt.TransformationMode.SmoothTransformation,
        )
        sx = (scaled.width() - px) // 2
        sy = (scaled.height() - px) // 2
        painter.drawPixmap(0, 0, size, size, scaled, sx, sy, px, px)
        painter.end()

        if len(self._rounded) > 160:
            self._rounded.clear()
        self._rounded[ckey] = out
        return out


class GlobalHotkeyFilter(QAbstractNativeEventFilter, QObject):
    """Lightweight Win32 RegisterHotKey listener (zero keyboard hook overhead)."""

    triggered = Signal()

    MOD_ALT = 0x0001
    MOD_CONTROL = 0x0002
    MOD_SHIFT = 0x0004
    MOD_WIN = 0x0008
    MOD_NOREPEAT = 0x4000
    WM_HOTKEY = 0x0312
    HOTKEY_ID = 0x4155  # 'AU'

    def __init__(self, parent: QObject | None = None) -> None:
        QAbstractNativeEventFilter.__init__(self)
        QObject.__init__(self, parent)
        self._registered = False

    def register(self, shortcut_str: str) -> bool:
        self.unregister()
        mods, vk = self._parse_shortcut(shortcut_str)
        if vk == 0:
            return False
        ok = bool(user32.RegisterHotKey(None, self.HOTKEY_ID, mods | self.MOD_NOREPEAT, vk))
        self._registered = ok
        return ok

    def unregister(self) -> None:
        if self._registered:
            try:
                user32.UnregisterHotKey(None, self.HOTKEY_ID)
            except Exception:
                pass
            self._registered = False

    def _parse_shortcut(self, s: str) -> tuple[int, int]:
        if not s:
            return (0, 0)
        mods = 0
        vk = 0
        special = {
            "SPACE": win32con.VK_SPACE,
            "TAB": win32con.VK_TAB,
            "ENTER": win32con.VK_RETURN,
            "ESC": win32con.VK_ESCAPE,
            "F1": win32con.VK_F1,
            "F2": win32con.VK_F2,
            "F3": win32con.VK_F3,
            "F4": win32con.VK_F4,
            "F5": win32con.VK_F5,
            "F6": win32con.VK_F6,
            "F7": win32con.VK_F7,
            "F8": win32con.VK_F8,
            "F9": win32con.VK_F9,
            "F10": win32con.VK_F10,
            "F11": win32con.VK_F11,
            "F12": win32con.VK_F12,
        }
        for part in [p.strip().upper() for p in s.split("+") if p.strip()]:
            if part in ("ALT",):
                mods |= self.MOD_ALT
            elif part in ("CTRL", "CONTROL"):
                mods |= self.MOD_CONTROL
            elif part in ("SHIFT",):
                mods |= self.MOD_SHIFT
            elif part in ("WIN", "META", "SUPER"):
                mods |= self.MOD_WIN
            elif part in special:
                vk = special[part]
            elif len(part) == 1 and ("A" <= part <= "Z" or "0" <= part <= "9"):
                vk = ord(part)
        return (mods, vk)

    def nativeEventFilter(self, event_type: Any, message: Any) -> tuple[bool, int]:
        if event_type in (b"windows_generic_MSG", b"windows_dispatcher_MSG"):
            msg = wintypes.MSG.from_address(int(message))
            if msg.message == self.WM_HOTKEY and msg.wParam == self.HOTKEY_ID:
                self.triggered.emit()
                return True, 0
        return False, 0


def is_autostart_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_KEY, 0, winreg.KEY_READ) as k:
            winreg.QueryValueEx(k, RUN_VALUE_NAME)
            return True
    except OSError:
        return False


def set_autostart(enabled: bool) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_KEY, 0, winreg.KEY_SET_VALUE) as k:
            if enabled:
                if getattr(sys, "frozen", False):
                    cmd = f'"{sys.executable}"'
                else:
                    py_dir = Path(sys.executable).parent
                    pythonw = py_dir / "pythonw.exe"
                    exe = str(pythonw if pythonw.exists() else sys.executable)
                    entry = Path(__file__).resolve().parent / "AuraIsland.pyw"
                    cmd = f'"{exe}" "{entry}"'
                winreg.SetValueEx(k, RUN_VALUE_NAME, 0, winreg.REG_SZ, cmd)
            else:
                try:
                    winreg.DeleteValue(k, RUN_VALUE_NAME)
                except FileNotFoundError:
                    pass
        return True
    except OSError:
        return False

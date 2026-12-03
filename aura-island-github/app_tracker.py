"""Lightweight application tracker, resource profiler, and focus/stopwatch timer state."""

from __future__ import annotations

from dataclasses import dataclass
import os
from pathlib import Path
import time
from typing import Any

import psutil

from audio_backend import AudioBackend
from config import save_config
from win_utils import (
    enumerate_desktop_apps,
    find_app_window,
    friendly_app_name,
    get_foreground_window_info,
)


@dataclass(slots=True)
class AppStatus:
    id: str = ""
    name: str = ""
    exe_path: str = ""
    title: str = ""
    hwnd: int = 0
    pid: int = 0
    status: str = "closed"  # "active" | "running" | "minimized" | "closed"
    cpu_percent: float = 0.0
    ram_mb: float = 0.0
    volume: float | None = None
    muted: bool = False
    custom_color: str = ""
    pinned: bool = False


@dataclass(slots=True)
class SystemStats:
    cpu_percent: float = 0.0
    ram_percent: float = 0.0
    ram_used_gb: float = 0.0
    ram_total_gb: float = 0.0
    net_down_kbps: float = 0.0
    net_up_kbps: float = 0.0


class TimerState:
    """Built-in Pomodoro / Countdown / Stopwatch state."""

    def __init__(self) -> None:
        self.mode: str = "countdown"  # "countdown" | "stopwatch"
        self.running: bool = False
        self.duration_sec: float = 25 * 60.0
        self.remaining_sec: float = 25 * 60.0
        self.elapsed_sec: float = 0.0
        self._last_tick: float = 0.0

    def start_preset(self, minutes: int) -> None:
        self.mode = "countdown"
        self.duration_sec = float(minutes * 60)
        self.remaining_sec = self.duration_sec
        self.running = True
        self._last_tick = time.monotonic()

    def start_stopwatch(self) -> None:
        self.mode = "stopwatch"
        self.elapsed_sec = 0.0
        self.running = True
        self._last_tick = time.monotonic()

    def toggle(self) -> None:
        if self.running:
            self.tick()
            self.running = False
        else:
            if self.mode == "countdown" and self.remaining_sec <= 0:
                self.remaining_sec = self.duration_sec
            self.running = True
            self._last_tick = time.monotonic()

    def reset(self) -> None:
        self.running = False
        if self.mode == "countdown":
            self.remaining_sec = self.duration_sec
        else:
            self.elapsed_sec = 0.0

    def tick(self) -> bool:
        """Advance timer. Returns True on the exact tick when countdown hits zero."""
        if not self.running:
            return False
        now = time.monotonic()
        dt = max(0.0, now - self._last_tick)
        self._last_tick = now
        if self.mode == "countdown":
            self.remaining_sec = max(0.0, self.remaining_sec - dt)
            if self.remaining_sec <= 0.0:
                self.running = False
                return True
        else:
            self.elapsed_sec += dt
        return False

    def display_seconds(self) -> float:
        return self.remaining_sec if self.mode == "countdown" else self.elapsed_sec

    def progress(self) -> float:
        if self.mode == "countdown" and self.duration_sec > 0:
            return 1.0 - (self.remaining_sec / self.duration_sec)
        return (self.elapsed_sec % 60.0) / 60.0

    def formatted(self) -> str:
        total = max(0, int(round(self.display_seconds())))
        mins, secs = divmod(total, 60)
        hrs, mins = divmod(mins, 60)
        if hrs > 0:
            return f"{hrs}:{mins:02d}:{secs:02d}"
        return f"{mins:02d}:{secs:02d}"


class AppTracker:
    """Tracks foreground windows, pinned apps, and throttled process/system metrics."""

    def __init__(self, cfg: dict[str, Any], audio: AudioBackend) -> None:
        self.cfg = cfg
        self.audio = audio
        self.own_pid = os.getpid()
        self._cpu_count = max(1, psutil.cpu_count() or 1)
        self._proc_cache: dict[int, psutil.Process] = {}
        self._last_fg: dict[str, Any] | None = None
        self._last_metrics_ts = 0.0
        self._cached_app_cpu: dict[int, tuple[float, float]] = {}
        self._sys_stats = SystemStats()
        self._last_net = None
        self._last_net_ts = 0.0
        self.timer = TimerState()

        # Prime psutil system cpu once
        try:
            psutil.cpu_percent(interval=None)
        except Exception:
            pass

        self._ensure_initial_apps()

    def _ensure_initial_apps(self) -> None:
        if self.cfg.get("first_run_populated"):
            return
        desktop = enumerate_desktop_apps(self.own_pid)
        priority = (
            "yandex",
            "spotify",
            "telegram",
            "discord",
            "chrome",
            "msedge",
            "firefox",
            "code",
            "cursor",
            "steam",
            "explorer",
        )

        def _rank(item: dict[str, Any]) -> tuple[int, str]:
            eid = item["id"]
            for idx, key in enumerate(priority):
                if key in eid:
                    return (idx, eid)
            return (99, eid)

        desktop.sort(key=_rank)
        picked = []
        for item in desktop[:5]:
            picked.append(
                {
                    "id": item["id"],
                    "name": item["name"],
                    "exe": item["exe"],
                    "color": "",
                }
            )
        if picked:
            self.cfg["tracked_apps"] = picked
            self.cfg["selected_app_id"] = picked[0]["id"]
        self.cfg["first_run_populated"] = True
        save_config(self.cfg)

    def auto_detect_apps(self) -> int:
        """Merge currently open desktop apps into tracked_apps without duplicates."""
        existing = {a["id"].lower(): a for a in self.cfg.get("tracked_apps", [])}
        desktop = enumerate_desktop_apps(self.own_pid)
        added = 0
        for item in desktop:
            aid = item["id"].lower()
            if aid not in existing:
                entry = {
                    "id": aid,
                    "name": item["name"],
                    "exe": item["exe"],
                    "color": "",
                }
                self.cfg.setdefault("tracked_apps", []).append(entry)
                existing[aid] = entry
                added += 1
        if not self.cfg.get("selected_app_id") and self.cfg.get("tracked_apps"):
            self.cfg["selected_app_id"] = self.cfg["tracked_apps"][0]["id"]
        if added > 0:
            save_config(self.cfg)
        return added

    def pin_app(self, exe_name: str, exe_path: str, name: str = "", color: str = "") -> bool:
        aid = exe_name.lower()
        if not aid:
            return False
        apps = self.cfg.setdefault("tracked_apps", [])
        for a in apps:
            if a["id"].lower() == aid:
                if exe_path and not a.get("exe"):
                    a["exe"] = exe_path
                self.cfg["selected_app_id"] = aid
                save_config(self.cfg)
                return False
        apps.append(
            {
                "id": aid,
                "name": name or friendly_app_name(exe_name, exe_path),
                "exe": exe_path,
                "color": color,
            }
        )
        self.cfg["selected_app_id"] = aid
        save_config(self.cfg)
        return True

    def is_pinned(self, exe_name: str) -> bool:
        aid = exe_name.lower()
        return any(a["id"].lower() == aid for a in self.cfg.get("tracked_apps", []))

    def cycle_selected_app(self, step: int) -> str:
        apps = self.cfg.get("tracked_apps", [])
        if not apps:
            return ""
        cur_id = (self.cfg.get("selected_app_id") or "").lower()
        ids = [a["id"].lower() for a in apps]
        idx = ids.index(cur_id) if cur_id in ids else 0
        new_idx = (idx + step) % len(ids)
        self.cfg["selected_app_id"] = apps[new_idx]["id"]
        return apps[new_idx]["id"]

    def poll_foreground(self) -> tuple[dict[str, Any] | None, bool]:
        """Fast foreground poll. Returns (fg_info, changed_flag)."""
        fg = get_foreground_window_info(self.own_pid)
        changed = False
        if fg is not None:
            prev_hwnd = self._last_fg["hwnd"] if self._last_fg else None
            prev_title = self._last_fg["title"] if self._last_fg else None
            if fg["hwnd"] != prev_hwnd or fg["title"] != prev_title:
                changed = True
            self._last_fg = fg

            # Auto-follow pinned app if focused and enabled
            if (
                self.cfg.get("mode") == "auto"
                and self.cfg.get("auto_switch_on_focus", True)
                and self.is_pinned(fg["exe_name"])
            ):
                self.cfg["selected_app_id"] = fg["exe_name"].lower()
        return self._last_fg, changed

    def _sample_process_metrics(self, pid: int) -> tuple[float, float]:
        if pid <= 0:
            return (0.0, 0.0)
        now = time.monotonic()
        if pid in self._cached_app_cpu and (now - self._last_metrics_ts) < 1.2:
            return self._cached_app_cpu[pid]
        try:
            proc = self._proc_cache.get(pid)
            if proc is None:
                proc = psutil.Process(pid)
                proc.cpu_percent(interval=None)
                if len(self._proc_cache) > 32:
                    self._proc_cache.clear()
                self._proc_cache[pid] = proc
            cpu = proc.cpu_percent(interval=None) / self._cpu_count
            ram = proc.memory_info().rss / (1024 * 1024)
            res = (round(min(100.0, max(0.0, cpu)), 1), round(ram, 0))
            self._cached_app_cpu[pid] = res
            return res
        except Exception:
            self._proc_cache.pop(pid, None)
            return (0.0, 0.0)

    def get_system_stats(self, force: bool = False) -> SystemStats:
        now = time.monotonic()
        if not force and (now - self._last_metrics_ts) < 1.4:
            return self._sys_stats
        self._last_metrics_ts = now
        try:
            self._sys_stats.cpu_percent = round(psutil.cpu_percent(interval=None), 1)
            vm = psutil.virtual_memory()
            self._sys_stats.ram_percent = round(vm.percent, 1)
            self._sys_stats.ram_used_gb = round(vm.used / (1024**3), 1)
            self._sys_stats.ram_total_gb = round(vm.total / (1024**3), 1)

            net = psutil.net_io_counters()
            if self._last_net is not None and self._last_net_ts > 0:
                dt = max(0.1, now - self._last_net_ts)
                self._sys_stats.net_down_kbps = max(
                    0.0, (net.bytes_recv - self._last_net.bytes_recv) / 1024.0 / dt
                )
                self._sys_stats.net_up_kbps = max(
                    0.0, (net.bytes_sent - self._last_net.bytes_sent) / 1024.0 / dt
                )
            self._last_net = net
            self._last_net_ts = now
        except Exception:
            pass
        return self._sys_stats

    def get_active_app_status(self, include_audio: bool = True, include_metrics: bool = True) -> AppStatus:
        """Resolve the app currently represented by the App Island."""
        apps = self.cfg.get("tracked_apps", [])
        sel_id = (self.cfg.get("selected_app_id") or "").lower()
        mode = self.cfg.get("mode", "auto")

        chosen_entry: dict[str, Any] | None = None
        if sel_id:
            for a in apps:
                if a["id"].lower() == sel_id:
                    chosen_entry = a
                    break
        if chosen_entry is None and apps and mode == "pinned":
            chosen_entry = apps[0]

        # In auto mode, if no tracked app is selected (or none pinned), show active foreground app
        if chosen_entry is None:
            fg = self._last_fg
            if fg:
                cpu, ram = (
                    self._sample_process_metrics(fg["pid"]) if include_metrics else (0.0, 0.0)
                )
                vol_info = (
                    self.audio.get_app_volume(fg["exe_name"], self.own_pid)
                    if include_audio
                    else None
                )
                return AppStatus(
                    id=fg["exe_name"].lower(),
                    name=fg["name"],
                    exe_path=fg["exe_path"],
                    title=fg["title"],
                    hwnd=fg["hwnd"],
                    pid=fg["pid"],
                    status="active",
                    cpu_percent=cpu,
                    ram_mb=ram,
                    volume=vol_info[0] if vol_info else None,
                    muted=vol_info[1] if vol_info else False,
                    custom_color="",
                    pinned=self.is_pinned(fg["exe_name"]),
                )
            return AppStatus()

        exe_id = chosen_entry["id"]
        exe_path = chosen_entry.get("exe", "")
        name = chosen_entry.get("name", "") or friendly_app_name(exe_id, exe_path)
        custom_color = chosen_entry.get("color", "")

        # Fast check if currently foreground
        fg = self._last_fg
        if fg and fg["exe_name"].lower() == exe_id.lower():
            if not exe_path and fg["exe_path"]:
                chosen_entry["exe"] = fg["exe_path"]
                exe_path = fg["exe_path"]
            cpu, ram = self._sample_process_metrics(fg["pid"]) if include_metrics else (0.0, 0.0)
            vol_info = (
                self.audio.get_app_volume(fg["exe_name"], self.own_pid)
                if include_audio
                else None
            )
            return AppStatus(
                id=exe_id,
                name=name,
                exe_path=exe_path,
                title=fg["title"],
                hwnd=fg["hwnd"],
                pid=fg["pid"],
                status="active",
                cpu_percent=cpu,
                ram_mb=ram,
                volume=vol_info[0] if vol_info else None,
                muted=vol_info[1] if vol_info else False,
                custom_color=custom_color,
                pinned=True,
            )

        # Otherwise find open window for this tracked app
        win = find_app_window(exe_id, self.own_pid)
        if win:
            if not exe_path and win["exe_path"]:
                chosen_entry["exe"] = win["exe_path"]
                exe_path = win["exe_path"]
            cpu, ram = self._sample_process_metrics(win["pid"]) if include_metrics else (0.0, 0.0)
            vol_info = (
                self.audio.get_app_volume(win["exe_name"], self.own_pid)
                if include_audio
                else None
            )
            return AppStatus(
                id=exe_id,
                name=name,
                exe_path=exe_path,
                title=win["title"],
                hwnd=win["hwnd"],
                pid=win["pid"],
                status="minimized" if win["minimized"] else "running",
                cpu_percent=cpu,
                ram_mb=ram,
                volume=vol_info[0] if vol_info else None,
                muted=vol_info[1] if vol_info else False,
                custom_color=custom_color,
                pinned=True,
            )

        # App is closed / background without window; check if audio session still exists
        vol_info = self.audio.get_app_volume(exe_id, self.own_pid) if include_audio else None
        return AppStatus(
            id=exe_id,
            name=name,
            exe_path=exe_path,
            title=Path(exe_path).name if exe_path else exe_id,
            hwnd=0,
            pid=0,
            status="closed",
            cpu_percent=0.0,
            ram_mb=0.0,
            volume=vol_info[0] if vol_info else None,
            muted=vol_info[1] if vol_info else False,
            custom_color=custom_color,
            pinned=True,
        )

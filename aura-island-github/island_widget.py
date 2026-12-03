"""Dynamic Island overlay widget with Liquid Glass theme, per-app media players, and zero-idle-CPU loop."""

from __future__ import annotations

import math
import time
from typing import Any

from PySide6.QtCore import QPointF, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush,
    QColor,
    QFont,
    QFontMetricsF,
    QGuiApplication,
    QLinearGradient,
    QPainter,
    QPainterPath,
    QPen,
    QPixmap,
    QPolygonF,
    QRadialGradient,
)
from PySide6.QtWidgets import QMenu, QWidget

from app_tracker import AppStatus, AppTracker, SystemStats
from audio_backend import AppAudioSession, AudioBackend
from config import SPRING_PRESETS, THEMES, save_config, tr
from media_backend import MediaState, match_app_to_media, match_media_to_exe
from spring import SpringValue, clamp, lerp, lerp_color
from win_utils import (
    AppAssetCache,
    configure_overlay_window,
    enumerate_desktop_apps,
    focus_window,
    is_foreground_fullscreen,
    launch_or_focus_app,
    minimize_window,
)


class _HitZone:
    __slots__ = ("rect", "kind", "payload", "cursor_hand")

    def __init__(self, rect: QRectF, kind: str, payload: Any = None, cursor_hand: bool = True) -> None:
        self.rect = rect
        self.kind = kind
        self.payload = payload
        self.cursor_hand = cursor_hand


class IslandWidget(QWidget):
    """Top-center Dynamic Island overlay with spring morphing and per-app media controls."""

    request_open_settings = Signal()
    request_quit = Signal()
    request_open_app_picker = Signal()

    BASE_CANVAS_W = 560
    BASE_CANVAS_H = 340

    def __init__(
        self,
        cfg: dict[str, Any],
        tracker: AppTracker,
        audio: AudioBackend,
        assets: AppAssetCache,
    ) -> None:
        super().__init__(None)
        self.cfg = cfg
        self.tracker = tracker
        self.audio = audio
        self.assets = assets

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.NoDropShadowWindowHint
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setMouseTracking(True)

        # State
        self._expanded = False
        self._user_hidden = False
        self._fullscreen_hidden = False
        self._active_tab = "app"  # "app" | "media" | "mixer" | "timer"
        self._tab_locked_by_user = False

        # Multi-session media state + cached artwork/accents
        self._media_sessions: list[MediaState] = []
        self._selected_media_app_id = ""
        self._media_cache: dict[str, tuple[QPixmap, QColor]] = {}
        self._last_primary_track_key = ""

        # App & Audio state
        self._app_status = AppStatus()
        self._sys_stats = SystemStats()
        self._mixer_sessions: list[AppAudioSession] = []
        self._master_vol = 0.5
        self._master_muted = False
        self._last_polled_master: tuple[float, bool] | None = None
        self._desktop_exes_cache: list[str] = []

        # Visualizer & Marquee
        self._audio_peak = 0.0
        self._bars = [0.14, 0.14, 0.14, 0.14, 0.14]
        self._vis_phase = 0.0
        self._marquee_offset = 0.0
        self._marquee_key = ""
        self._marquee_needed = False

        # Toast transient notification
        self._toast_kind = ""
        self._toast_title = ""
        self._toast_value = 0.0
        self._toast_active = False

        # Interaction state
        self._zones: list[_HitZone] = []
        self._hover_zone_kind = ""
        self._hover_zone_payload: Any = None
        self._pointer_inside_pill = False
        self._dragging_zone: _HitZone | None = None
        self._last_pill_rect = QRectF(0, 0, 228, 36)

        # Springs
        sp = SPRING_PRESETS.get(self.cfg.get("spring_preset", "silky"), SPRING_PRESETS["silky"])
        k, d = sp["stiffness"], sp["damping"]
        self._sp_w = SpringValue(228.0, k, d, epsilon=0.15)
        self._sp_h = SpringValue(36.0, k, d, epsilon=0.15)
        self._sp_r = SpringValue(18.0, k, d, epsilon=0.10)
        self._sp_expand = SpringValue(0.0, k, d, epsilon=0.005)
        self._sp_toast = SpringValue(0.0, k * 1.15, d, epsilon=0.005)
        self._sp_hover = SpringValue(0.0, 360.0, 32.0, epsilon=0.005)
        self._sp_press = SpringValue(1.0, 520.0, 34.0, epsilon=0.002)
        self._sp_tab = SpringValue(1.0, 380.0, 32.0, epsilon=0.008)

        self._cur_accent = QColor(THEMES["liquid_glass"]["accent"])
        self._target_accent = QColor(THEMES["liquid_glass"]["accent"])
        self._cur_accent2 = QColor(THEMES["liquid_glass"]["accent"]).darker(130)
        self._target_accent2 = QColor(THEMES["liquid_glass"]["accent"]).darker(130)
        self._has_track_mood = False

        # Timers
        self._last_frame_ts = time.monotonic()
        self._fps_counter = 0
        self._fps_window_ts = time.monotonic()
        self.measured_fps = 0

        self._anim_timer = QTimer(self)
        self._anim_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._anim_timer.timeout.connect(self._on_anim_tick)

        self._hover_timer = QTimer(self)
        self._hover_timer.setSingleShot(True)
        self._hover_timer.timeout.connect(self._on_hover_expand)

        self._collapse_timer = QTimer(self)
        self._collapse_timer.setSingleShot(True)
        self._collapse_timer.timeout.connect(self._on_hover_collapse)

        self._toast_timer = QTimer(self)
        self._toast_timer.setSingleShot(True)
        self._toast_timer.timeout.connect(self._dismiss_toast)

        self._fast_poll_timer = QTimer(self)
        self._fast_poll_timer.timeout.connect(self._on_fast_poll)
        self._fast_poll_timer.start(140)

        self._fg_poll_timer = QTimer(self)
        self._fg_poll_timer.timeout.connect(self._on_fg_poll)
        self._fg_poll_timer.start(380)

        self._slow_poll_timer = QTimer(self)
        self._slow_poll_timer.timeout.connect(self._on_slow_poll)
        self._slow_poll_timer.start(1300)

        self.apply_config()
        self._refresh_data(include_slow=True)
        self._update_targets()
        self._snap_springs()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        configure_overlay_window(int(self.winId()))

    def _snap_springs(self) -> None:
        tw, th, tr_val = self._compute_target_geometry()
        self._sp_w.snap(tw)
        self._sp_h.snap(th)
        self._sp_r.snap(tr_val)
        self._sp_expand.snap(1.0 if self._expanded else 0.0)
        self._sp_toast.snap(1.0 if self._toast_active else 0.0)
        self._sp_tab.snap(1.0)
        self._cur_accent = QColor(self._target_accent)
        self._cur_accent2 = QColor(self._target_accent2)
        self.update()

    def apply_config(self) -> None:
        sp = SPRING_PRESETS.get(self.cfg.get("spring_preset", "silky"), SPRING_PRESETS["silky"])
        if self.cfg.get("eco_mode"):
            sp = SPRING_PRESETS["eco"]
        k, d = sp["stiffness"], sp["damping"]
        self._sp_w.set_params(k, d)
        self._sp_h.set_params(k, d)
        self._sp_r.set_params(k, d)
        self._sp_expand.set_params(k, d)
        self._sp_toast.set_params(k * 1.15, d)

        fps = 30 if self.cfg.get("eco_mode") else int(self.cfg.get("target_fps", 60))
        fps = max(24, min(144, fps))
        self._anim_timer.setInterval(max(6, int(1000 / fps)))

        if self.cfg.get("eco_mode"):
            self._fast_poll_timer.setInterval(260)
            self._fg_poll_timer.setInterval(750)
            self._slow_poll_timer.setInterval(2400)
        else:
            self._fast_poll_timer.setInterval(120)
            self._fg_poll_timer.setInterval(380)
            self._slow_poll_timer.setInterval(1300)

        self._reposition_canvas()
        self._sync_mode_tab()
        self._update_targets()
        self._wake_anim()

    def _reposition_canvas(self) -> None:
        screens = QGuiApplication.screens()
        if not screens:
            return
        idx = int(self.cfg.get("monitor_index", 0))
        if idx < 0 or idx >= len(screens):
            idx = 0
        geo = screens[idx].geometry()
        scale = float(self.cfg.get("scale", 1.0))
        cw = int(self.BASE_CANVAS_W * scale)
        ch = int(self.BASE_CANVAS_H * scale)
        offset_x = int(self.cfg.get("offset_x", 0))
        top_margin = max(0, int(self.cfg.get("top_margin", 8)))
        x = geo.x() + (geo.width() - cw) // 2 + offset_x
        y = geo.y() + top_margin
        if self.width() != cw or self.height() != ch or self.x() != x or self.y() != y:
            self.setGeometry(x, y, cw, ch)
            configure_overlay_window(int(self.winId()))

    # ------------------------------------------------------------------
    # Multi-Session Media Resolution & Caching
    # ------------------------------------------------------------------

    def _selected_media(self) -> MediaState:
        if not self._media_sessions:
            return MediaState()
        if self._selected_media_app_id:
            for s in self._media_sessions:
                if s.app_id == self._selected_media_app_id:
                    return s
        for s in self._media_sessions:
            if s.is_playing:
                return s
        return self._media_sessions[0]

    def _app_matched_media(self) -> MediaState | None:
        if not self._media_sessions or not self._app_status.id:
            return None
        return match_app_to_media(self._app_status.id, self._app_status.name, self._media_sessions)

    def _get_media_artwork(self, m: MediaState) -> tuple[QPixmap, QColor, QColor]:
        theme_acc = QColor(THEMES.get(self.cfg.get("theme", "liquid_glass"), THEMES["liquid_glass"])["accent"])
        fallback_2 = QColor(theme_acc).darker(135)
        if not m.active or not m.track_key:
            return (QPixmap(), theme_acc, fallback_2)
        if m.track_key in self._media_cache:
            cached_pm, c1, c2 = self._media_cache[m.track_key]
            if not cached_pm.isNull() or not m.thumbnail_bytes:
                return (cached_pm, c1, c2)
        pm = QPixmap()
        if m.thumbnail_bytes and pm.loadFromData(m.thumbnail_bytes):
            c1, c2 = self.assets.extract_track_palette(f"media:{m.track_key}", pm, theme_acc)
            if len(self._media_cache) > 24:
                self._media_cache.clear()
            self._media_cache[m.track_key] = (pm, c1, c2)
            return (pm, c1, c2)
        return (QPixmap(), theme_acc, fallback_2)

    def _resolve_audio_for_media(self, m: MediaState) -> tuple[str, float, bool, bool]:
        """Return (matched_exe_or_empty, volume, muted, is_per_app)."""
        if not m.active:
            return ("", self._master_vol, self._master_muted, False)
        candidates = [s.exe_name for s in self._mixer_sessions]
        for a in self.cfg.get("tracked_apps", []):
            if a.get("id") and a["id"] not in candidates:
                candidates.append(a["id"])
        for ex in self._desktop_exes_cache:
            if ex not in candidates:
                candidates.append(ex)

        matched_exe = match_media_to_exe(m.app_id, m.app_name, candidates)
        if matched_exe:
            for s in self._mixer_sessions:
                if s.exe_name.lower() == matched_exe.lower():
                    return (s.exe_name, s.volume, s.muted, True)
            vol_info = self.audio.get_app_volume(matched_exe, self.tracker.own_pid)
            if vol_info is not None:
                return (matched_exe, vol_info[0], vol_info[1], True)
        return ("", self._master_vol, self._master_muted, False)

    def on_sessions_updated(self, sessions: list[MediaState]) -> None:
        prev_playing_key = self._last_primary_track_key
        prev_had_sessions = bool(self._media_sessions)
        self._media_sessions = list(sessions)

        # Pre-cache artwork for incoming sessions
        for s in self._media_sessions:
            if s.thumbnail_bytes and s.track_key not in self._media_cache:
                self._get_media_artwork(s)

        # Keep selected_media_app_id valid if still present, else follow playing session
        ids = {s.app_id for s in self._media_sessions}
        if self._selected_media_app_id and self._selected_media_app_id not in ids:
            self._selected_media_app_id = ""

        # If a new session starts actively playing while not user-locked on another paused tab, follow it
        for s in self._media_sessions:
            if s.is_playing:
                if not self._selected_media_app_id:
                    self._selected_media_app_id = s.app_id
                break

        cur_m = self._selected_media()
        if cur_m.active and cur_m.track_key and cur_m.track_key != prev_playing_key:
            self._last_primary_track_key = cur_m.track_key
            if prev_had_sessions and self.cfg.get("track_toast", True) and not self._expanded:
                subtitle = f"{cur_m.title} — {cur_m.artist}" if cur_m.artist else cur_m.title
                self._push_toast("track", subtitle, 0.0, duration_ms=1900)

        self._sync_mode_tab()
        self._update_targets()
        self._wake_anim()

    def on_media_updated(self, state: MediaState) -> None:
        # Backward-compatible single-session entrypoint (also used in tests)
        sessions = [state] if state.active else []
        self.on_sessions_updated(sessions)

    def _sync_mode_tab(self) -> None:
        mode = self.cfg.get("mode", "auto")
        if mode == "pinned":
            self._active_tab = "app"
        elif mode == "media":
            self._active_tab = "media"
        elif mode in ("system", "timer"):
            self._active_tab = "timer"
        elif mode == "auto" and not self._tab_locked_by_user:
            any_playing = any(s.is_playing for s in self._media_sessions)
            if any_playing:
                self._active_tab = "media"
            elif self.tracker.timer.running:
                self._active_tab = "timer"
            else:
                self._active_tab = "app"

    # ------------------------------------------------------------------
    # Visibility & Toasts
    # ------------------------------------------------------------------

    def toggle_visibility(self) -> None:
        self._user_hidden = not self._user_hidden
        if self._user_hidden:
            self.hide()
            self._anim_timer.stop()
        else:
            if not self._fullscreen_hidden:
                self._reposition_canvas()
                self.show()
                configure_overlay_window(int(self.winId()))
                self._wake_anim()

    def toggle_expand(self) -> None:
        if self._user_hidden:
            self._user_hidden = False
            self.show()
            configure_overlay_window(int(self.winId()))
        self.set_expanded(not self._expanded)

    def set_expanded(self, expanded: bool) -> None:
        if self._expanded == expanded:
            return
        self._expanded = expanded
        if expanded:
            self._toast_active = False
            self._sp_toast.set_target(0.0)
            self._refresh_data(include_slow=True)
        else:
            self._tab_locked_by_user = False
            self._sync_mode_tab()
        self._update_targets()
        self._wake_anim()

    def _push_toast(self, kind: str, title: str, value: float = 0.0, duration_ms: int = 1600) -> None:
        if self._expanded or self._user_hidden or self._fullscreen_hidden:
            return
        self._toast_kind = kind
        self._toast_title = title
        self._toast_value = clamp(value, 0.0, 1.0)
        self._toast_active = True
        self._sp_toast.set_target(1.0)
        self._update_targets()
        self._wake_anim()
        self._toast_timer.start(duration_ms)

    def _dismiss_toast(self) -> None:
        self._toast_active = False
        self._sp_toast.set_target(0.0)
        self._update_targets()
        self._wake_anim()

    # ------------------------------------------------------------------
    # Background Polls
    # ------------------------------------------------------------------

    def _on_fast_poll(self) -> None:
        vol, muted = self.audio.get_master_volume()
        self._master_vol = vol
        self._master_muted = muted
        if self._last_polled_master is not None:
            prev_v, prev_m = self._last_polled_master
            if abs(vol - prev_v) > 0.008 or muted != prev_m:
                if self.cfg.get("volume_osd", True) and not self._expanded:
                    pct = int(round(vol * 100))
                    label = "Mute" if muted else f"{pct}%"
                    self._push_toast("volume", label, 0.0 if muted else vol, duration_ms=1450)
                else:
                    self.update()
        self._last_polled_master = (vol, muted)

        if self.tracker.timer.running:
            prev_sec = int(round(self.tracker.timer.display_seconds()))
            finished = self.tracker.timer.tick()
            new_sec = int(round(self.tracker.timer.display_seconds()))
            if finished:
                self._push_toast("timer", tr(self.cfg, "timer_done"), 1.0, duration_ms=2600)
            elif new_sec != prev_sec:
                self.update()

        vis_style = self.cfg.get("visualizer_style", "bars")
        any_playing = any(s.is_playing for s in self._media_sessions)
        need_peak = (
            not self._user_hidden
            and not self._fullscreen_hidden
            and vis_style != "off"
            and (any_playing or (self._expanded and self._active_tab in ("media", "mixer", "app")))
        )
        if need_peak:
            self._audio_peak = self.audio.get_peak()
            if self._audio_peak > 0.01 or any_playing:
                self._wake_anim()
        else:
            self._audio_peak *= 0.6

    def _on_fg_poll(self) -> None:
        if self.cfg.get("hide_in_fullscreen", True):
            fs = is_foreground_fullscreen(self.tracker.own_pid)
            if fs != self._fullscreen_hidden:
                self._fullscreen_hidden = fs
                if fs:
                    self.hide()
                    self._anim_timer.stop()
                elif not self._user_hidden:
                    self._reposition_canvas()
                    self.show()
                    configure_overlay_window(int(self.winId()))
                    self._wake_anim()
        elif self._fullscreen_hidden:
            self._fullscreen_hidden = False
            if not self._user_hidden:
                self.show()
                configure_overlay_window(int(self.winId()))

        if self._user_hidden or self._fullscreen_hidden:
            return

        _, changed = self.tracker.poll_foreground()
        if changed or not self._expanded:
            self._app_status = self.tracker.get_active_app_status(
                include_audio=self._expanded, include_metrics=self._expanded
            )
            self._sync_mode_tab()
            self._update_targets()
            if changed:
                self._wake_anim()

    def _on_slow_poll(self) -> None:
        if self._user_hidden or self._fullscreen_hidden:
            return
        self._refresh_data(include_slow=True)

    def _refresh_data(self, include_slow: bool = False) -> None:
        need_sys = self._expanded or self.cfg.get("mode") == "system"
        self._app_status = self.tracker.get_active_app_status(
            include_audio=self._expanded or include_slow,
            include_metrics=self._expanded,
        )
        if need_sys:
            self._sys_stats = self.tracker.get_system_stats()
        if self._expanded and self._active_tab in ("mixer", "media", "app"):
            self._mixer_sessions = self.audio.get_app_sessions(self.tracker.own_pid)[:6]
            self._desktop_exes_cache = [d["exe_name"] for d in enumerate_desktop_apps(self.tracker.own_pid)]
        self._update_targets()
        if self._expanded or self.cfg.get("mode") == "system":
            self.update()

    # ------------------------------------------------------------------
    # Target Geometry & Accent Computation
    # ------------------------------------------------------------------

    def _resolve_theme_palette(self) -> tuple[QColor, QColor, bool]:
        tkey = self.cfg.get("theme", "liquid_glass")
        theme = THEMES.get(tkey, THEMES["liquid_glass"])
        t_acc = QColor(theme["accent"])
        t_acc2 = QColor(theme.get("border_secondary", theme["accent"])).darker(125)
        amode = self.cfg.get("accent_mode", "auto")
        bg_mode = self.cfg.get("bg_color_mode", "track")
        if not self.cfg.get("adaptive_track_bg", True) and bg_mode == "track":
            bg_mode = "neutral"

        if bg_mode == "custom":
            c1 = QColor(self.cfg.get("custom_accent", theme["accent"]))
            c2 = QColor(self.cfg.get("custom_accent_2", c1.name()))
            return (c1, c2, True)

        if amode == "custom":
            c = QColor(self.cfg.get("custom_accent", theme["accent"]))
            return (c, QColor(c).darker(125), bg_mode != "neutral")

        # Check active media track mood
        track_m: MediaState | None = None
        if self._active_tab == "media":
            sel = self._selected_media()
            if sel.active and sel.thumbnail_bytes:
                track_m = sel
        elif self._active_tab == "app":
            app_m = self._app_matched_media()
            if app_m and app_m.thumbnail_bytes:
                track_m = app_m
        elif bg_mode in ("track", "single_track"):
            sel = self._selected_media()
            if sel.active and sel.is_playing and sel.thumbnail_bytes:
                track_m = sel

        if track_m is not None:
            pm, c1, c2 = self._get_media_artwork(track_m)
            if not pm.isNull():
                acc_out = t_acc if amode == "theme" else c1
                if bg_mode == "neutral":
                    return (acc_out, acc_out, False)
                if bg_mode == "single_track":
                    return (acc_out, QColor(acc_out).darker(112), True)
                return (acc_out, c2, True)

        if amode == "theme":
            return (t_acc, t_acc2, False)

        if self._active_tab in ("timer", "mixer") and tkey != "aurora":
            return (t_acc, t_acc2, False)

        if self._app_status.custom_color:
            c = QColor(self._app_status.custom_color)
            return (c, QColor(c).darker(125), bg_mode != "neutral")
        if self._app_status.exe_path:
            pm = self.assets.get_icon(self._app_status.exe_path, 48)
            if not pm.isNull():
                c1, c2 = self.assets.extract_track_palette(f"app:{self._app_status.id}", pm, t_acc)
                if bg_mode == "single_track":
                    c2 = QColor(c1).darker(115)
                return (c1, c2, False)
        return (t_acc, t_acc2, False)

    def _compute_target_geometry(self) -> tuple[float, float, float]:
        corner_style = self.cfg.get("corner_style", "pill")
        if self._expanded:
            w = 468.0
            if self._active_tab == "mixer":
                rows = max(1, min(4, len(self._mixer_sessions)))
                h = 128.0 + rows * 34.0
            elif self._active_tab == "media":
                has_switcher = len(self._media_sessions) > 0
                h = 228.0 if has_switcher else 198.0
            elif self._active_tab == "timer":
                h = 194.0
            else:
                has_media = self._app_matched_media() is not None
                if has_media:
                    h = 248.0
                else:
                    h = 212.0 if self._app_status.volume is not None else 198.0
            r = 28.0 if corner_style == "pill" else (20.0 if corner_style == "squircle" else 12.0)
            return (w, h, r)

        if self._toast_active:
            w = 290.0 if self._toast_kind in ("track", "timer") else 252.0
            h = 40.0
            r = 20.0 if corner_style == "pill" else (14.0 if corner_style == "squircle" else 10.0)
            return (w, h, r)

        mode = self.cfg.get("mode", "auto")
        cur_m = self._selected_media()
        app_m = self._app_matched_media()
        if (self._active_tab == "media" and cur_m.active) or (self._active_tab == "app" and app_m and app_m.is_playing):
            w = 284.0
            h = 38.0
        elif mode == "system":
            w = 264.0
            h = 36.0
        elif self.tracker.timer.running or mode == "timer":
            w = 230.0
            h = 36.0
        else:
            w = 234.0
            h = 36.0

        r = h * 0.5 if corner_style == "pill" else (12.0 if corner_style == "squircle" else 8.0)
        return (w, h, r)

    def _update_targets(self) -> None:
        tw, th, tr_val = self._compute_target_geometry()
        self._sp_w.set_target(tw)
        self._sp_h.set_target(th)
        self._sp_r.set_target(tr_val)
        self._sp_expand.set_target(1.0 if self._expanded else 0.0)
        c1, c2, has_mood = self._resolve_theme_palette()
        self._target_accent = c1
        self._target_accent2 = c2
        self._has_track_mood = has_mood

    # ------------------------------------------------------------------
    # Animation Loop
    # ------------------------------------------------------------------

    def _wake_anim(self) -> None:
        if self._user_hidden or self._fullscreen_hidden:
            return
        if not self._anim_timer.isActive():
            self._last_frame_ts = time.monotonic()
            self._fps_window_ts = self._last_frame_ts
            self._fps_counter = 0
            self._anim_timer.start()

    def _on_anim_tick(self) -> None:
        now = time.monotonic()
        dt = max(0.001, min(0.05, now - self._last_frame_ts))
        self._last_frame_ts = now

        self._fps_counter += 1
        if now - self._fps_window_ts >= 0.8:
            self.measured_fps = int(round(self._fps_counter / (now - self._fps_window_ts)))
            self._fps_counter = 0
            self._fps_window_ts = now

        moving = False
        moving |= self._sp_w.step(dt)
        moving |= self._sp_h.step(dt)
        moving |= self._sp_r.step(dt)
        moving |= self._sp_expand.step(dt)
        moving |= self._sp_toast.step(dt)
        moving |= self._sp_hover.step(dt)
        moving |= self._sp_press.step(dt)
        moving |= self._sp_tab.step(dt)

        for cur_attr, tgt_attr in (("_cur_accent", "_target_accent"), ("_cur_accent2", "_target_accent2")):
            cur_c = getattr(self, cur_attr)
            tgt_c = getattr(self, tgt_attr)
            if cur_c != tgt_c:
                lerped = lerp_color(cur_c, tgt_c, min(1.0, dt * 8.0))
                if (
                    abs(lerped.red() - tgt_c.red()) <= 2
                    and abs(lerped.green() - tgt_c.green()) <= 2
                    and abs(lerped.blue() - tgt_c.blue()) <= 2
                ):
                    setattr(self, cur_attr, QColor(tgt_c))
                else:
                    setattr(self, cur_attr, lerped)
                    moving = True

        vis_on = self.cfg.get("visualizer_style", "bars") != "off"
        any_playing = any(s.is_playing for s in self._media_sessions)
        sel_m = self._selected_media()
        app_m = self._app_matched_media()
        playing_anim = vis_on and any_playing and (
            not self._expanded or self._active_tab in ("media", "mixer", "app")
        )
        if playing_anim or self._audio_peak > 0.02:
            self._vis_phase += dt * 7.2
            weights = (0.58, 0.94, 1.0, 0.84, 0.52)
            base_energy = max(self._audio_peak, 0.28 if any_playing else 0.0)
            for i in range(5):
                wave = 0.5 + 0.5 * math.sin(self._vis_phase + i * 1.15)
                target_b = clamp(base_energy * weights[i] * (0.45 + 0.65 * wave), 0.14, 1.0)
                self._bars[i] = lerp(self._bars[i], target_b, min(1.0, dt * 14.0))
            moving = True
        else:
            for i in range(5):
                if self._bars[i] > 0.15:
                    self._bars[i] = lerp(self._bars[i], 0.14, min(1.0, dt * 10.0))
                    moving = True

        if self._marquee_needed:
            self._marquee_offset += dt * 25.0
            moving = True

        if self._expanded and (
            (self._active_tab == "media" and sel_m.active and sel_m.is_playing)
            or (self._active_tab == "app" and app_m and app_m.is_playing)
        ):
            moving = True

        self.update()
        if not moving:
            self.measured_fps = 0
            self._anim_timer.stop()

    # ------------------------------------------------------------------
    # Mouse & Scroll Interaction
    # ------------------------------------------------------------------

    def _on_hover_expand(self) -> None:
        if self._pointer_inside_pill and not self._expanded:
            self.set_expanded(True)

    def _on_hover_collapse(self) -> None:
        if not self._pointer_inside_pill and self._expanded and self._dragging_zone is None:
            self.set_expanded(False)

    def mouseMoveEvent(self, event) -> None:
        pos = event.position()
        scale = float(self.cfg.get("scale", 1.0))
        lpos = QPointF(pos.x() / scale, pos.y() / scale)

        if self._dragging_zone is not None:
            self._handle_drag(self._dragging_zone, lpos)
            return

        inside = self._last_pill_rect.adjusted(-6, -6, 6, 10).contains(lpos)
        if inside != self._pointer_inside_pill:
            self._pointer_inside_pill = inside
            self._sp_hover.set_target(1.0 if inside else 0.0)
            self._wake_anim()
            if inside:
                self._collapse_timer.stop()
                if self.cfg.get("expand_on_hover", True) and not self._expanded:
                    self._hover_timer.start(max(40, int(self.cfg.get("hover_delay_ms", 130))))
            else:
                self._hover_timer.stop()
                if self._expanded:
                    self._collapse_timer.start(max(120, int(self.cfg.get("collapse_delay_ms", 420))))

        new_kind = ""
        new_payload = None
        hand = False
        for z in reversed(self._zones):
            if z.rect.contains(lpos):
                new_kind = z.kind
                new_payload = z.payload
                hand = z.cursor_hand
                break
        if new_kind != self._hover_zone_kind or new_payload != self._hover_zone_payload:
            self._hover_zone_kind = new_kind
            self._hover_zone_payload = new_payload
            self.setCursor(Qt.CursorShape.PointingHandCursor if hand else Qt.CursorShape.ArrowCursor)
            self.update()

    def leaveEvent(self, event) -> None:
        self._pointer_inside_pill = False
        self._hover_zone_kind = ""
        self._hover_zone_payload = None
        self._sp_hover.set_target(0.0)
        self._hover_timer.stop()
        if self._expanded and self._dragging_zone is None:
            self._collapse_timer.start(max(120, int(self.cfg.get("collapse_delay_ms", 420))))
        self._wake_anim()
        super().leaveEvent(event)

    def mousePressEvent(self, event) -> None:
        pos = event.position()
        scale = float(self.cfg.get("scale", 1.0))
        lpos = QPointF(pos.x() / scale, pos.y() / scale)

        if not self._last_pill_rect.adjusted(-4, -4, 4, 6).contains(lpos):
            return

        if event.button() == Qt.MouseButton.RightButton:
            self._show_context_menu(event.globalPosition().toPoint())
            return
        if event.button() != Qt.MouseButton.LeftButton:
            return

        self._sp_press.set_target(0.965)
        self._wake_anim()

        if not self._expanded:
            self.set_expanded(True)
            return

        for z in reversed(self._zones):
            if z.rect.contains(lpos):
                if z.kind in (
                    "app_vol",
                    "master_vol",
                    "media_seek",
                    "media_vol",
                    "app_media_seek",
                    "app_player_vol",
                    "mixer_vol",
                ):
                    self._dragging_zone = z
                    self._handle_drag(z, lpos)
                else:
                    self._trigger_zone(z)
                return

    def mouseReleaseEvent(self, event) -> None:
        self._sp_press.set_target(1.0)
        if self._dragging_zone is not None:
            self._dragging_zone = None
            if not self._pointer_inside_pill and self._expanded:
                self._collapse_timer.start(max(120, int(self.cfg.get("collapse_delay_ms", 420))))
        self._wake_anim()
        super().mouseReleaseEvent(event)

    def wheelEvent(self, event) -> None:
        pos = event.position()
        scale = float(self.cfg.get("scale", 1.0))
        lpos = QPointF(pos.x() / scale, pos.y() / scale)
        if not self._last_pill_rect.adjusted(-8, -8, 8, 8).contains(lpos):
            return

        delta = 1 if event.angleDelta().y() > 0 else -1
        for z in reversed(self._zones):
            if z.rect.contains(lpos) and z.kind in (
                "app_vol",
                "master_vol",
                "media_vol",
                "app_player_vol",
                "mixer_vol",
            ):
                if z.kind == "app_vol" and self._app_status.id:
                    cur = self._app_status.volume if self._app_status.volume is not None else 1.0
                    self.audio.set_app_volume(
                        self._app_status.id, clamp(cur + delta * 0.05, 0.0, 1.0), self.tracker.own_pid
                    )
                    self._refresh_data()
                elif z.kind in ("media_vol", "app_player_vol"):
                    target_exe, cur_v, _muted, is_app = z.payload
                    nv = clamp(cur_v + delta * 0.05, 0.0, 1.0)
                    if is_app and target_exe:
                        self.audio.set_app_volume(target_exe, nv, self.tracker.own_pid)
                    else:
                        self.audio.set_master_volume(nv)
                        self._master_vol = nv
                    self._refresh_data()
                elif z.kind == "master_vol":
                    self.audio.set_master_volume(clamp(self._master_vol + delta * 0.05, 0.0, 1.0))
                    self._master_vol, self._master_muted = self.audio.get_master_volume()
                    self.update()
                elif z.kind == "mixer_vol":
                    exe_name, cur_v = z.payload
                    self.audio.set_app_volume(
                        exe_name, clamp(cur_v + delta * 0.05, 0.0, 1.0), self.tracker.own_pid
                    )
                    self._refresh_data()
                return

        if not self._expanded:
            # Scroll on compact pill cycles tracked apps (or media sessions in media mode)
            if self._active_tab == "media" and len(self._media_sessions) > 1:
                ids = [s.app_id for s in self._media_sessions]
                cur_id = self._selected_media().app_id
                idx = ids.index(cur_id) if cur_id in ids else 0
                self._selected_media_app_id = ids[(idx - delta) % len(ids)]
                self._sp_tab.snap(0.2)
                self._sp_tab.set_target(1.0)
                self._update_targets()
                self._wake_anim()
                return
            apps = self.cfg.get("tracked_apps", [])
            if apps:
                self.tracker.cycle_selected_app(-delta)
                save_config(self.cfg)
                self._tab_locked_by_user = True
                self._active_tab = "app"
                self._sp_tab.snap(0.2)
                self._sp_tab.set_target(1.0)
                self._sp_press.snap(0.95)
                self._sp_press.set_target(1.0)
                self._refresh_data()
                self._wake_anim()
        else:
            tabs = ["app", "media", "mixer", "timer"]
            idx = tabs.index(self._active_tab) if self._active_tab in tabs else 0
            self._switch_tab(tabs[(idx - delta) % len(tabs)])

    def _handle_drag(self, z: _HitZone, lpos: QPointF) -> None:
        ratio = clamp((lpos.x() - z.rect.left()) / max(1.0, z.rect.width()), 0.0, 1.0)
        if z.kind == "app_vol" and self._app_status.id:
            self.audio.set_app_volume(self._app_status.id, ratio, self.tracker.own_pid)
            self._app_status.volume = ratio
            self._app_status.muted = False
            self.update()
        elif z.kind in ("media_vol", "app_player_vol"):
            target_exe, _cur_v, _muted, is_app = z.payload
            if is_app and target_exe:
                self.audio.set_app_volume(target_exe, ratio, self.tracker.own_pid)
                for s in self._mixer_sessions:
                    if s.exe_name.lower() == target_exe.lower():
                        s.volume = ratio
                        s.muted = False
                if self._app_status.id.lower() == target_exe.lower():
                    self._app_status.volume = ratio
                    self._app_status.muted = False
            else:
                self.audio.set_master_volume(ratio)
                self._master_vol = ratio
                self._master_muted = False
            self.update()
        elif z.kind == "master_vol":
            self.audio.set_master_volume(ratio)
            self._master_vol = ratio
            self._master_muted = False
            self.update()
        elif z.kind == "mixer_vol":
            exe_name, _ = z.payload
            self.audio.set_app_volume(exe_name, ratio, self.tracker.own_pid)
            for s in self._mixer_sessions:
                if s.exe_name.lower() == exe_name.lower():
                    s.volume = ratio
                    s.muted = False
            self.update()
        elif z.kind in ("media_seek", "app_media_seek"):
            m: MediaState = z.payload
            if m and m.can_seek and m.duration_sec > 0:
                self._send_seek(ratio * m.duration_sec, m.app_id)

    def _send_media_cmd(self, cmd: str, app_id: str | None = None) -> None:
        if hasattr(self, "on_media_cmd"):
            self.on_media_cmd(cmd, app_id)

    def _send_seek(self, sec: float, app_id: str | None = None) -> None:
        if hasattr(self, "on_seek_requested"):
            self.on_seek_requested(sec, app_id)

    def _switch_tab(self, tab: str) -> None:
        if self._active_tab == tab:
            return
        self._active_tab = tab
        self._tab_locked_by_user = True
        self._sp_tab.snap(0.25)
        self._sp_tab.set_target(1.0)
        self._refresh_data(include_slow=True)
        self._update_targets()
        self._wake_anim()

    def _focus_media_app(self, m: MediaState) -> None:
        if not m.active:
            return
        candidates = [a["id"] for a in self.cfg.get("tracked_apps", [])]
        candidates.extend(self._desktop_exes_cache)
        candidates.extend(
            ["yandexmusic.exe", "Яндекс Музыка.exe", "spotify.exe", "chrome.exe", "msedge.exe", "telegram.exe", "vlc.exe"]
        )
        matched = match_media_to_exe(m.app_id, m.app_name, candidates)
        if matched:
            exe_path = ""
            for a in self.cfg.get("tracked_apps", []):
                if a["id"].lower() == matched.lower():
                    exe_path = a.get("exe", "")
                    break
            launch_or_focus_app(matched, exe_path, self.tracker.own_pid)

    def _trigger_zone(self, z: _HitZone) -> None:
        k = z.kind
        p = z.payload
        if k == "tab":
            self._switch_tab(p)
        elif k == "open_settings":
            self.request_open_settings.emit()
        elif k == "open_picker":
            self.request_open_app_picker.emit()
        elif k == "select_media_session":
            self._selected_media_app_id = p
            self._sp_tab.snap(0.3)
            self._sp_tab.set_target(1.0)
            self._refresh_data(include_slow=True)
            self._update_targets()
            self._wake_anim()
        elif k == "app_focus":
            if self._app_status.hwnd:
                focus_window(self._app_status.hwnd)
            else:
                launch_or_focus_app(
                    self._app_status.id, self._app_status.exe_path, self.tracker.own_pid
                )
            self.set_expanded(False)
        elif k == "app_minimize":
            if self._app_status.hwnd:
                minimize_window(self._app_status.hwnd)
                self._refresh_data()
        elif k == "app_pin":
            if self._app_status.id:
                self.tracker.pin_app(
                    self._app_status.id, self._app_status.exe_path, self._app_status.name
                )
                self._refresh_data()
        elif k == "app_mute":
            if self._app_status.id:
                self.audio.toggle_app_mute(self._app_status.id, self.tracker.own_pid)
                self._refresh_data()
        elif k in ("media_vol_mute", "app_player_mute"):
            target_exe, is_app = p
            if is_app and target_exe:
                self.audio.toggle_app_mute(target_exe, self.tracker.own_pid)
            else:
                self.audio.toggle_master_mute()
                self._master_vol, self._master_muted = self.audio.get_master_volume()
            self._refresh_data()
        elif k == "master_mute":
            self.audio.toggle_master_mute()
            self._master_vol, self._master_muted = self.audio.get_master_volume()
            self.update()
        elif k == "switch_app":
            self.cfg["selected_app_id"] = p
            save_config(self.cfg)
            self._sp_tab.snap(0.25)
            self._sp_tab.set_target(1.0)
            self._refresh_data(include_slow=True)
            self._update_targets()
            self._wake_anim()
        elif k == "mixer_mute":
            self.audio.toggle_app_mute(p, self.tracker.own_pid)
            self._refresh_data()
        elif k in ("media_prev", "app_media_prev"):
            self._send_media_cmd("prev", p)
        elif k in ("media_play", "app_media_play"):
            self._send_media_cmd("play", p)
        elif k in ("media_next", "app_media_next"):
            self._send_media_cmd("next", p)
        elif k == "media_focus":
            self._focus_media_app(p)
        elif k == "timer_preset":
            self.tracker.timer.start_preset(int(p))
            self._wake_anim()
        elif k == "timer_stopwatch":
            self.tracker.timer.start_stopwatch()
            self._wake_anim()
        elif k == "timer_toggle":
            self.tracker.timer.toggle()
            self._wake_anim()
        elif k == "timer_reset":
            self.tracker.timer.reset()
            self._wake_anim()
        self.update()

    def _show_context_menu(self, global_pos) -> None:
        menu = QMenu(self)
        menu.setStyleSheet(
            "QMenu { background: #161822; color: #F5F7FF; border: 1px solid #30364D; border-radius: 8px; padding: 4px; }"
            "QMenu::item { padding: 6px 14px; border-radius: 5px; }"
            "QMenu::item:selected { background: #3B6BFF; }"
        )
        act_pin = menu.addAction(tr(self.cfg, "ctx_pin_active"))
        mode_menu = menu.addMenu(tr(self.cfg, "ctx_mode"))
        mode_actions = {}
        for m_key, lbl_key in (
            ("auto", "mode_auto"),
            ("pinned", "mode_pinned"),
            ("media", "mode_media"),
            ("system", "mode_system"),
            ("timer", "mode_timer"),
        ):
            act = mode_menu.addAction(tr(self.cfg, lbl_key))
            act.setCheckable(True)
            act.setChecked(self.cfg.get("mode") == m_key)
            mode_actions[act] = m_key

        theme_menu = menu.addMenu(tr(self.cfg, "ctx_theme"))
        theme_actions = {}
        lang = self.cfg.get("language", "ru")
        for tk, tdata in THEMES.items():
            act = theme_menu.addAction(tdata["name_ru"] if lang == "ru" else tdata["name_en"])
            act.setCheckable(True)
            act.setChecked(self.cfg.get("theme") == tk)
            theme_actions[act] = tk

        bg_menu = menu.addMenu(tr(self.cfg, "ctx_bg_color"))
        bg_actions = {}
        cur_bg = self.cfg.get("bg_color_mode", "track")
        for bk, blk in (
            ("track", "bg_mode_track"),
            ("single_track", "bg_mode_single_track"),
            ("neutral", "bg_mode_neutral"),
            ("custom", "bg_mode_custom"),
        ):
            act = bg_menu.addAction(tr(self.cfg, blk))
            act.setCheckable(True)
            act.setChecked(cur_bg == bk)
            bg_actions[act] = bk

        menu.addSeparator()
        act_settings = menu.addAction(tr(self.cfg, "tray_settings"))
        act_hide = menu.addAction(tr(self.cfg, "ctx_hide"))
        act_quit = menu.addAction(tr(self.cfg, "tray_quit"))

        chosen = menu.exec(global_pos)
        if chosen is None:
            return
        if chosen == act_pin and self._app_status.id:
            self.tracker.pin_app(
                self._app_status.id, self._app_status.exe_path, self._app_status.name
            )
            self._refresh_data()
        elif chosen in mode_actions:
            self.cfg["mode"] = mode_actions[chosen]
            save_config(self.cfg)
            self._tab_locked_by_user = False
            self._sync_mode_tab()
            self._update_targets()
            self._wake_anim()
        elif chosen in theme_actions:
            self.cfg["theme"] = theme_actions[chosen]
            save_config(self.cfg)
            self.apply_config()
        elif chosen in bg_actions:
            self.cfg["bg_color_mode"] = bg_actions[chosen]
            self.cfg["adaptive_track_bg"] = bg_actions[chosen] in ("track", "single_track")
            save_config(self.cfg)
            self.apply_config()
        elif chosen == act_settings:
            self.request_open_settings.emit()
        elif chosen == act_hide:
            self.toggle_visibility()
        elif chosen == act_quit:
            self.request_quit.emit()

    # ------------------------------------------------------------------
    # Painting (including Liquid Glass Shader-Style Layering)
    # ------------------------------------------------------------------

    def paintEvent(self, event) -> None:
        self._zones.clear()
        self._marquee_needed = False
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)
        painter.setRenderHint(QPainter.RenderHint.SmoothPixmapTransform, True)

        scale = float(self.cfg.get("scale", 1.0))
        painter.scale(scale, scale)

        theme = THEMES.get(self.cfg.get("theme", "liquid_glass"), THEMES["liquid_glass"])
        is_light = bool(theme.get("is_light"))
        is_liquid = bool(theme.get("liquid_glass"))
        accent = self._cur_accent
        accent2 = self._cur_accent2
        track_bg_on = self._has_track_mood and not is_light

        base_opacity = float(self.cfg.get("opacity", 0.94))
        if (
            self.cfg.get("idle_dim", False)
            and not self._expanded
            and self._sp_hover.value < 0.05
            and not self._toast_active
        ):
            base_opacity *= float(self.cfg.get("idle_opacity", 0.78))

        notch_mode = int(self.cfg.get("top_margin", 8)) == 0
        w = self._sp_w.value
        h = self._sp_h.value
        r = min(self._sp_r.value, h * 0.5, w * 0.5)

        cx = self.BASE_CANVAS_W * 0.5
        pill_top = 0.0 if notch_mode else 6.0

        ps = self._sp_press.value
        if abs(ps - 1.0) > 0.001:
            painter.save()
            painter.translate(cx, pill_top + h * 0.5)
            painter.scale(ps, ps)
            painter.translate(-cx, -(pill_top + h * 0.5))

        pill_rect = QRectF(cx - w * 0.5, pill_top, w, h)
        self._last_pill_rect = pill_rect
        pill_path = self._build_pill_path(pill_rect, r, notch_mode)

        # 1. Soft ambient shadow
        glow_strength = float(theme.get("glow_strength", 0.55)) * (
            0.35 + 0.45 * self._sp_hover.value + 0.35 * self._sp_expand.value
        )
        for step_px, alpha_val in ((8, 22), (4, 36)):
            s_rect = pill_rect.adjusted(-step_px, -step_px * 0.2, step_px, step_px * 1.1)
            s_path = self._build_pill_path(s_rect, r + step_px * 0.6, notch_mode)
            shadow_col = QColor(accent if glow_strength > 0.65 and not is_light and not is_liquid else "#000000")
            shadow_col.setAlpha(int(alpha_val * (0.65 + 0.4 * glow_strength)))
            painter.fillPath(s_path, shadow_col)

        # 2. Pill Body (Liquid Glass translucent crystal vs standard theme fill, tinted by active track!)
        if is_liquid:
            glass_alpha = int(clamp(base_opacity * 0.74, 0.38, 0.88) * 255)
            base_top = QColor(24, 28, 38)
            base_mid = QColor(14, 17, 24)
            base_bot = QColor(20, 24, 34)
            if track_bg_on:
                base_top = lerp_color(base_top, accent, 0.36)
                base_mid = lerp_color(base_mid, accent2, 0.28)
                base_bot = lerp_color(base_bot, accent2, 0.38)
            g1 = QColor(base_top.red(), base_top.green(), base_top.blue(), glass_alpha)
            g2 = QColor(base_mid.red(), base_mid.green(), base_mid.blue(), min(238, glass_alpha + 24))
            g3 = QColor(base_bot.red(), base_bot.green(), base_bot.blue(), min(235, glass_alpha + 12))
            bg_grad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomRight())
            bg_grad.setColorAt(0.0, g1)
            bg_grad.setColorAt(0.52, g2)
            bg_grad.setColorAt(1.0, g3)
            painter.fillPath(pill_path, bg_grad)

            painter.save()
            painter.setClipPath(pill_path)

            # Track aura glow inside glass (left cover glow + right secondary mood glow)
            rad = QRadialGradient(
                pill_rect.left() + pill_rect.width() * 0.24,
                pill_rect.top() + pill_rect.height() * 0.35,
                pill_rect.width() * 0.68,
            )
            gc = QColor(accent)
            gc.setAlpha((95 if self._expanded else 68) if track_bg_on else (46 if self._expanded else 28))
            rad.setColorAt(0.0, gc)
            rad.setColorAt(1.0, QColor(0, 0, 0, 0))
            painter.fillRect(pill_rect, rad)

            if track_bg_on:
                rad2 = QRadialGradient(
                    pill_rect.right() - pill_rect.width() * 0.16,
                    pill_rect.bottom() - pill_rect.height() * 0.20,
                    pill_rect.width() * 0.55,
                )
                gc2 = QColor(accent2)
                gc2.setAlpha(68 if self._expanded else 44)
                rad2.setColorAt(0.0, gc2)
                rad2.setColorAt(1.0, QColor(0, 0, 0, 0))
                painter.fillRect(pill_rect, rad2)

            # Curved liquid gloss sheen across upper half + lower catchlight
            sheen = QLinearGradient(pill_rect.topLeft(), QPointF(pill_rect.left(), pill_rect.top() + pill_rect.height() * 0.52))
            sheen.setColorAt(0.0, QColor(255, 255, 255, 58))
            sheen.setColorAt(0.35, QColor(255, 255, 255, 16))
            sheen.setColorAt(1.0, QColor(255, 255, 255, 0))
            painter.fillRect(pill_rect, sheen)

            bounce = QLinearGradient(QPointF(pill_rect.left(), pill_rect.bottom() - pill_rect.height() * 0.25), pill_rect.bottomLeft())
            bounce.setColorAt(0.0, QColor(255, 255, 255, 0))
            bounce.setColorAt(1.0, QColor(255, 255, 255, 22))
            painter.fillRect(pill_rect, bounce)
            painter.restore()
        else:
            bg_c1 = QColor(theme["bg"])
            bg_c2 = QColor(theme["bg_secondary"])
            if track_bg_on:
                bg_c1 = lerp_color(bg_c1, accent, 0.28)
                bg_c2 = lerp_color(bg_c2, accent2, 0.36)
            elif theme.get("adaptive_tint"):
                bg_c1 = lerp_color(bg_c1, accent, 0.16)
                bg_c2 = lerp_color(bg_c2, accent, 0.24)
            alpha_byte = int(clamp(base_opacity, 0.4, 1.0) * 255)
            bg_c1.setAlpha(alpha_byte)
            bg_c2.setAlpha(alpha_byte)
            bg_grad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomRight())
            bg_grad.setColorAt(0.0, bg_c1)
            bg_grad.setColorAt(1.0, bg_c2)
            painter.fillPath(pill_path, bg_grad)

            if glow_strength > 0.15 or track_bg_on:
                rad = QRadialGradient(
                    pill_rect.left() + pill_rect.width() * 0.22,
                    pill_rect.top() + pill_rect.height() * 0.28,
                    pill_rect.width() * 0.60,
                )
                gc = QColor(accent)
                gc.setAlpha(int((78 if track_bg_on else 36) * max(0.5, glow_strength) * (0.55 + 0.45 * self._sp_expand.value)))
                rad.setColorAt(0.0, gc)
                rad.setColorAt(1.0, QColor(0, 0, 0, 0))
                painter.save()
                painter.setClipPath(pill_path)
                painter.fillRect(pill_rect, rad)
                painter.restore()

        # 3. Rim Border (Liquid Glass multi-stop specular refraction vs standard border)
        if is_liquid:
            lgrad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomRight())
            top_rim = lerp_color(QColor(255, 255, 255), accent, 0.20) if track_bg_on else QColor(255, 255, 255)
            top_rim.setAlpha(205)
            mid_rim = lerp_color(QColor(255, 255, 255), accent2, 0.35) if track_bg_on else QColor(255, 255, 255)
            mid_rim.setAlpha(85 if track_bg_on else 58)
            bot_rim = lerp_color(QColor(255, 255, 255), accent, 0.28) if track_bg_on else QColor(255, 255, 255)
            bot_rim.setAlpha(155 if track_bg_on else 130)
            lgrad.setColorAt(0.0, top_rim)
            lgrad.setColorAt(0.45, mid_rim)
            lgrad.setColorAt(1.0, bot_rim)
            painter.strokePath(pill_path, QPen(QBrush(lgrad), 1.35))
        elif theme.get("gradient_border"):
            bgrad = QLinearGradient(pill_rect.topLeft(), pill_rect.bottomRight())
            b1 = QColor(theme["border"])
            b2 = QColor(theme.get("border_secondary", accent))
            b1.setAlpha(200)
            b2.setAlpha(200)
            bgrad.setColorAt(0.0, b1)
            bgrad.setColorAt(1.0, b2)
            painter.strokePath(pill_path, QPen(QBrush(bgrad), 1.35))
        else:
            bcol = lerp_color(QColor(theme["border"]), accent, 0.22 + 0.3 * self._sp_hover.value)
            bcol.setAlpha(185 if not is_light else 210)
            painter.strokePath(pill_path, QPen(bcol, 1.1))

        # 4. Inner Content
        painter.save()
        painter.setClipPath(pill_path)

        expand_t = self._sp_expand.value
        toast_t = self._sp_toast.value

        if expand_t < 0.85:
            compact_alpha = (1.0 - clamp(expand_t * 1.8, 0.0, 1.0)) * (1.0 - toast_t)
            if compact_alpha > 0.02:
                painter.setOpacity(compact_alpha)
                self._paint_compact(painter, pill_rect, theme, accent)
            if toast_t > 0.02:
                painter.setOpacity(toast_t * (1.0 - clamp(expand_t * 1.8, 0.0, 1.0)))
                self._paint_toast(painter, pill_rect, theme, accent)

        if expand_t > 0.15:
            exp_alpha = clamp((expand_t - 0.15) / 0.85, 0.0, 1.0) * clamp(self._sp_tab.value, 0.35, 1.0)
            painter.setOpacity(exp_alpha)
            self._paint_expanded(painter, pill_rect, theme, accent)

        painter.setOpacity(1.0)
        painter.restore()

        if abs(ps - 1.0) > 0.001:
            painter.restore()

    def _build_pill_path(self, rect: QRectF, r: float, notch_mode: bool) -> QPainterPath:
        path = QPainterPath()
        if not notch_mode:
            path.addRoundedRect(rect, r, r)
            return path
        x, y, w, h = rect.x(), rect.y(), rect.width(), rect.height()
        br = min(r, w * 0.5, h)
        path.moveTo(x, y)
        path.lineTo(x + w, y)
        path.lineTo(x + w, y + h - br)
        path.quadTo(x + w, y + h, x + w - br, y + h)
        path.lineTo(x + br, y + h)
        path.quadTo(x, y + h, x, y + h - br)
        path.closeSubpath()
        return path

    # ------------------------------------------------------------------
    # Compact Pill Painting
    # ------------------------------------------------------------------

    def _paint_compact(
        self, p: QPainter, rect: QRectF, theme: dict[str, Any], accent: QColor
    ) -> None:
        text_col = QColor(theme["text"])
        muted_col = QColor(theme["text_muted"])
        mode = self.cfg.get("mode", "auto")
        cy = rect.center().y()

        cur_m = self._selected_media()
        app_m = self._app_matched_media()

        # Media compact view (or App playing media)
        compact_m = cur_m if (self._active_tab == "media" and cur_m.active) else (app_m if (self._active_tab == "app" and app_m and app_m.is_playing) else None)
        if compact_m and compact_m.active:
            art_size = 24
            art_x = rect.left() + 8
            art_y = cy - art_size * 0.5
            pm, _, _ = self._get_media_artwork(compact_m)
            if not pm.isNull():
                p.drawPixmap(int(art_x), int(art_y), self.assets.get_rounded(f"m:{compact_m.track_key}", pm, art_size, 7))
            elif self._app_status.exe_path:
                app_pm = self.assets.get_icon(self._app_status.exe_path, 48)
                if not app_pm.isNull():
                    p.drawPixmap(int(art_x), int(art_y), self.assets.get_rounded(f"ai:{self._app_status.id}", app_pm, art_size, 7))
                else:
                    p.setBrush(accent)
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawRoundedRect(QRectF(art_x, art_y, art_size, art_size), 7, 7)
            else:
                p.setBrush(accent)
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(QRectF(art_x, art_y, art_size, art_size), 7, 7)

            vis_w = 28.0
            self._paint_visualizer(p, QRectF(rect.right() - vis_w - 10, cy - 8, vis_w, 16), accent)

            txt_rect = QRectF(art_x + art_size + 8, rect.top(), rect.width() - art_size - vis_w - 30, rect.height())
            f = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            label = compact_m.title or compact_m.app_name
            self._draw_marquee_text(p, txt_rect, label, f, text_col, Qt.AlignmentFlag.AlignVCenter)
            return

        if mode == "system":
            f = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            p.setFont(f)
            p.setPen(accent)
            p.drawText(
                QRectF(rect.left() + 12, rect.top(), rect.width() - 24, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignCenter,
                f"CPU {self._sys_stats.cpu_percent:.0f}%   •   RAM {self._sys_stats.ram_percent:.0f}%",
            )
            return

        if self.tracker.timer.running or mode == "timer":
            ring_r = QRectF(rect.left() + 10, cy - 10, 20, 20)
            p.setPen(QPen(self._surface_col(theme, "pill_hover", 70), 2.2))
            p.setBrush(Qt.BrushStyle.NoBrush)
            p.drawEllipse(ring_r)
            prog = clamp(self.tracker.timer.progress(), 0.0, 1.0)
            p.setPen(QPen(accent, 2.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
            p.drawArc(ring_r, 90 * 16, int(-360 * prog * 16))

            f = QFont("Segoe UI", 10, QFont.Weight.Bold)
            p.setFont(f)
            p.setPen(text_col)
            p.drawText(
                QRectF(ring_r.right() + 10, rect.top(), rect.width() - 62, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                self.tracker.timer.formatted(),
            )
            badge = tr(self.cfg, "tab_timer")
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(muted_col)
            p.drawText(
                QRectF(rect.right() - 72, rect.top(), 60, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                badge,
            )
            return

        # Default App Pill
        app = self._app_status
        ico_size = 22
        ico_x = rect.left() + 9
        ico_y = cy - ico_size * 0.5
        if app.exe_path:
            pm = self.assets.get_icon(app.exe_path, 48)
            if not pm.isNull():
                p.drawPixmap(int(ico_x), int(ico_y), self.assets.get_rounded(f"i:{app.id}", pm, ico_size, 6))
        else:
            p.setBrush(accent)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(QRectF(ico_x, ico_y, ico_size, ico_size), 6, 6)

        dot_cols = {
            "active": QColor("#34D399"),
            "running": QColor("#38BDF8"),
            "minimized": QColor("#FBBF24"),
            "closed": QColor("#9CA3AF"),
        }
        p.setBrush(dot_cols.get(app.status, QColor("#9CA3AF")))
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(QPointF(rect.right() - 15, cy), 4.0, 4.0)

        name_txt = app.name or tr(self.cfg, "no_apps_title")
        if app_m and app_m.title:
            name_txt = f"{name_txt} · {app_m.title}"
        f = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
        p.setFont(f)
        p.setPen(text_col)
        fm = QFontMetricsF(f)
        name_rect = QRectF(ico_x + ico_size + 8, rect.top(), rect.width() - ico_size - 40, rect.height())
        p.drawText(
            name_rect,
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            fm.elidedText(name_txt, Qt.TextElideMode.ElideRight, name_rect.width()),
        )

    def _paint_toast(
        self, p: QPainter, rect: QRectF, theme: dict[str, Any], accent: QColor
    ) -> None:
        text_col = QColor(theme["text"])
        cy = rect.center().y()
        if self._toast_kind == "volume":
            self._draw_speaker_icon(p, QPointF(rect.left() + 18, cy), accent, muted=(self._toast_value <= 0.001))
            bar_x = rect.left() + 36
            bar_w = rect.width() - 90
            bar_r = QRectF(bar_x, cy - 3.5, bar_w, 7.0)
            p.setPen(Qt.PenStyle.NoPen)
            p.setBrush(self._surface_col(theme, "pill_hover", 60))
            p.drawRoundedRect(bar_r, 3.5, 3.5)
            if self._toast_value > 0.001:
                fill_r = QRectF(bar_x, cy - 3.5, max(7.0, bar_w * self._toast_value), 7.0)
                p.setBrush(accent)
                p.drawRoundedRect(fill_r, 3.5, 3.5)
            p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
            p.setPen(text_col)
            p.drawText(
                QRectF(rect.right() - 50, rect.top(), 40, rect.height()),
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight,
                self._toast_title,
            )
        else:
            p.setBrush(accent)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(rect.left() + 16, cy), 4.5, 4.5)
            f = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            p.setFont(f)
            p.setPen(text_col)
            fm = QFontMetricsF(f)
            tr_rect = QRectF(rect.left() + 28, rect.top(), rect.width() - 40, rect.height())
            p.drawText(
                tr_rect,
                Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
                fm.elidedText(self._toast_title, Qt.TextElideMode.ElideRight, tr_rect.width()),
            )

    # ------------------------------------------------------------------
    # Expanded Island Painting
    # ------------------------------------------------------------------

    def _paint_expanded(
        self, p: QPainter, rect: QRectF, theme: dict[str, Any], accent: QColor
    ) -> None:
        pad = 14.0
        inner = rect.adjusted(pad, 10.0, -pad, -12.0)

        hdr_h = 26.0
        hdr_rect = QRectF(inner.left(), inner.top(), inner.width(), hdr_h)
        self._paint_header_tabs(p, hdr_rect, theme, accent)

        body = QRectF(inner.left(), hdr_rect.bottom() + 10.0, inner.width(), inner.bottom() - hdr_rect.bottom() - 10.0)
        if self._active_tab == "media":
            self._paint_tab_media(p, body, theme, accent)
        elif self._active_tab == "mixer":
            self._paint_tab_mixer(p, body, theme, accent)
        elif self._active_tab == "timer":
            self._paint_tab_timer(p, body, theme, accent)
        else:
            self._paint_tab_app(p, body, theme, accent)

    def _paint_header_tabs(
        self, p: QPainter, rect: QRectF, theme: dict[str, Any], accent: QColor
    ) -> None:
        tabs = [
            ("app", tr(self.cfg, "tab_app")),
            ("media", tr(self.cfg, "tab_media")),
            ("mixer", tr(self.cfg, "tab_mixer")),
            ("timer", tr(self.cfg, "tab_timer")),
        ]
        x = rect.left()
        f = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        p.setFont(f)
        fm = QFontMetricsF(f)
        is_liquid = bool(theme.get("liquid_glass"))

        for key, label in tabs:
            # Show live dot on Media tab if any media is playing
            extra_dot = 8.0 if (key == "media" and any(s.is_playing for s in self._media_sessions)) else 0.0
            tw = fm.horizontalAdvance(label) + 20.0 + extra_dot
            tr_box = QRectF(x, rect.top(), tw, rect.height())
            selected = self._active_tab == key
            hovered = self._hover_zone_kind == "tab" and self._hover_zone_payload == key
            if selected:
                bg = QColor(accent)
                bg.setAlpha(60 if is_liquid else 46)
                p.setBrush(bg)
                p.setPen(QPen(QColor(255, 255, 255, 110) if is_liquid else accent, 1.0))
                p.drawRoundedRect(tr_box, 13.0, 13.0)
                p.setPen(QColor(theme["text"]))
            elif hovered:
                p.setBrush(self._surface_col(theme, "pill_hover", 48))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(tr_box, 13.0, 13.0)
                p.setPen(QColor(theme["text"]))
            else:
                p.setPen(QColor(theme["text_muted"]))

            lbl_r = QRectF(tr_box.left(), tr_box.top(), tr_box.width() - extra_dot, tr_box.height())
            p.drawText(lbl_r, Qt.AlignmentFlag.AlignCenter, label)
            if extra_dot > 0:
                p.setBrush(QColor("#34D399"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(tr_box.right() - 10, tr_box.center().y()), 2.8, 2.8)
            self._zones.append(_HitZone(tr_box, "tab", key))
            x += tw + 6.0

        g_box = QRectF(rect.right() - 26.0, rect.top(), 26.0, 26.0)
        hovered_g = self._hover_zone_kind == "open_settings"
        if hovered_g:
            p.setBrush(self._surface_col(theme, "pill_hover", 48))
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(g_box)
        self._draw_gear_icon(p, g_box.center(), QColor(theme["text"] if hovered_g else theme["text_muted"]))
        self._zones.append(_HitZone(g_box, "open_settings", None))

    def _paint_tab_app(
        self, p: QPainter, rect: QRectF, theme: dict[str, Any], accent: QColor
    ) -> None:
        app = self._app_status
        app_m = self._app_matched_media()
        text_col = QColor(theme["text"])
        muted_col = QColor(theme["text_muted"])

        # Top row: Icon / Album Cover + Title + Status badge
        ico_size = 46
        ico_rect = QRectF(rect.left(), rect.top(), ico_size, ico_size)
        art_pm = QPixmap()
        if app_m and app_m.thumbnail_bytes:
            art_pm, _, _ = self._get_media_artwork(app_m)
        if not art_pm.isNull():
            glow = QRadialGradient(ico_rect.center(), ico_size * 0.9)
            gcol = QColor(accent)
            gcol.setAlpha(75)
            glow.setColorAt(0.0, gcol)
            glow.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(ico_rect.adjusted(-12, -12, 12, 12), glow)
            p.drawPixmap(int(ico_rect.left()), int(ico_rect.top()), self.assets.get_rounded(f"appm:{app_m.track_key}", art_pm, ico_size, 12))
        elif app.exe_path:
            pm = self.assets.get_icon(app.exe_path, 64)
            if not pm.isNull():
                p.drawPixmap(int(ico_rect.left()), int(ico_rect.top()), self.assets.get_rounded(f"app46:{app.id}", pm, ico_size, 12))
        else:
            p.setBrush(self._surface_col(theme, "card_bg", 35))
            p.setPen(QPen(self._surface_col(theme, "border", 70), 1.0))
            p.drawRoundedRect(ico_rect, 12, 12)

        info_left = ico_rect.right() + 12.0
        status_map = {
            "active": (tr(self.cfg, "status_active"), QColor("#34D399")),
            "running": (tr(self.cfg, "status_running"), QColor("#38BDF8")),
            "minimized": (tr(self.cfg, "status_minimized"), QColor("#FBBF24")),
            "closed": (tr(self.cfg, "status_closed"), QColor("#9CA3AF")),
        }
        st_lbl, st_col = status_map.get(app.status, ("", QColor("#9CA3AF")))
        if app_m:
            if app_m.is_playing:
                st_lbl, st_col = (tr(self.cfg, "status_playing"), QColor("#34D399"))
            else:
                st_lbl, st_col = (tr(self.cfg, "status_paused"), QColor("#FBBF24"))

        f_st = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        fm_st = QFontMetricsF(f_st)
        st_w = fm_st.horizontalAdvance(st_lbl) + 22.0
        st_rect = QRectF(rect.right() - st_w, rect.top() + 2, st_w, 20.0)
        bg_st = QColor(st_col)
        bg_st.setAlpha(40)
        p.setBrush(bg_st)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawRoundedRect(st_rect, 10, 10)
        p.setBrush(st_col)
        p.drawEllipse(QPointF(st_rect.left() + 9, st_rect.center().y()), 3.2, 3.2)
        p.setFont(f_st)
        p.setPen(st_col)
        p.drawText(
            QRectF(st_rect.left() + 15, st_rect.top(), st_w - 18, 20.0),
            Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft,
            st_lbl,
        )

        f_title = QFont("Segoe UI", 11, QFont.Weight.Bold)
        p.setFont(f_title)
        p.setPen(text_col)
        title_w = st_rect.left() - info_left - 8.0
        main_title = app_m.title if (app_m and app_m.title) else (app.name or tr(self.cfg, "no_apps_title"))
        self._draw_marquee_text(p, QRectF(info_left, rect.top(), title_w, 22), main_title, f_title, text_col, Qt.AlignmentFlag.AlignVCenter)

        f_sub = QFont("Segoe UI", 9)
        sub_txt = f"{app.name} — {app_m.artist}" if (app_m and app_m.artist) else (app.title or tr(self.cfg, "no_apps_sub"))
        if app.pid > 0 and not app_m:
            sub_txt = f"{sub_txt}  •  CPU {app.cpu_percent:.1f}% · {int(app.ram_mb)} MB"
        sub_rect = QRectF(info_left, rect.top() + 22, rect.width() - ico_size - 14, 20)
        self._draw_marquee_text(p, sub_rect, sub_txt, f_sub, muted_col, Qt.AlignmentFlag.AlignVCenter)

        y_cur = ico_rect.bottom() + 8.0

        # Embedded Per-App Media Player Bar when this app has video/music session!
        if app_m is not None:
            dur = max(0.0, app_m.duration_sec)
            if app_m.is_playing and app_m.last_update_ts > 0:
                pos_s = clamp(app_m.position_sec + (time.monotonic() - app_m.last_update_ts), 0.0, dur if dur > 0 else 99999.0)
            else:
                pos_s = app_m.position_sec
            ratio = clamp(pos_s / dur, 0.0, 1.0) if dur > 0 else 0.0

            # Inline controls + Seek bar on one clean glass strip
            ctrl_strip = QRectF(rect.left(), y_cur, rect.width(), 34.0)
            p.setBrush(self._surface_col(theme, "card_bg", 26))
            p.setPen(QPen(self._surface_col(theme, "border", 55), 1.0))
            p.drawRoundedRect(ctrl_strip, 12, 12)

            prev_r = QRectF(ctrl_strip.left() + 6, y_cur + 3, 28, 28)
            play_r = QRectF(ctrl_strip.left() + 36, y_cur + 2, 30, 30)
            next_r = QRectF(ctrl_strip.left() + 68, y_cur + 3, 28, 28)

            for r_box, kind in ((prev_r, "app_media_prev"), (next_r, "app_media_next")):
                if self._hover_zone_kind == kind:
                    p.setBrush(self._surface_col(theme, "pill_hover", 55))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawEllipse(r_box)
                self._zones.append(_HitZone(r_box, kind, app_m.app_id))

            self._draw_skip_icon(p, prev_r.center(), text_col, direction=-1)
            self._draw_skip_icon(p, next_r.center(), text_col, direction=1)

            p.setBrush(accent)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(play_r)
            self._draw_play_pause_icon(p, play_r.center(), self._contrast_fg(accent), playing=app_m.is_playing)
            self._zones.append(_HitZone(play_r, "app_media_play", app_m.app_id))

            # Time + seek bar inside strip
            p.setFont(QFont("Segoe UI", 8))
            p.setPen(muted_col)
            p.drawText(QRectF(next_r.right() + 6, y_cur, 34, 34), Qt.AlignmentFlag.AlignCenter, self._fmt_mmss(pos_s))
            seek_r = QRectF(next_r.right() + 44, y_cur + 14, ctrl_strip.right() - next_r.right() - 88, 6)
            self._paint_slider(p, seek_r, ratio, theme, accent)
            if app_m.can_seek:
                self._zones.append(_HitZone(seek_r.adjusted(0, -8, 0, 8), "app_media_seek", app_m))
            p.setPen(muted_col)
            p.drawText(QRectF(ctrl_strip.right() - 40, y_cur, 34, 34), Qt.AlignmentFlag.AlignCenter, self._fmt_mmss(dur))
            y_cur += 40.0

            # Volume Slider for this app (or Master fallback)
            target_exe, vol_val, muted_val, is_app_vol = self._resolve_audio_for_media(app_m)
            if not target_exe and app.volume is not None:
                target_exe, vol_val, muted_val, is_app_vol = app.id, app.volume, app.muted, True

            mute_r = QRectF(rect.left(), y_cur, 24, 22)
            self._draw_speaker_icon(p, mute_r.center(), muted_col if muted_val else accent, muted=muted_val)
            self._zones.append(_HitZone(mute_r, "app_player_mute", (target_exe, is_app_vol)))

            sl_r = QRectF(mute_r.right() + 8, y_cur + 7, rect.width() - 78, 7)
            self._paint_slider(p, sl_r, 0.0 if muted_val else vol_val, theme, accent)
            self._zones.append(_HitZone(sl_r.adjusted(0, -6, 0, 6), "app_player_vol", (target_exe, vol_val, muted_val, is_app_vol)))

            p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
            p.setPen(muted_col)
            p.drawText(QRectF(rect.right() - 42, y_cur, 42, 22), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{int(round(vol_val * 100))}%")
            y_cur += 26.0
        else:
            # Standard Per-app Audio Slider (or Master fallback)
            has_app_vol = app.volume is not None
            vol_val = app.volume if has_app_vol else self._master_vol
            muted_val = app.muted if has_app_vol else self._master_muted
            mute_kind = "app_mute" if has_app_vol else "master_mute"
            sl_kind = "app_vol" if has_app_vol else "master_vol"

            mute_r = QRectF(rect.left(), y_cur, 24, 22)
            self._draw_speaker_icon(p, mute_r.center(), muted_col if muted_val else accent, muted=muted_val)
            self._zones.append(_HitZone(mute_r, mute_kind, None))

            slider_rect = QRectF(mute_r.right() + 8, y_cur + 7, rect.width() - 78, 7)
            self._paint_slider(p, slider_rect, 0.0 if muted_val else vol_val, theme, accent)
            self._zones.append(_HitZone(slider_rect.adjusted(0, -6, 0, 6), sl_kind, None))

            p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
            p.setPen(muted_col)
            p.drawText(QRectF(rect.right() - 42, y_cur, 42, 22), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignRight, f"{int(round(vol_val * 100))}%")
            y_cur += 27.0

        # Quick Action Buttons Row
        btn_h = 26.0
        primary_lbl = tr(self.cfg, "btn_focus") if app.hwnd else tr(self.cfg, "btn_launch")
        bx = rect.left()
        bx = self._paint_action_btn(p, QRectF(bx, y_cur, 108, btn_h), primary_lbl, "app_focus", theme, accent, primary=True)
        if app.hwnd:
            bx = self._paint_action_btn(p, QRectF(bx + 8, y_cur, 96, btn_h), tr(self.cfg, "btn_minimize"), "app_minimize", theme, accent)
        pin_lbl = tr(self.cfg, "btn_pinned") if app.pinned else tr(self.cfg, "btn_pin")
        self._paint_action_btn(p, QRectF(bx + 8, y_cur, 98, btn_h), pin_lbl, "app_pin", theme, accent)

        # Bottom Pinned App Switcher Strip
        strip_y = rect.bottom() - 30.0
        apps = self.cfg.get("tracked_apps", [])
        sx = rect.left()
        for entry in apps[:9]:
            eid = entry["id"]
            chip = QRectF(sx, strip_y, 30, 30)
            is_sel = eid.lower() == app.id.lower()
            is_hov = self._hover_zone_kind == "switch_app" and self._hover_zone_payload == eid
            if is_sel or is_hov:
                cbg = QColor(accent if is_sel else self._surface_col(theme, "pill_hover", 55))
                if is_sel:
                    cbg.setAlpha(60)
                p.setBrush(cbg)
                p.setPen(QPen(accent, 1.3) if is_sel else Qt.PenStyle.NoPen)
                p.drawRoundedRect(chip, 9, 9)
            else:
                p.setBrush(self._surface_col(theme, "card_bg", 26))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawRoundedRect(chip, 9, 9)

            pm = self.assets.get_icon(entry.get("exe", ""), 48)
            if not pm.isNull():
                p.drawPixmap(int(chip.left() + 4), int(chip.top() + 4), self.assets.get_rounded(f"chip:{eid}", pm, 22, 5))
            else:
                p.setFont(QFont("Segoe UI", 9, QFont.Weight.Bold))
                p.setPen(text_col)
                p.drawText(chip, Qt.AlignmentFlag.AlignCenter, (entry.get("name", "A")[:1]).upper())

            # Tiny green media dot if this app currently has an active playing session
            if match_app_to_media(eid, entry.get("name", ""), [s for s in self._media_sessions if s.is_playing]):
                p.setBrush(QColor("#34D399"))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(QPointF(chip.right() - 4, chip.top() + 4), 2.8, 2.8)

            self._zones.append(_HitZone(chip, "switch_app", eid))
            sx += 36.0

        plus_chip = QRectF(sx, strip_y, 30, 30)
        if plus_chip.right() <= rect.right():
            p.setBrush(self._surface_col(theme, "pill_hover" if self._hover_zone_kind == "open_picker" else "card_bg", 40))
            p.setPen(QPen(self._surface_col(theme, "border", 60), 1.0))
            p.drawRoundedRect(plus_chip, 9, 9)
            p.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            p.setPen(muted_col)
            p.drawText(plus_chip, Qt.AlignmentFlag.AlignCenter, "+")
            self._zones.append(_HitZone(plus_chip, "open_picker", None))

    def _paint_tab_media(
        self, p: QPainter, rect: QRectF, theme: dict[str, Any], accent: QColor
    ) -> None:
        text_col = QColor(theme["text"])
        muted_col = QColor(theme["text_muted"])

        if not self._media_sessions:
            p.setFont(QFont("Segoe UI", 12, QFont.Weight.Bold))
            p.setPen(text_col)
            p.drawText(QRectF(rect.left(), rect.top() + 26, rect.width(), 28), Qt.AlignmentFlag.AlignCenter, tr(self.cfg, "no_media_title"))
            p.setFont(QFont("Segoe UI", 9))
            p.setPen(muted_col)
            p.drawText(QRectF(rect.left(), rect.top() + 56, rect.width(), 24), Qt.AlignmentFlag.AlignCenter, tr(self.cfg, "no_media_sub"))
            return

        m = self._selected_media()

        # Top Media Session Switcher Pills (switch between Yandex Music, Chrome video, Telegram, etc.!)
        y_off = rect.top()
        f_chip = QFont("Segoe UI", 8, QFont.Weight.DemiBold)
        fm_chip = QFontMetricsF(f_chip)
        cx = rect.left()
        for sess in self._media_sessions[:5]:
            lbl = sess.app_name
            cw = fm_chip.horizontalAdvance(lbl) + 24.0
            if cx + cw > rect.right():
                break
            c_rect = QRectF(cx, y_off, cw, 22.0)
            is_sel = sess.app_id == m.app_id
            is_hov = self._hover_zone_kind == "select_media_session" and self._hover_zone_payload == sess.app_id
            if is_sel:
                bg = QColor(accent)
                bg.setAlpha(68)
                p.setBrush(bg)
                p.setPen(QPen(accent, 1.0))
            elif is_hov:
                p.setBrush(self._surface_col(theme, "pill_hover", 55))
                p.setPen(Qt.PenStyle.NoPen)
            else:
                p.setBrush(self._surface_col(theme, "card_bg", 28))
                p.setPen(QPen(self._surface_col(theme, "border", 50), 0.9))
            p.drawRoundedRect(c_rect, 11.0, 11.0)

            dot_col = QColor("#34D399") if sess.is_playing else QColor("#9CA3AF")
            p.setBrush(dot_col)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(QPointF(c_rect.left() + 9, c_rect.center().y()), 2.8, 2.8)

            p.setFont(f_chip)
            p.setPen(text_col if is_sel else muted_col)
            p.drawText(QRectF(c_rect.left() + 15, c_rect.top(), cw - 18, 22.0), Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft, lbl)
            self._zones.append(_HitZone(c_rect, "select_media_session", sess.app_id))
            cx += cw + 6.0

        y_off += 30.0

        # Album Art (clickable to focus player window) with soft ambient halo
        art_size = 64
        art_rect = QRectF(rect.left(), y_off, art_size, art_size)
        art_pm, _, _ = self._get_media_artwork(m)
        if not art_pm.isNull():
            halo = QRadialGradient(art_rect.center(), art_size * 0.95)
            hcol = QColor(accent)
            hcol.setAlpha(90)
            halo.setColorAt(0.0, hcol)
            halo.setColorAt(1.0, QColor(0, 0, 0, 0))
            p.fillRect(art_rect.adjusted(-16, -16, 16, 16), halo)
            p.drawPixmap(int(art_rect.left()), int(art_rect.top()), self.assets.get_rounded(f"art64:{m.track_key}", art_pm, art_size, 13))
        else:
            p.setBrush(accent)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawRoundedRect(art_rect, 13, 13)
        self._zones.append(_HitZone(art_rect, "media_focus", m))

        info_x = art_rect.right() + 13.0
        info_w = rect.width() - art_size - 56.0
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        p.setPen(accent)
        state_lbl = tr(self.cfg, "status_playing") if m.is_playing else tr(self.cfg, "status_paused")
        p.drawText(QRectF(info_x, y_off, info_w, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, f"{m.app_name} · {state_lbl}")

        self._paint_visualizer(p, QRectF(rect.right() - 34, y_off + 1, 32, 16), accent)

        f_t = QFont("Segoe UI", 12, QFont.Weight.Bold)
        self._draw_marquee_text(p, QRectF(info_x, y_off + 17, info_w + 34, 24), m.title, f_t, text_col, Qt.AlignmentFlag.AlignVCenter)

        f_a = QFont("Segoe UI", 9)
        p.setFont(f_a)
        p.setPen(muted_col)
        sub = m.artist if not m.album else f"{m.artist} · {m.album}"
        p.drawText(
            QRectF(info_x, y_off + 42, info_w + 34, 18),
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            QFontMetricsF(f_a).elidedText(sub, Qt.TextElideMode.ElideRight, info_w + 34),
        )

        # Seek Timeline
        tl_y = art_rect.bottom() + 12.0
        dur = max(0.0, m.duration_sec)
        if m.is_playing and m.last_update_ts > 0:
            pos_s = clamp(m.position_sec + (time.monotonic() - m.last_update_ts), 0.0, dur if dur > 0 else 99999.0)
        else:
            pos_s = m.position_sec
        ratio = clamp(pos_s / dur, 0.0, 1.0) if dur > 0 else 0.0

        p.setFont(QFont("Segoe UI", 8))
        p.setPen(muted_col)
        p.drawText(QRectF(rect.left(), tl_y - 4, 38, 16), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, self._fmt_mmss(pos_s))
        p.drawText(QRectF(rect.right() - 38, tl_y - 4, 38, 16), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, self._fmt_mmss(dur))

        seek_rect = QRectF(rect.left() + 44, tl_y + 1, rect.width() - 88, 6)
        self._paint_slider(p, seek_rect, ratio, theme, accent)
        if m.can_seek:
            self._zones.append(_HitZone(seek_rect.adjusted(0, -6, 0, 6), "media_seek", m))

        # Controls + Per-App Volume Slider
        ctrl_y = rect.bottom() - 36.0
        prev_r = QRectF(rect.left() + 4, ctrl_y + 2, 32, 32)
        play_r = QRectF(rect.left() + 40, ctrl_y, 36, 36)
        next_r = QRectF(rect.left() + 80, ctrl_y + 2, 32, 32)

        for r_box, kind in ((prev_r, "media_prev"), (next_r, "media_next")):
            if self._hover_zone_kind == kind:
                p.setBrush(self._surface_col(theme, "pill_hover", 55))
                p.setPen(Qt.PenStyle.NoPen)
                p.drawEllipse(r_box)
            self._zones.append(_HitZone(r_box, kind, m.app_id))

        self._draw_skip_icon(p, prev_r.center(), text_col, direction=-1)
        self._draw_skip_icon(p, next_r.center(), text_col, direction=1)

        p.setBrush(accent)
        p.setPen(Qt.PenStyle.NoPen)
        p.drawEllipse(play_r)
        self._draw_play_pause_icon(p, play_r.center(), self._contrast_fg(accent), playing=m.is_playing)
        self._zones.append(_HitZone(play_r, "media_play", m.app_id))

        # Per-app volume slider on right half of transport row
        target_exe, vol_val, muted_val, is_app_vol = self._resolve_audio_for_media(m)
        vol_mute_r = QRectF(next_r.right() + 18, ctrl_y + 6, 24, 24)
        self._draw_speaker_icon(p, vol_mute_r.center(), muted_col if muted_val else accent, muted=muted_val)
        self._zones.append(_HitZone(vol_mute_r, "media_vol_mute", (target_exe, is_app_vol)))

        vol_bar_r = QRectF(vol_mute_r.right() + 6, ctrl_y + 15, rect.right() - vol_mute_r.right() - 48, 7)
        self._paint_slider(p, vol_bar_r, 0.0 if muted_val else vol_val, theme, accent)
        self._zones.append(_HitZone(vol_bar_r.adjusted(0, -7, 0, 7), "media_vol", (target_exe, vol_val, muted_val, is_app_vol)))

        p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        p.setPen(muted_col)
        p.drawText(QRectF(rect.right() - 38, ctrl_y + 6, 38, 24), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{int(round(vol_val * 100))}%")

    def _paint_tab_mixer(
        self, p: QPainter, rect: QRectF, theme: dict[str, Any], accent: QColor
    ) -> None:
        text_col = QColor(theme["text"])
        muted_col = QColor(theme["text_muted"])
        y = rect.top()

        if not self._mixer_sessions:
            p.setFont(QFont("Segoe UI", 10))
            p.setPen(muted_col)
            p.drawText(QRectF(rect.left(), y + 10, rect.width(), 28), Qt.AlignmentFlag.AlignCenter, tr(self.cfg, "mixer_empty"))
        else:
            f = QFont("Segoe UI", 9, QFont.Weight.DemiBold)
            fm = QFontMetricsF(f)
            for sess in self._mixer_sessions[:4]:
                row_r = QRectF(rect.left(), y, rect.width(), 30)
                pm = self.assets.get_icon(sess.exe_path, 32) if sess.exe_path else QPixmap()
                if not pm.isNull():
                    p.drawPixmap(int(row_r.left()), int(y + 4), self.assets.get_rounded(f"mx:{sess.exe_name}", pm, 20, 5))
                if sess.is_active:
                    p.setBrush(QColor("#34D399"))
                    p.setPen(Qt.PenStyle.NoPen)
                    p.drawEllipse(QPointF(row_r.left() + 26, y + 14), 3.0, 3.0)

                p.setFont(f)
                p.setPen(text_col)
                p.drawText(
                    QRectF(row_r.left() + 34, y, 108, 28),
                    Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
                    fm.elidedText(sess.name, Qt.TextElideMode.ElideRight, 106),
                )

                mute_r = QRectF(row_r.left() + 146, y + 3, 22, 22)
                self._draw_speaker_icon(p, mute_r.center(), muted_col if sess.muted else accent, muted=sess.muted)
                self._zones.append(_HitZone(mute_r, "mixer_mute", sess.exe_name))

                sl_r = QRectF(row_r.left() + 174, y + 11, rect.width() - 220, 6)
                self._paint_slider(p, sl_r, 0.0 if sess.muted else sess.volume, theme, accent)
                self._zones.append(_HitZone(sl_r.adjusted(0, -6, 0, 6), "mixer_vol", (sess.exe_name, sess.volume)))

                p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
                p.setPen(muted_col)
                p.drawText(QRectF(rect.right() - 40, y, 40, 28), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{int(round(sess.volume * 100))}%")
                y += 34.0

        my = rect.bottom() - 26.0
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        p.setPen(muted_col)
        p.drawText(QRectF(rect.left(), my, 120, 24), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, tr(self.cfg, "master_vol"))

        m_mute_r = QRectF(rect.left() + 146, my + 1, 22, 22)
        self._draw_speaker_icon(p, m_mute_r.center(), muted_col if self._master_muted else text_col, muted=self._master_muted)
        self._zones.append(_HitZone(m_mute_r, "master_mute", None))

        m_sl = QRectF(rect.left() + 174, my + 9, rect.width() - 220, 6)
        self._paint_slider(p, m_sl, 0.0 if self._master_muted else self._master_vol, theme, accent)
        self._zones.append(_HitZone(m_sl.adjusted(0, -6, 0, 6), "master_vol", None))

        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.setPen(text_col)
        p.drawText(QRectF(rect.right() - 40, my, 40, 24), Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, f"{int(round(self._master_vol * 100))}%")

    def _paint_tab_timer(
        self, p: QPainter, rect: QRectF, theme: dict[str, Any], accent: QColor
    ) -> None:
        text_col = QColor(theme["text"])
        muted_col = QColor(theme["text_muted"])

        left_w = rect.width() * 0.53
        left_r = QRectF(rect.left(), rect.top(), left_w - 8, rect.height())
        right_r = QRectF(rect.left() + left_w + 8, rect.top(), rect.width() - left_w - 8, rect.height())

        t = self.tracker.timer
        p.setFont(QFont("Segoe UI", 24, QFont.Weight.Bold))
        p.setPen(text_col)
        p.drawText(QRectF(left_r.left(), left_r.top(), left_r.width(), 40), Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter, t.formatted())

        self._paint_slider(p, QRectF(left_r.left(), left_r.top() + 44, left_r.width(), 6), t.progress(), theme, accent)

        py = left_r.top() + 58
        px = left_r.left()
        for mins, lbl in ((5, "5m"), (15, "15m"), (25, "25m")):
            pr = QRectF(px, py, 44, 24)
            hov = self._hover_zone_kind == "timer_preset" and self._hover_zone_payload == mins
            p.setBrush(self._surface_col(theme, "pill_hover" if hov else "card_bg", 48 if hov else 28))
            p.setPen(QPen(self._surface_col(theme, "border", 60), 1.0))
            p.drawRoundedRect(pr, 8, 8)
            p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
            p.setPen(text_col)
            p.drawText(pr, Qt.AlignmentFlag.AlignCenter, lbl)
            self._zones.append(_HitZone(pr, "timer_preset", mins))
            px += 49

        sw_r = QRectF(px, py, left_r.right() - px, 24)
        hov_sw = self._hover_zone_kind == "timer_stopwatch"
        p.setBrush(self._surface_col(theme, "pill_hover" if hov_sw else "card_bg", 48 if hov_sw else 28))
        p.setPen(QPen(self._surface_col(theme, "border", 60), 1.0))
        p.drawRoundedRect(sw_r, 8, 8)
        self._draw_stopwatch_icon(p, sw_r.center(), text_col)
        self._zones.append(_HitZone(sw_r, "timer_stopwatch", None))

        by = left_r.bottom() - 30
        b_lbl = tr(self.cfg, "timer_pause") if t.running else tr(self.cfg, "timer_start")
        bx = self._paint_action_btn(p, QRectF(left_r.left(), by, 102, 28), b_lbl, "timer_toggle", theme, accent, primary=True)
        self._paint_action_btn(p, QRectF(bx + 8, by, 84, 28), tr(self.cfg, "timer_reset"), "timer_reset", theme, accent)

        card_r = right_r.adjusted(0, 2, 0, -2)
        p.setBrush(self._surface_col(theme, "card_bg", 28))
        p.setPen(QPen(self._surface_col(theme, "border", 60), 1.0))
        p.drawRoundedRect(card_r, 14, 14)

        ss = self._sys_stats
        in_r = card_r.adjusted(12, 10, -12, -10)
        p.setFont(QFont("Segoe UI", 8, QFont.Weight.Bold))
        p.setPen(accent)
        p.drawText(QRectF(in_r.left(), in_r.top(), in_r.width(), 16), Qt.AlignmentFlag.AlignLeft, "PC MONITOR")

        p.setFont(QFont("Segoe UI", 8, QFont.Weight.DemiBold))
        p.setPen(text_col)
        p.drawText(QRectF(in_r.left(), in_r.top() + 22, in_r.width(), 16), Qt.AlignmentFlag.AlignLeft, f"CPU  {ss.cpu_percent:.0f}%")
        self._paint_slider(p, QRectF(in_r.left(), in_r.top() + 40, in_r.width(), 5), ss.cpu_percent / 100.0, theme, accent)

        p.setPen(text_col)
        p.drawText(QRectF(in_r.left(), in_r.top() + 54, in_r.width(), 16), Qt.AlignmentFlag.AlignLeft, f"RAM  {ss.ram_used_gb:.1f}/{ss.ram_total_gb:.0f} GB ({ss.ram_percent:.0f}%)")
        self._paint_slider(p, QRectF(in_r.left(), in_r.top() + 72, in_r.width(), 5), ss.ram_percent / 100.0, theme, accent)

        p.setPen(muted_col)
        dn = f"{ss.net_down_kbps/1024:.1f} MB/s" if ss.net_down_kbps >= 1024 else f"{ss.net_down_kbps:.0f} KB/s"
        up = f"{ss.net_up_kbps/1024:.1f} MB/s" if ss.net_up_kbps >= 1024 else f"{ss.net_up_kbps:.0f} KB/s"
        p.drawText(QRectF(in_r.left(), in_r.bottom() - 20, in_r.width(), 18), Qt.AlignmentFlag.AlignLeft, f"↓ {dn}   ↑ {up}")

    # ------------------------------------------------------------------
    # Helpers & Vector Primitives
    # ------------------------------------------------------------------

    @staticmethod
    def _surface_col(theme: dict[str, Any], key: str, liquid_alpha: int) -> QColor:
        c = QColor(theme[key])
        if theme.get("liquid_glass"):
            c.setAlpha(liquid_alpha)
        return c

    @staticmethod
    def _contrast_fg(bg: QColor) -> QColor:
        luma = 0.299 * bg.red() + 0.587 * bg.green() + 0.114 * bg.blue()
        return QColor("#101218") if luma > 182 else QColor("#FFFFFF")

    def _paint_action_btn(
        self,
        p: QPainter,
        rect: QRectF,
        label: str,
        kind: str,
        theme: dict[str, Any],
        accent: QColor,
        primary: bool = False,
    ) -> float:
        hovered = self._hover_zone_kind == kind
        is_liquid = bool(theme.get("liquid_glass"))
        if primary:
            bg = QColor(accent)
            if hovered:
                bg = bg.lighter(112)
            if is_liquid:
                bg.setAlpha(210)
            p.setBrush(bg)
            p.setPen(QPen(QColor(255, 255, 255, 110), 1.0) if is_liquid else Qt.PenStyle.NoPen)
            fg = self._contrast_fg(bg)
        else:
            p.setBrush(self._surface_col(theme, "pill_hover" if hovered else "card_bg", 50 if hovered else 28))
            p.setPen(QPen(self._surface_col(theme, "border", 70), 1.0))
            fg = QColor(theme["text"])
        p.drawRoundedRect(rect, 11.0, 11.0)
        p.setFont(QFont("Segoe UI", 9, QFont.Weight.DemiBold))
        p.setPen(fg)
        p.drawText(rect, Qt.AlignmentFlag.AlignCenter, label)
        self._zones.append(_HitZone(rect, kind, None))
        return rect.right()

    def _paint_slider(
        self, p: QPainter, rect: QRectF, ratio: float, theme: dict[str, Any], accent: QColor
    ) -> None:
        ratio = clamp(ratio, 0.0, 1.0)
        r = rect.height() * 0.5
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(self._surface_col(theme, "pill_hover", 48))
        p.drawRoundedRect(rect, r, r)
        if ratio > 0.005:
            fill_w = max(rect.height(), rect.width() * ratio)
            p.setBrush(accent)
            p.drawRoundedRect(QRectF(rect.left(), rect.top(), fill_w, rect.height()), r, r)

    def _paint_visualizer(self, p: QPainter, rect: QRectF, accent: QColor) -> None:
        style = self.cfg.get("visualizer_style", "bars")
        if style == "off":
            return
        if style == "dot":
            val = sum(self._bars) / 5.0
            rad = 2.5 + val * 3.5
            p.setBrush(accent)
            p.setPen(Qt.PenStyle.NoPen)
            p.drawEllipse(rect.center(), rad, rad)
            return
        bar_w = 3.2
        gap = (rect.width() - bar_w * 5) / 4.0
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(accent)
        cy = rect.center().y()
        for i in range(5):
            bh = max(3.2, rect.height() * self._bars[i])
            bx = rect.left() + i * (bar_w + gap)
            by = cy - bh * 0.5 if style == "bars" else (rect.bottom() - bh)
            p.drawRoundedRect(QRectF(bx, by, bar_w, bh), 1.6, 1.6)

    def _draw_marquee_text(
        self,
        p: QPainter,
        rect: QRectF,
        text: str,
        font: QFont,
        color: QColor,
        align: Qt.AlignmentFlag,
    ) -> None:
        fm = QFontMetricsF(font)
        tw = fm.horizontalAdvance(text)
        p.setFont(font)
        p.setPen(color)
        if tw <= rect.width():
            p.drawText(rect, align | Qt.AlignmentFlag.AlignLeft, text)
            return

        self._marquee_needed = True
        if text != self._marquee_key:
            self._marquee_key = text
            self._marquee_offset = 0.0

        gap = 38.0
        cycle = tw + gap
        offset = self._marquee_offset % cycle
        p.save()
        p.setClipRect(rect)
        p.drawText(QRectF(rect.left() - offset, rect.top(), tw + 10, rect.height()), align | Qt.AlignmentFlag.AlignLeft, text)
        p.drawText(QRectF(rect.left() - offset + cycle, rect.top(), tw + 10, rect.height()), align | Qt.AlignmentFlag.AlignLeft, text)
        p.restore()

    def _draw_speaker_icon(self, p: QPainter, c: QPointF, col: QColor, muted: bool) -> None:
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        poly = QPolygonF(
            [
                QPointF(c.x() - 6, c.y() - 2.5),
                QPointF(c.x() - 3, c.y() - 2.5),
                QPointF(c.x() + 1, c.y() - 5.5),
                QPointF(c.x() + 1, c.y() + 5.5),
                QPointF(c.x() - 3, c.y() + 2.5),
                QPointF(c.x() - 6, c.y() + 2.5),
            ]
        )
        p.drawPolygon(poly)
        p.setPen(QPen(col, 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        if muted:
            p.drawLine(QPointF(c.x() + 3, c.y() - 3), QPointF(c.x() + 7, c.y() + 3))
            p.drawLine(QPointF(c.x() + 7, c.y() - 3), QPointF(c.x() + 3, c.y() + 3))
        else:
            p.drawArc(QRectF(c.x(), c.y() - 3.5, 5, 7), -55 * 16, 110 * 16)
            p.drawArc(QRectF(c.x() + 1.5, c.y() - 5.5, 7, 11), -55 * 16, 110 * 16)
        p.restore()

    def _draw_play_pause_icon(self, p: QPainter, c: QPointF, col: QColor, playing: bool) -> None:
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        if playing:
            p.drawRoundedRect(QRectF(c.x() - 5, c.y() - 6, 3.4, 12), 1.4, 1.4)
            p.drawRoundedRect(QRectF(c.x() + 1.6, c.y() - 6, 3.4, 12), 1.4, 1.4)
        else:
            tri = QPolygonF([QPointF(c.x() - 4, c.y() - 6.5), QPointF(c.x() + 6.5, c.y()), QPointF(c.x() - 4, c.y() + 6.5)])
            p.drawPolygon(tri)
        p.restore()

    def _draw_skip_icon(self, p: QPainter, c: QPointF, col: QColor, direction: int) -> None:
        p.save()
        p.setPen(Qt.PenStyle.NoPen)
        p.setBrush(col)
        if direction > 0:
            tri = QPolygonF([QPointF(c.x() - 5, c.y() - 5), QPointF(c.x() + 2.5, c.y()), QPointF(c.x() - 5, c.y() + 5)])
            p.drawPolygon(tri)
            p.drawRoundedRect(QRectF(c.x() + 3.5, c.y() - 5, 2.2, 10), 1, 1)
        else:
            tri = QPolygonF([QPointF(c.x() + 5, c.y() - 5), QPointF(c.x() - 2.5, c.y()), QPointF(c.x() + 5, c.y() + 5)])
            p.drawPolygon(tri)
            p.drawRoundedRect(QRectF(c.x() - 5.7, c.y() - 5, 2.2, 10), 1, 1)
        p.restore()

    def _draw_gear_icon(self, p: QPainter, c: QPointF, col: QColor) -> None:
        p.save()
        p.setPen(QPen(col, 1.5))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(c, 3.2, 3.2)
        for i in range(6):
            ang = i * math.pi / 3.0
            p.drawLine(
                QPointF(c.x() + math.cos(ang) * 4.8, c.y() + math.sin(ang) * 4.8),
                QPointF(c.x() + math.cos(ang) * 6.8, c.y() + math.sin(ang) * 6.8),
            )
        p.restore()

    def _draw_stopwatch_icon(self, p: QPainter, c: QPointF, col: QColor) -> None:
        p.save()
        p.setPen(QPen(col, 1.4, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
        p.setBrush(Qt.BrushStyle.NoBrush)
        p.drawEllipse(QPointF(c.x(), c.y() + 1.0), 5.2, 5.2)
        p.drawLine(QPointF(c.x() - 2.0, c.y() - 5.5), QPointF(c.x() + 2.0, c.y() - 5.5))
        p.drawLine(QPointF(c.x(), c.y() + 1.0), QPointF(c.x(), c.y() - 2.2))
        p.drawLine(QPointF(c.x(), c.y() + 1.0), QPointF(c.x() + 2.4, c.y() + 1.0))
        p.restore()

    @staticmethod
    def _fmt_mmss(sec: float) -> str:
        s = max(0, int(sec))
        m, s = divmod(s, 60)
        return f"{m}:{s:02d}"

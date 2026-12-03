"""Multi-session Windows System Media Transport Controls (SMTC) async backend."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
from pathlib import Path
import re
import threading
import time
from typing import Any

from PySide6.QtCore import QObject, Signal
import winsdk.windows.media.control as wmc
import winsdk.windows.storage.streams as wss


@dataclass(slots=True)
class MediaState:
    active: bool = False
    app_id: str = ""
    app_name: str = ""
    title: str = ""
    artist: str = ""
    album: str = ""
    is_playing: bool = False
    can_play_pause: bool = False
    can_next: bool = False
    can_prev: bool = False
    can_seek: bool = False
    position_sec: float = 0.0
    duration_sec: float = 0.0
    last_update_ts: float = 0.0
    thumbnail_bytes: bytes = b""
    track_key: str = ""


_TRANSLIT = {
    "яндекс": "yandex",
    "музыка": "music",
    "телеграм": "telegram",
    "дискорд": "discord",
    "хром": "chrome",
    "браузер": "browser",
    "спотифай": "spotify",
    "вк": "vk",
    "кино": "kino",
    "плеер": "player",
}


def _tokens(text: str) -> set[str]:
    low = (text or "").lower()
    for ru, en in _TRANSLIT.items():
        low = low.replace(ru, f" {en} ")
    parts = re.split(r"[^a-z0-9]+", low)
    return {p for p in parts if len(p) >= 2 and p not in {"exe", "app", "desktop", "win32", "x64"}}


def match_app_to_media(
    exe_name: str, app_name: str, sessions: list[MediaState]
) -> MediaState | None:
    """Find the SMTC MediaState belonging to a given desktop app."""
    if not sessions:
        return None
    target_toks = _tokens(exe_name) | _tokens(app_name)
    if not target_toks:
        return None

    best_score = 0
    best_sess: MediaState | None = None
    for s in sessions:
        s_toks = _tokens(s.app_id) | _tokens(s.app_name)
        overlap = len(target_toks & s_toks)
        if overlap == 0:
            # Substring fallback (e.g. yandexmusic vs Yandex.Music)
            t_join = "".join(sorted(target_toks))
            s_join = "".join(sorted(s_toks))
            if any(t in s.app_id.lower() or t in s.app_name.lower() for t in target_toks if len(t) >= 4):
                overlap = 1
            elif t_join and t_join == s_join:
                overlap = 2
        if overlap > best_score:
            best_score = overlap
            best_sess = s
        elif overlap == best_score and overlap > 0 and best_sess is not None:
            if s.is_playing and not best_sess.is_playing:
                best_sess = s
    return best_sess


def match_media_to_exe(
    media_app_id: str, media_app_name: str, exe_candidates: list[str]
) -> str:
    """Find the closest matching Win32 exe_name for an SMTC media session."""
    if not exe_candidates:
        return ""
    m_toks = _tokens(media_app_id) | _tokens(media_app_name)
    if not m_toks:
        return ""
    best_score = 0
    best_exe = ""
    for exe in exe_candidates:
        e_toks = _tokens(exe)
        score = len(m_toks & e_toks)
        if score == 0:
            low_exe = exe.lower()
            for t in m_toks:
                if len(t) >= 4 and t in low_exe:
                    score = 1
                    break
        if score > best_score:
            best_score = score
            best_exe = exe
    return best_exe


def _friendly_aumid(aumid: str) -> str:
    if not aumid:
        return "Media"
    low = aumid.lower()
    mapping = {
        "spotify": "Spotify",
        "yandex": "Яндекс Музыка",
        "яндекс": "Яндекс Музыка",
        "chrome": "Chrome",
        "msedge": "Edge",
        "firefox": "Firefox",
        "opera": "Opera",
        "telegram": "Telegram",
        "discord": "Discord",
        "vlc": "VLC",
        "aimp": "AIMP",
        "zune": "Media Player",
        "potplayer": "PotPlayer",
        "mpc": "MPC-HC",
    }
    for k, v in mapping.items():
        if k in low:
            return v
    name = aumid.split("!")[0]
    name = Path(name).stem if "." in name else name
    return name[:20] or "Media"


def _td_seconds(td: Any) -> float:
    try:
        return max(0.0, float(td.total_seconds()))
    except Exception:
        return 0.0


class MediaBackend(QObject):
    """Event-driven multi-session SMTC watcher on a dedicated asyncio thread."""

    media_updated = Signal(object)  # Emits primary MediaState
    sessions_updated = Signal(object)  # Emits list[MediaState]

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self._loop: asyncio.AbstractEventLoop | None = None
        self._thread: threading.Thread | None = None
        self._stop_event = threading.Event()
        self._mgr: wmc.GlobalSystemMediaTransportControlsSessionManager | None = None
        self._watched: dict[str, tuple[Any, list[tuple[str, Any]]]] = {}
        self._thumb_cache: dict[str, bytes] = {}
        self._thumb_retries: dict[str, int] = {}
        self._refresh_scheduled = False
        self._current_state = MediaState()
        self._current_sessions: list[MediaState] = []

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="SMTCWorker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._loop and self._loop.is_running():
            self._loop.call_soon_threadsafe(self._loop.stop)
        if self._thread:
            self._thread.join(timeout=1.5)
            self._thread = None

    def _run_loop(self) -> None:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        self._loop = loop
        try:
            loop.create_task(self._init_smtc())
            loop.run_forever()
        except Exception:
            pass
        finally:
            try:
                self._detach_all_sessions()
            except Exception:
                pass
            loop.close()

    async def _init_smtc(self) -> None:
        try:
            self._mgr = await wmc.GlobalSystemMediaTransportControlsSessionManager.request_async()
            self._mgr.add_current_session_changed(self._on_mgr_changed)
            self._mgr.add_sessions_changed(self._on_mgr_changed)
            await self._refresh_state()
        except Exception:
            self.sessions_updated.emit([])
            self.media_updated.emit(MediaState())

    def _on_mgr_changed(self, *_args: Any) -> None:
        self._schedule_refresh()

    def _on_session_changed(self, *_args: Any) -> None:
        self._schedule_refresh()

    def _schedule_refresh(self) -> None:
        if self._loop and self._loop.is_running() and not self._refresh_scheduled:
            self._refresh_scheduled = True
            self._loop.call_soon_threadsafe(self._dispatch_refresh)

    def _dispatch_refresh(self) -> None:
        self._refresh_scheduled = False
        if self._loop and self._loop.is_running():
            self._loop.create_task(self._refresh_state())

    def _detach_all_sessions(self) -> None:
        for _sid, (sess, tokens) in list(self._watched.items()):
            self._detach_tokens(sess, tokens)
        self._watched.clear()

    @staticmethod
    def _detach_tokens(sess: Any, tokens: list[tuple[str, Any]]) -> None:
        for kind, tok in tokens:
            try:
                if kind == "media":
                    sess.remove_media_properties_changed(tok)
                elif kind == "playback":
                    sess.remove_playback_info_changed(tok)
                elif kind == "timeline":
                    sess.remove_timeline_properties_changed(tok)
            except Exception:
                pass

    def _sync_session_watchers(self, raw_sessions: list[Any]) -> None:
        active_ids: set[str] = set()
        for sess in raw_sessions:
            try:
                sid = sess.source_app_user_model_id or ""
            except Exception:
                continue
            active_ids.add(sid)
            if sid not in self._watched:
                tokens: list[tuple[str, Any]] = []
                try:
                    tokens.append(("media", sess.add_media_properties_changed(self._on_session_changed)))
                    tokens.append(("playback", sess.add_playback_info_changed(self._on_session_changed)))
                    tokens.append(("timeline", sess.add_timeline_properties_changed(self._on_session_changed)))
                except Exception:
                    pass
                self._watched[sid] = (sess, tokens)

        for old_id in list(self._watched.keys()):
            if old_id not in active_ids:
                sess, tokens = self._watched.pop(old_id)
                self._detach_tokens(sess, tokens)

    async def _read_thumbnail(self, props: Any) -> bytes:
        try:
            thumb_ref = props.thumbnail
            if not thumb_ref:
                return b""
            stream = await thumb_ref.open_read_async()
            size = int(stream.size)
            if size <= 0 or size > 6 * 1024 * 1024:
                try:
                    stream.close()
                except Exception:
                    pass
                return b""
            reader = wss.DataReader(stream.get_input_stream_at(0))
            loaded = await reader.load_async(size)
            if loaded <= 0:
                return b""
            buf = reader.read_buffer(loaded)
            data = bytes(buf)
            try:
                reader.close()
                stream.close()
            except Exception:
                pass
            return data
        except Exception:
            return b""

    async def _extract_session_state(self, session: Any) -> MediaState | None:
        try:
            aumid = session.source_app_user_model_id or ""
            pinfo = session.get_playback_info()
            status = pinfo.playback_status
            if status == wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.CLOSED:
                return None

            props = await session.try_get_media_properties_async()
            title = (props.title or "").strip() if props else ""
            artist = (props.artist or "").strip() if props else ""
            album = (props.album_title or "").strip() if props else ""

            if not title and not artist:
                return None

            tkey = f"{aumid}|{title}|{artist}|{album}"
            if tkey in self._thumb_cache:
                thumb_bytes = self._thumb_cache[tkey]
            else:
                thumb_bytes = await self._read_thumbnail(props)
                if thumb_bytes:
                    if len(self._thumb_cache) > 24:
                        self._thumb_cache.clear()
                    self._thumb_cache[tkey] = thumb_bytes
                    self._thumb_retries.pop(tkey, None)
                else:
                    # Electron players (e.g. Yandex Music) often attach artwork ~200-600ms after title change
                    tries = self._thumb_retries.get(tkey, 0)
                    if tries < 3 and self._loop and self._loop.is_running():
                        self._thumb_retries[tkey] = tries + 1
                        self._loop.call_later(0.45, self._schedule_refresh)

            tl = session.get_timeline_properties()
            start_s = _td_seconds(tl.start_time) if tl else 0.0
            end_s = _td_seconds(tl.end_time) if tl else 0.0
            pos_s = _td_seconds(tl.position) if tl else 0.0
            duration = max(0.0, end_s - start_s)
            position = max(0.0, min(duration, pos_s - start_s)) if duration > 0 else 0.0

            ctrls = pinfo.controls
            is_playing = status == wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING

            return MediaState(
                active=True,
                app_id=aumid,
                app_name=_friendly_aumid(aumid),
                title=title,
                artist=artist,
                album=album,
                is_playing=is_playing,
                can_play_pause=bool(
                    ctrls.is_play_pause_toggle_enabled
                    or ctrls.is_play_enabled
                    or ctrls.is_pause_enabled
                ),
                can_next=bool(ctrls.is_next_enabled),
                can_prev=bool(ctrls.is_previous_enabled),
                can_seek=bool(ctrls.is_playback_position_enabled) and duration > 0,
                position_sec=position,
                duration_sec=duration,
                last_update_ts=time.monotonic(),
                thumbnail_bytes=thumb_bytes,
                track_key=tkey,
            )
        except Exception:
            return None

    async def _refresh_state(self) -> None:
        if not self._mgr:
            return
        try:
            win_sessions = self._mgr.get_sessions()
            raw_list = [win_sessions.get_at(i) for i in range(win_sessions.size)]
        except Exception:
            raw_list = []

        if not raw_list:
            self._detach_all_sessions()
            self._current_sessions = []
            self._current_state = MediaState()
            self.sessions_updated.emit([])
            self.media_updated.emit(self._current_state)
            return

        self._sync_session_watchers(raw_list)

        states: list[MediaState] = []
        seen_ids: set[str] = set()
        for sess in raw_list:
            st = await self._extract_session_state(sess)
            if st and st.app_id not in seen_ids:
                seen_ids.add(st.app_id)
                states.append(st)

        # Put playing sessions first, keeping stable order otherwise
        states.sort(key=lambda s: (not s.is_playing,))
        self._current_sessions = states
        self._current_state = states[0] if states else MediaState()
        self.sessions_updated.emit(states)
        self.media_updated.emit(self._current_state)

    def _find_session_by_app_id(self, target_app_id: str | None) -> Any | None:
        if not self._mgr:
            return None
        try:
            sessions = self._mgr.get_sessions()
            raw = [sessions.get_at(i) for i in range(sessions.size)]
        except Exception:
            return None

        if target_app_id:
            for s in raw:
                try:
                    if (s.source_app_user_model_id or "") == target_app_id:
                        return s
                except Exception:
                    pass

        # Fallback: first playing or current session
        for s in raw:
            try:
                if (
                    s.get_playback_info().playback_status
                    == wmc.GlobalSystemMediaTransportControlsSessionPlaybackStatus.PLAYING
                ):
                    return s
            except Exception:
                pass
        try:
            cur = self._mgr.get_current_session()
            return cur if cur is not None else (raw[0] if raw else None)
        except Exception:
            return raw[0] if raw else None

    def _run_cmd(self, coro_factory) -> None:
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(coro_factory(), self._loop)

    def play_pause(self, target_app_id: str | None = None) -> None:
        async def _op() -> None:
            s = self._find_session_by_app_id(target_app_id)
            if s:
                try:
                    await s.try_toggle_play_pause_async()
                except Exception:
                    pass

        self._run_cmd(_op)

    def next_track(self, target_app_id: str | None = None) -> None:
        async def _op() -> None:
            s = self._find_session_by_app_id(target_app_id)
            if s:
                try:
                    await s.try_skip_next_async()
                except Exception:
                    pass

        self._run_cmd(_op)

    def prev_track(self, target_app_id: str | None = None) -> None:
        async def _op() -> None:
            s = self._find_session_by_app_id(target_app_id)
            if s:
                try:
                    await s.try_skip_previous_async()
                except Exception:
                    pass

        self._run_cmd(_op)

    def seek(self, seconds: float, target_app_id: str | None = None) -> None:
        async def _op() -> None:
            s = self._find_session_by_app_id(target_app_id)
            if s:
                try:
                    ticks = max(0, int(seconds * 10_000_000))
                    await s.try_change_playback_position_async(ticks)
                    await self._refresh_state()
                except Exception:
                    pass

        self._run_cmd(_op)

"""Automated verification tests for AuraIsland subsystems and rendering."""

from __future__ import annotations

import copy
import os
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import QApplication

from app_tracker import AppTracker, TimerState
from audio_backend import AudioBackend
from config import DEFAULT_CONFIG, SPRING_PRESETS, THEMES, tr
from island_widget import IslandWidget
from media_backend import MediaState, match_app_to_media, match_media_to_exe
from settings_window import SettingsWindow
from spring import SpringValue
from win_utils import AppAssetCache, enumerate_desktop_apps


class TestAuraIsland(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def test_spring_convergence(self) -> None:
        for name, preset in SPRING_PRESETS.items():
            sp = SpringValue(0.0, preset["stiffness"], preset["damping"])
            sp.set_target(100.0)
            steps = 0
            while sp.step(1 / 60.0) and steps < 300:
                steps += 1
            self.assertFalse(sp.is_settled() is False, f"Spring {name} failed to settle")
            self.assertAlmostEqual(sp.value, 100.0, delta=0.1)

    def test_localization_completeness(self) -> None:
        cfg_ru = {"language": "ru"}
        cfg_en = {"language": "en"}
        self.assertEqual(tr(cfg_ru, "tab_app"), "Приложение")
        self.assertEqual(tr(cfg_en, "tab_app"), "App")

    def test_timer_state(self) -> None:
        t = TimerState()
        t.start_preset(1)
        self.assertTrue(t.running)
        self.assertEqual(t.formatted(), "01:00")
        t.toggle()
        self.assertFalse(t.running)
        t.reset()
        self.assertEqual(t.remaining_sec, 60.0)

    def test_audio_and_win_utils(self) -> None:
        audio = AudioBackend()
        vol, muted = audio.get_master_volume()
        self.assertTrue(0.0 <= vol <= 1.0)
        self.assertIsInstance(muted, bool)
        peak = audio.get_peak()
        self.assertTrue(0.0 <= peak <= 1.0)
        _ = audio.get_app_sessions(os.getpid())

        apps = enumerate_desktop_apps(os.getpid())
        self.assertIsInstance(apps, list)

        assets = AppAssetCache()
        pm = assets.get_icon(r"C:\Windows\explorer.exe", 48)
        self.assertFalse(pm.isNull())
        col = assets.extract_dominant_color("test:explorer", pm, QColor("#5B8CFF"))
        self.assertTrue(col.isValid())
        c1, c2 = assets.extract_track_palette("test:explorer:pal", pm, QColor("#5B8CFF"))
        self.assertTrue(c1.isValid() and c2.isValid())

    def test_late_artwork_not_poisoned(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["first_run_populated"] = True
        audio = AudioBackend()
        assets = AppAssetCache()
        tracker = AppTracker(cfg, audio)
        island = IslandWidget(cfg, tracker, audio, assets)

        # 1. Track changes before artwork bytes arrive (thumbnail_bytes=b"")
        m_empty = MediaState(
            active=True,
            app_id="ru.yandex.desktop.music",
            app_name="Яндекс Музыка",
            title="Slide.",
            artist="Plastic Tree",
            is_playing=True,
            track_key="ru.yandex.desktop.music|Slide.|Plastic Tree|",
            thumbnail_bytes=b"",
        )
        island.on_sessions_updated([m_empty])
        pm0, _, _ = island._get_media_artwork(m_empty)
        self.assertTrue(pm0.isNull())

        # 2. Artwork arrives 300ms later for the exact same track_key
        img_src = QImage(32, 32, QImage.Format.Format_ARGB32)
        img_src.fill(QColor("#D92332"))
        from PySide6.QtCore import QBuffer, QIODevice
        qbuf = QBuffer()
        qbuf.open(QIODevice.OpenModeFlag.WriteOnly)
        img_src.save(qbuf, "PNG")
        png_bytes = bytes(qbuf.data())

        m_loaded = MediaState(
            active=True,
            app_id="ru.yandex.desktop.music",
            app_name="Яндекс Музыка",
            title="Slide.",
            artist="Plastic Tree",
            is_playing=True,
            track_key="ru.yandex.desktop.music|Slide.|Plastic Tree|",
            thumbnail_bytes=png_bytes,
        )
        island.on_sessions_updated([m_loaded])
        pm1, c1, c2 = island._get_media_artwork(m_loaded)
        self.assertFalse(pm1.isNull())
        self.assertGreater(c1.red(), 150)
        self.assertTrue(c2.isValid())

        # 3. Verify bg_color_mode modes
        cfg["bg_color_mode"] = "custom"
        cfg["custom_accent"] = "#8B5CF6"
        cfg["custom_accent_2"] = "#06B6D4"
        rc1, rc2, r_mood = island._resolve_theme_palette()
        self.assertEqual(rc1.name().lower(), "#8b5cf6")
        self.assertEqual(rc2.name().lower(), "#06b6d4")
        self.assertTrue(r_mood)

        cfg["bg_color_mode"] = "neutral"
        _, _, r_mood_n = island._resolve_theme_palette()
        self.assertFalse(r_mood_n)

        # 4. Verify muddy brown secondary color is skipped when blue is dominant
        mixed = QImage(24, 24, QImage.Format.Format_ARGB32)
        for y in range(24):
            for x in range(24):
                mixed.setPixelColor(x, y, QColor("#2468E0") if y < 14 else QColor("#6E4730"))
        pm_mix = QPixmap.fromImage(mixed)
        mc1, mc2 = assets.extract_track_palette("test:blue_brick", pm_mix, QColor("#5B8CFF"))
        self.assertGreater(mc1.blue(), mc1.red())
        self.assertGreater(mc2.blue(), mc2.red())
        island.close()

    def test_multi_session_matching(self) -> None:
        ym = MediaState(active=True, app_id="Yandex.Music", app_name="Яндекс Музыка", title="Slide.", artist="Plastic Tree", is_playing=False)
        ch = MediaState(active=True, app_id="Chrome", app_name="Chrome", title="YouTube Video", artist="Channel", is_playing=True)
        tg = MediaState(active=True, app_id="Telegram.TelegramDesktop", app_name="Telegram", title="Voice", is_playing=False)
        sessions = [ch, ym, tg]

        self.assertEqual(match_app_to_media("Яндекс Музыка.exe", "Яндекс Музыка", sessions), ym)
        self.assertEqual(match_app_to_media("chrome.exe", "Google Chrome", sessions), ch)
        self.assertEqual(match_app_to_media("Telegram.exe", "Telegram", sessions), tg)
        self.assertEqual(
            match_media_to_exe("Yandex.Music", "Яндекс Музыка", ["chrome.exe", "Яндекс Музыка.exe"]),
            "Яндекс Музыка.exe",
        )

    def test_island_render_all_themes_and_tabs(self) -> None:
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        cfg["first_run_populated"] = True
        cfg["tracked_apps"] = [
            {
                "id": "yandexmusic.exe",
                "name": "Яндекс Музыка",
                "exe": r"C:\Windows\explorer.exe",
                "color": "",
            },
            {
                "id": "chrome.exe",
                "name": "Google Chrome",
                "exe": r"C:\Windows\System32\notepad.exe",
                "color": "",
            },
        ]
        cfg["selected_app_id"] = "yandexmusic.exe"

        audio = AudioBackend()
        assets = AppAssetCache()
        tracker = AppTracker(cfg, audio)
        island = IslandWidget(cfg, tracker, audio, assets)

        # Simulate multi-session media state (Chrome playing video + Yandex Music paused)
        island.on_sessions_updated(
            [
                MediaState(
                    active=True,
                    app_id="Chrome",
                    app_name="Chrome",
                    title="4K Nature Relaxing Video",
                    artist="YouTube",
                    is_playing=True,
                    can_play_pause=True,
                    can_next=True,
                    can_prev=True,
                    can_seek=True,
                    position_sec=80.0,
                    duration_sec=360.0,
                    track_key="chrome_yt",
                ),
                MediaState(
                    active=True,
                    app_id="Yandex.Music",
                    app_name="Яндекс Музыка",
                    title="Slide.",
                    artist="Plastic Tree",
                    album="Parade",
                    is_playing=False,
                    can_play_pause=True,
                    can_next=True,
                    can_prev=True,
                    can_seek=True,
                    position_sec=45.0,
                    duration_sec=243.0,
                    track_key="ym_slide",
                ),
            ]
        )

        img = QImage(620, 360, QImage.Format.Format_ARGB32_Premultiplied)
        for theme_key in THEMES:
            cfg["theme"] = theme_key
            cfg["top_margin"] = 0 if theme_key == "cyber" else 8
            island.apply_config()

            island.set_expanded(False)
            island._snap_springs()
            img.fill(0)
            island.render(img)

            island.set_expanded(True)
            for tab in ("app", "media", "mixer", "timer"):
                island._switch_tab(tab)
                island._snap_springs()
                img.fill(0)
                island.render(img)
                zones_kinds = {z.kind for z in island._zones}
                self.assertGreater(len(zones_kinds), 0)
                if tab == "media":
                    self.assertIn("select_media_session", zones_kinds)
                    self.assertIn("media_vol", zones_kinds)
                if tab == "app":
                    self.assertIn("app_media_play", zones_kinds)
                    self.assertIn("app_player_vol", zones_kinds)

        settings = SettingsWindow(cfg, tracker, assets, lambda: island.measured_fps)
        settings._update_telemetry()
        self.assertIn("RAM:", settings.lbl_tele_ram.text())
        island.close()
        settings.close()


if __name__ == "__main__":
    unittest.main()

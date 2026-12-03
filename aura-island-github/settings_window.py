"""Sleek live-preview Customization & App Manager Studio for AuraIsland."""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import psutil
from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon
from PySide6.QtWidgets import (
    QCheckBox,
    QColorDialog,
    QComboBox,
    QDialog,
    QFileDialog,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSlider,
    QStackedWidget,
    QVBoxLayout,
    QWidget,
)

from app_tracker import AppTracker
from config import APP_NAME, APP_VERSION, SPRING_PRESETS, THEMES, save_config, tr
from win_utils import (
    AppAssetCache,
    enumerate_desktop_apps,
    friendly_app_name,
    is_autostart_enabled,
    set_autostart,
)


STUDIO_QSS = """
QWidget#StudioRoot {
    background-color: #0E1017;
    color: #F2F4FA;
    font-family: "Segoe UI";
    font-size: 13px;
}
QFrame#Sidebar {
    background-color: #131620;
    border-right: 1px solid #23283A;
}
QPushButton#NavBtn {
    text-align: left;
    padding: 10px 14px;
    border-radius: 10px;
    border: none;
    background: transparent;
    color: #9BA3BA;
    font-weight: 600;
}
QPushButton#NavBtn:hover {
    background-color: #1C2030;
    color: #FFFFFF;
}
QPushButton#NavBtn[active="true"] {
    background-color: #28365A;
    color: #FFFFFF;
    border: 1px solid #4A74FF;
}
QFrame#Card {
    background-color: #151824;
    border: 1px solid #242A3D;
    border-radius: 14px;
}
QLabel#SectionTitle {
    font-size: 15px;
    font-weight: 700;
    color: #FFFFFF;
}
QLabel#Muted {
    color: #8E97B0;
    font-size: 12px;
}
QPushButton#PrimaryBtn {
    background-color: #4A74FF;
    color: #FFFFFF;
    border: none;
    border-radius: 9px;
    padding: 8px 16px;
    font-weight: 600;
}
QPushButton#PrimaryBtn:hover {
    background-color: #5E84FF;
}
QPushButton#SecondaryBtn {
    background-color: #1E2233;
    color: #E2E7F5;
    border: 1px solid #2E354D;
    border-radius: 9px;
    padding: 7px 13px;
    font-weight: 600;
}
QPushButton#SecondaryBtn:hover {
    background-color: #272D42;
}
QComboBox {
    background-color: #1B1F2E;
    color: #F2F4FA;
    border: 1px solid #2D344B;
    border-radius: 8px;
    padding: 6px 10px;
    min-height: 20px;
}
QComboBox::drop-down {
    border: none;
    width: 24px;
}
QComboBox QAbstractItemView {
    background-color: #1B1F2E;
    color: #F2F4FA;
    selection-background-color: #4A74FF;
    border: 1px solid #2D344B;
}
QSlider::groove:horizontal {
    height: 6px;
    background: #23283B;
    border-radius: 3px;
}
QSlider::sub-page:horizontal {
    background: #4A74FF;
    border-radius: 3px;
}
QSlider::handle:horizontal {
    background: #FFFFFF;
    width: 14px;
    height: 14px;
    margin: -4px 0;
    border-radius: 7px;
}
QCheckBox {
    spacing: 8px;
    color: #E7EBF7;
}
QCheckBox::indicator {
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1px solid #3A425E;
    background: #1B1F2E;
}
QCheckBox::indicator:checked {
    background: #4A74FF;
    border-color: #4A74FF;
}
QListWidget {
    background-color: #121520;
    border: 1px solid #242A3D;
    border-radius: 10px;
    padding: 4px;
}
QListWidget::item {
    padding: 8px;
    border-radius: 8px;
}
QListWidget::item:selected {
    background-color: #243052;
}
QScrollArea {
    border: none;
    background: transparent;
}
"""


class RunningAppPickerDialog(QDialog):
    """Modal picker listing currently open desktop windows with real icons."""

    def __init__(self, cfg: dict[str, Any], tracker: AppTracker, assets: AppAssetCache, parent=None) -> None:
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle(tr(cfg, "btn_add_running"))
        self.resize(440, 420)
        self.setStyleSheet(STUDIO_QSS)
        self.setObjectName("StudioRoot")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        self.list_widget = QListWidget()
        desktop = enumerate_desktop_apps(tracker.own_pid)
        for item in desktop:
            pm = assets.get_icon(item["exe"], 48)
            lw = QListWidgetItem(QIcon(pm), f"{item['name']}  —  {item['title'][:42]}")
            lw.setData(Qt.ItemDataRole.UserRole, item)
            self.list_widget.addItem(lw)

        self.list_widget.itemDoubleClicked.connect(self.accept)
        layout.addWidget(self.list_widget)

        btn_row = QHBoxLayout()
        btn_row.addStretch()
        cancel_btn = QPushButton("Cancel" if cfg.get("language") == "en" else "Отмена")
        cancel_btn.setObjectName("SecondaryBtn")
        cancel_btn.clicked.connect(self.reject)
        ok_btn = QPushButton("Add" if cfg.get("language") == "en" else "Добавить")
        ok_btn.setObjectName("PrimaryBtn")
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(ok_btn)
        layout.addLayout(btn_row)

    def selected_app(self) -> dict[str, Any] | None:
        item = self.list_widget.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None


class ThemeCard(QPushButton):
    """Visual theme selector card with live mini pill preview."""

    def __init__(self, key: str, data: dict[str, Any], lang: str, parent=None) -> None:
        super().__init__(parent)
        self.theme_key = key
        self.setCheckable(True)
        self.setMinimumHeight(74)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        name = data["name_ru"] if lang == "ru" else data["name_en"]
        self.setText(name)
        bg = data["bg"]
        border = data["border"]
        accent = data["accent"]
        fg = data["text"]
        if data.get("liquid_glass"):
            bg_css = "qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 rgba(255,255,255,0.22), stop:0.5 rgba(38,44,62,0.75), stop:1 rgba(255,255,255,0.12))"
            border_css = "rgba(255,255,255,0.55)"
        else:
            bg_css = bg
            border_css = border
        self.setStyleSheet(
            f"""
            QPushButton {{
                background: {bg_css};
                color: {fg};
                border: 2px solid {border_css};
                border-radius: 14px;
                padding: 12px;
                font-weight: 700;
                font-size: 12px;
                text-align: left;
            }}
            QPushButton:hover {{
                border: 2px solid {accent};
            }}
            QPushButton:checked {{
                border: 2px solid {accent};
                background-color: {data['bg_secondary']};
            }}
            """
        )


class SettingsWindow(QWidget):
    """Live Customization, App Manager, and Telemetry window."""

    config_changed = Signal()
    hotkey_changed = Signal(str)
    language_changed = Signal()

    def __init__(
        self,
        cfg: dict[str, Any],
        tracker: AppTracker,
        assets: AppAssetCache,
        fps_provider,
    ) -> None:
        super().__init__()
        self.cfg = cfg
        self.tracker = tracker
        self.assets = assets
        self.fps_provider = fps_provider
        self._own_proc = psutil.Process(os.getpid())
        self._suppress_signals = False
        self._nav_buttons: list[QPushButton] = []
        self._theme_cards: dict[str, ThemeCard] = {}

        self.setObjectName("StudioRoot")
        self.setStyleSheet(STUDIO_QSS)
        self.setWindowTitle(tr(cfg, "settings_title"))
        self.resize(790, 560)
        self.setMinimumSize(700, 500)

        self._build_ui()
        self._load_values()

        self._tele_timer = QTimer(self)
        self._tele_timer.timeout.connect(self._update_telemetry)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        self._load_values()
        self._update_telemetry()
        self._tele_timer.start(700)

    def hideEvent(self, event) -> None:
        self._tele_timer.stop()
        super().hideEvent(event)

    def _build_ui(self) -> None:
        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # Sidebar
        sidebar = QFrame()
        sidebar.setObjectName("Sidebar")
        sidebar.setFixedWidth(195)
        sb_lay = QVBoxLayout(sidebar)
        sb_lay.setContentsMargins(14, 18, 14, 16)
        sb_lay.setSpacing(6)

        brand = QLabel(f"✦ {APP_NAME}")
        brand.setStyleSheet("font-size: 18px; font-weight: 800; color: #FFFFFF; padding-bottom: 2px;")
        ver = QLabel(f"v{APP_VERSION} · Windows 11")
        ver.setObjectName("Muted")
        sb_lay.addWidget(brand)
        sb_lay.addWidget(ver)
        sb_lay.addSpacing(14)

        self.stack = QStackedWidget()
        nav_keys = ("nav_design", "nav_apps", "nav_motion", "nav_perf")
        for idx, k in enumerate(nav_keys):
            btn = QPushButton(tr(self.cfg, k))
            btn.setObjectName("NavBtn")
            btn.setProperty("active", idx == 0)
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, i=idx: self._switch_page(i))
            sb_lay.addWidget(btn)
            self._nav_buttons.append(btn)

        sb_lay.addStretch()
        done_btn = QPushButton(tr(self.cfg, "btn_close"))
        done_btn.setObjectName("PrimaryBtn")
        done_btn.clicked.connect(self.hide)
        sb_lay.addWidget(done_btn)
        root.addWidget(sidebar)

        # Right Stack Pages
        self.stack.addWidget(self._wrap_scroll(self._build_design_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_apps_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_motion_page()))
        self.stack.addWidget(self._wrap_scroll(self._build_perf_page()))
        root.addWidget(self.stack, 1)

    def _wrap_scroll(self, inner: QWidget) -> QScrollArea:
        sc = QScrollArea()
        sc.setWidgetResizable(True)
        sc.setWidget(inner)
        return sc

    def _switch_page(self, idx: int) -> None:
        self.stack.setCurrentIndex(idx)
        for i, b in enumerate(self._nav_buttons):
            b.setProperty("active", i == idx)
            b.style().unpolish(b)
            b.style().polish(b)

    # ------------------------------------------------------------------
    # Page 1: Design
    # ------------------------------------------------------------------

    def _build_design_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(16)

        lbl_themes = QLabel(tr(self.cfg, "sec_themes"))
        lbl_themes.setObjectName("SectionTitle")
        lay.addWidget(lbl_themes)

        grid = QGridLayout()
        grid.setSpacing(10)
        lang = self.cfg.get("language", "ru")
        for idx, (k, data) in enumerate(THEMES.items()):
            card = ThemeCard(k, data, lang)
            card.clicked.connect(lambda _=False, tk=k: self._select_theme(tk))
            grid.addWidget(card, idx // 2, idx % 2)
            self._theme_cards[k] = card
        lay.addLayout(grid)

        card = QFrame()
        card.setObjectName("Card")
        c_lay = QVBoxLayout(card)
        c_lay.setContentsMargins(16, 16, 16, 16)
        c_lay.setSpacing(12)

        sec_lbl = QLabel(tr(self.cfg, "sec_style"))
        sec_lbl.setObjectName("SectionTitle")
        c_lay.addWidget(sec_lbl)

        # Background Color Mode + Dual Custom Color Pickers
        bg_row = QHBoxLayout()
        bg_row.addWidget(QLabel(tr(self.cfg, "lbl_bg_color_mode")))
        self.cmb_bg_mode = QComboBox()
        for bk, blk in (
            ("track", "bg_mode_track"),
            ("single_track", "bg_mode_single_track"),
            ("neutral", "bg_mode_neutral"),
            ("custom", "bg_mode_custom"),
        ):
            self.cmb_bg_mode.addItem(tr(self.cfg, blk), bk)
        self.cmb_bg_mode.currentIndexChanged.connect(self._on_ui_changed)
        bg_row.addWidget(self.cmb_bg_mode, 1)
        c_lay.addLayout(bg_row)

        # Accent mode + Color 1 / Color 2 pickers
        acc_row = QHBoxLayout()
        acc_row.addWidget(QLabel(tr(self.cfg, "lbl_accent_mode")))
        self.cmb_accent_mode = QComboBox()
        self.cmb_accent_mode.addItem(tr(self.cfg, "accent_auto"), "auto")
        self.cmb_accent_mode.addItem(tr(self.cfg, "accent_theme"), "theme")
        self.cmb_accent_mode.addItem(tr(self.cfg, "accent_custom"), "custom")
        self.cmb_accent_mode.currentIndexChanged.connect(self._on_ui_changed)
        acc_row.addWidget(self.cmb_accent_mode, 1)

        self.btn_pick_color = QPushButton(tr(self.cfg, "btn_pick_color"))
        self.btn_pick_color.setObjectName("SecondaryBtn")
        self.btn_pick_color.clicked.connect(self._pick_custom_color)
        acc_row.addWidget(self.btn_pick_color)

        self.btn_pick_color_2 = QPushButton(tr(self.cfg, "btn_pick_color_2"))
        self.btn_pick_color_2.setObjectName("SecondaryBtn")
        self.btn_pick_color_2.clicked.connect(self._pick_custom_color_2)
        acc_row.addWidget(self.btn_pick_color_2)
        c_lay.addLayout(acc_row)

        # Corner Style & Monitor
        shape_row = QHBoxLayout()
        shape_row.addWidget(QLabel(tr(self.cfg, "lbl_corner")))
        self.cmb_corner = QComboBox()
        self.cmb_corner.addItem(tr(self.cfg, "corner_pill"), "pill")
        self.cmb_corner.addItem(tr(self.cfg, "corner_squircle"), "squircle")
        self.cmb_corner.addItem(tr(self.cfg, "corner_tech"), "tech")
        self.cmb_corner.currentIndexChanged.connect(self._on_ui_changed)
        shape_row.addWidget(self.cmb_corner, 1)

        shape_row.addSpacing(12)
        shape_row.addWidget(QLabel(tr(self.cfg, "lbl_monitor")))
        self.cmb_monitor = QComboBox()
        for i, scr in enumerate(QGuiApplication.screens()):
            g = scr.geometry()
            self.cmb_monitor.addItem(f"#{i + 1} ({g.width()}×{g.height()})", i)
        self.cmb_monitor.currentIndexChanged.connect(self._on_ui_changed)
        shape_row.addWidget(self.cmb_monitor)
        c_lay.addLayout(shape_row)

        # Sliders
        self.sl_opacity, self.lbl_opacity_val = self._make_slider_row(
            c_lay, tr(self.cfg, "lbl_opacity"), 60, 100, lambda v: f"{v}%"
        )
        self.sl_scale, self.lbl_scale_val = self._make_slider_row(
            c_lay, tr(self.cfg, "lbl_scale"), 80, 140, lambda v: f"{v}%"
        )
        self.sl_top_margin, self.lbl_top_val = self._make_slider_row(
            c_lay, tr(self.cfg, "lbl_top_margin"), 0, 36, lambda v: f"{v} px"
        )
        self.sl_offset_x, self.lbl_offx_val = self._make_slider_row(
            c_lay, tr(self.cfg, "lbl_offset_x"), -350, 350, lambda v: f"{v:+d} px"
        )

        reset_row = QHBoxLayout()
        reset_row.addStretch()
        btn_reset_pos = QPushButton(tr(self.cfg, "btn_reset_pos"))
        btn_reset_pos.setObjectName("SecondaryBtn")
        btn_reset_pos.clicked.connect(self._reset_position)
        reset_row.addWidget(btn_reset_pos)
        c_lay.addLayout(reset_row)

        lay.addWidget(card)
        lay.addStretch()
        return page

    # ------------------------------------------------------------------
    # Page 2: Apps
    # ------------------------------------------------------------------

    def _build_apps_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)

        title = QLabel(tr(self.cfg, "sec_apps"))
        title.setObjectName("SectionTitle")
        lay.addWidget(title)

        hint = QLabel(tr(self.cfg, "apps_hint"))
        hint.setObjectName("Muted")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        mode_card = QFrame()
        mode_card.setObjectName("Card")
        mc_lay = QVBoxLayout(mode_card)
        mc_lay.setContentsMargins(14, 14, 14, 14)
        mc_lay.setSpacing(10)

        m_row = QHBoxLayout()
        m_row.addWidget(QLabel(tr(self.cfg, "lbl_mode")))
        self.cmb_mode = QComboBox()
        for k, lk in (
            ("auto", "mode_auto"),
            ("pinned", "mode_pinned"),
            ("media", "mode_media"),
            ("system", "mode_system"),
            ("timer", "mode_timer"),
        ):
            self.cmb_mode.addItem(tr(self.cfg, lk), k)
        self.cmb_mode.currentIndexChanged.connect(self._on_ui_changed)
        m_row.addWidget(self.cmb_mode, 1)
        mc_lay.addLayout(m_row)

        self.chk_auto_focus = QCheckBox(tr(self.cfg, "chk_auto_focus_switch"))
        self.chk_auto_focus.toggled.connect(self._on_ui_changed)
        mc_lay.addWidget(self.chk_auto_focus)
        lay.addWidget(mode_card)

        btn_bar = QHBoxLayout()
        btn_add_run = QPushButton(tr(self.cfg, "btn_add_running"))
        btn_add_run.setObjectName("PrimaryBtn")
        btn_add_run.clicked.connect(self.open_running_picker)

        btn_add_exe = QPushButton(tr(self.cfg, "btn_add_exe"))
        btn_add_exe.setObjectName("SecondaryBtn")
        btn_add_exe.clicked.connect(self._browse_exe)

        btn_auto = QPushButton(tr(self.cfg, "btn_detect_apps"))
        btn_auto.setObjectName("SecondaryBtn")
        btn_auto.clicked.connect(self._auto_detect_apps)

        btn_bar.addWidget(btn_add_run)
        btn_bar.addWidget(btn_add_exe)
        btn_bar.addWidget(btn_auto)
        btn_bar.addStretch()
        lay.addLayout(btn_bar)

        self.apps_container = QVBoxLayout()
        self.apps_container.setSpacing(8)
        lay.addLayout(self.apps_container)
        lay.addStretch()
        return page

    # ------------------------------------------------------------------
    # Page 3: Motion & Behavior
    # ------------------------------------------------------------------

    def _build_motion_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)

        anim_card = QFrame()
        anim_card.setObjectName("Card")
        al = QVBoxLayout(anim_card)
        al.setContentsMargins(16, 16, 16, 16)
        al.setSpacing(12)

        t1 = QLabel(tr(self.cfg, "sec_anim"))
        t1.setObjectName("SectionTitle")
        al.addWidget(t1)

        r1 = QHBoxLayout()
        r1.addWidget(QLabel(tr(self.cfg, "lbl_spring")))
        self.cmb_spring = QComboBox()
        lang = self.cfg.get("language", "ru")
        for k, sp in SPRING_PRESETS.items():
            self.cmb_spring.addItem(sp["name_ru"] if lang == "ru" else sp["name_en"], k)
        self.cmb_spring.currentIndexChanged.connect(self._on_ui_changed)
        r1.addWidget(self.cmb_spring, 1)
        al.addLayout(r1)

        r2 = QHBoxLayout()
        r2.addWidget(QLabel(tr(self.cfg, "lbl_fps")))
        self.cmb_fps = QComboBox()
        for fval, flbl in ((30, "30 FPS (Eco)"), (60, "60 FPS (Standard)"), (120, "120 FPS (Ultra)")):
            self.cmb_fps.addItem(flbl, fval)
        self.cmb_fps.currentIndexChanged.connect(self._on_ui_changed)
        r2.addWidget(self.cmb_fps, 1)

        r2.addSpacing(12)
        r2.addWidget(QLabel(tr(self.cfg, "lbl_vis")))
        self.cmb_vis = QComboBox()
        for vk, vlk in (("bars", "vis_bars"), ("wave", "vis_wave"), ("dot", "vis_dot"), ("off", "vis_off")):
            self.cmb_vis.addItem(tr(self.cfg, vlk), vk)
        self.cmb_vis.currentIndexChanged.connect(self._on_ui_changed)
        r2.addWidget(self.cmb_vis, 1)
        al.addLayout(r2)
        lay.addWidget(anim_card)

        beh_card = QFrame()
        beh_card.setObjectName("Card")
        bl = QVBoxLayout(beh_card)
        bl.setContentsMargins(16, 16, 16, 16)
        bl.setSpacing(10)

        t2 = QLabel(tr(self.cfg, "sec_behavior"))
        t2.setObjectName("SectionTitle")
        bl.addWidget(t2)

        self.chk_hover = QCheckBox(tr(self.cfg, "chk_hover"))
        self.chk_hover.toggled.connect(self._on_ui_changed)
        bl.addWidget(self.chk_hover)

        self.sl_hover_delay, _ = self._make_slider_row(
            bl, tr(self.cfg, "lbl_hover_delay"), 40, 500, lambda v: f"{v} ms"
        )
        self.sl_collapse_delay, _ = self._make_slider_row(
            bl, tr(self.cfg, "lbl_collapse_delay"), 120, 1200, lambda v: f"{v} ms"
        )

        self.chk_fullscreen = QCheckBox(tr(self.cfg, "chk_fullscreen"))
        self.chk_fullscreen.toggled.connect(self._on_ui_changed)
        bl.addWidget(self.chk_fullscreen)

        self.chk_idle_dim = QCheckBox(tr(self.cfg, "chk_idle_dim"))
        self.chk_idle_dim.toggled.connect(self._on_ui_changed)
        bl.addWidget(self.chk_idle_dim)

        self.chk_vol_osd = QCheckBox(tr(self.cfg, "chk_vol_osd"))
        self.chk_vol_osd.toggled.connect(self._on_ui_changed)
        bl.addWidget(self.chk_vol_osd)

        self.chk_track_toast = QCheckBox(tr(self.cfg, "chk_track_toast"))
        self.chk_track_toast.toggled.connect(self._on_ui_changed)
        bl.addWidget(self.chk_track_toast)

        self.chk_autostart = QCheckBox(tr(self.cfg, "chk_autostart"))
        self.chk_autostart.toggled.connect(self._on_autostart_toggled)
        bl.addWidget(self.chk_autostart)

        hk_row = QHBoxLayout()
        hk_row.addWidget(QLabel(tr(self.cfg, "lbl_hotkey")))
        self.cmb_hotkey = QComboBox()
        for hk in ("Alt+Space", "Ctrl+Shift+D", "Ctrl+Alt+I", "Alt+I", "F9"):
            self.cmb_hotkey.addItem(hk, hk)
        self.cmb_hotkey.currentIndexChanged.connect(self._on_hotkey_ui_changed)
        hk_row.addWidget(self.cmb_hotkey, 1)

        hk_row.addSpacing(12)
        hk_row.addWidget(QLabel(tr(self.cfg, "lbl_lang")))
        self.cmb_lang = QComboBox()
        self.cmb_lang.addItem("Русский", "ru")
        self.cmb_lang.addItem("English", "en")
        self.cmb_lang.currentIndexChanged.connect(self._on_ui_changed)
        hk_row.addWidget(self.cmb_lang)
        bl.addLayout(hk_row)

        lay.addWidget(beh_card)
        lay.addStretch()
        return page

    # ------------------------------------------------------------------
    # Page 4: Optimization Telemetry
    # ------------------------------------------------------------------

    def _build_perf_page(self) -> QWidget:
        page = QWidget()
        lay = QVBoxLayout(page)
        lay.setContentsMargins(24, 20, 24, 24)
        lay.setSpacing(14)

        card = QFrame()
        card.setObjectName("Card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(16, 16, 16, 16)
        cl.setSpacing(12)

        t = QLabel(tr(self.cfg, "sec_perf"))
        t.setObjectName("SectionTitle")
        cl.addWidget(t)

        self.lbl_tele_ram = QLabel("RAM: —")
        self.lbl_tele_fps = QLabel("Animation FPS: —")
        self.lbl_tele_info = QLabel(
            "• Анимация пружины полностью усыпляется (0 FPS) в состоянии покоя.\n"
            "• Мониторинг медиа использует событийный Windows SMTC (без постоянного опроса).\n"
            "• CPU/RAM процессов измеряется точечно только для активного островка.\n"
            "• Авто-пауза рендера в полноэкранных играх и видео."
            if self.cfg.get("language") == "ru"
            else "• Spring timer automatically sleeps (0 FPS) when settled.\n"
            "• Event-driven Windows SMTC media tracking.\n"
            "• Single-process CPU/RAM profiling instead of full process scans.\n"
            "• Auto-suspends rendering in fullscreen games/videos."
        )
        self.lbl_tele_info.setObjectName("Muted")
        self.lbl_tele_info.setWordWrap(True)

        self.lbl_tele_ram.setStyleSheet("font-size: 16px; font-weight: 700; color: #4CC2FF;")
        self.lbl_tele_fps.setStyleSheet("font-size: 16px; font-weight: 700; color: #34D399;")

        cl.addWidget(self.lbl_tele_ram)
        cl.addWidget(self.lbl_tele_fps)
        cl.addWidget(self.lbl_tele_info)

        self.chk_eco = QCheckBox(tr(self.cfg, "chk_eco"))
        self.chk_eco.toggled.connect(self._on_ui_changed)
        cl.addWidget(self.chk_eco)

        lay.addWidget(card)
        lay.addStretch()
        return page

    # ------------------------------------------------------------------
    # Helpers & Data Binding
    # ------------------------------------------------------------------

    def _make_slider_row(self, parent_lay, label_text: str, lo: int, hi: int, fmt):
        row = QHBoxLayout()
        lbl = QLabel(label_text)
        lbl.setMinimumWidth(185)
        sl = QSlider(Qt.Orientation.Horizontal)
        sl.setRange(lo, hi)
        val_lbl = QLabel(fmt(lo))
        val_lbl.setMinimumWidth(62)
        val_lbl.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)

        def _upd(v: int) -> None:
            val_lbl.setText(fmt(v))
            self._on_ui_changed()

        sl.valueChanged.connect(_upd)
        row.addWidget(lbl)
        row.addWidget(sl, 1)
        row.addWidget(val_lbl)
        parent_lay.addLayout(row)
        return sl, val_lbl

    def _load_values(self) -> None:
        self._suppress_signals = True
        try:
            tkey = self.cfg.get("theme", "obsidian")
            for k, card in self._theme_cards.items():
                card.setChecked(k == tkey)

            self._set_combo_val(self.cmb_bg_mode, self.cfg.get("bg_color_mode", "track"))
            self._set_combo_val(self.cmb_accent_mode, self.cfg.get("accent_mode", "auto"))
            self._refresh_color_swatches()
            self._set_combo_val(self.cmb_corner, self.cfg.get("corner_style", "pill"))
            self._set_combo_val(self.cmb_monitor, int(self.cfg.get("monitor_index", 0)))
            self.sl_opacity.setValue(int(round(float(self.cfg.get("opacity", 0.94)) * 100)))
            self.sl_scale.setValue(int(round(float(self.cfg.get("scale", 1.0)) * 100)))
            self.sl_top_margin.setValue(int(self.cfg.get("top_margin", 8)))
            self.sl_offset_x.setValue(int(self.cfg.get("offset_x", 0)))

            self._set_combo_val(self.cmb_mode, self.cfg.get("mode", "auto"))
            self.chk_auto_focus.setChecked(bool(self.cfg.get("auto_switch_on_focus", True)))

            self._set_combo_val(self.cmb_spring, self.cfg.get("spring_preset", "silky"))
            self._set_combo_val(self.cmb_fps, int(self.cfg.get("target_fps", 60)))
            self._set_combo_val(self.cmb_vis, self.cfg.get("visualizer_style", "bars"))

            self.chk_hover.setChecked(bool(self.cfg.get("expand_on_hover", True)))
            self.sl_hover_delay.setValue(int(self.cfg.get("hover_delay_ms", 130)))
            self.sl_collapse_delay.setValue(int(self.cfg.get("collapse_delay_ms", 420)))
            self.chk_fullscreen.setChecked(bool(self.cfg.get("hide_in_fullscreen", True)))
            self.chk_idle_dim.setChecked(bool(self.cfg.get("idle_dim", False)))
            self.chk_vol_osd.setChecked(bool(self.cfg.get("volume_osd", True)))
            self.chk_track_toast.setChecked(bool(self.cfg.get("track_toast", True)))
            self.chk_autostart.setChecked(is_autostart_enabled())
            self._set_combo_val(self.cmb_hotkey, self.cfg.get("hotkey", "Alt+Space"))
            self._set_combo_val(self.cmb_lang, self.cfg.get("language", "ru"))
            self.chk_eco.setChecked(bool(self.cfg.get("eco_mode", False)))
        finally:
            self._suppress_signals = False
        self._rebuild_apps_list()

    @staticmethod
    def _set_combo_val(cmb: QComboBox, value: Any) -> None:
        idx = cmb.findData(value)
        if idx >= 0:
            cmb.setCurrentIndex(idx)

    def _on_ui_changed(self, *_args: Any) -> None:
        if self._suppress_signals:
            return
        bg_mode = self.cmb_bg_mode.currentData()
        self.cfg["bg_color_mode"] = bg_mode
        self.cfg["adaptive_track_bg"] = bg_mode in ("track", "single_track")
        self.cfg["accent_mode"] = self.cmb_accent_mode.currentData()
        self.cfg["corner_style"] = self.cmb_corner.currentData()
        self.cfg["monitor_index"] = int(self.cmb_monitor.currentData() or 0)
        self.cfg["opacity"] = round(self.sl_opacity.value() / 100.0, 2)
        self.cfg["scale"] = round(self.sl_scale.value() / 100.0, 2)
        self.cfg["top_margin"] = int(self.sl_top_margin.value())
        self.cfg["offset_x"] = int(self.sl_offset_x.value())
        self.cfg["mode"] = self.cmb_mode.currentData()
        self.cfg["auto_switch_on_focus"] = self.chk_auto_focus.isChecked()
        self.cfg["spring_preset"] = self.cmb_spring.currentData()
        self.cfg["target_fps"] = int(self.cmb_fps.currentData() or 60)
        self.cfg["visualizer_style"] = self.cmb_vis.currentData()
        self.cfg["expand_on_hover"] = self.chk_hover.isChecked()
        self.cfg["hover_delay_ms"] = int(self.sl_hover_delay.value())
        self.cfg["collapse_delay_ms"] = int(self.sl_collapse_delay.value())
        self.cfg["hide_in_fullscreen"] = self.chk_fullscreen.isChecked()
        self.cfg["idle_dim"] = self.chk_idle_dim.isChecked()
        self.cfg["volume_osd"] = self.chk_vol_osd.isChecked()
        self.cfg["track_toast"] = self.chk_track_toast.isChecked()
        prev_lang = self.cfg.get("language", "ru")
        new_lang = self.cmb_lang.currentData()
        self.cfg["language"] = new_lang
        self.cfg["eco_mode"] = self.chk_eco.isChecked()
        save_config(self.cfg)
        self.config_changed.emit()
        if new_lang != prev_lang:
            self.language_changed.emit()

    def _on_hotkey_ui_changed(self) -> None:
        if self._suppress_signals:
            return
        hk = self.cmb_hotkey.currentData()
        self.cfg["hotkey"] = hk
        save_config(self.cfg)
        self.hotkey_changed.emit(hk)

    def _on_autostart_toggled(self, checked: bool) -> None:
        if self._suppress_signals:
            return
        set_autostart(checked)

    def _select_theme(self, key: str) -> None:
        self.cfg["theme"] = key
        for k, card in self._theme_cards.items():
            card.setChecked(k == key)
        save_config(self.cfg)
        self.config_changed.emit()

    def _refresh_color_swatches(self) -> None:
        c1 = QColor(self.cfg.get("custom_accent", "#5B8CFF"))
        c2 = QColor(self.cfg.get("custom_accent_2", "#38BDF8"))
        for btn, c in ((self.btn_pick_color, c1), (self.btn_pick_color_2, c2)):
            luma = 0.299 * c.red() + 0.587 * c.green() + 0.114 * c.blue()
            fg = "#101218" if luma > 170 else "#FFFFFF"
            btn.setStyleSheet(
                f"background-color: {c.name()}; color: {fg}; border: 1px solid rgba(255,255,255,0.35); border-radius: 9px; padding: 7px 12px; font-weight: 600;"
            )

    def _pick_custom_color(self) -> None:
        cur = QColor(self.cfg.get("custom_accent", "#5B8CFF"))
        col = QColorDialog.getColor(cur, self, tr(self.cfg, "btn_pick_color"))
        if col.isValid():
            self.cfg["custom_accent"] = col.name()
            self.cfg["accent_mode"] = "custom"
            self.cfg["bg_color_mode"] = "custom"
            self._suppress_signals = True
            self._set_combo_val(self.cmb_accent_mode, "custom")
            self._set_combo_val(self.cmb_bg_mode, "custom")
            self._suppress_signals = False
            self._refresh_color_swatches()
            save_config(self.cfg)
            self.config_changed.emit()

    def _pick_custom_color_2(self) -> None:
        cur = QColor(self.cfg.get("custom_accent_2", "#38BDF8"))
        col = QColorDialog.getColor(cur, self, tr(self.cfg, "btn_pick_color_2"))
        if col.isValid():
            self.cfg["custom_accent_2"] = col.name()
            self.cfg["bg_color_mode"] = "custom"
            self._suppress_signals = True
            self._set_combo_val(self.cmb_bg_mode, "custom")
            self._suppress_signals = False
            self._refresh_color_swatches()
            save_config(self.cfg)
            self.config_changed.emit()

    def _reset_position(self) -> None:
        self._suppress_signals = True
        self.sl_top_margin.setValue(8)
        self.sl_offset_x.setValue(0)
        self.sl_scale.setValue(100)
        self._suppress_signals = False
        self._on_ui_changed()

    # ------------------------------------------------------------------
    # Apps Management
    # ------------------------------------------------------------------

    def _rebuild_apps_list(self) -> None:
        while self.apps_container.count():
            item = self.apps_container.takeAt(0)
            w = item.widget()
            if w:
                w.deleteLater()

        apps = self.cfg.get("tracked_apps", [])
        sel_id = (self.cfg.get("selected_app_id") or "").lower()
        for idx, entry in enumerate(apps):
            row = QFrame()
            row.setObjectName("Card")
            rl = QHBoxLayout(row)
            rl.setContentsMargins(12, 8, 12, 8)
            rl.setSpacing(10)

            ico_lbl = QLabel()
            pm = self.assets.get_icon(entry.get("exe", ""), 32)
            if not pm.isNull():
                ico_lbl.setPixmap(self.assets.get_rounded(f"set:{entry['id']}", pm, 28, 7))
            ico_lbl.setFixedSize(30, 30)
            rl.addWidget(ico_lbl)

            txt_col = QVBoxLayout()
            txt_col.setSpacing(1)
            n_lbl = QLabel(entry.get("name", entry["id"]))
            n_lbl.setStyleSheet("font-weight: 700;")
            p_lbl = QLabel(entry.get("exe", entry["id"]))
            p_lbl.setObjectName("Muted")
            txt_col.addWidget(n_lbl)
            txt_col.addWidget(p_lbl)
            rl.addLayout(txt_col, 1)

            is_sel = entry["id"].lower() == sel_id
            sel_btn = QPushButton("★" if is_sel else "☆")
            sel_btn.setObjectName("PrimaryBtn" if is_sel else "SecondaryBtn")
            sel_btn.setFixedWidth(36)
            sel_btn.clicked.connect(lambda _=False, eid=entry["id"]: self._set_selected_app(eid))
            rl.addWidget(sel_btn)

            col_btn = QPushButton("🎨")
            col_btn.setObjectName("SecondaryBtn")
            col_btn.setFixedWidth(36)
            if entry.get("color"):
                col_btn.setStyleSheet(f"background-color: {entry['color']}; border-radius: 9px;")
            col_btn.clicked.connect(lambda _=False, i=idx: self._pick_app_color(i))
            rl.addWidget(col_btn)

            del_btn = QPushButton("✕")
            del_btn.setObjectName("SecondaryBtn")
            del_btn.setFixedWidth(36)
            del_btn.clicked.connect(lambda _=False, i=idx: self._remove_app(i))
            rl.addWidget(del_btn)

            self.apps_container.addWidget(row)

    def open_running_picker(self) -> None:
        dlg = RunningAppPickerDialog(self.cfg, self.tracker, self.assets, self)
        if dlg.exec() == QDialog.DialogCode.Accepted:
            app = dlg.selected_app()
            if app:
                self.tracker.pin_app(app["exe_name"], app["exe"], app["name"])
                self._rebuild_apps_list()
                self.config_changed.emit()

    def _browse_exe(self) -> None:
        path, _ = QFileDialog.getOpenFileName(
            self,
            tr(self.cfg, "btn_add_exe"),
            os.path.expandvars(r"%ProgramFiles%"),
            "Executables (*.exe)",
        )
        if path:
            exe_name = Path(path).name
            self.tracker.pin_app(exe_name, path, friendly_app_name(exe_name, path))
            self._rebuild_apps_list()
            self.config_changed.emit()

    def _auto_detect_apps(self) -> None:
        self.tracker.auto_detect_apps()
        self._rebuild_apps_list()
        self.config_changed.emit()

    def _set_selected_app(self, app_id: str) -> None:
        self.cfg["selected_app_id"] = app_id
        save_config(self.cfg)
        self._rebuild_apps_list()
        self.config_changed.emit()

    def _pick_app_color(self, idx: int) -> None:
        apps = self.cfg.get("tracked_apps", [])
        if 0 <= idx < len(apps):
            cur = QColor(apps[idx].get("color") or "#5B8CFF")
            col = QColorDialog.getColor(cur, self)
            if col.isValid():
                apps[idx]["color"] = col.name()
                save_config(self.cfg)
                self._rebuild_apps_list()
                self.config_changed.emit()

    def _remove_app(self, idx: int) -> None:
        apps = self.cfg.get("tracked_apps", [])
        if 0 <= idx < len(apps):
            removed = apps.pop(idx)
            if self.cfg.get("selected_app_id", "").lower() == removed["id"].lower():
                self.cfg["selected_app_id"] = apps[0]["id"] if apps else ""
            save_config(self.cfg)
            self._rebuild_apps_list()
            self.config_changed.emit()

    def _update_telemetry(self) -> None:
        try:
            ram_mb = self._own_proc.memory_info().rss / (1024 * 1024)
            fps = int(self.fps_provider())
            state_lbl = "Sleep (0% Idle)" if fps == 0 else f"{fps} FPS"
            self.lbl_tele_ram.setText(f"RAM: {ram_mb:.1f} MB")
            self.lbl_tele_fps.setText(f"Render: {state_lbl}")
        except Exception:
            pass

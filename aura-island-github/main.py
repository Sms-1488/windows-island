"""Main application lifecycle, single-instance lock, system tray, and backend wiring."""

from __future__ import annotations

import sys

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtNetwork import QLocalServer, QLocalSocket
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from app_tracker import AppTracker
from audio_backend import AudioBackend
from config import APP_NAME, load_config, save_config, tr
from island_widget import IslandWidget
from media_backend import MediaBackend
from settings_window import SettingsWindow
from win_utils import AppAssetCache, GlobalHotkeyFilter

INSTANCE_KEY = "AuraIsland_SingleInstance_v1"


def _build_tray_icon() -> QIcon:
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setBrush(QColor("#0C0D14"))
    p.setPen(QColor("#4A74FF"))
    p.drawRoundedRect(6, 20, 52, 24, 12, 12)
    p.setBrush(QColor("#4CC2FF"))
    p.setPen(Qt.PenStyle.NoPen)
    p.drawEllipse(16, 28, 8, 8)
    p.setBrush(QColor("#A855F7"))
    p.drawRoundedRect(30, 29, 18, 6, 3, 3)
    p.end()
    return QIcon(pm)


def _notify_existing_instance() -> bool:
    sock = QLocalSocket()
    sock.connectToServer(INSTANCE_KEY)
    if sock.waitForConnected(250):
        sock.write(b"SHOW_SETTINGS")
        sock.waitForBytesWritten(250)
        sock.disconnectFromServer()
        return True
    return False


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName(APP_NAME)
    app.setWindowIcon(_build_tray_icon())
    app.setQuitOnLastWindowClosed(False)

    if _notify_existing_instance():
        return 0

    # Clean stale socket if previous crash left one
    QLocalServer.removeServer(INSTANCE_KEY)
    ipc_server = QLocalServer()
    ipc_server.listen(INSTANCE_KEY)

    cfg = load_config()
    assets = AppAssetCache()
    audio = AudioBackend()
    tracker = AppTracker(cfg, audio)
    media = MediaBackend()

    island = IslandWidget(cfg, tracker, audio, assets)
    settings_holder: list[SettingsWindow] = []

    def _on_media_cmd(cmd: str, app_id: str | None = None) -> None:
        if cmd == "play":
            media.play_pause(app_id)
        elif cmd == "next":
            media.next_track(app_id)
        elif cmd == "prev":
            media.prev_track(app_id)

    island.on_media_cmd = _on_media_cmd
    island.on_seek_requested = media.seek
    media.sessions_updated.connect(island.on_sessions_updated)

    # Global Hotkey
    hotkey_filter = GlobalHotkeyFilter()
    app.installNativeEventFilter(hotkey_filter)
    hotkey_filter.register(cfg.get("hotkey", "Alt+Space"))
    hotkey_filter.triggered.connect(island.toggle_expand)

    # System Tray
    tray = QSystemTrayIcon(_build_tray_icon(), app)
    tray.setToolTip(f"{APP_NAME} — Dynamic Island")
    tray_menu = QMenu()
    act_toggle = tray_menu.addAction(tr(cfg, "tray_show"))
    act_expand = tray_menu.addAction(tr(cfg, "tray_expand"))
    act_settings = tray_menu.addAction(tr(cfg, "tray_settings"))
    tray_menu.addSeparator()
    act_quit = tray_menu.addAction(tr(cfg, "tray_quit"))

    def _retranslate_tray() -> None:
        act_toggle.setText(tr(cfg, "tray_show"))
        act_expand.setText(tr(cfg, "tray_expand"))
        act_settings.setText(tr(cfg, "tray_settings"))
        act_quit.setText(tr(cfg, "tray_quit"))

    def _create_settings(show_page: int | None = None) -> SettingsWindow:
        sw = SettingsWindow(cfg, tracker, assets, lambda: island.measured_fps)
        sw.config_changed.connect(island.apply_config)
        sw.hotkey_changed.connect(hotkey_filter.register)
        sw.language_changed.connect(lambda: QTimer.singleShot(0, _reload_language))
        if show_page is not None:
            sw._switch_page(show_page)
        settings_holder.clear()
        settings_holder.append(sw)
        return sw

    def _reload_language() -> None:
        _retranslate_tray()
        old = settings_holder[0] if settings_holder else None
        was_visible = old.isVisible() if old else False
        cur_page = old.stack.currentIndex() if old else 0
        geo = old.geometry() if old else None
        new_sw = _create_settings(show_page=cur_page)
        if geo is not None:
            new_sw.setGeometry(geo)
        if old:
            old.hide()
            old.deleteLater()
        if was_visible:
            new_sw.show()
            new_sw.raise_()
            new_sw.activateWindow()

    _create_settings()

    def _open_settings() -> None:
        sw = settings_holder[0]
        sw.show()
        sw.raise_()
        sw.activateWindow()

    def _open_picker() -> None:
        _open_settings()
        sw = settings_holder[0]
        sw._switch_page(1)
        sw.open_running_picker()

    island.request_open_settings.connect(_open_settings)
    island.request_open_app_picker.connect(_open_picker)

    act_toggle.triggered.connect(island.toggle_visibility)
    act_expand.triggered.connect(island.toggle_expand)
    act_settings.triggered.connect(_open_settings)

    def _quit_app() -> None:
        media.stop()
        hotkey_filter.unregister()
        tray.hide()
        save_config(cfg)
        app.quit()

    act_quit.triggered.connect(_quit_app)
    island.request_quit.connect(_quit_app)

    tray.activated.connect(
        lambda reason: _open_settings()
        if reason in (QSystemTrayIcon.ActivationReason.DoubleClick, QSystemTrayIcon.ActivationReason.Trigger)
        else None
    )
    tray.setContextMenu(tray_menu)
    tray.show()

    # Single-instance IPC handler
    def _on_ipc_conn() -> None:
        conn = ipc_server.nextPendingConnection()
        if conn:
            conn.readyRead.connect(lambda: _open_settings())

    ipc_server.newConnection.connect(_on_ipc_conn)

    media.start()
    island.show()

    # Open settings automatically on very first launch or if requested via CLI
    if "--settings" in sys.argv:
        _open_settings()

    code = app.exec()
    media.stop()
    hotkey_filter.unregister()
    return code


if __name__ == "__main__":
    sys.exit(main())

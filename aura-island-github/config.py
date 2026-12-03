"""Configuration, theme presets, spring presets, and localization for AuraIsland."""

from __future__ import annotations

import copy
import json
import os
from pathlib import Path
from typing import Any

APP_NAME = "AuraIsland"
APP_VERSION = "1.0.0"


def get_config_dir() -> Path:
    appdata = os.getenv("APPDATA")
    base = Path(appdata) if appdata else Path.home()
    cfg_dir = base / APP_NAME
    cfg_dir.mkdir(parents=True, exist_ok=True)
    return cfg_dir


CONFIG_PATH = get_config_dir() / "config.json"


THEMES: dict[str, dict[str, Any]] = {
    "liquid_glass": {
        "name_ru": "Жидкое стекло (Liquid Glass)",
        "name_en": "Liquid Glass (iOS 26)",
        "bg": "#141720",
        "bg_secondary": "#1D2230",
        "border": "#FFFFFF",
        "text": "#FFFFFF",
        "text_muted": "#D3DAF0",
        "accent": "#60A5FA",
        "card_bg": "#FFFFFF",
        "pill_hover": "#FFFFFF",
        "is_light": False,
        "glow_strength": 0.72,
        "liquid_glass": True,
    },
    "obsidian": {
        "name_ru": "Обсидиан (iOS OLED)",
        "name_en": "Obsidian (iOS OLED)",
        "bg": "#09090D",
        "bg_secondary": "#14141C",
        "border": "#262634",
        "text": "#F7F8FA",
        "text_muted": "#9296A6",
        "accent": "#5B8CFF",
        "card_bg": "#151620",
        "pill_hover": "#232536",
        "is_light": False,
        "glow_strength": 0.55,
    },
    "frosted": {
        "name_ru": "Матовое стекло (Win11)",
        "name_en": "Frosted Glass (Win11)",
        "bg": "#151822",
        "bg_secondary": "#1F2433",
        "border": "#3A4258",
        "text": "#F5F7FF",
        "text_muted": "#9AA5C0",
        "accent": "#4CC2FF",
        "card_bg": "#212636",
        "pill_hover": "#2E354A",
        "is_light": False,
        "glow_strength": 0.45,
    },
    "aurora": {
        "name_ru": "Адаптивная Аврора",
        "name_en": "Adaptive Aurora",
        "bg": "#0D1018",
        "bg_secondary": "#161B29",
        "border": "#2F3A56",
        "text": "#FFFFFF",
        "text_muted": "#A2AFC8",
        "accent": "#A855F7",
        "card_bg": "#181E2E",
        "pill_hover": "#252D45",
        "is_light": False,
        "glow_strength": 0.85,
        "adaptive_tint": True,
    },
    "cyber": {
        "name_ru": "Кибер-Неон",
        "name_en": "Cyber Neon",
        "bg": "#070811",
        "bg_secondary": "#111326",
        "border": "#00E5FF",
        "border_secondary": "#FF2E93",
        "text": "#F2FAFF",
        "text_muted": "#8896B8",
        "accent": "#00E5FF",
        "card_bg": "#12152B",
        "pill_hover": "#1D2242",
        "is_light": False,
        "glow_strength": 0.90,
        "gradient_border": True,
    },
    "paper": {
        "name_ru": "Светлый Фарфор",
        "name_en": "Porcelain Light",
        "bg": "#F5F7FC",
        "bg_secondary": "#E9EDF7",
        "border": "#D1D8E8",
        "text": "#121520",
        "text_muted": "#606980",
        "accent": "#3B6BFF",
        "card_bg": "#FFFFFF",
        "pill_hover": "#D5DDF0",
        "is_light": True,
        "glow_strength": 0.35,
    },
    "amber": {
        "name_ru": "Тёплая Студия",
        "name_en": "Warm Studio",
        "bg": "#120E0A",
        "bg_secondary": "#1E1711",
        "border": "#3B2D20",
        "text": "#FFF6EB",
        "text_muted": "#B89F84",
        "accent": "#FFAA3B",
        "card_bg": "#211912",
        "pill_hover": "#312419",
        "is_light": False,
        "glow_strength": 0.65,
    },
}


SPRING_PRESETS: dict[str, dict[str, Any]] = {
    "silky": {
        "name_ru": "Плавная (Silky)",
        "name_en": "Silky Smooth",
        "stiffness": 270.0,
        "damping": 27.0,
    },
    "snappy": {
        "name_ru": "Чёткая (Snappy)",
        "name_en": "Snappy",
        "stiffness": 420.0,
        "damping": 32.0,
    },
    "bouncy": {
        "name_ru": "Пружинистая (Bouncy)",
        "name_en": "Bouncy Spring",
        "stiffness": 310.0,
        "damping": 18.5,
    },
    "eco": {
        "name_ru": "Эко / Мгновенная",
        "name_en": "Eco / Fast",
        "stiffness": 650.0,
        "damping": 48.0,
    },
}


DEFAULT_CONFIG: dict[str, Any] = {
    "language": "ru",
    "mode": "auto",  # "auto" | "pinned" | "media" | "system" | "timer"
    "theme": "liquid_glass",
    "accent_mode": "auto",  # "auto" | "theme" | "custom"
    "custom_accent": "#5B8CFF",
    "custom_accent_2": "#38BDF8",
    "bg_color_mode": "track",  # "track" | "single_track" | "neutral" | "custom"
    "adaptive_track_bg": True,
    "opacity": 0.94,
    "corner_style": "pill",  # "pill" | "squircle" | "tech"
    "scale": 1.0,
    "top_margin": 8,  # 0 = Notch attached to top edge
    "offset_x": 0,
    "monitor_index": 0,
    "spring_preset": "silky",
    "target_fps": 60,  # 30 | 60 | 120
    "visualizer_style": "bars",  # "bars" | "wave" | "dot" | "off"
    "expand_on_hover": True,
    "hover_delay_ms": 130,
    "collapse_delay_ms": 420,
    "hide_in_fullscreen": True,
    "idle_dim": False,
    "idle_opacity": 0.78,
    "volume_osd": True,
    "track_toast": True,
    "auto_switch_on_focus": True,
    "eco_mode": False,
    "hotkey": "Alt+Space",
    "selected_app_id": "",
    "tracked_apps": [],  # list of {"id", "name", "exe", "color"}
    "first_run_populated": False,
}


STRINGS: dict[str, dict[str, str]] = {
    "ru": {
        "tab_app": "Приложение",
        "tab_media": "Медиа",
        "tab_mixer": "Микшер",
        "tab_timer": "Таймер",
        "mode_auto": "Умный авто",
        "mode_pinned": "Выбранное",
        "mode_media": "Медиа",
        "mode_system": "ПК Монитор",
        "mode_timer": "Таймер",
        "status_active": "Активно",
        "status_running": "Открыто",
        "status_minimized": "Свёрнуто",
        "status_closed": "Не запущено",
        "status_playing": "Играет",
        "status_paused": "Пауза",
        "btn_focus": "Открыть",
        "btn_launch": "Запустить",
        "btn_minimize": "Свернуть",
        "btn_pin": "Закрепить",
        "btn_pinned": "В списке",
        "btn_settings": "Настройки",
        "no_apps_title": "Добавьте приложение",
        "no_apps_sub": "Колёсико или «+» для выбора окна",
        "no_media_title": "Ничего не играет",
        "no_media_sub": "Запустите музыку или видео в любом приложении",
        "mixer_empty": "Нет активных аудио-приложений",
        "master_vol": "Общий звук",
        "app_vol": "Звук окна",
        "ctx_theme": "Тема оформления",
        "timer_title": "Фокус и Система",
        "timer_start": "Старт",
        "timer_pause": "Пауза",
        "timer_reset": "Сброс",
        "stopwatch": "Секундомер",
        "timer_done": "Таймер завершён!",
        "tray_show": "Показать / Скрыть островок",
        "tray_expand": "Раскрыть островок",
        "tray_settings": "Кастомизация и приложения",
        "tray_quit": "Выход",
        "ctx_pin_active": "Добавить текущее окно в островки",
        "ctx_mode": "Режим островка",
        "ctx_hide": "Скрыть временно",
        "settings_title": "AuraIsland — Кастомизация и Механика",
        "nav_design": "Дизайн",
        "nav_apps": "Приложения",
        "nav_motion": "Анимации и Механика",
        "nav_perf": "Оптимизация",
        "sec_themes": "Темы оформления (по выбору)",
        "sec_style": "Форма, цвет и позиция",
        "lbl_accent_mode": "Акцентный цвет",
        "accent_auto": "Авто из иконки / обложки",
        "accent_theme": "Цвет выбранной темы",
        "accent_custom": "Свой цвет",
        "btn_pick_color": "Цвет 1 (Акцент)",
        "btn_pick_color_2": "Цвет 2 (Справа)",
        "lbl_bg_color_mode": "Цвет фона островка",
        "bg_mode_track": "Авто из обложки (2 цвета)",
        "bg_mode_single_track": "Один цвет обложки (ровный фон)",
        "bg_mode_neutral": "Нейтральное стекло / цвет темы",
        "bg_mode_custom": "Свои цвета (по выбору)",
        "ctx_bg_color": "Цвет фона островка",
        "chk_adaptive_track_bg": "Менять фон островка под цвет обложки трека (Яндекс Музыка и др.)",
        "lbl_opacity": "Прозрачность",
        "lbl_corner": "Форма углов",
        "corner_pill": "Капсула (Pill)",
        "corner_squircle": "Скругление (Squircle)",
        "corner_tech": "Строгий стиль",
        "lbl_scale": "Размер островка",
        "lbl_top_margin": "Отступ сверху (0 = чёлка)",
        "lbl_offset_x": "Смещение по горизонтали",
        "lbl_monitor": "Монитор",
        "sec_apps": "Островки приложений",
        "apps_hint": "Выберите приложения, для которых островок будет отображать статус, иконку, громкость и быстрые действия. Крутите колёсико мыши на островке, чтобы переключаться между ними.",
        "btn_add_running": "+ Из открытых окон",
        "btn_add_exe": "+ Выбрать .exe",
        "btn_detect_apps": "Авто-подбор",
        "lbl_mode": "Режим работы",
        "chk_auto_focus_switch": "В «Умном режиме» показывать закреплённое приложение при фокусе",
        "sec_anim": "Физика и анимации",
        "lbl_spring": "Характер пружины",
        "lbl_fps": "Частота анимации",
        "lbl_vis": "Аудио-визуализатор",
        "vis_bars": "Эквалайзер (столбики)",
        "vis_wave": "Волна",
        "vis_dot": "Пульсирующая точка",
        "vis_off": "Выключен",
        "sec_behavior": "Поведение и механика",
        "chk_hover": "Раскрывать при наведении мыши",
        "lbl_hover_delay": "Задержка наведения",
        "lbl_collapse_delay": "Задержка сворачивания",
        "chk_fullscreen": "Автоматически скрывать в полноэкранных играх/видео",
        "chk_idle_dim": "Приглушать прозрачность в покое",
        "chk_vol_osd": "Показывать островок громкости при изменении звука",
        "chk_track_toast": "Короткое уведомление при смене трека",
        "chk_autostart": "Запускать вместе с Windows",
        "lbl_hotkey": "Горячая клавиша",
        "lbl_lang": "Язык интерфейса",
        "sec_perf": "Телеметрия оптимизации",
        "chk_eco": "Режим максимальной экономии (30 FPS + редкий опрос)",
        "btn_reset_pos": "Сбросить позицию",
        "btn_close": "Готово",
    },
    "en": {
        "tab_app": "App",
        "tab_media": "Media",
        "tab_mixer": "Mixer",
        "tab_timer": "Timer",
        "mode_auto": "Smart Auto",
        "mode_pinned": "Pinned App",
        "mode_media": "Media",
        "mode_system": "PC Stats",
        "mode_timer": "Timer",
        "status_active": "Focused",
        "status_running": "Open",
        "status_minimized": "Minimized",
        "status_closed": "Closed",
        "status_playing": "Playing",
        "status_paused": "Paused",
        "btn_focus": "Focus",
        "btn_launch": "Launch",
        "btn_minimize": "Minimize",
        "btn_pin": "Pin App",
        "btn_pinned": "Pinned",
        "btn_settings": "Settings",
        "no_apps_title": "Add an App",
        "no_apps_sub": "Scroll wheel or click + to pick an app",
        "no_media_title": "Nothing Playing",
        "no_media_sub": "Play music or video in any app",
        "mixer_empty": "No active audio sessions",
        "master_vol": "Master Vol",
        "app_vol": "App Vol",
        "ctx_theme": "Theme",
        "timer_title": "Focus & System",
        "timer_start": "Start",
        "timer_pause": "Pause",
        "timer_reset": "Reset",
        "stopwatch": "Stopwatch",
        "timer_done": "Timer Finished!",
        "tray_show": "Show / Hide Island",
        "tray_expand": "Expand Island",
        "tray_settings": "Customization & Apps",
        "tray_quit": "Quit",
        "ctx_pin_active": "Pin current foreground app",
        "ctx_mode": "Island Mode",
        "ctx_hide": "Hide temporarily",
        "settings_title": "AuraIsland — Customization & Mechanics",
        "nav_design": "Design",
        "nav_apps": "Apps",
        "nav_motion": "Motion & Logic",
        "nav_perf": "Performance",
        "sec_themes": "Design Themes",
        "sec_style": "Shape, Color & Position",
        "lbl_accent_mode": "Accent Color",
        "accent_auto": "Auto from App / Cover",
        "accent_theme": "Theme Default",
        "accent_custom": "Custom Color",
        "btn_pick_color": "Color 1 (Accent)",
        "btn_pick_color_2": "Color 2 (Right)",
        "lbl_bg_color_mode": "Background Color Mode",
        "bg_mode_track": "Auto from Cover (Dual)",
        "bg_mode_single_track": "Single Cover Color",
        "bg_mode_neutral": "Neutral Glass / Theme",
        "bg_mode_custom": "Custom Colors",
        "ctx_bg_color": "Background Color",
        "chk_adaptive_track_bg": "Adapt island background to track artwork color",
        "lbl_opacity": "Opacity",
        "lbl_corner": "Corner Geometry",
        "corner_pill": "Capsule (Pill)",
        "corner_squircle": "Squircle",
        "corner_tech": "Sharp Tech",
        "lbl_scale": "Island Scale",
        "lbl_top_margin": "Top Margin (0 = Notch)",
        "lbl_offset_x": "Horizontal Offset",
        "lbl_monitor": "Monitor",
        "sec_apps": "App Islands",
        "apps_hint": "Choose which applications get their own island status, icon, per-app volume, and quick actions. Scroll mouse wheel on the island to switch apps.",
        "btn_add_running": "+ From Open Apps",
        "btn_add_exe": "+ Browse .exe",
        "btn_detect_apps": "Auto-Detect",
        "lbl_mode": "Active Mode",
        "chk_auto_focus_switch": "In Smart Auto, surface pinned app on focus",
        "sec_anim": "Spring Physics & Animations",
        "lbl_spring": "Spring Feel",
        "lbl_fps": "Animation Frame Rate",
        "lbl_vis": "Audio Visualizer",
        "vis_bars": "EQ Bars",
        "vis_wave": "Wave",
        "vis_dot": "Pulse Dot",
        "vis_off": "Off",
        "sec_behavior": "Mechanics & Behavior",
        "chk_hover": "Expand on mouse hover",
        "lbl_hover_delay": "Hover Delay",
        "lbl_collapse_delay": "Collapse Delay",
        "chk_fullscreen": "Auto-hide in fullscreen games/videos",
        "chk_idle_dim": "Dim opacity when idle",
        "chk_vol_osd": "Show Volume OSD inside island",
        "chk_track_toast": "Brief toast on track change",
        "chk_autostart": "Start with Windows",
        "lbl_hotkey": "Global Hotkey",
        "lbl_lang": "Language",
        "sec_perf": "Optimization Telemetry",
        "chk_eco": "Max Eco Mode (30 FPS + slower polling)",
        "btn_reset_pos": "Reset Position",
        "btn_close": "Done",
    },
}


def load_config() -> dict[str, Any]:
    cfg = copy.deepcopy(DEFAULT_CONFIG)
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                for k, v in data.items():
                    if k in cfg:
                        cfg[k] = v
        except Exception:
            pass
    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    try:
        CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
        tmp = CONFIG_PATH.with_suffix(".tmp")
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(cfg, f, indent=2, ensure_ascii=False)
        tmp.replace(CONFIG_PATH)
    except Exception:
        pass


def tr(cfg: dict[str, Any], key: str) -> str:
    lang = cfg.get("language", "ru")
    table = STRINGS.get(lang, STRINGS["ru"])
    return table.get(key, STRINGS["en"].get(key, key))

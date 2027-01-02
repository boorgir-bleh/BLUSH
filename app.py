"""
Blush, the desktop app. One file, in five parts:

    settings       what Blush remembers: settings.json, chats.db (SQLite), and the API key in
                   Windows Credential Manager (never in a file). All in %LOCALAPPDATA%\\Blush.
    themes         "midnight" (dark navy) and "paper" (light), pink as the only accent
    setup wizard   the first-run steps: choose an AI, paste and test a key, pick a theme
    settings window  General (theme, AI, model, key) and Developer (chunking, search mode, top k, cutoff, answer length, debug)
    main window    Library and Chats on the left, the chat in the middle, the cited source on the right,
                   plus the Ctrl+K command palette, keyboard shortcuts and toasts

The pipeline itself (loaders, chunking, embeddings, ChromaDB, the LLM) is in core.py.
Slow work (loading the model, indexing, asking the AI) runs in a background thread,
one job at a time, so the window never freezes.

Run it: double-click Blush.bat, or  .venv\\Scripts\\python app.py
"""

import html
import os
import re
import shutil
import sqlite3
import sys
import time
import uuid
from contextlib import closing
from pathlib import Path

from PySide6.QtCore import (QEasingCurve, QEvent, QFileInfo, QObject, QPropertyAnimation, QRunnable, Qt,
                            QThreadPool, QTimer, Signal, Slot)
from PySide6.QtGui import QColor, QFont, QFontDatabase, QKeySequence, QShortcut, QTextCharFormat, QTextCursor
from PySide6.QtWidgets import (QApplication, QComboBox, QFileDialog, QFileIconProvider, QFrame,
                               QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem,
                               QMainWindow, QMenu, QMessageBox, QPushButton, QSplitter,
                               QStackedWidget, QTextBrowser, QVBoxLayout, QWidget)
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import (QButtonGroup, QCheckBox, QDialog, QDialogButtonBox, QDoubleSpinBox,
                               QFormLayout, QGraphicsOpacityEffect, QRadioButton, QSpinBox, QTabWidget,
                               QWizard, QWizardPage)
import keyring
import json

import core
from core import MODEL_NAME, SUPPORTED, build_prompt, load_file


# ============================================================ settings

DATA = Path(os.environ.get("BLUSH_DATA") or Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Blush")
LIBRARY = DATA / "library"          # Blush's own copies of your files
DB = DATA / "db"
SETTINGS_FILE = DATA / "settings.json"
CHATS_DB = DATA / "chats.db"        # chat history (SQLite)
OLD_CHATS_FILE = DATA / "chats.json"   # before 2 Jan 2027: copied into chats.db once, then kept as .bak
KEYRING_SERVICE = os.environ.get("BLUSH_KEYRING", "Blush")

DEFAULTS = {
    "setup_done": False,
    "theme": "dark",
    "provider": "gemini",
    "gemini_model": "gemini-3.5-flash-lite",
    # Developer settings
    "chunking": "parent_child",
    "chunk_size": 800,
    "overlap": 80,
    "search": "vector",
    "top_k": 3,
    "min_score": 0.58,
    "answer_length": "medium",
    "debug": False,
    # Layout: whether the side cards are open (the collapse buttons)
    "left_open": True,
    "right_open": True,
}
SIDE_WIDTH = 300    # both side cards are this wide, so the chat card sits exactly in the middle

GEMINI_MODELS = [               # (model id, label) shown in Settings > General
    ("gemini-3.8-flash", "3.8 Flash: best quality, often busy"),
    ("gemini-3.7-flash", "3.7 Flash"),
    ("gemini-3.6-flash", "3.6 Flash"),
    ("gemini-3.5-flash", "3.5 Flash"),
    ("gemini-3.5-flash-lite", "3.5 Flash-Lite: fast"),
    ("gemini-3.1-flash-lite", "3.1 Flash-Lite: fastest, smallest"),
]

CHUNKING_STRATEGIES = [          # (id, label) shown in Settings > Developer
    ("parent_child", "Parent-child (search small chunks, send the bigger passage)"),
    ("semantic", "Semantic (split where the meaning changes)"),
    ("fixed", "Fixed size with overlap"),
]


def _read_json(path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, json.JSONDecodeError):
        return default


def _write_json(path, data):
    DATA.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    tmp.replace(path)       # write-then-rename, so a crash can't leave half a file


def load_settings() -> dict:
    settings = {**DEFAULTS, **_read_json(SETTINGS_FILE, {})}
    if settings["theme"] not in THEMES:      # e.g. the old "pink" theme
        settings["theme"] = "dark"
    return settings


def save_settings(settings: dict) -> None:
    _write_json(SETTINGS_FILE, settings)


# ---------- chat history: SQLite ----------
# Two tables. Asking a question adds one row to messages, so saving stays just as fast
# however many chats you have (a JSON file had to be rewritten whole every time).
#   chats     id, title, created               one row per chat
#   messages  chat_id, position, data (JSON)   one row per question or answer, in order
# sqlite3 comes with Python. Each call opens a short connection, commits and closes.

def _chat_db():
    DATA.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(CHATS_DB)
    con.execute("CREATE TABLE IF NOT EXISTS chats (id TEXT PRIMARY KEY, title TEXT NOT NULL, created REAL NOT NULL)")
    con.execute("CREATE TABLE IF NOT EXISTS messages (chat_id TEXT NOT NULL, position INTEGER NOT NULL, "
                "data TEXT NOT NULL, PRIMARY KEY (chat_id, position))")
    return con


def load_chats() -> list:
    """Every chat with its messages, newest first. Copies an old chats.json in the first time."""
    with closing(_chat_db()) as con, con:
        if OLD_CHATS_FILE.exists() and not con.execute("SELECT 1 FROM chats LIMIT 1").fetchone():
            for chat in _read_json(OLD_CHATS_FILE, []):
                con.execute("INSERT OR IGNORE INTO chats VALUES (?, ?, ?)", (chat["id"], chat["title"], chat["created"]))
                con.executemany("INSERT OR IGNORE INTO messages VALUES (?, ?, ?)",
                                [(chat["id"], i, json.dumps(m, ensure_ascii=False)) for i, m in enumerate(chat["messages"])])
        if OLD_CHATS_FILE.exists():
            OLD_CHATS_FILE.replace(OLD_CHATS_FILE.with_name("chats.json.bak"))   # keep the old file as a backup
        chats = [{"id": i, "title": title, "created": created, "messages": []}
                 for i, title, created in con.execute("SELECT id, title, created FROM chats ORDER BY created DESC")]
        by_id = {c["id"]: c for c in chats}
        for chat_id, data in con.execute("SELECT chat_id, data FROM messages ORDER BY chat_id, position"):
            if chat_id in by_id:
                by_id[chat_id]["messages"].append(json.loads(data))
    return chats


def add_chat(chat: dict) -> None:
    with closing(_chat_db()) as con, con:
        con.execute("INSERT INTO chats VALUES (?, ?, ?)", (chat["id"], chat["title"], chat["created"]))


def add_message(chat_id: str, position: int, message: dict) -> None:
    with closing(_chat_db()) as con, con:
        con.execute("INSERT OR REPLACE INTO messages VALUES (?, ?, ?)",
                    (chat_id, position, json.dumps(message, ensure_ascii=False)))


def delete_chat_rows(chat_id: str) -> None:
    with closing(_chat_db()) as con, con:
        con.execute("DELETE FROM messages WHERE chat_id = ?", (chat_id,))
        con.execute("DELETE FROM chats WHERE id = ?", (chat_id,))


def get_key(provider: str) -> str | None:
    try:
        return keyring.get_password(KEYRING_SERVICE, provider)
    except Exception:
        return None


def set_key(provider: str, key: str) -> None:
    keyring.set_password(KEYRING_SERVICE, provider, key)


# ============================================================ themes
# Two themes in the same soft style as the website: "Midnight" (dark) and "Paper" (light),
# with pink as the only accent. apply_theme() gives the colours to Qt as a palette (standard
# widgets) and a style sheet (QSS, Qt's CSS). The chat and source panes read the same colours.

THEMES = {
    "dark": {
        "label": "Midnight",
        "bg": "#0c0b10", "panel": "#15131a", "panel_alt": "#1e1b24", "border": "#28242f",
        "text": "#f2edf1", "muted": "#867e8b", "accent": "#ff7aa8", "accent_soft": "rgba(255, 122, 168, 34)",
        "accent_text": "#1a0c12", "user_bubble": "#25212b", "bot_bubble": "#15131a", "highlight": "#5c2a44",
        "success": "#7fd6a8", "danger": "#ff8f8f", "warning": "#f5c77e",
        # the glass chat bar: a see-through fill that is lighter at the top, and a bright edge
        "glass_top": "rgba(255, 255, 255, 20)", "glass_bottom": "rgba(255, 255, 255, 6)",
        "glass_edge": "rgba(255, 255, 255, 34)",
    },
    "light": {
        "label": "Paper",
        "bg": "#f6f3f4", "panel": "#ffffff", "panel_alt": "#f2edf0", "border": "#e8e1e5",
        "text": "#1f1a1d", "muted": "#8e858a", "accent": "#d63f76", "accent_soft": "rgba(214, 63, 118, 26)",
        "accent_text": "#ffffff", "user_bubble": "#efe8ec", "bot_bubble": "#ffffff", "highlight": "#f8d2e0",
        "success": "#23875a", "danger": "#c93b3b", "warning": "#9a6a12",
        "glass_top": "rgba(245, 245, 250, 235)", "glass_bottom": "rgba(236, 236, 242, 190)",
        "glass_edge": "rgba(0, 0, 0, 22)",
    },
}
# One typeface everywhere: Inter (SIL Open Font License, files in fonts/), a close cousin of
# Apple's SF Pro. apply_theme() loads it from the fonts folder the first time.
FONT = '"Inter"'
DISPLAY_FONT = '"Fraunces"'   # a soft serif for the logo and headings only (SIL OFL, fonts/)
FONT_FOLDER = Path(__file__).parent / "fonts"

# The tick in checkboxes and the arrow in drop-downs. Qt style sheets need image files,
# so these two tiny SVGs are written next to settings.json the first time.
ICONS = {
    "check.svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M3.5 8.5l3 3 6-7" '
                 'fill="none" stroke="#ffffff" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
    "chevron.svg": '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16"><path d="M4 6l4 4 4-4" '
                   'fill="none" stroke="#8c96a8" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"/></svg>',
}


def icon_path(name: str) -> str:
    path = DATA / "icons" / name
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(ICONS[name], encoding="utf-8")
    return path.as_posix()


ARROW_PATHS = {"up": "M4 10l4-4 4 4", "down": "M4 6l4 4 4-4", "left": "M10 4l-4 4 4 4", "right": "M6 4l4 4-4 4"}


def arrow_path(direction: str, color: str) -> str:
    """A small scrollbar arrow in the theme's accent colour (one file per colour, so themes don't clash)."""
    path = DATA / "icons" / f"arrow-{direction}-{color.lstrip('#')}.svg"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 16 16">'
                        f'<path d="{ARROW_PATHS[direction]}" fill="none" stroke="{color}" stroke-width="2" '
                        'stroke-linecap="round" stroke-linejoin="round"/></svg>', encoding="utf-8")
    return path.as_posix()


def translucent(hex_color: str, alpha: int) -> str:
    """'#ff7aa8', 120 -> 'rgba(255, 122, 168, 120)' for style sheets."""
    r, g, b = (int(hex_color[i:i + 2], 16) for i in (1, 3, 5))
    return f"rgba({r}, {g}, {b}, {alpha})"


def scrollbar_qss(c: dict) -> str:
    """Rounded, translucent-pink scrollbars with small pink arrows, in both directions."""
    thumb, hover, track = translucent(c["accent"], 90), translucent(c["accent"], 170), translucent(c["accent"], 18)
    css = f"""
    QScrollBar:vertical {{ background: {track}; width: 12px; margin: 14px 0; border: none; border-radius: 6px; }}
    QScrollBar:horizontal {{ background: {track}; height: 12px; margin: 0 14px; border: none; border-radius: 6px; }}
    QScrollBar::handle:vertical {{ background: {thumb}; border-radius: 6px; min-height: 30px; }}
    QScrollBar::handle:horizontal {{ background: {thumb}; border-radius: 6px; min-width: 30px; }}
    QScrollBar::handle:hover, QScrollBar::handle:pressed {{ background: {hover}; }}
    QScrollBar::add-page, QScrollBar::sub-page {{ background: none; }}
    QScrollBar::sub-line:vertical {{ subcontrol-position: top; subcontrol-origin: margin; height: 14px; }}
    QScrollBar::add-line:vertical {{ subcontrol-position: bottom; subcontrol-origin: margin; height: 14px; }}
    QScrollBar::sub-line:horizontal {{ subcontrol-position: left; subcontrol-origin: margin; width: 14px; }}
    QScrollBar::add-line:horizontal {{ subcontrol-position: right; subcontrol-origin: margin; width: 14px; }}
    QScrollBar::add-line, QScrollBar::sub-line {{ background: none; border: none; }}
    """
    for direction in ARROW_PATHS:
        css += f"QScrollBar::{direction}-arrow {{ image: url({arrow_path(direction, c['accent'])}); width: 10px; height: 10px; }}\n"
    return css


def corner_path(corner: str, color: str, r: int = 12) -> str:
    """A filled quarter circle for one corner of a chat bubble. Qt's rich text has no
    border-radius, so each bubble is a 3x3 table with these four images in its corners."""
    shapes = {"tl": f"M{r} 0A{r} {r} 0 0 0 0 {r}L{r} {r}Z", "tr": f"M0 0A{r} {r} 0 0 1 {r} {r}L0 {r}Z",
              "bl": f"M0 0A{r} {r} 0 0 0 {r} {r}L{r} 0Z", "br": f"M{r} 0A{r} {r} 0 0 1 0 {r}L0 0Z"}
    path = DATA / "icons" / f"corner-{corner}-{color.lstrip('#')}.svg"
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'<svg xmlns="http://www.w3.org/2000/svg" width="{r}" height="{r}" viewBox="0 0 {r} {r}">'
                        f'<path d="{shapes[corner]}" fill="{color}"/></svg>', encoding="utf-8")
    return path.as_posix()


MD_HEADING = re.compile(r"^(#{1,6})\s+")


def pretty_location(location: str) -> str:
    """"section 'Blush on the web'" -> "Blush on the web"; "page 3" stays "page 3"."""
    m = re.fullmatch(r"section '(.*)'", location)
    return m.group(1) if m else location


def markdown_spans(text: str, headings: bool = True):
    """Markdown's **bold** and # headings, without the symbols. Returns the clean text plus
    the (start, end) of each bold part and (start, end, level) of each heading line,
    so the source pane can show the formatting and still find the cited chunk."""
    lines, bold, heads, pos = [], [], [], 0
    for line in text.split("\n"):
        m = MD_HEADING.match(line) if headings else None
        if m:
            line = line[m.end():]
        pieces = line.split("**")
        clean = ""
        for i, piece in enumerate(pieces):
            if i % 2 and i < len(pieces) - 1 and piece:     # between a pair of **
                bold.append((pos + len(clean), pos + len(clean) + len(piece)))
            clean += piece
        if m and clean:
            heads.append((pos, pos + len(clean), len(m.group(1))))
        lines.append(clean)
        pos += len(clean) + 1
    return "\n".join(lines), bold, heads


def markdown_html(escaped: str) -> str:
    """An answer from the AI, already HTML-escaped: **bold**, # headings and * bullets
    become real formatting instead of showing the symbols."""
    out = []
    for line in escaped.split("\n"):
        line = re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", line)
        m = MD_HEADING.match(line)
        if m:
            line = f'<span style="font-size:11pt; font-weight:700">{line[m.end():]}</span>'
        else:
            line = re.sub(r"^(\s*)[*-]\s+", r"\1• ", line)
        out.append(line)
    return "<br>".join(out)


def stylesheet(c: dict) -> str:
    return f"""
    QWidget {{ font-family: {FONT}; font-size: 10pt; color: {c['text']}; }}
    QMainWindow, QDialog, QWizard, QWizardPage {{ background: {c['bg']}; }}
    QFrame#panel {{ background: {c['panel']}; border: none; border-radius: 20px; }}
    QFrame#hero {{ background: {c['panel_alt']}; border: none; border-radius: 18px; }}
    QLabel#heroTitle {{ font-size: 18pt; font-weight: 700; }}
    QFrame#divider {{ background: {c['border']}; border: none; }}
    QFrame#askbar {{ border: 1px solid {c['glass_edge']}; border-radius: 26px;
        background: qlineargradient(x1:0, y1:0, x2:0, y2:1, stop:0 {c['glass_top']}, stop:1 {c['glass_bottom']}); }}
    QLabel#title {{ font-family: {DISPLAY_FONT}; font-size: 19pt; font-weight: 600; }}
    QLabel#subtitle {{ color: {c['muted']}; font-size: 9pt; }}
    QLabel#heading {{ font-family: {DISPLAY_FONT}; font-size: 12pt; font-weight: 600; }}
    QLabel#hint {{ color: {c['muted']}; font-size: 9pt; }}
    QTextBrowser, QListWidget {{ background: transparent; border: none; }}
    QListWidget::item {{ padding: 7px 6px; border-radius: 8px; }}
    QListWidget::item:selected {{ background: {c['panel_alt']}; color: {c['text']}; }}
    QListWidget::item:hover {{ background: {c['panel_alt']}; }}
    QLineEdit, QComboBox {{
        background: {c['panel_alt']}; border: 1px solid transparent; border-radius: 10px; padding: 7px 10px; }}
    QLineEdit:focus, QComboBox:focus {{ border: 1px solid {c['accent']}; }}
    QComboBox::drop-down {{ border: none; width: 24px; }}
    QComboBox::down-arrow {{ image: url("{icon_path('chevron.svg')}"); width: 14px; height: 14px; }}
    QComboBox QAbstractItemView {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 8px;
        selection-background-color: {c['accent']}; selection-color: {c['accent_text']}; }}
    QSpinBox, QDoubleSpinBox {{ min-height: 26px; }}
    QLineEdit#ask {{ padding: 8px 0; font-size: 10.5pt; border: none; background: transparent; }}
    QLineEdit#ask:focus {{ border: none; }}
    QPushButton {{ font-size: 9.5pt; font-weight: 500; background: {c['panel_alt']}; border: none;
        border-radius: 10px; padding: 8px 14px; }}
    QPushButton:hover {{ background: {c['border']}; }}
    QPushButton:disabled {{ color: {c['muted']}; }}
    QPushButton#primary {{ background: {c['accent']}; color: {c['accent_text']}; }}
    QPushButton#primary:hover {{ background: {c['accent']}; border: 1px solid {c['glass_edge']}; }}
    QPushButton#primary:disabled {{ background: {c['panel_alt']}; color: {c['muted']}; }}
    QPushButton#pill {{ border-radius: 14px; padding: 8px 12px; min-height: 18px; background: {c['panel_alt']}; }}
    QPushButton#pill:hover {{ background: {c['border']}; }}
    QPushButton#icon {{ background: transparent; border-radius: 14px; padding: 0; font-size: 14pt; color: {c['muted']}; }}
    QPushButton#icon:hover {{ background: {c['panel_alt']}; color: {c['text']}; }}
    QCheckBox {{ color: {c['muted']}; spacing: 8px; }}
    QPushButton#send {{ background: {c['accent']}; color: {c['accent_text']}; border-radius: 20px;
        font-size: 13pt; font-weight: 600; padding: 0; }}
    QPushButton#send:disabled {{ background: {c['panel_alt']}; color: {c['muted']}; }}
    QPushButton#ghost {{ background: transparent; border: none; color: {c['muted']}; padding: 4px 8px; }}
    QPushButton#ghost:hover {{ color: {c['accent']}; }}
    QTabWidget::pane {{ border: none; border-radius: 12px; background: {c['panel']}; }}
    QTabBar::tab {{ background: transparent; padding: 8px 16px; color: {c['muted']}; font-weight: 500; }}
    QTabBar::tab:selected {{ color: {c['accent']}; border-bottom: 2px solid {c['accent']}; }}
    QListWidget::indicator, QCheckBox::indicator {{ width: 16px; height: 16px; border-radius: 5px;
        border: 1.5px solid {c['muted']}; background: {c['panel']}; }}
    QListWidget::indicator:checked, QCheckBox::indicator:checked {{
        background: {c['accent']}; border: 1.5px solid {c['accent']}; image: url("{icon_path('check.svg')}"); }}
    QSplitter::handle {{ background: transparent; }}
    QStatusBar {{ color: {c['muted']}; font-size: 8.5pt; }}
    QPushButton:focus, QCheckBox:focus {{ border: 1px solid {c['accent']}; }}
    QPushButton#cmd {{ background: transparent; border: 1px solid {c['border']}; color: {c['muted']}; }}
    QPushButton#cmd:hover {{ background: {c['panel_alt']}; color: {c['text']}; }}
    QLabel#warn {{ color: {c['warning']}; font-size: 9pt; }}
    QLabel#toast {{ background: {c['panel_alt']}; border: 1px solid {c['border']}; border-radius: 14px;
        padding: 7px 16px; font-size: 9.5pt; }}
    QFrame#paletteCard {{ background: {c['panel']}; border: 1px solid {c['border']}; border-radius: 16px; }}
    QFrame#paletteCard QLineEdit {{ background: transparent; border: none; border-bottom: 1px solid {c['border']};
        border-radius: 0; padding: 12px 14px; font-size: 11pt; }}
    QFrame#paletteCard QListWidget::item {{ padding: 9px 10px; }}
    QFrame#paletteCard QListWidget::item:selected {{ background: {c['accent_soft']}; color: {c['text']}; }}
    """ + scrollbar_qss(c)


def palette(c: dict) -> QPalette:
    p = QPalette()
    for role, key in [(QPalette.Window, "bg"), (QPalette.Base, "panel_alt"), (QPalette.AlternateBase, "panel"),
                      (QPalette.Text, "text"), (QPalette.WindowText, "text"), (QPalette.ButtonText, "text"),
                      (QPalette.Button, "panel_alt"), (QPalette.Highlight, "accent"),
                      (QPalette.HighlightedText, "accent_text"), (QPalette.Link, "accent"),
                      (QPalette.ToolTipBase, "panel"), (QPalette.ToolTipText, "text"),
                      (QPalette.PlaceholderText, "muted")]:
        p.setColor(role, QColor(c[key]))
    return p


def apply_theme(app, name: str) -> dict:
    c = THEMES.get(name, THEMES["dark"])
    # Fusion is a plain style that follows our palette. Set it only once: replacing the
    # style while widgets are on screen (e.g. a drop-down that is closing) crashes Qt.
    if not app.property("blush_styled"):
        app.setStyle("Fusion")
        app.setProperty("blush_styled", True)
        for ttf in [*FONT_FOLDER.glob("Inter-*.ttf"), FONT_FOLDER / "Fraunces.ttf"]:   # bundled: same look on every PC
            QFontDatabase.addApplicationFont(str(ttf))
        app.setFont(QFont("Inter", 10))
    app.setPalette(palette(c))
    app.setStyleSheet(stylesheet(c))
    return c


# ============================================================ setup wizard (first run)

PROVIDERS = {
    "gemini": {
        "name": "Google Gemini",
        "blurb": "Free tier, no card needed. Google may use what you send to improve its products, "
                 "and there are daily limits.",
        "steps": 'Go to <a href="https://aistudio.google.com/apikey">aistudio.google.com/apikey</a>, '
                 "sign in with a Google account, click <b>Create API key</b>, and copy it.",
    },
    "claude": {
        "name": "Anthropic Claude",
        "blurb": "Paid: you buy API credit in advance. Higher quality answers.",
        "steps": 'Go to <a href="https://platform.claude.com">platform.claude.com</a>, add credit under '
                 "Billing, then create a key under <b>API keys</b> and copy it.",
    },
}


def label(text, name=None, wrap=True):
    lab = QLabel(text)
    lab.setWordWrap(wrap)
    lab.setTextFormat(Qt.RichText)
    lab.setOpenExternalLinks(True)
    if name:
        lab.setObjectName(name)
    return lab


class WelcomePage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Welcome to Blush")
        lay = QVBoxLayout(self)
        lay.addWidget(label("<b>Brain Library for Understanding Stored Handouts</b>"))
        lay.addWidget(label(
            "Add your documents (PDF, Word, PowerPoint, Excel, text) and ask questions about them. "
            "Blush finds the right passages and an AI writes the answer, showing where it came from."))
        lay.addWidget(label(
            "<b>Privacy:</b> your documents stay on this computer. Only your question and the few "
            "passages that match it are sent to the AI service you choose next.", "hint"))
        lay.addStretch()


class ProviderPage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Choose your AI")
        self.setSubTitle("This writes the answers. You can change it later in Settings.")
        lay = QVBoxLayout(self)
        self.group = QButtonGroup(self)
        for pid, info in PROVIDERS.items():
            rb = QRadioButton(info["name"])
            rb.setProperty("pid", pid)
            rb.setChecked(pid == "gemini")
            self.group.addButton(rb)
            lay.addWidget(rb)
            blurb = label(info["blurb"], "hint")
            blurb.setContentsMargins(24, 0, 0, 10)
            lay.addWidget(blurb)
        lay.addStretch()

    def provider(self):
        return self.group.checkedButton().property("pid")


class KeyPage(QWizardPage):
    def __init__(self, run_job):
        super().__init__()
        self.run_job = run_job
        self.setTitle("Your API key")
        self.setSubTitle("A key is like a password that lets Blush use the AI on your account.")
        lay = QVBoxLayout(self)
        self.steps = label("")
        lay.addWidget(self.steps)
        row = QHBoxLayout()
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.key.setPlaceholderText("Paste your key here")
        self.key.textChanged.connect(self.key_changed)
        show = QCheckBox("Show")
        show.toggled.connect(lambda on: self.key.setEchoMode(QLineEdit.Normal if on else QLineEdit.Password))
        row.addWidget(self.key)
        row.addWidget(show)
        lay.addLayout(row)
        test_row = QHBoxLayout()
        self.test_btn = QPushButton("Test key")
        self.test_btn.clicked.connect(self.test)
        self.result = label("", "hint")
        test_row.addWidget(self.test_btn)
        test_row.addWidget(self.result, 1)
        lay.addLayout(test_row)
        self.skip = QCheckBox("Skip for now (Blush will show matching passages but not write answers)")
        self.skip.toggled.connect(self.completeChanged)
        lay.addWidget(self.skip)
        lay.addWidget(label("Keep your key private: never paste it into chats, emails or screenshots. "
                            "Blush stores it in Windows Credential Manager, not in a file.", "hint"))
        lay.addStretch()

    def initializePage(self):
        self.provider = self.wizard().page(1).provider()
        self.steps.setText(PROVIDERS[self.provider]["steps"])
        self.result.setText("")

    def key_changed(self):
        self.result.setText("")
        self.completeChanged.emit()

    def isComplete(self):
        return bool(self.key.text().strip()) or self.skip.isChecked()

    def test(self):
        key = self.key.text().strip()
        if not key:
            return
        self.test_btn.setEnabled(False)
        self.result.setText("Testing… (a few seconds)")

        def check():
            core.use(self.provider, key)
            core.test_key()
            return True

        def ok(_):
            self.test_btn.setEnabled(True)
            self.result.setText("✔ The key works.")

        def bad(message):
            self.test_btn.setEnabled(True)
            self.result.setText(f"✘ {message}")

        self.run_job(check, done=ok, failed=bad)


class ThemePage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("Pick a look")
        self.setSubTitle("You'll see it change as you click. You can switch any time from the top bar.")
        lay = QVBoxLayout(self)
        self.group = QButtonGroup(self)
        for name, text in [(n, t["label"]) for n, t in THEMES.items()]:
            rb = QRadioButton(text)
            rb.setProperty("theme", name)
            rb.setChecked(name == "dark")
            rb.toggled.connect(lambda on, n=name: on and apply_theme(QApplication.instance(), n))
            self.group.addButton(rb)
            lay.addWidget(rb)
        lay.addStretch()

    def theme(self):
        return self.group.checkedButton().property("theme")


class DonePage(QWizardPage):
    def __init__(self):
        super().__init__()
        self.setTitle("All set")
        lay = QVBoxLayout(self)
        lay.addWidget(label("Next: drag some documents onto the Blush window, or click <b>Add files</b>. "
                            "Then ask a question. Click a [chunk] in an answer to see where it came from."))
        lay.addStretch()


class SetupWizard(QWizard):
    def __init__(self, run_job, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Set up Blush")
        self.setWizardStyle(QWizard.ModernStyle)
        self.resize(620, 460)
        self.provider_page = ProviderPage()
        self.key_page = KeyPage(run_job)
        self.theme_page = ThemePage()
        for page in (WelcomePage(), self.provider_page, self.key_page, self.theme_page, DonePage()):
            self.addPage(page)

    def results(self):
        key = "" if self.key_page.skip.isChecked() else self.key_page.key.text().strip()
        return {"provider": self.provider_page.provider(), "key": key, "theme": self.theme_page.theme()}


# ============================================================ settings window

def hint(text):
    lab = QLabel(text)
    lab.setObjectName("hint")
    lab.setWordWrap(True)
    return lab


class SettingsDialog(QDialog):
    def __init__(self, settings: dict, has_key: dict, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Blush settings")
        self.resize(520, 480)
        tabs = QTabWidget()

        # ---- General ----
        general = QWidget()
        g = QFormLayout(general)
        self.theme = QComboBox()
        for name, t in THEMES.items():
            self.theme.addItem(t["label"], name)
        self.theme.setCurrentIndex(self.theme.findData(settings["theme"]))
        g.addRow("Theme", self.theme)
        self.provider = QComboBox()
        for pid, info in PROVIDERS.items():
            self.provider.addItem(info["name"], pid)
        self.provider.setCurrentIndex(self.provider.findData(settings["provider"]))
        g.addRow("AI provider", self.provider)
        self.gemini_model = QComboBox()
        for mid, text in GEMINI_MODELS:
            self.gemini_model.addItem(text, mid)
        self.gemini_model.setCurrentIndex(max(0, self.gemini_model.findData(settings["gemini_model"])))
        g.addRow("Gemini model", self.gemini_model)
        g.addRow("", hint("If answers are slow or time out, pick a lighter model. Bigger models are more careful."))
        self.key = QLineEdit()
        self.key.setEchoMode(QLineEdit.Password)
        self.has_key = has_key
        self.provider.currentIndexChanged.connect(self.update_key_hint)
        g.addRow("New API key", self.key)
        self.key_hint = hint("")
        g.addRow("", self.key_hint)
        self.update_key_hint()
        tabs.addTab(general, "General")

        # ---- Developer ----
        dev = QWidget()
        d = QFormLayout(dev)
        self.chunking = QComboBox()
        for sid, text in CHUNKING_STRATEGIES:
            self.chunking.addItem(text, sid)
        self.chunking.setCurrentIndex(max(0, self.chunking.findData(settings["chunking"])))
        d.addRow("Chunking strategy", self.chunking)
        self.chunk_size = QSpinBox()
        self.chunk_size.setRange(100, 4000)
        self.chunk_size.setSingleStep(50)
        self.chunk_size.setSuffix(" characters")
        self.chunk_size.setValue(settings["chunk_size"])
        d.addRow("Chunk size", self.chunk_size)
        self.overlap = QSpinBox()
        self.overlap.setRange(0, 1000)
        self.overlap.setSingleStep(10)
        self.overlap.setSuffix(" characters")
        self.overlap.setValue(settings["overlap"])
        d.addRow("Overlap", self.overlap)
        self.search = QComboBox()
        self.search.addItem("Meaning only (embeddings)", "vector")
        self.search.addItem("Hybrid (meaning + keywords, BM25)", "hybrid")
        self.search.setCurrentIndex(max(0, self.search.findData(settings["search"])))
        d.addRow("Search", self.search)
        self.top_k = QSpinBox()
        self.top_k.setRange(1, 20)
        self.top_k.setValue(settings["top_k"])
        d.addRow("Top k (chunks sent to the AI)", self.top_k)
        self.min_score = QDoubleSpinBox()
        self.min_score.setRange(0.0, 1.0)
        self.min_score.setSingleStep(0.01)
        self.min_score.setDecimals(2)
        self.min_score.setValue(settings["min_score"])
        d.addRow("Minimum score (cutoff)", self.min_score)
        self.answer_length = QComboBox()
        for lid, text in [("short", "Short (2 or 3 sentences)"), ("medium", "Medium (1 or 2 paragraphs)"),
                          ("long", "Long (3 to 5 paragraphs)")]:
            self.answer_length.addItem(text, lid)
        self.answer_length.setCurrentIndex(max(0, self.answer_length.findData(settings["answer_length"])))
        d.addRow("Answer length", self.answer_length)
        self.debug = QCheckBox("Show retrieved chunks and scores under each answer")
        self.debug.setChecked(settings["debug"])
        d.addRow("Debug view", self.debug)
        self.error = hint("")
        d.addRow("", self.error)
        d.addRow("", hint("Changing chunking, chunk size or overlap re-indexes every file. "
                          "Measured best on the samples (Step 7): parent-child, 800 / 80, meaning-only search, top k 3, cutoff 0.58."))
        tabs.addTab(dev, "Developer")

        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.accepted.connect(self.check_and_accept)
        buttons.rejected.connect(self.reject)
        lay = QVBoxLayout(self)
        lay.addWidget(tabs)
        lay.addWidget(buttons)

    def update_key_hint(self):
        pid = self.provider.currentData()
        self.key_hint.setText("A key is saved. Leave empty to keep it." if self.has_key.get(pid)
                              else "No key saved for this provider yet. Paste one to get answers.")

    def check_and_accept(self):
        if self.overlap.value() >= self.chunk_size.value():
            self.error.setText("Overlap must be smaller than the chunk size.")
            return
        self.accept()

    def values(self) -> dict:
        return {
            "theme": self.theme.currentData(), "provider": self.provider.currentData(),
            "gemini_model": self.gemini_model.currentData(),
            "chunking": self.chunking.currentData(), "chunk_size": self.chunk_size.value(),
            "overlap": self.overlap.value(), "search": self.search.currentData(), "top_k": self.top_k.value(),
            "min_score": round(self.min_score.value(), 2), "debug": self.debug.isChecked(),
            "answer_length": self.answer_length.currentData(),
        }

    def new_key(self) -> str:
        return self.key.text().strip()


# ============================================================ main window

# ---------- background jobs ----------

class JobSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


class Job(QRunnable):
    """Runs fn(*args) in a background thread, then emits done(result) or failed(message)."""

    def __init__(self, fn, *args):
        super().__init__()
        self.fn, self.args, self.signals = fn, args, JobSignals()

    def run(self):
        try:
            self.signals.done.emit(self.fn(*self.args))
        except Exception as e:                  # show any error in the app instead of crashing
            self.signals.failed.emit(str(e) or type(e).__name__)


class Relay(QObject):
    """Lives in the main thread. Signals connected to its methods are delivered there,
    which matters: only the main thread may touch the window. (A plain lambda would
    run in the background thread and freeze the app.)"""

    def __init__(self, done, failed, forget):
        super().__init__()
        self._done, self._failed, self._forget = done, failed, forget

    @Slot(object)
    def on_done(self, result):
        self._forget(self)
        self._done(result)

    @Slot(str)
    def on_failed(self, message):
        self._forget(self)
        self._failed(message)


def panel():
    frame = QFrame()
    frame.setObjectName("panel")              # styled as a rounded card by the theme
    lay = QVBoxLayout(frame)
    lay.setContentsMargins(14, 12, 14, 12)
    return frame, lay


def text_label(text, name=None):
    lab = QLabel(text)
    if name:
        lab.setObjectName(name)
    lab.setWordWrap(True)
    return lab


def animations_on() -> bool:
    """False if Windows' "Animation effects" setting is off (the desktop version of the
    browser's prefers-reduced-motion). Other systems: on."""
    if sys.platform != "win32":
        return True
    import ctypes
    enabled = ctypes.c_int(1)                                           # a Windows BOOL is 4 bytes
    ctypes.windll.user32.SystemParametersInfoW(0x1042, 0, ctypes.byref(enabled), 0)   # SPI_GETCLIENTAREAANIMATION
    return bool(enabled.value)


def tabular(widget):
    """Digits of equal width, so counts like "3 of 12" don't jiggle as they change."""
    f = widget.font()
    f.setFeature(QFont.Tag.fromString("tnum"), 1)
    widget.setFont(f)
    return widget


class Toast(QLabel):
    """A short message that floats above the chat bar, then fades away.
    kind: info | success | error (the coloured dot in front)."""

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("toast")
        self.setTextFormat(Qt.RichText)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.effect = QGraphicsOpacityEffect(self)
        self.setGraphicsEffect(self.effect)
        self.fade = QPropertyAnimation(self.effect, b"opacity", self)
        self.fade.setEasingCurve(QEasingCurve.OutCubic)
        self.fade.finished.connect(lambda: self.effect.opacity() < 0.01 and self.hide())
        self.timer = QTimer(self, singleShot=True, timeout=lambda: self.animate(0))
        self.hide()

    def show_message(self, text, kind, colors, anchor):
        dot = {"success": colors["success"], "error": colors["danger"]}.get(kind, colors["accent"])
        self.setText(f'<span style="color:{dot}">●</span>&nbsp;&nbsp;{html.escape(text)}')
        self.adjustSize()
        # centred just above the chat bar (anchor)
        top_left = anchor.mapTo(self.parentWidget(), anchor.rect().topLeft())
        self.move(top_left.x() + (anchor.width() - self.width()) // 2, top_left.y() - self.height() - 12)
        self.show()
        self.raise_()
        self.animate(1)
        self.timer.start(7000 if kind == "error" else 4000)

    def animate(self, to):
        self.fade.stop()
        if not animations_on():
            self.effect.setOpacity(to)
            self.setVisible(bool(to))
            return
        self.fade.setDuration(200)
        self.fade.setStartValue(self.effect.opacity() if self.isVisible() else 0.0)
        self.fade.setEndValue(float(to))
        self.fade.start()


class CommandPalette(QDialog):
    """Ctrl+K: a searchable list of everything Blush can do. Type to filter,
    arrows to move, Enter to run, Esc to close."""

    def __init__(self, commands, parent):
        super().__init__(parent, Qt.FramelessWindowHint | Qt.Dialog)
        self.setAttribute(Qt.WA_TranslucentBackground)   # the window is see-through; the card inside
        self.commands = commands                          # draws the rounded box
        self.setFixedWidth(560)
        card = QFrame()
        card.setObjectName("paletteCard")
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(card)
        lay = QVBoxLayout(card)
        lay.setContentsMargins(1, 1, 1, 8)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Type a command…")
        self.search.textChanged.connect(self.fill)
        self.search.installEventFilter(self)
        self.list = QListWidget()
        self.list.setFocusPolicy(Qt.NoFocus)
        self.list.itemClicked.connect(lambda _item: self.run())
        self.list.setMinimumHeight(320)
        lay.addWidget(self.search)
        lay.addWidget(self.list)
        lay.addWidget(text_label("  ↑ ↓ move    Enter run    Esc close", "hint"))
        self.fill()

    def fill(self):
        words = self.search.text().lower().split()
        self.list.clear()
        for group, name, keys, fn in self.commands:
            if all(w in f"{group} {name}".lower() for w in words):
                item = QListWidgetItem(f"{name}" + (f"      {keys}" if keys else ""))
                item.setData(Qt.UserRole, fn)
                item.setToolTip(group)
                self.list.addItem(item)
        self.list.setCurrentRow(0)

    def eventFilter(self, obj, event):
        if obj is self.search and event.type() == QEvent.KeyPress:
            step = {Qt.Key_Down: 1, Qt.Key_Up: -1}.get(event.key())
            if step and self.list.count():
                self.list.setCurrentRow((self.list.currentRow() + step) % self.list.count())
                return True
            if event.key() in (Qt.Key_Return, Qt.Key_Enter):
                self.run()
                return True
        return super().eventFilter(obj, event)

    def run(self):
        item = self.list.currentItem()
        self.accept()
        if item:
            QTimer.singleShot(0, item.data(Qt.UserRole))   # after the palette has closed


# ---------- the window ----------

class BlushWindow(QMainWindow):
    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        self.colors = THEMES.get(settings["theme"], THEMES["dark"])
        self.setWindowTitle("Blush")
        self.resize(1360, 800)
        self.setAcceptDrops(True)

        self.embedder = None
        self.collection = None
        self.busy = False
        self.current_citation = None               # (message index, chunk number) shown on the right
        self.chats = load_chats()
        self.chat_index = None                     # which chat is open
        self.notes = []                            # short-lived messages, not saved
        self.relays = set()
        self.pool = QThreadPool()
        self.pool.setMaxThreadCount(1)             # the model and database aren't shared between threads

        # Three cards side by side: library | chat | source. The side cards have the same
        # width, so the chat is centred. Collapsing a side card leaves a slim rail with a button.
        root = QWidget()
        outer = QVBoxLayout(root)
        outer.setContentsMargins(16, 12, 16, 4)
        outer.setSpacing(12)
        outer.addLayout(self.build_top_bar())
        cards = QHBoxLayout()
        cards.setSpacing(12)
        self.left_card, self.source_card = self.build_left(), self.build_source()
        self.left_rail = self.build_rail("›", "Show the library", lambda: self.show_side("left", True))
        self.right_rail = self.build_rail("‹", "Show the source", lambda: self.show_side("right", True))
        for card in (self.left_card, self.source_card):
            card.setFixedWidth(SIDE_WIDTH)
        for w, stretch in [(self.left_rail, 0), (self.left_card, 0), (self.build_chat(), 1),
                           (self.source_card, 0), (self.right_rail, 0)]:
            cards.addWidget(w, stretch)
        outer.addLayout(cards, 1)
        self.setCentralWidget(root)
        self.toast_label = Toast(root)
        self.toast_after_index = None              # a message to show when indexing finishes
        for keys, fn in [("Ctrl+K", self.open_palette), ("Ctrl+N", lambda: self.open_chat(None)),
                         ("Ctrl+O", self.pick_files), ("Ctrl+,", self.open_settings),
                         ("Ctrl+L", self.question.setFocus), ("Ctrl+[", lambda: self.toggle_side("left")),
                         ("Ctrl+]", lambda: self.toggle_side("right"))]:
            QShortcut(QKeySequence(keys), self, fn)
        for button in root.findChildren(QPushButton):   # focus ring only when you use Tab, not on click
            button.setFocusPolicy(Qt.TabFocus)
        self.show_side("left", self.settings["left_open"], save=False)
        self.show_side("right", self.settings["right_open"], save=False)

        self.refresh_chat_list()
        self.open_chat(0 if self.chats else None)
        self.set_busy(True, "Loading the embedding model (the first time can take a minute)…")
        self.run_job(self.startup, done=self.after_index)

    # ----- building the panes -----

    def build_top_bar(self):
        bar = QHBoxLayout()
        self.brand = title = text_label("", "title")
        title.setWordWrap(False)
        self.paint_brand()
        subtitle = text_label("Brain Library for Understanding Stored Handouts", "subtitle")
        subtitle.setWordWrap(False)
        bar.addWidget(title)
        bar.addSpacing(10)
        bar.addWidget(subtitle, 0, Qt.AlignBottom)
        bar.addStretch()
        # (2 Jan) no Commands button: Ctrl+K still opens the palette for keyboard users
        settings_btn = QPushButton("Settings")            # the theme is in here too
        settings_btn.setToolTip("Settings (Ctrl+,)")
        settings_btn.clicked.connect(self.open_settings)
        bar.addWidget(settings_btn)
        return bar

    def card_head(self, title, collapse_text=None, collapse_tip="", on_collapse=None):
        """A card's heading row: title on the left, optional collapse button on the right."""
        head = QHBoxLayout()
        head.addWidget(text_label(title, "heading"))
        head.addStretch()
        if collapse_text:
            btn = QPushButton(collapse_text)
            btn.setObjectName("icon")
            btn.setToolTip(collapse_tip)
            btn.setFixedSize(30, 30)
            btn.clicked.connect(on_collapse)
            head.addWidget(btn)
        return head

    def build_rail(self, arrow, tip, on_click):
        rail = QFrame()
        rail.setObjectName("panel")
        rail.setFixedWidth(44)
        lay = QVBoxLayout(rail)
        lay.setContentsMargins(6, 12, 6, 12)
        btn = QPushButton(arrow)
        btn.setObjectName("icon")
        btn.setToolTip(tip)
        btn.setFixedSize(30, 30)
        btn.clicked.connect(on_click)
        lay.addWidget(btn, 0, Qt.AlignHCenter)
        lay.addStretch()
        return rail

    def build_left(self):
        card, lay = panel()
        lay.setSpacing(10)
        head = self.card_head("Library", "‹", "Hide the library", lambda: self.show_side("left", False))
        self.library_count = tabular(text_label("", "hint"))
        self.library_count.setWordWrap(False)         # "3 files" stays on one line next to the title
        head.insertWidget(1, self.library_count)
        head.insertSpacing(1, 8)
        lay.addLayout(head)

        row = QHBoxLayout()
        add_btn = QPushButton("+  Add files")
        add_btn.setObjectName("pill")
        add_btn.clicked.connect(self.pick_files)
        remove_btn = QPushButton("Remove")
        remove_btn.setObjectName("pill")
        remove_btn.clicked.connect(self.remove_selected)
        row.addWidget(add_btn, 1)
        row.addWidget(remove_btn, 1)
        lay.addLayout(row)

        self.select_all = QCheckBox("Select all")
        self.select_all.clicked.connect(self.toggle_all)
        self.select_all.setContentsMargins(6, 0, 0, 0)
        lay.addWidget(self.select_all)

        self.library = QListWidget()
        self.library.setContextMenuPolicy(Qt.CustomContextMenu)
        self.library.customContextMenuRequested.connect(self.library_menu)
        self.library.itemChanged.connect(lambda _item: self.update_counts())
        empty = text_label("Drop files here\n\nPDF · Word · PowerPoint · Excel · CSV · Text · Markdown", "hint")
        empty.setAlignment(Qt.AlignCenter)
        self.library_stack = QStackedWidget()
        self.library_stack.addWidget(empty)
        self.library_stack.addWidget(self.library)
        lay.addWidget(self.library_stack, 3)

        line = QFrame()
        line.setObjectName("divider")
        line.setFixedHeight(1)
        lay.addWidget(line)

        head = QHBoxLayout()
        head.addWidget(text_label("Chats", "heading"))
        head.addStretch()
        new_btn = QPushButton("+ New chat")
        new_btn.setObjectName("ghost")
        new_btn.clicked.connect(lambda: self.open_chat(None))
        head.addWidget(new_btn)
        lay.addLayout(head)
        self.chat_list = QListWidget()
        self.chat_list.itemClicked.connect(lambda item: self.open_chat(item.data(Qt.UserRole)))
        self.chat_list.setContextMenuPolicy(Qt.CustomContextMenu)
        self.chat_list.customContextMenuRequested.connect(self.chat_menu)
        lay.addWidget(self.chat_list, 2)
        return card

    def build_chat(self):
        card, lay = panel()
        lay.setContentsMargins(20, 16, 20, 16)
        lay.setSpacing(12)
        hero = QFrame()                              # the header card: chat title and sources
        hero.setObjectName("hero")
        hero_lay = QVBoxLayout(hero)
        hero_lay.setContentsMargins(22, 18, 22, 18)
        hero_lay.setSpacing(4)
        self.chat_title = text_label("New chat", "heroTitle")
        self.chat_meta = tabular(text_label("", "hint"))
        hero_lay.addWidget(self.chat_title)
        hero_lay.addWidget(self.chat_meta)
        lay.addWidget(hero)
        hero.setVisible(False)       # 2 Jan: header hidden so the chat has the room; the labels stay for the code

        self.chat = QTextBrowser()
        self.chat.setOpenLinks(False)              # citation clicks are handled by open_citation
        self.chat.anchorClicked.connect(lambda url: self.open_citation(*map(int, url.toString().split(":")[1:])))
        lay.addWidget(self.chat, 1)

        bar = QFrame()                               # the floating pill chat bar
        bar.setObjectName("askbar")
        bar_lay = QHBoxLayout(bar)
        bar_lay.setContentsMargins(18, 6, 6, 6)
        bar_lay.setSpacing(8)
        self.question = QLineEdit()
        self.question.setObjectName("ask")
        self.question.setPlaceholderText("Ask about your documents")
        self.question.returnPressed.connect(self.ask)
        self.question.textChanged.connect(lambda _text: self.validate_ask())
        self.sources_label = tabular(text_label("", "hint"))
        self.sources_label.setWordWrap(False)
        self.send_btn = QPushButton("↑")
        self.send_btn.setObjectName("send")
        self.send_btn.setToolTip("Ask (Enter)")
        self.send_btn.setFixedSize(40, 40)
        self.send_btn.clicked.connect(self.ask)
        bar_lay.addWidget(self.question, 1)
        bar_lay.addWidget(self.sources_label)
        bar_lay.addWidget(self.send_btn)
        lay.addWidget(bar)
        self.ask_bar = bar
        self.ask_hint = text_label("", "hint")           # inline guidance under the chat bar
        self.ask_hint.setAlignment(Qt.AlignCenter)
        lay.addWidget(self.ask_hint)
        return card

    def build_source(self):
        card, lay = panel()
        lay.addLayout(self.card_head("Source", "›", "Hide the source", lambda: self.show_side("right", False)))
        self.source_where = text_label("Click a citation number in an answer to see where it came from.", "hint")
        lay.addWidget(self.source_where)
        self.source = QTextBrowser()
        lay.addWidget(self.source, 1)
        return card

    def show_side(self, side, visible, save=True):
        card, rail = (self.left_card, self.left_rail) if side == "left" else (self.source_card, self.right_rail)
        card.setVisible(visible)
        rail.setVisible(not visible)
        self.settings[f"{side}_open"] = visible
        if save:
            save_settings(self.settings)

    def toggle_side(self, side):
        card = self.left_card if side == "left" else self.source_card
        self.show_side(side, not card.isVisible())

    def paint_brand(self):
        self.brand.setText(f'blush<span style="color:{self.colors["accent"]}">.</span>')

    def toast(self, text, kind="info"):
        self.toast_label.show_message(text, kind, self.colors, self.ask_bar)

    def validate_ask(self):
        """Grey out Send until there's a question and a ticked file, and say what's missing."""
        total, ticked = self.library.count(), len(self.checked_files())
        warn = ("Add a file first: drop it anywhere, or use Add files (Ctrl+O)." if not total else
                "No files are ticked. Tick at least one in the library to ask." if not ticked else "")
        self.send_btn.setEnabled(not self.busy and bool(self.question.text().strip()) and not warn)
        self.ask_hint.setObjectName("warn" if warn else "hint")
        self.ask_hint.setText(warn or "Blush can make mistakes. Check the highlighted source.")
        self.ask_hint.style().unpolish(self.ask_hint)    # re-read the style after the name change
        self.ask_hint.style().polish(self.ask_hint)

    def open_palette(self):
        commands = [
            ("Chat", "Ask a question", "Ctrl+L", self.question.setFocus),
            ("Chat", "New chat", "Ctrl+N", lambda: self.open_chat(None)),
            ("Library", "Add files…", "Ctrl+O", self.pick_files),
            ("Library", "Tick all files", "", lambda: self.tick_all(Qt.Checked)),
            ("Library", "Untick all files", "", lambda: self.tick_all(Qt.Unchecked)),
            ("Library", "Remove the selected file", "", self.remove_selected),
            ("View", "Show or hide the library", "Ctrl+[", lambda: self.toggle_side("left")),
            ("View", "Show or hide the source", "Ctrl+]", lambda: self.toggle_side("right")),
            ("View", f"Switch to {'Paper (light)' if self.settings['theme'] == 'dark' else 'Midnight (dark)'} theme", "",
             lambda: self.set_theme("light" if self.settings["theme"] == "dark" else "dark")),
            ("View", f"{'Hide' if self.settings['debug'] else 'Show'} the debug view (chunks and scores)", "",
             self.toggle_debug),
            ("Blush", "Settings", "Ctrl+,", self.open_settings),
        ]
        if self.chat_index is not None:
            commands.insert(2, ("Chat", "Delete this chat", "", lambda: self.delete_chat(self.chat_index)))
        palette_ = CommandPalette(commands, self)
        geo = self.geometry()
        palette_.move(geo.x() + (geo.width() - palette_.width()) // 2, geo.y() + int(geo.height() * 0.14))
        palette_.exec()

    def toggle_debug(self):
        self.settings["debug"] = not self.settings["debug"]
        save_settings(self.settings)
        self.render_chat()

    def toggle_all(self):
        everything_ticked = all(self.library.item(i).checkState() == Qt.Checked for i in range(self.library.count()))
        self.tick_all(Qt.Unchecked if everything_ticked else Qt.Checked)

    def update_counts(self):
        """The source count in the chat bar and header, and the Select all box."""
        total = self.library.count()
        ticked = len(self.checked_files())
        self.sources_label.setText(f"{ticked} source{'' if ticked == 1 else 's'}")
        when = (time.strftime("%d %b %Y", time.localtime(self.chats[self.chat_index]["created"]))
                if self.chat_index is not None else "New chat")
        self.chat_meta.setText(f"{ticked} of {total} sources ticked  ·  {when}")
        self.select_all.blockSignals(True)
        self.select_all.setCheckState(Qt.Checked if total and ticked == total
                                      else Qt.Unchecked if ticked == 0 else Qt.PartiallyChecked)
        self.select_all.blockSignals(False)
        self.validate_ask()

    # ----- small helpers -----

    def run_job(self, fn, *args, done, failed=None):
        relay = Relay(done, failed or self.job_failed, self.relays.discard)
        self.relays.add(relay)                     # keep it alive until the job finishes
        job = Job(fn, *args)
        job.signals.done.connect(relay.on_done)
        job.signals.failed.connect(relay.on_failed)
        self.pool.start(job)

    def set_busy(self, busy, message=""):
        self.busy = busy
        self.question.setEnabled(not busy)
        self.validate_ask()
        self.chat_list.setEnabled(not busy)     # don't switch chats while an answer is coming
        self.statusBar().showMessage(message)
        if not busy:
            self.question.setFocus()

    def job_failed(self, message):
        self.note(f"Something went wrong: {message}", error=True)
        self.set_busy(False, "Ready.")

    def note(self, text, error=False):
        self.notes.append({"text": text, "error": error})
        self.render_chat()

    def checked_files(self):
        return [self.library.item(i).data(Qt.UserRole) for i in range(self.library.count())
                if self.library.item(i).checkState() == Qt.Checked]

    # ----- theme and settings -----

    def set_theme(self, name):
        self.settings["theme"] = name
        save_settings(self.settings)
        self.colors = apply_theme(QApplication.instance(), name)
        self.paint_brand()
        self.render_chat()
        if self.current_citation:
            self.open_citation(*self.current_citation)   # redraw the highlight in the new colour

    def open_settings(self):
        has_key = {pid: bool(get_key(pid)) or (pid == core.LLM_PROVIDER and not core.missing_key())
                   for pid in core.KEY_NAMES}
        dialog = SettingsDialog(self.settings, has_key, self)
        if not dialog.exec():
            return
        new = dialog.values()
        rechunk = any(new[k] != self.settings[k] for k in ("chunking", "chunk_size", "overlap"))
        self.settings.update(new)
        save_settings(self.settings)
        if dialog.new_key():
            set_key(new["provider"], dialog.new_key())
        core.use(new["provider"], dialog.new_key() or get_key(new["provider"]))
        core.GEMINI_MODEL = new["gemini_model"]
        self.set_theme(new["theme"])
        if rechunk and not self.busy:
            self.set_busy(True, "Re-indexing with the new chunk settings…")
            self.run_job(self.reindex, done=self.after_index)

    # ----- indexing (background) -----

    def startup(self):
        from fastembed import TextEmbedding         # imported here so the window opens quickly
        LIBRARY.mkdir(parents=True, exist_ok=True)
        self.embedder = TextEmbedding(MODEL_NAME)
        self.collection = core.open_collection(DB)
        return self.reindex()

    def reindex(self):
        s = self.settings
        return core.index_folder(self.collection, LIBRARY, self.embedder, s["chunk_size"], s["overlap"], s["chunking"])

    def after_index(self, counts):
        was_checked = {self.library.item(i).data(Qt.UserRole): self.library.item(i).checkState()
                       for i in range(self.library.count())}
        per_file = {}
        for meta in self.collection.get(include=["metadatas"])["metadatas"]:
            per_file[meta["source"]] = per_file.get(meta["source"], 0) + 1
        icons = QFileIconProvider()
        self.library.clear()
        for name in sorted(per_file, key=str.lower):
            item = QListWidgetItem(icons.icon(QFileInfo(str(LIBRARY / name))), name)
            item.setData(Qt.UserRole, name)
            item.setToolTip(f"{per_file[name]} chunks")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(was_checked.get(name, Qt.Checked))   # new files start ticked
            self.library.addItem(item)
        self.library_stack.setCurrentIndex(1 if per_file else 0)
        self.library_count.setText(f"{len(per_file)} file{'' if len(per_file) == 1 else 's'}")
        self.update_counts()
        done = f"Embedded {counts['chunks_embedded']} new chunks. " if counts["chunks_embedded"] else ""
        self.set_busy(False, f"{done}{len(per_file)} file{'' if len(per_file) == 1 else 's'}, {self.collection.count()} chunks. Ready.")
        if not self.current_messages():
            self.render_chat()                     # the welcome steps follow the library
        if self.toast_after_index:
            self.toast(self.toast_after_index, "success")
            self.toast_after_index = None

    # ----- adding and removing files -----

    def pick_files(self):
        exts = " ".join(f"*{e}" for e in sorted(SUPPORTED))
        paths, _ = QFileDialog.getOpenFileNames(self, "Add files to Blush", "", f"Documents ({exts})")
        self.add_files([Path(p) for p in paths])

    def dragEnterEvent(self, event):
        if event.mimeData().hasUrls():
            event.acceptProposedAction()

    def dropEvent(self, event):
        self.add_files([Path(u.toLocalFile()) for u in event.mimeData().urls()])

    def add_files(self, paths):
        if self.busy:
            self.toast("Blush is busy. Add the files again in a moment.", "error")
            return
        added, skipped = 0, []
        for p in paths:
            if not p.is_file() or p.suffix.lower() not in SUPPORTED:
                skipped.append(p.name)
                continue
            target = LIBRARY / p.name
            if target.exists() and QMessageBox.question(
                    self, "Replace file?", f"{p.name} is already in the library. Replace it?") != QMessageBox.Yes:
                continue
            shutil.copy2(p, target)                 # Blush keeps its own copy
            added += 1
        if skipped:
            self.toast(f"Skipped (not a supported file type): {', '.join(skipped)}", "error")
        if added:
            self.toast_after_index = f"{added} file{'' if added == 1 else 's'} added. Ask away."
            self.set_busy(True, f"Reading and indexing {added} file{'' if added == 1 else 's'}…")
            self.run_job(self.reindex, done=self.after_index)

    def remove_selected(self):
        item = self.library.currentItem()
        if not item or self.busy:
            return
        name = item.data(Qt.UserRole)
        if QMessageBox.question(self, "Remove file?",
                                f"Remove {name} from Blush?\n\nYour original file is not touched.") != QMessageBox.Yes:
            return
        (LIBRARY / name).unlink(missing_ok=True)
        self.toast_after_index = f"Removed {name}."
        self.set_busy(True, "Updating the library…")
        self.run_job(self.reindex, done=self.after_index)

    def library_menu(self, pos):
        menu = QMenu(self)
        menu.addAction("Tick all", lambda: self.tick_all(Qt.Checked))
        menu.addAction("Untick all", lambda: self.tick_all(Qt.Unchecked))
        if self.library.itemAt(pos):
            menu.addAction("Remove", self.remove_selected)
        menu.exec(self.library.mapToGlobal(pos))

    def tick_all(self, state):
        for i in range(self.library.count()):
            self.library.item(i).setCheckState(state)

    # ----- chats -----

    def current_messages(self):
        return self.chats[self.chat_index]["messages"] if self.chat_index is not None else []

    def refresh_chat_list(self):
        self.chat_list.clear()
        for i, chat in enumerate(self.chats):
            item = QListWidgetItem(chat["title"])
            item.setData(Qt.UserRole, i)
            item.setToolTip(time.strftime("%d %b %Y, %H:%M", time.localtime(chat["created"])))
            self.chat_list.addItem(item)
            if i == self.chat_index:
                item.setSelected(True)

    def open_chat(self, index):
        """index None = a new, empty chat (only saved once you ask something)."""
        self.chat_index = index
        self.notes = []
        self.current_citation = None
        self.chat_title.setText(self.chats[index]["title"] if index is not None else "New chat")
        self.source.clear()
        self.source_where.setText("Click a citation number in an answer to see where it came from.")
        self.refresh_chat_list()
        self.update_counts()
        self.render_chat()

    def chat_menu(self, pos):
        item = self.chat_list.itemAt(pos)
        if not item or self.busy:
            return
        menu = QMenu(self)
        menu.addAction("Delete chat", lambda: self.delete_chat(item.data(Qt.UserRole)))
        menu.exec(self.chat_list.mapToGlobal(pos))

    def delete_chat(self, index):
        if QMessageBox.question(self, "Delete chat?", f"Delete \"{self.chats[index]['title']}\"?") != QMessageBox.Yes:
            return
        delete_chat_rows(self.chats[index]["id"])
        del self.chats[index]
        self.open_chat(0 if self.chats else None)

    # ----- asking -----

    def ask(self):
        question = self.question.text().strip()
        if not question or self.busy:
            return
        sources = self.checked_files()
        if not sources:
            self.validate_ask()
            return
        if self.chat_index is None:                 # first question starts a saved chat
            title = question if len(question) <= 40 else question[:38] + "…"
            self.chats.insert(0, {"id": uuid.uuid4().hex, "title": title, "created": time.time(), "messages": []})
            add_chat(self.chats[0])
            self.chat_index = 0
            self.chat_title.setText(title)
            self.refresh_chat_list()
            self.update_counts()
        self.notes = []
        self.question.clear()
        chat = self.chats[self.chat_index]
        chat["messages"].append({"role": "user", "text": question})
        add_message(chat["id"], len(chat["messages"]) - 1, chat["messages"][-1])
        self.set_busy(True, "Searching your documents…")
        self.render_chat(thinking=True)
        s = self.settings
        chat_id = self.chats[self.chat_index]["id"]
        self.run_job(self.answer, chat_id, question, sources, s["top_k"], s["min_score"], done=self.show_answer)

    def answer(self, chat_id, question, sources, top_k, min_score):
        """Background thread: retrieve, apply the cutoff, then ask the AI."""
        hits = core.search(self.collection, self.embedder, question, top_k, sources, self.settings["search"])
        msg = {"role": "blush", "chat_id": chat_id, "hits": hits, "cutoff": min_score}
        if not hits or max(h["score"] for h in hits) < min_score:   # hybrid order isn't by score
            return {**msg, "kind": "idk", "text": "I don't know. The documents don't cover that."}
        if core.missing_key():
            return {**msg, "kind": "passages",
                    "text": "No API key is set, so here are the passages that match. Add a key in Settings to get written answers."}
        try:
            return {**msg, "kind": "answer", "text": core.ask_llm(core.system_prompt(self.settings["answer_length"]), build_prompt(question, hits))}
        except core.LLMError as e:
            return {**msg, "kind": "passages", "text": f"{e}\n\nHere are the passages that match."}

    def show_answer(self, result):
        chat = next(c for c in self.chats if c["id"] == result.pop("chat_id"))
        chat["messages"].append(result)
        add_message(chat["id"], len(chat["messages"]) - 1, result)
        self.set_busy(False, "Ready.")
        self.render_chat()
        if result["kind"] == "passages" and result["hits"]:
            self.open_citation(len(self.current_messages()) - 1, 1)

    # ----- drawing the chat -----

    def render_chat(self, thinking=False):
        c = self.colors
        self.chat.document().setDefaultStyleSheet(
            f"a {{ color: {c['accent']}; text-decoration: none; font-weight: 600; }}")
        parts = []
        messages = self.current_messages()
        if not messages and not thinking:
            parts.append(f'<p style="color:{c["muted"]}"><br><br><br>'
                         f'<span style="font-family:Fraunces; font-size:21pt; font-weight:600; color:{c["text"]}">Ask your </span>'
                         f'<span style="font-family:Fraunces; font-size:21pt; font-weight:600; color:{c["accent"]}">handouts</span>'
                         f'<span style="font-family:Fraunces; font-size:21pt; font-weight:600; color:{c["text"]}">.</span><br><br>'
                         f'Blush answers only from the ticked files, and shows where each answer came from.<br><br>'
                         f'<span style="color:{c["success"] if self.library.count() else c["accent"]}">①</span> Add files'
                         f'&nbsp;&nbsp;&nbsp;<span style="color:{c["accent"] if self.library.count() else c["muted"]}">②</span> Ask a question'
                         f'&nbsp;&nbsp;&nbsp;<span style="color:{c["muted"]}">③</span> Click a number to see the source</p>')
        for n, m in enumerate(messages):
            if m["role"] == "user":
                parts.append(self.bubble(html.escape(m["text"]), c["user_bubble"], right=True))
            else:
                parts.append(self.bubble(self.answer_html(n, m), c["bot_bubble"]))
        if thinking:
            parts.append(self.bubble(f'<span style="color:{c["muted"]}">Blush is thinking…</span>', c["bot_bubble"]))
        for note in self.notes:
            color = c["danger"] if note["error"] else c["muted"]
            parts.append(f'<p style="color:{color}; font-size:9pt">{html.escape(note["text"])}</p>')
        self.chat.setHtml("".join(parts))
        bar = self.chat.verticalScrollBar()
        QTimer.singleShot(0, lambda: bar.setValue(bar.maximum()))   # after the layout has settled

    def bubble(self, inner, color, right=False):
        align = "right" if right else "left"
        img = lambda corner: f'<img src="{corner_path(corner, color)}" width="12" height="12">'
        bg = f'style="background:{color}"'
        tiny = f'style="background:{color}; font-size:1px; line-height:1px"'   # rows only as tall as a corner
        edge = 'style="font-size:1px; line-height:1px"'
        return (f'<table align="{align}" width="80%" cellpadding="0" cellspacing="0" style="margin: 6px 0">'
                f'<tr><td width="12" {edge}>{img("tl")}</td><td {tiny}></td><td width="12" {edge}>{img("tr")}</td></tr>'
                f'<tr><td width="12" {bg}></td><td {bg}>{inner}</td><td width="12" {bg}></td></tr>'
                f'<tr><td width="12" {edge}>{img("bl")}</td><td {tiny}></td><td width="12" {edge}>{img("br")}</td></tr>'
                f'</table><br clear="all">')

    def answer_html(self, n, m):
        c = self.colors
        text = markdown_html(html.escape(m["text"]))
        text = re.sub(r"\[chunk (\d+)\]", lambda g: f'<a href="cite:{n}:{g.group(1)}">[{g.group(1)}]</a>', text)
        out = f'<span style="color:{c["muted"]}; font-size:9pt; font-weight:600">Blush</span><br>{text}'
        hits = m.get("hits", [])
        if m["kind"] == "idk" and hits:
            out += f'<br><span style="color:{c["muted"]}; font-size:9pt">Best match scored {hits[0]["score"]:.2f}, below the cutoff of {m["cutoff"]}.</span>'
        elif hits:
            # one tidy row per source: the number, the file name, then where in the file (muted)
            rows = "".join(
                f'<tr><td width="26" valign="top"><a href="cite:{n}:{i}">{i}</a></td>'
                f'<td><a href="cite:{n}:{i}" style="color:{c["text"]}; font-weight:500">{html.escape(h["source"])}</a>'
                f'<span style="color:{c["muted"]}">&nbsp;&nbsp;·&nbsp;&nbsp;{html.escape(pretty_location(h["location"]))}</span></td></tr>'
                for i, h in enumerate(hits, start=1))
            out += (f'<br><br><span style="color:{c["muted"]}; font-size:8pt; font-weight:600; letter-spacing:1px">SOURCES</span>'
                    f'<table cellpadding="3" cellspacing="0" style="font-size:9pt; margin-top:2px">{rows}</table>')
        if self.settings["debug"] and hits:
            rows = "".join(
                f'<tr><td>{i}</td><td>{h["score"]:.3f}{"" if h["score"] >= m["cutoff"] else " ✘"}</td>'
                f'<td>{html.escape(h["source"])}, {html.escape(h["location"])}<br>'
                f'<span style="color:{c["muted"]}">{html.escape(" ".join(h["text"].split())[:180])}…</span></td></tr>'
                for i, h in enumerate(hits, start=1))
            out += (f'<br><br><span style="font-size:8.5pt"><b>Debug:</b> top {len(hits)} chunks, cutoff {m["cutoff"]}'
                    f'<table cellpadding="3" style="font-size:8.5pt">{rows}</table></span>')
        return out

    # ----- source pane -----

    def open_citation(self, message_index, chunk_number):
        messages = self.current_messages()
        if message_index >= len(messages) or chunk_number > len(messages[message_index].get("hits", [])):
            return
        hit = messages[message_index]["hits"][chunk_number - 1]
        self.current_citation = (message_index, chunk_number)
        self.chat.setTextCursor(QTextCursor(self.chat.document()))   # no dotted focus box on the clicked link
        if not self.source_card.isVisible():
            self.show_side("right", True)
        path = LIBRARY / hit["source"]
        self.source_where.setText(f"{hit['source']}  ·  {hit['location']}")
        if not path.exists():
            self.source.setPlainText("This file has been removed from the library.")
            return

        # Rebuild the whole document as text, section by section, and remember where
        # the cited section starts, so we can find the chunk inside it.
        # Markdown files show their **bold** and # headings as formatting, not symbols.
        is_md = path.suffix.lower() == ".md"
        full, section_start, bold, heads = "", None, [], []
        for section in load_file(path):
            if section["location"] == hit["location"] and section_start is None:
                section_start = len(full)
            full += f"── {section['location']} ──\n"
            text, b, h = markdown_spans(section["text"].replace("\r", ""), headings=is_md)
            bold += [(s + len(full), e + len(full)) for s, e in b]
            heads += [(s + len(full), e + len(full), lvl) for s, e, lvl in h]
            full += text + "\n\n"

        self.source.setCurrentCharFormat(QTextCharFormat())    # forget any old highlight colour
        self.source.setPlainText(full)
        cursor = QTextCursor(self.source.document())
        for s, e in bold:
            cursor.setPosition(s)
            cursor.setPosition(e, QTextCursor.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setFontWeight(QFont.Bold)
            cursor.mergeCharFormat(fmt)
        for s, e, level in heads:
            cursor.setPosition(s)
            cursor.setPosition(e, QTextCursor.KeepAnchor)
            fmt = QTextCharFormat()
            fmt.setFontWeight(QFont.Bold)
            fmt.setFontPointSize({1: 14, 2: 12.5}.get(level, 11))
            cursor.mergeCharFormat(fmt)

        chunk = markdown_spans(hit["text"].replace("\r", ""), headings=is_md)[0]
        start = full.find(chunk, section_start or 0)
        if start < 0:                          # chunk edge cut through some markdown: match its middle
            middle = chunk[len(chunk) // 4: len(chunk) * 3 // 4]
            found = full.find(middle, section_start or 0) if middle else -1
            if found < 0:
                return
            start = max(0, found - len(chunk) // 4)
        cursor.setPosition(start)
        cursor.setPosition(start + len(chunk), QTextCursor.KeepAnchor)
        fmt = QTextCharFormat()
        fmt.setBackground(QColor(self.colors["highlight"]))
        cursor.mergeCharFormat(fmt)
        cursor.setPosition(start)
        self.source.setTextCursor(cursor)
        self.source.ensureCursorVisible()


def main():
    app = QApplication(sys.argv)
    app.setApplicationName("Blush")
    settings = load_settings()
    apply_theme(app, settings["theme"])
    # A key saved by the wizard wins; otherwise an environment variable (setx) still works.
    core.use(settings["provider"], get_key(settings["provider"]))
    core.GEMINI_MODEL = settings["gemini_model"]   # chosen in Settings > General

    window = BlushWindow(settings)          # starts loading the model in the background
    if not settings["setup_done"]:
        env_before = dict(os.environ)       # "Test key" sets the key; undo that if the user skips
        wizard = SetupWizard(window.run_job)
        if wizard.exec():
            r = wizard.results()
            settings.update(provider=r["provider"], theme=r["theme"], setup_done=True)
            if r["key"]:
                set_key(r["provider"], r["key"])
            save_settings(settings)
        for name in core.KEY_NAMES.values():
            if name in env_before:
                os.environ[name] = env_before[name]
            else:
                os.environ.pop(name, None)
        core.use(settings["provider"], get_key(settings["provider"]))
        window.set_theme(settings["theme"])
    window.showMaximized()   # fill the screen; un-maximizing goes back to 1360 x 800
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

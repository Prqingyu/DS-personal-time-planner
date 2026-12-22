"""个人时间规划与动态重排 —— Minecraft 暗色像素工作台。

界面只依赖标准库、tkinter 与 src.session（PlanSession / SessionSnapshot）；
当日议程、依赖图与规则选项全部来自快照，不直接接触核心模块。
视觉：深色像素方块、0 圆角、平涂色块 + 细线/留白、Fusion Pixel + Minecraftia 像素字体。
旧暖纸版（app_warm_v1.py）已存档在 _work/，本文件为重写版。

调试开关（正常运行完全不受影响，详见 run.py）：
    python run.py --state initial|meeting|slack [--tab heap|graph|chain]
    python run.py --screenshot PATH
    SCHED_AUTOCLOSE_MS=1500 python run.py
"""

from __future__ import annotations

import ctypes
import math
import re
import sys
import time
import tkinter as tk
import tkinter.font as tkfont
from pathlib import Path
from tkinter import messagebox

from .session import (
    DAY_END_SLOT,
    DAY_START_SLOT,
    DAYS,
    DEFAULT_RULE,
    PRESET_STATES,
    SLOTS_PER_HOUR,
    SLOTS_PER_DAY,
    STATUS_LABELS,
    WEEK_SLOTS,
    PlanSession,
    SessionSnapshot,
    day_time,
    fmt_duration,
    kind_label,
    parse_day_time,
    slot_day,
    slot_time,
)

# ---------------------------------------------------------------------------
# 设计令牌（Minecraft 暗色像素主题，取值参照 total-station-guide/theme-mc.css）
# ---------------------------------------------------------------------------

APP_TITLE = "个人时间规划与动态重排"

# 课堂投屏/录屏默认 16:9；小屏在保留最小窗口的前提下按可用空间取 16:9。
WINDOW_DEFAULT = (1600, 900)
WINDOW_MIN = (1260, 800)


def window_size_for_screen(screen_w: int, screen_h: int) -> tuple[int, int]:
    """优先 1600×900；放不下时减到能放进屏幕的 16:9 大小。

    宽/高各预留 48/96px 给窗口边缘与任务栏，避免压到屏幕边缘。
    1260×800 是最小窗口下限（仅在屏幕连最小尺寸都放不下时由 Tk 保持该下限）。
    """
    avail_w = int(screen_w) - 48
    avail_h = int(screen_h) - 96
    # 16k × 9k 保证严格 16:9；最大 1600×900。
    k = min(WINDOW_DEFAULT[0] // 16, avail_w // 16, avail_h // 9)
    w, h = 16 * k, 9 * k
    if w < WINDOW_MIN[0] or h < WINDOW_MIN[1]:
        w, h = max(w, WINDOW_MIN[0]), max(h, WINDOW_MIN[1])
    return int(w), int(h)


BG = "#15161a"
BG_CHECK = "#18191d"
PANEL = "#26282d"
PANEL_MID = "#202126"
SLOT = "#1c1d22"
SLOT_DARK = "#17181c"
SLOT_DEEP = "#101114"
BLACK = "#0b0c0e"
BEVEL_LIGHT = "#4a4c52"
BEVEL_LIGHT2 = "#5a5c63"
GRID = "#34373d"
GRID_DIM = "#24262c"
INK = "#e8e8ea"
INK_WHITE = "#ffffff"
INK2 = "#c3c6cc"
MUTED = "#9a9ca3"
DIM = "#6d7078"
CYAN = "#4aedd9"
CYAN_LIGHT = "#b6fff6"
CYAN_DIM = "#2c8e84"
CYAN_DARK = "#1f6f68"
GOLD = "#f0dfa8"
GOLD_DIM = "#9c8d62"
GREEN = "#5fd85f"
GREEN_BTN = "#4caf50"
GREEN_LIGHT = "#8be88b"
GREEN_DARK = "#1d5b23"
GREEN_DEEP = "#2f6b35"
RED = "#ff5a5a"
RED_DIM = "#c34c4c"
DANGER_BG = "#2a1717"
COMPLETED = "#7fa57f"

# 任务在议程 / 链表 / 图上的 Minecraft 羊毛色系（顺序稳定）
TASK_COLORS = (
    "#c79a3b",  # gold wool
    "#5f9a4b",  # green wool
    "#8a62b5",  # purple wool
    "#4a78b5",  # blue wool
    "#c7783c",  # orange wool
    "#3c8f89",  # teal wool
    "#ad5965",  # rose wool
    "#6f8c58",  # olive wool
)

# 任意非内置占用 kind（如「设备检修」「外出」）共用的稳定占用色；
# 必须与 meeting 红、task 任务色、rest 灰明显区分。
CUSTOM_KIND_FILL = "#4a4257"
CUSTOM_KIND_LIGHT = "#7a6c91"
CUSTOM_KIND_DARK = "#221d2b"
CUSTOM_KIND_COL = "#d6c4ee"
CUSTOM_KIND_TEXT = "#f3edff"
CUSTOM_KIND_SUB = "#d1c3e4"

DAY_DATES = ("12/21", "12/22", "12/23", "12/24", "12/25", "12/26", "12/27")

_STATUS_COLORS = {
    "done": ("#8aaa8a", "#1a241c"),
    "scheduled": (GREEN, "#16251a"),
    "partial": (GOLD, "#2a2518"),
    "blocked": ("#d85a5a", "#2a1616"),
    "late": (RED, "#2a1616"),
    "pending": ("#c6b07a", "#24211a"),
}

# 状态中文名只来自服务层（session.STATUS_LABELS）；界面这里只配前景 / 底色。
STATUS_INFO = {
    code: (label, *_STATUS_COLORS.get(code, (MUTED, "#24211a")))
    for code, label in STATUS_LABELS.items()
}


_DAY_EN = {
    "Monday": "周一", "Tuesday": "周二", "Wednesday": "周三", "Thursday": "周四",
    "Friday": "周五", "Saturday": "周六", "Sunday": "周日",
    "Mon": "周一", "Tue": "周二", "Wed": "周三", "Thu": "周四",
    "Fri": "周五", "Sat": "周六", "Sun": "周日",
}
_DAY_EN_RE = re.compile(r"\b(" + "|".join(sorted(_DAY_EN, key=len, reverse=True)) + r")\b")


def zh_text(text) -> str:
    """把核心文案里的 Mon/Tue… 转成中文，并兜底跨天钟点（42:00 → 18:00）。"""
    out = _DAY_EN_RE.sub(lambda m: _DAY_EN[m.group(1)], str(text))

    def _clock(m):
        hh, mm = int(m.group(1)), int(m.group(2))
        if hh > 24:
            hh %= 24
        return f"{hh:02d}:{mm:02d}"

    out = re.sub(r"\b(\d{1,2}):(\d{2})\b", _clock, out)
    return out.replace("先排 ", "先排")


# ---------------------------------------------------------------------------
# 字体：Fusion Pixel 12px + Minecraftia（注册一次；失败回退 YaHei）
# ---------------------------------------------------------------------------


class _Fonts:
    pass


FT = _Fonts()
FONT_INFO = {"fusion": "", "minecraft": "", "scale": 1.0}


def _register_pixel_fonts(root: tk.Misc):
    fonts_dir = Path(__file__).resolve().parent.parent / "assets" / "fonts"
    for name in ("fusion-pixel-12px-zh_hans.ttf", "Minecraftia.ttf"):
        path = fonts_dir / name
        if not path.exists():
            continue
        try:
            ctypes.windll.gdi32.AddFontResourceExW(str(path), 0x10, 0)
        except Exception:
            pass
    try:
        families = set(tkfont.families(root))
    except tk.TclError:
        families = set()
    fusion = None
    for fam in ("Fusion Pixel 12px Prop zh-Hans", "Fusion Pixel 12px Monospaced Simplified Chinese"):
        if fam in families:
            fusion = fam
            break
    if fusion is None:
        for fam in ("Microsoft YaHei UI", "Microsoft YaHei", "SimHei"):
            if fam in families:
                fusion = fam
                break
    if fusion is None:
        fusion = "TkDefaultFont"
    mc = None
    for fam in families:
        low = fam.lower()
        if low in ("minecraftia", "minecraft"):
            mc = fam
            break
    if mc is None:
        mc = fusion
    return fusion, mc


def init_fonts(root: tk.Misc) -> None:
    fusion, mc = _register_pixel_fonts(root)
    try:
        scale = max(1.0, root.winfo_fpixels("1i") / 96.0)
    except tk.TclError:
        scale = 1.0
    # 本机（Tk 以 96dpi 虚拟化，系统 150%）为 1.0；物理截图再由 Windows 放大 1.5x。
    FONT_INFO.update({"fusion": fusion, "minecraft": mc, "scale": scale})

    def f(px):
        return tkfont.Font(root=root, family=fusion, size=-int(round(px * scale)))

    def m(px):
        return tkfont.Font(root=root, family=mc, size=-int(round(px * scale)))

    FT.family = fusion
    FT.mc_family = mc
    FT.scale = scale
    # 易读字号表：实际绘制文字最小 12px（不再用 9/10px）；数值/时间使用 Minecraftia。
    FT.brand = f(30)
    FT.brand_sub = f(14)   # 兼容保留；顶栏副标题已去除
    FT.title = f(22)
    FT.subtitle = f(16)
    FT.body = f(15)
    FT.body13 = f(16)
    FT.small = f(14)
    FT.tiny = f(13)
    FT.micro = f(12)
    FT.now = f(18)
    FT.mc9 = m(12)
    FT.mc10 = m(13)
    FT.mc11 = m(14)
    FT.mc12 = m(15)
    FT.mc13 = m(16)
    FT.mc14 = m(18)


# ---------------------------------------------------------------------------
# 基础工具
# ---------------------------------------------------------------------------


def _rgb(color: str):
    return tuple(int(color[i : i + 2], 16) for i in (1, 3, 5))


def mix(c1: str, c2: str, t: float) -> str:
    t = max(0.0, min(1.0, t))
    a, b = _rgb(c1), _rgb(c2)
    return "#%02X%02X%02X" % tuple(int(round(x * (1 - t) + y * t)) for x, y in zip(a, b))


def lighten(c: str, t: float = 0.3) -> str:
    return mix(c, "#FFFFFF", t)


def darken(c: str, t: float = 0.35) -> str:
    return mix(c, "#000000", t)


def ellipsize(font: tkfont.Font, text, max_w: int) -> str:
    text = "" if text is None else str(text)
    if max_w <= 2:
        return ""
    if font.measure(text) <= max_w:
        return text
    dot = "…"
    dw = font.measure(dot)
    if dw > max_w:
        return ""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if font.measure(text[:mid]) + dw <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo] + dot


def _text_tokens(text: str):
    tokens = []
    buf = ""
    for ch in text:
        if ch.isspace():
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(" ")
        elif ord(ch) < 0x2E80:
            buf += ch
        else:
            if buf:
                tokens.append(buf)
                buf = ""
            tokens.append(ch)
    if buf:
        tokens.append(buf)
    return tokens


def wrap_text(font: tkfont.Font, text, max_w: int, max_lines: int | None = None):
    lines: list[str] = []
    for para in str(text).split("\n"):
        if not para:
            lines.append("")
            continue
        cur = ""
        for tok in _text_tokens(para):
            if tok == " ":
                if cur and not cur.endswith(" "):
                    cur += " "
                continue
            if font.measure((cur + tok).rstrip()) <= max_w:
                cur += tok
                continue
            if cur.strip():
                lines.append(cur.rstrip())
                cur = ""
            while tok and font.measure(tok) > max_w:
                cut = len(tok)
                while cut > 1 and font.measure(tok[:cut]) > max_w:
                    cut -= 1
                lines.append(tok[:cut])
                tok = tok[cut:]
            cur = tok
        if cur.strip():
            lines.append(cur.rstrip())
    if max_lines and len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and font.measure(last + "…") > max_w:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def wrap_joined_tokens(font: tkfont.Font, tokens, sep: str, max_w: int):
    """按分隔符折行，但绝不把单个 token（例如任务标题）劈成两半。"""
    lines: list[str] = []
    cur = ""
    for tok in tokens:
        piece = tok if not cur else sep + tok
        if not cur or font.measure(cur + piece) <= max_w:
            cur += piece
        else:
            lines.append(cur)
            cur = tok
    if cur:
        lines.append(cur)
    return lines


def short_title(title: str, max_chars: int = 4) -> str:
    """用于节点/堆的短标题：优先去掉通用后缀，保留有辨识度的部分。"""
    title = str(title or "")
    for suffix in ("准备", "排版", "复习"):
        if title.endswith(suffix) and len(title) - len(suffix) >= max_chars:
            return title[: -len(suffix)]
    if len(title) > max_chars:
        return title[:max_chars] + "…"
    return title


# ---------------------------------------------------------------------------
# 像素绘图原语（全部 0 圆角、硬边）
# ---------------------------------------------------------------------------


def px_text(cv: tk.Canvas, x, y, text, font, fill, anchor="nw", shadow=None, tags=()):
    if shadow:
        cv.create_text(x + 1, y + 1, text=text, font=font, fill=shadow, anchor=anchor, tags=tags)
    return cv.create_text(x, y, text=text, font=font, fill=fill, anchor=anchor, tags=tags)


def pixel_box(cv: tk.Canvas, x0, y0, x1, y1, fill, light=None, dark=None, ow=2,
              tags=(), outline=None, outline_width=1):
    """平涂方块（0 圆角）；不再叠高光/内阴。outline 只留给功能性状态使用。"""
    if x1 - x0 < 2 or y1 - y0 < 2:
        return
    cv.create_rectangle(x0, y0, x1, y1, fill=fill, outline="", tags=tags)
    if outline:
        cv.create_rectangle(x0, y0, x1, y1, outline=outline, width=outline_width, tags=tags)


def pixel_recess(cv: tk.Canvas, x0, y0, x1, y1, fill, light=None, dark=None,
                 tags=(), outline=None):
    """平涂暗面（输入框/信息区用）；默认无边框，不叠内阴影与高光。"""
    if x1 - x0 < 2 or y1 - y0 < 2:
        return
    cv.create_rectangle(x0, y0, x1, y1, fill=fill, outline="", tags=tags)
    if outline:
        cv.create_rectangle(x0, y0, x1, y1, outline=outline, width=1, tags=tags)


def pixel_swatch(cv: tk.Canvas, x, y, size, fill, tags=()):
    cv.create_rectangle(x, y, x + size, y + size, fill=fill, outline="", tags=tags)


def draw_check_px(cv: tk.Canvas, x, y, size, color, width=2, tags=()):
    cv.create_line(
        x + size * 0.16, y + size * 0.52, x + size * 0.42, y + size * 0.78,
        x + size * 0.86, y + size * 0.22, fill=color, width=width, tags=tags,
    )


def draw_tri(cv: tk.Canvas, cx, cy, direction, color, size=4, tags=()):
    s = size
    if direction == "down":
        pts = (cx - s, cy - s * 0.6, cx + s, cy - s * 0.6, cx, cy + s * 0.7)
    elif direction == "up":
        pts = (cx - s, cy + s * 0.6, cx + s, cy + s * 0.6, cx, cy - s * 0.7)
    elif direction == "right":
        pts = (cx - s * 0.6, cy - s, cx - s * 0.6, cy + s, cx + s * 0.7, cy)
    else:
        pts = (cx + s * 0.6, cy - s, cx + s * 0.6, cy + s, cx - s * 0.7, cy)
    cv.create_polygon(pts, fill=color, outline="", tags=tags)


def draw_hourglass(cv: tk.Canvas, x, y, size=34, tags=()):
    """纯 Canvas 像素沙漏 logo。"""
    s = size
    # outer frame
    cv.create_rectangle(x + 1, y + 1, x + s - 1, y + s - 1, fill="#172a2e", outline=BLACK, width=2, tags=tags)
    cv.create_line(x + 3, y + 3, x + s - 3, y + 3, fill=CYAN, width=2, tags=tags)
    cv.create_line(x + 3, y + 3, x + 3, y + s - 3, fill=CYAN, width=2, tags=tags)
    cv.create_line(x + 3, y + s - 3, x + s - 3, y + s - 3, fill=CYAN_DARK, width=2, tags=tags)
    cv.create_line(x + s - 3, y + 3, x + s - 3, y + s - 3, fill=CYAN_DARK, width=2, tags=tags)
    # bars
    cv.create_rectangle(x + 9, y + 7, x + s - 9, y + 10, fill=GOLD, outline=BLACK, width=1, tags=tags)
    cv.create_rectangle(x + 9, y + s - 10, x + s - 9, y + s - 7, fill=GOLD, outline=BLACK, width=1, tags=tags)
    # glass triangles
    mid = x + s / 2
    cv.create_polygon(x + 11, y + 11, x + s - 11, y + 11, mid + 2, mid, mid - 2, mid, fill=CYAN, outline=BLACK, width=1, tags=tags)
    cv.create_polygon(mid - 2, mid, mid + 2, mid, x + s - 11, y + s - 11, x + 11, y + s - 11, fill=CYAN, outline=BLACK, width=1, tags=tags)
    # sand
    cv.create_polygon(x + 14, y + 15, x + s - 14, y + 15, mid, mid - 1, fill=GOLD, outline="", tags=tags)
    cv.create_polygon(x + 14, y + s - 12, x + s - 14, y + s - 12, mid, mid + 4, fill=GOLD, outline="", tags=tags)


def draw_shadow_text(cv, x, y, text, font, fill, anchor="nw", tags=()):
    return px_text(cv, x, y, text, font, fill, anchor=anchor, shadow="#000000", tags=tags)


# ---------------------------------------------------------------------------
# 面板 / 按钮
# ---------------------------------------------------------------------------


class PixelPanel(tk.Frame):
    """0 圆角平涂暗色面板：无外框、无高光；子控件放进 .body。"""

    def __init__(self, master, padx=10, pady=8, bg=PANEL, outer=BG):
        super().__init__(master, bg=outer)
        self._px = padx
        self._py = pady
        self._bg = bg
        self.cv = tk.Canvas(self, bg=outer, highlightthickness=0, bd=0)
        self.cv.place(x=0, y=0, relwidth=1, relheight=1)
        self.body = tk.Frame(self, bg=bg)
        self.bind("<Configure>", self._sync)

    def _sync(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 8 or h < 8:
            return
        self.body.place(x=self._px + 3, y=self._py + 3,
                        width=max(1, w - 2 * (self._px + 3)),
                        height=max(1, h - 2 * (self._py + 3)))
        cv = self.cv
        cv.delete("bg")
        cv.create_rectangle(0, 0, w, h, fill=self._bg, outline="", tags="bg")


class PixelButton(tk.Canvas):
    """方块按钮：平涂填充 + hover 变色，按下位移 1px；不再叠描边与 bevel。"""

    STYLES = {
        "primary": dict(fill=GREEN_BTN, light=GREEN_LIGHT, dark=GREEN_DARK, fg="#0b1109",
                        hover=GREEN, hover_light="#b6ffb6", hover_dark="#2b7a31", press="#3f9744",
                        hover_fg="#0b1109"),
        "normal": dict(fill="#2f3136", light=BEVEL_LIGHT2, dark=BLACK, fg=INK,
                       hover="#3d4046", hover_light=CYAN, hover_dark=CYAN_DARK, press="#25272b",
                       hover_fg=CYAN),
        "ghost": dict(fill=PANEL_MID, light="#3c3f46", dark=BLACK, fg=INK2,
                      hover="#2d3036", hover_light=CYAN, hover_dark=CYAN_DARK, press="#202126",
                      hover_fg=CYAN),
        "danger": dict(fill="#7a2d2d", light="#b65a5a", dark="#351111", fg="#ffe9e9",
                       hover="#963a3a", hover_light="#ffb3b3", hover_dark="#4a1717", press="#5f2424",
                       hover_fg="#ffffff"),
    }

    def __init__(self, master, text, command=None, style="normal", width=None, height=32,
                 font=None, bg=PANEL, radius=None):
        self._font = font or FT.body
        if width is None:
            width = self._font.measure(text) + 24
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._text = text
        self._command = command
        self._style = self.STYLES.get(style, self.STYLES["normal"])
        self._hover = False
        self._pressed = False
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<ButtonRelease-1>", self._release)

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        self.delete("all")
        st = self._style
        fill, light, dark, fg = st["fill"], st["light"], st["dark"], st["fg"]
        if self._pressed:
            fill, fg = st["press"], st["fg"]
        elif self._hover:
            fill, light, dark, fg = st["hover"], st["hover_light"], st["hover_dark"], st["hover_fg"]
        off = 1 if self._pressed else 0
        self.create_rectangle(0, 0, w, h, fill=self["bg"], outline="")
        self.create_rectangle(off, off, w + off - 1, h + off - 1, fill=fill, outline="")
        self.create_text((w / 2) + off, (h / 2) + off, text=self._text, fill=fg, font=self._font, anchor="center")

    def _enter(self, _e):
        self._hover = True
        self._draw()

    def _leave(self, _e):
        self._hover = False
        self._pressed = False
        self._draw()

    def _press(self, _e):
        self._pressed = True
        self._draw()

    def _release(self, e):
        was = self._pressed
        self._pressed = False
        self._draw()
        if was and 0 <= e.x <= self.winfo_width() and 0 <= e.y <= self.winfo_height():
            if self._command:
                self._command()

    def set_text(self, text):
        self._text = text
        self._draw()


class RuleTabs(tk.Canvas):
    """顶栏规则切换：规则、顺序与短文案全部来自 snapshot.rule_options。

    这里不写死规则 id 或条数——注册第三条规则后，切换条会自动多一格。
    """

    OPTIONS: tuple = ()

    def __init__(self, master, value="", command=None, width=184, height=32, bg=PANEL, options=None):
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._value = value
        self._command = command
        self._choices = self._normalize_options(options) or list(self.OPTIONS)
        self._hover = None
        self._boxes = []
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._set_hover(None))
        self.bind("<ButtonRelease-1>", self._click)

    @staticmethod
    def _normalize_options(options):
        result = []
        for option in options or ():
            if hasattr(option, "id") and hasattr(option, "short"):
                key, label = str(option.id), str(option.short)
            else:
                try:
                    key, label = option
                except (TypeError, ValueError):
                    continue
                key, label = str(key), str(label)
            if key and not any(existing[0] == key for existing in result):
                result.append((key, label))
        return result

    def set_options(self, options):
        """从 SessionSnapshot.rule_options 更新规则 tab 的 short 文案。"""
        normalized = self._normalize_options(options)
        if normalized and normalized != self._choices:
            self._choices = normalized
            self._hover = None
            self._draw()

    def set_value(self, value):
        if value != self._value:
            self._value = value
            self._draw()

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 20:
            return
        self.delete("all")
        gap = 4
        count = max(1, len(self._choices))
        tw = (w - gap * (count - 1)) / count
        self._boxes = []
        for i, (key, label) in enumerate(self._choices):
            x0 = i * (tw + gap)
            x1 = x0 + tw
            self._boxes.append((x0, 0, x1, h))
            active = key == self._value
            hover = self._hover == i
            if active:
                fill, fg = CYAN, BLACK
            elif hover:
                fill, fg = "#3d4046", CYAN
            else:
                fill, fg = "#2f3136", INK
            self.create_rectangle(x0, 0, x1, h, fill=fill, outline="")
            self.create_text((x0 + x1) / 2, h / 2, text=label, fill=fg, font=FT.body, anchor="center")

    def _index_at(self, x):
        for i, box in enumerate(self._boxes):
            if box[0] <= x <= box[2]:
                return i
        if not self._choices:
            return 0
        return 0 if x < self.winfo_width() / 2 else len(self._choices) - 1

    def _set_hover(self, idx):
        if idx != self._hover:
            self._hover = idx
            self._draw()

    def _motion(self, e):
        if not self._choices:
            return
        idx = self._index_at(e.x)
        self._set_hover(None if self._choices[idx][0] == self._value else idx)

    def _click(self, e):
        idx = self._index_at(e.x)
        if idx is None or idx >= len(self._choices):
            return
        key = self._choices[idx][0]
        if key != self._value:
            self._value = key
            self._draw()
            if self._command:
                self._command(key)


class NowChip(tk.Canvas):
    def __init__(self, master, width=172, height=32, bg=PANEL):
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0, bd=0)
        self._text = "周三 14:00"
        self.bind("<Configure>", lambda e: self._draw())

    def set_text(self, text):
        self._text = text
        self._draw()

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        self.delete("all")
        self.create_rectangle(0, 0, w, h, fill=SLOT, outline="")
        self.create_rectangle(9, h / 2 - 4, 17, h / 2 + 4, fill=CYAN, outline="")
        self.create_text(24, h / 2, text="现在", fill=MUTED, font=FT.small, anchor="w")
        self.create_text(w - 9, h / 2, text=self._text, fill=GOLD, font=FT.now, anchor="e")


# ---------------------------------------------------------------------------
# 弹窗表单控件（暗色方块）
# ---------------------------------------------------------------------------


class TextField(tk.Frame):
    def __init__(self, master, width=200, height=42, value="", font=None, justify="left", bg=PANEL, on_change=None):
        super().__init__(master, bg=bg, width=width, height=height)
        self.pack_propagate(False)
        self.var = tk.StringVar(value=value)
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.entry = tk.Entry(
            self, textvariable=self.var, bd=0, relief="flat", bg=SLOT, fg=INK_WHITE,
            insertbackground=CYAN, font=font or FT.body, highlightthickness=0,
            justify=justify, selectbackground=CYAN, selectforeground=BLACK,
        )
        self.entry.place(x=12, y=(height - 22) / 2, width=width - 24, height=22)
        self._focus = False
        self.entry.bind("<FocusIn>", self._on_focus, add="+")
        self.entry.bind("<FocusOut>", self._on_blur, add="+")
        self.bind("<Configure>", self._sync)
        if on_change is not None:
            self.var.trace_add("write", lambda *a: on_change())
        self._draw()

    def _sync(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        self.entry.place_configure(x=12, y=(h - 22) / 2, width=max(10, w - 24), height=22)
        self._draw()

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        cv = self.canvas
        cv.delete("all")
        pixel_recess(cv, 0, 0, w, h, SLOT, outline=CYAN if self._focus else BEVEL_LIGHT)

    def _on_focus(self, _e):
        self._focus = True
        self._draw()

    def _on_blur(self, _e):
        self._focus = False
        self._draw()

    def get(self) -> str:
        return self.var.get()

    def set(self, value):
        self.var.set(value)

    def focus(self):
        self.entry.focus_set()
        self.entry.selection_range(0, "end")


class TimePicker(tk.Frame):
    def __init__(self, master, width=140, height=42, value="16:00", bg=PANEL, on_change=None):
        super().__init__(master, bg=bg, width=width, height=height)
        self.pack_propagate(False)
        self.var = tk.StringVar(value=value)
        self._focus = False
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.entry = tk.Entry(
            self, textvariable=self.var, bd=0, relief="flat", bg=SLOT, fg=INK_WHITE,
            insertbackground=CYAN, font=FT.body, highlightthickness=0, justify="center",
            selectbackground=CYAN, selectforeground=BLACK,
        )
        self.entry.place(x=8, y=(height - 22) / 2, width=width - 44, height=22)
        self.entry.bind("<FocusIn>", self._on_focus, add="+")
        self.entry.bind("<FocusOut>", self._on_blur, add="+")
        self.canvas.bind("<Button-1>", self._on_click)
        self.canvas.bind("<Motion>", self._on_motion)
        self.canvas.bind("<Leave>", lambda e: self._set_hover(None))
        self._hover = None
        self.bind("<Configure>", self._sync)
        if on_change is not None:
            self.var.trace_add("write", lambda *a: on_change())
        self._draw()

    def _sync(self, _e=None):
        w, h = self.winfo_width(), self.winfo_height()
        self.entry.place_configure(x=8, y=(h - 22) / 2, width=max(10, w - 44), height=22)
        self._draw()

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        cv = self.canvas
        cv.delete("all")
        pixel_recess(cv, 0, 0, w, h, SLOT, outline=CYAN if self._focus else BEVEL_LIGHT)
        bx = w - 28
        bw = 24
        # two square stepper buttons
        for i, direction in enumerate(("up", "down")):
            y0 = 4 + i * (h - 8) / 2
            y1 = y0 + (h - 8) / 2 - 1
            hov = self._hover == direction
            cv.create_rectangle(bx, y0, bx + bw, y1, fill="#2f3136" if not hov else "#3d4046", outline="")
            draw_tri(cv, bx + bw / 2, (y0 + y1) / 2, direction, CYAN if hov else MUTED, 3.4)

    def _on_focus(self, _e):
        self._focus = True
        self._draw()

    def _on_blur(self, _e):
        self._focus = False
        self._draw()

    def _step_zone(self, e):
        if e.x < self.winfo_width() - 30:
            return None
        return "up" if e.y < self.winfo_height() / 2 else "down"

    def _set_hover(self, zone):
        if zone != self._hover:
            self._hover = zone
            self._draw()

    def _on_motion(self, e):
        self._set_hover(self._step_zone(e))

    def _on_click(self, e):
        zone = self._step_zone(e)
        if zone is None:
            self.entry.focus_set()
            return
        try:
            slot = parse_day_time(0, self.var.get())
            mins = slot * 15
        except ValueError:
            mins = 16 * 60
        mins = (mins + (15 if zone == "up" else -15)) % (24 * 60)
        self.var.set(f"{mins // 60:02d}:{mins % 60:02d}")

    def get(self) -> str:
        return self.var.get()


class _Dropdown(tk.Toplevel):
    ROW_H = 32

    def __init__(self, host: "SelectBox", options, value, on_pick):
        super().__init__(host)
        self.host = host
        self.options = list(options)
        self.value = value
        self.on_pick = on_pick
        self.overrideredirect(True)
        self.configure(bg=BLACK)
        w = max(80, host.winfo_width())
        h = len(self.options) * self.ROW_H + 8
        x = host.winfo_rootx()
        y = host.winfo_rooty() + host.winfo_height() + 2
        sw, sh = self.winfo_screenwidth(), self.winfo_screenheight()
        if x + w > sw - 8:
            x = sw - w - 8
        if y + h > sh - 8:
            y = host.winfo_rooty() - h - 2
        self.geometry(f"{w}x{h}+{x}+{y}")
        self.canvas = tk.Canvas(self, bg=SLOT_DARK, highlightthickness=0, bd=0)
        self.canvas.pack(fill="both", expand=True)
        self._hover = None
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("<Leave>", lambda e: self._set_hover(None))
        self.canvas.bind("<ButtonRelease-1>", self._click)
        self.bind("<Escape>", lambda e: self.close())
        self._draw()
        self.after(10, self._bind_outside)

    def _draw(self):
        cv = self.canvas
        w = cv.winfo_width() or self.winfo_width()
        h = cv.winfo_height() or self.winfo_height()
        cv.delete("all")
        cv.create_rectangle(0, 0, w, h, fill=SLOT_DARK, outline="")
        for i, (key, label) in enumerate(self.options):
            y0 = 3 + i * self.ROW_H
            y1 = y0 + self.ROW_H
            active = key == self.value
            if active:
                cv.create_rectangle(4, y0, w - 4, y1 - 2, fill="#16302d", outline="")
                cv.create_rectangle(4, y0, 8, y1 - 2, fill=CYAN, outline="")
            elif i == self._hover:
                cv.create_rectangle(4, y0, w - 4, y1 - 2, fill="#2f3136", outline="")
            cv.create_text(
                16, (y0 + y1) / 2, text=label, anchor="w",
                fill=CYAN if active else (INK if i == self._hover else INK2),
                font=FT.body,
            )
            if active:
                draw_check_px(cv, w - 27, (y0 + y1) / 2 - 6, 12, CYAN, 2)
        cv.create_rectangle(0, 0, w - 1, h - 1, outline="#3a3d44", width=1)

    def _index_at(self, e):
        i = int((e.y - 3) // self.ROW_H)
        return i if 0 <= i < len(self.options) else None

    def _set_hover(self, idx):
        if idx != self._hover:
            self._hover = idx
            self._draw()

    def _motion(self, e):
        self._set_hover(self._index_at(e))

    def _click(self, e):
        idx = self._index_at(e)
        if idx is not None:
            self.on_pick(self.options[idx][0])
            self.close()

    def _bind_outside(self):
        try:
            self._outside_funcid = self.host.winfo_toplevel().bind("<Button-1>", self._outside, add="+")
            self._bound = True
        except tk.TclError:
            pass

    def _outside(self, _e):
        self.close()

    def close(self):
        try:
            funcid = getattr(self, "_outside_funcid", None)
            if funcid:
                self.host.winfo_toplevel().unbind("<Button-1>", funcid)
            else:
                self.host.winfo_toplevel().unbind("<Button-1>")
        except tk.TclError:
            pass
        try:
            self.destroy()
        except tk.TclError:
            pass
        self.host._popup = None


class SelectBox(tk.Frame):
    def __init__(self, master, width=140, height=42, options=(), value=None, bg=PANEL, command=None, font=None):
        super().__init__(master, bg=bg, width=width, height=height)
        self.pack_propagate(False)
        self._opts = list(options)
        self.value = value if value is not None else (self._opts[0][0] if self._opts else "")
        self._command = command
        self._popup = None
        self._hover = False
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self._font = font or FT.body
        self.canvas.bind("<ButtonRelease-1>", self._open)
        self.canvas.bind("<Enter>", lambda e: self._set_hover(True))
        self.canvas.bind("<Leave>", lambda e: self._set_hover(False))
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _set_hover(self, val):
        self._hover = val
        self._draw()

    def _label(self):
        for key, label in self._opts:
            if key == self.value:
                return label
        return str(self.value)

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4:
            return
        cv = self.canvas
        cv.delete("all")
        pixel_recess(cv, 0, 0, w, h, SLOT if not self._hover else "#22242a",
                     outline=CYAN if self._hover else BEVEL_LIGHT)
        cv.create_text(12, h / 2, text=self._label(), anchor="w", fill=INK, font=self._font)
        draw_tri(cv, w - 16, h / 2 + 1, "down", CYAN if self._hover else MUTED, 3.6)

    def _open(self, _e=None):
        if self._popup is not None:
            try:
                self._popup.close()
            except tk.TclError:
                self._popup = None
            return
        self._popup = _Dropdown(self, self._opts, self.value, self._pick)

    def _pick(self, key):
        self.value = key
        self._draw()
        if self._command:
            self._command(key)

    def set_value(self, key):
        self._pick(key)


class ToggleSwitch(tk.Canvas):
    def __init__(self, master, width=440, height=44, value=False, text="", sub="", command=None, bg=PANEL):
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._value = bool(value)
        self._text = text
        self._sub = sub
        self._command = command
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._toggle)
        self._draw()

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        self.delete("all")
        tw, th = 40, 20
        x0 = w - tw
        y0 = h / 2 - th / 2
        if self._sub:
            avail = max(40, w - tw - 18)
            self.create_text(0, h / 2 - 9, text=ellipsize(FT.body, self._text, avail), anchor="w", fill=INK, font=FT.body)
            self.create_text(0, h / 2 + 10, text=ellipsize(FT.tiny, self._sub, avail), anchor="w", fill=MUTED, font=FT.tiny)
        else:
            self.create_text(0, h / 2, text=ellipsize(FT.body, self._text, max(40, w - tw - 18)), anchor="w", fill=INK, font=FT.body)
        pixel_recess(self, x0, y0, x0 + tw, y0 + th, "#2f6b35" if self._value else SLOT, outline="#3a3d44")
        knob = 12
        kx = x0 + tw - th + 3 if self._value else x0 + 4
        pixel_box(self, kx, y0 + 4, kx + knob, y0 + 4 + knob, CYAN if self._value else "#c3c6cc")

    def _toggle(self, _e=None):
        self._value = not self._value
        self._draw()
        if self._command:
            self._command(self._value)

    @property
    def value(self):
        return self._value


class DifficultyPicker(tk.Frame):
    OPTIONS = ((1, "易"), (2, "中"), (3, "难"))

    def __init__(self, master, value=2, width=452, height=38, bg=PANEL):
        super().__init__(master, bg=bg, width=width, height=height)
        self.pack_propagate(False)
        self.value = int(value)
        self._hover = None
        self.canvas = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self.canvas.bind("<ButtonRelease-1>", self._click)
        self.canvas.bind("<Motion>", self._motion)
        self.canvas.bind("<Leave>", lambda e: self._set_hover(None))
        self.bind("<Configure>", lambda e: self._draw())
        self._draw()

    def _chip_w(self):
        return 78

    def _chip_box(self, i):
        x0 = 0 + i * (self._chip_w() + 8)
        return x0, 0, x0 + self._chip_w(), self.winfo_height() - 1

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        cv = self.canvas
        cv.delete("all")
        for i, (val, label) in enumerate(self.OPTIONS):
            x0, y0, x1, y1 = self._chip_box(i)
            active = val == self.value
            hover = self._hover == i
            fill = "#16302d" if active else ("#2f3136" if hover else SLOT)
            pixel_box(cv, x0, y0, x1, y1, fill)
            if active or hover:
                cv.create_rectangle(x0, y0, x0 + 2, y1, fill=CYAN, outline="")
            cy = (y0 + y1) / 2
            for j in range(3):
                sx = x0 + 14 + j * 9
                if j < val:
                    cv.create_rectangle(sx, cy - 3, sx + 6, cy + 3, fill=GOLD, outline="")
                else:
                    cv.create_rectangle(sx, cy - 3, sx + 6, cy + 3, fill="#3a3d44", outline="")
            cv.create_text(x0 + 44, cy, text=label, anchor="w",
                           fill=CYAN if active else (INK if hover else INK2), font=FT.small)

    def _index_at(self, e):
        for i in range(len(self.OPTIONS)):
            x0, y0, x1, y1 = self._chip_box(i)
            if x0 <= e.x <= x1 and y0 <= e.y <= y1:
                return i
        return None

    def _set_hover(self, idx):
        if idx != self._hover:
            self._hover = idx
            self._draw()

    def _motion(self, e):
        self._set_hover(self._index_at(e))

    def _click(self, e):
        idx = self._index_at(e)
        if idx is not None:
            self.value = self.OPTIONS[idx][0]
            self._draw()


class MultiChecks(tk.Canvas):
    """前置任务多选：暗色方块清单，可滚动。"""

    def __init__(self, master, width=452, height=208, items=(), bg=PANEL):
        super().__init__(master, width=width, height=height, bg=bg, highlightthickness=0, bd=0)
        self.items = list(items)
        self.selected = set()
        self.row_h = 32
        self.offset = 0
        self._hover = None
        self.bind("<Configure>", lambda e: self._draw())
        self.bind("<Button-1>", self._click)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._set_hover(None))
        self.bind("<MouseWheel>", self._wheel)
        self.bind("<Enter>", lambda e: self.bind_all("<MouseWheel>", self._wheel))
        self.bind("<Leave>", lambda e: self.unbind_all("<MouseWheel>"), add="+")
        self._draw()

    def _visible(self):
        return max(1, (self.winfo_height() - 8) // self.row_h)

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 10:
            return
        cv = self
        cv.delete("all")
        pixel_recess(cv, 0, 0, w, h, SLOT_DARK, light=BEVEL_LIGHT, dark=BLACK)
        if not self.items:
            cv.create_text(w / 2, h / 2, text="暂无可作为前置的任务", fill=MUTED, font=FT.small, anchor="center")
            return
        vis = self._visible()
        self.offset = max(0, min(self.offset, max(0, len(self.items) - vis)))
        y = 4
        for idx in range(self.offset, min(len(self.items), self.offset + vis)):
            item = self.items[idx]
            row_y0 = y
            row_y1 = y + self.row_h
            if idx == self._hover:
                cv.create_rectangle(4, row_y0 + 1, w - 8, row_y1 - 1, fill="#23252b", outline="")
            checked = item[0] in self.selected
            bx, by = 14, row_y0 + self.row_h / 2 - 8
            if checked:
                pixel_box(cv, bx, by, bx + 16, by + 16, GREEN_BTN)
                draw_check_px(cv, bx + 2, by + 2, 11, BLACK, 2)
            else:
                pixel_box(cv, bx, by, bx + 16, by + 16, SLOT, outline=BEVEL_LIGHT)
            avail = max(40, w - 44 - 92)
            cv.create_text(40, row_y0 + self.row_h / 2, text=ellipsize(FT.small, item[1], avail),
                           anchor="w", fill=INK if checked else INK2, font=FT.small)
            if len(item) > 2 and item[2] is not None:
                cv.create_text(w - 16, row_y0 + self.row_h / 2, text=day_time(item[2]),
                               anchor="e", fill=MUTED, font=FT.tiny)
            y += self.row_h
        if len(self.items) > vis:
            track_h = h - 12
            bar_h = max(22, track_h * vis / len(self.items))
            bar_y = 6 + (track_h - bar_h) * (self.offset / max(1, len(self.items) - vis))
            cv.create_rectangle(w - 7, 4, w - 3, h - 4, fill=SLOT_DEEP, outline="")
            cv.create_rectangle(w - 7, bar_y, w - 3, bar_y + bar_h, fill=BEVEL_LIGHT2, outline="")

    def _index_at(self, e):
        local = e.y - 4
        if local < 0:
            return None
        idx = self.offset + int(local // self.row_h)
        vis = self._visible()
        if 0 <= idx < len(self.items) and idx < self.offset + vis:
            return idx
        return None

    def _set_hover(self, idx):
        if idx != self._hover:
            self._hover = idx
            self._draw()

    def _motion(self, e):
        self._set_hover(self._index_at(e))

    def _click(self, e):
        idx = self._index_at(e)
        if idx is None:
            return
        key = self.items[idx][0]
        if key in self.selected:
            self.selected.discard(key)
        else:
            self.selected.add(key)
        self._draw()

    def _wheel(self, e):
        if len(self.items) <= self._visible():
            return
        delta = int(e.delta / 120) if e.delta else 0
        if delta:
            self.offset = max(0, min(self.offset - delta, max(0, len(self.items) - self._visible())))
            self._draw()

    def selected_ids(self):
        return set(self.selected)


# ---------------------------------------------------------------------------
# 左栏：任务清单（Minecraft inventory slot 风格）
# ---------------------------------------------------------------------------


class TaskList(tk.Canvas):
    CARD_H = 88
    GAP = 4

    def __init__(self, master, app):
        super().__init__(master, bg=PANEL, highlightthickness=0, bd=0, yscrollincrement=22)
        self.app = app
        self._hover = None
        self._drag = None
        self._content_h = 0
        self._rects = {}
        self.bind("<Configure>", lambda e: self.redraw(keep_view=True))
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonPress-1>", self._press)
        self.bind("<B1-Motion>", self._drag_move)
        self.bind("<ButtonRelease-1>", self._release)
        self.bind("<Enter>", self._on_enter)
        self.bind("<MouseWheel>", self._wheel)

    # -- helpers ----------------------------------------------------------
    def content_height(self):
        if not self.app.views:
            return self.winfo_height()
        return 2 + len(self.app.views) * (self.CARD_H + self.GAP)

    def _on_enter(self, _e):
        self.bind_all("<MouseWheel>", self._wheel)

    def _leave(self, _e):
        try:
            self.unbind_all("<MouseWheel>")
        except tk.TclError:
            pass
        if self._drag is None and self._hover is not None:
            self._hover = None
            self.redraw(keep_view=True)

    # -- drawing ----------------------------------------------------------
    def redraw(self, keep_view=False):
        top = self.canvasy(0) if keep_view else 0
        self.delete("all")
        self._rects = {}
        w, h = self.winfo_width(), self.winfo_height()
        if w < 40 or h < 20:
            return
        if not self.app.views:
            self._draw_empty(w, h)
            self._content_h = h
            self.configure(scrollregion=(0, 0, w, h))
            return
        y = 2
        for i, view in enumerate(self.app.views):
            self._draw_card(i, view, 1, y, w - 10, y + self.CARD_H)
            y += self.CARD_H + self.GAP
        self._content_h = y + 2
        self.configure(scrollregion=(0, 0, w, self._content_h))
        if keep_view and top:
            self.yview_moveto(min(1.0, top / max(1, self._content_h)))
        self._sync_scrollbar()

    def _draw_empty(self, w, h):
        cx, cy = w / 2, h / 2 - 48
        # 空态只留一块淡色留白，不叠边框
        self.create_rectangle(cx - 36, cy - 26, cx + 36, cy + 26, fill=SLOT, outline="")
        self.create_rectangle(cx - 9, cy - 9, cx + 9, cy + 9, fill="#343941", outline="")
        self.create_text(cx, cy + 54, text="任务清单为空", fill=CYAN, font=FT.subtitle, anchor="center")
        self.create_text(cx, cy + 82, text="点右上「添加任务」放入第一项", fill=MUTED, font=FT.small, anchor="center")

    def _draw_card(self, idx, view, x0, y, w, y2):
        task = view.task
        selected = task.id == self.app.selected_task_id
        hover = idx == self._hover
        x1 = x0 + w
        h = self.CARD_H
        fill = "#1b2c2e" if selected else ("#22252b" if hover else SLOT)
        self.create_rectangle(x0, y, x1, y2, fill=fill, outline="")
        if selected:
            self.create_rectangle(x0, y, x0 + 3, y2, fill=CYAN, outline="")
        self._rects[idx] = (x0, y, x1, y2)
        done = view.status == "done"
        color = "#7fa57f" if done else self.app.task_color(task.id)
        # color block
        pixel_swatch(self, x0 + 12, y + 8, 14, color)
        # status chip
        label, scol = STATUS_INFO.get(view.status, (view.status or "待排", MUTED, "#24211a"))[:2]
        bgc = STATUS_INFO.get(view.status, ("", MUTED, "#24211a"))[2]
        cw = FT.tiny.measure(label) + 14
        cx0 = x1 - cw - 8
        cy0 = y + 5
        self.create_rectangle(cx0, cy0, x1 - 8, cy0 + 19, fill=bgc, outline="")
        self.create_text((cx0 + x1 - 8) / 2, cy0 + 9.5, text=label, fill=scol, font=FT.tiny, anchor="center")
        # title
        title_x = x0 + 31
        title_max = (cx0 - 6) - title_x
        self.create_text(title_x, y + 4, text=ellipsize(FT.body13, task.title, max(20, title_max)),
                         fill="#9ca89e" if done else INK_WHITE, font=FT.body13, anchor="nw")
        # meta
        mins = getattr(task, "duration", 0) * 15
        meta = f"{mins} 分钟 · 截止 {day_time(getattr(task, 'deadline', 0))}"
        self.create_text(x0 + 12, y + 26, text=ellipsize(FT.small, meta, w - 24),
                         fill="#a6aaa7" if done else INK2, font=FT.small, anchor="nw")
        # tags: importance / difficulty / continuous / deps
        ty = y + 46
        tx = x0 + 12
        self.create_text(tx, ty + 1, text="重要度", fill=MUTED, font=FT.tiny, anchor="nw")
        tx += FT.tiny.measure("重要度") + 6
        imp = int(getattr(task, "importance", 3) or 3)
        for k in range(5):
            sx = tx + k * 8
            if k < imp:
                self.create_rectangle(sx, ty + 6, sx + 7, ty + 13, fill=GOLD, outline="")
            else:
                self.create_rectangle(sx, ty + 6, sx + 7, ty + 13, fill="#3a3d44", outline="")
        tx += 5 * 8 + 8
        self.create_text(tx, ty + 1, text="难度", fill=MUTED, font=FT.tiny, anchor="nw")
        tx += FT.tiny.measure("难度") + 6
        diff = int(getattr(task, "difficulty", 1) or 1)
        for k in range(3):
            sx = tx + k * 10
            if k < diff:
                self.create_rectangle(sx, ty + 6, sx + 7, ty + 13, fill=GOLD, outline="")
            else:
                self.create_rectangle(sx, ty + 6, sx + 7, ty + 13, fill="#3a3d44", outline="")
        tx += 3 * 10 + 6
        if getattr(task, "continuous", False):
            cw2 = FT.tiny.measure("连续") + 10
            self.create_rectangle(tx, ty - 1, tx + cw2, ty + 18, fill="#153c3a", outline="")
            self.create_text(tx + cw2 / 2, ty + 8.5, text="连续", fill=CYAN, font=FT.tiny, anchor="center")
            tx += cw2 + 7
        deps = tuple(getattr(task, "deps", ()) or ())
        if deps:
            names = "、".join(self.app.task_title(d) for d in deps[:1])
            if len(deps) > 1:
                names += f" +{len(deps) - 1}"
            dep_text = "前置 " + names
            self.create_text(tx, ty + 1, text=ellipsize(FT.tiny, dep_text, x1 - 10 - tx),
                             fill="#8e929a", font=FT.tiny, anchor="nw")
        else:
            self.create_text(tx, ty + 1, text="无前置", fill=DIM, font=FT.tiny, anchor="nw")
        # footer
        fy = y + 66
        blocks = sorted(getattr(view, "blocks", None) or [])
        if view.status == "done":
            foot, fcolor = "已完成 · 无需再安排", COMPLETED
        elif view.status in ("late", "blocked"):
            foot = zh_text((view.reason or "未能按时排入").strip())
            fcolor = RED
        elif view.status == "partial":
            foot = f"部分排入 · 共 {sum(e - s for s, e in blocks) * 15} 分钟"
            fcolor = GOLD
        elif view.status == "pending":
            foot, fcolor = "等待可用空档", "#c6b07a"
        else:
            if len(blocks) <= 1:
                foot = "已排入 " + (f"{slot_time(blocks[0][0])}–{slot_time(blocks[0][1])}" if blocks else "—")
            else:
                foot = f"已排 {len(blocks)} 段 · 共 {sum(e - s for s, e in blocks) * 15} 分钟"
            fcolor = GREEN
        self.create_text(x0 + 12, fy, text=ellipsize(FT.small, foot, w - 24),
                         fill=fcolor, font=FT.small, anchor="nw")

    # -- interaction ------------------------------------------------------
    def _index_at(self, y):
        if not self.app.views:
            return None
        cy = self.canvasy(y) - 2
        if cy < 0:
            return None
        idx = int(cy // (self.CARD_H + self.GAP))
        if idx < 0 or idx >= len(self.app.views):
            return None
        top = idx * (self.CARD_H + self.GAP)
        if top <= cy <= top + self.CARD_H:
            return idx
        return None

    def _motion(self, e):
        if self._drag is not None:
            return
        scrollable = self._content_h > self.winfo_height() + 2
        over_bar = e.x >= self.winfo_width() - 11 and scrollable
        idx = self._index_at(e.y)
        if over_bar:
            self.configure(cursor="sb_v_double_arrow")
        elif idx is not None:
            self.configure(cursor="hand2")
        else:
            self.configure(cursor="")
        if idx != self._hover:
            self._hover = idx
            self.redraw(keep_view=True)

    def _press(self, e):
        if e.x >= self.winfo_width() - 11 and self._content_h > self.winfo_height() + 2:
            self._drag = (e.y, self.canvasy(0))
            return
        idx = self._index_at(e.y)
        if idx is not None:
            self.app.select_task(self.app.views[idx].task.id)

    def _drag_move(self, e):
        if self._drag is None:
            return
        y0, top0 = self._drag
        h = self.winfo_height()
        span = self._content_h - h
        if span <= 0:
            return
        bar_h = max(30, h * h / self._content_h)
        dy = e.y - y0
        new_top = top0 + dy * span / max(1, h - bar_h)
        self.yview_moveto(max(0.0, min(1.0, new_top / self._content_h)))
        self._sync_scrollbar()

    def _release(self, _e):
        self._drag = None

    def _wheel(self, e):
        if self._content_h <= self.winfo_height() + 2:
            return
        delta = int(e.delta / 120) if e.delta else 0
        if delta:
            self.yview_scroll(-delta * 3, "units")
            self._sync_scrollbar()

    def _sync_scrollbar(self):
        self.delete("sbar")
        w, h = self.winfo_width(), self.winfo_height()
        if self._content_h <= h + 2:
            return
        self.create_rectangle(w - 8, 2, w - 2, h - 2, fill=SLOT_DEEP, outline="", tags="sbar")
        bar_h = max(30, h * h / self._content_h)
        top = min(self.canvasy(0), max(0, self._content_h - h))
        y = max(2.0, min(h - bar_h - 2, top / self._content_h * h))
        self.create_rectangle(w - 7, y, w - 3, y + bar_h, fill=BEVEL_LIGHT2, outline="", tags="sbar")

    def reveal(self, task_id):
        for i, view in enumerate(self.app.views):
            if view.task.id == task_id:
                top = 2 + i * (self.CARD_H + self.GAP)
                h = self.winfo_height()
                cur = self.canvasy(0)
                if top < cur or top + self.CARD_H > cur + h:
                    self.yview_moveto(max(0.0, (top - 6) / max(1, self._content_h)))
                    self._sync_scrollbar()
                return


# ---------------------------------------------------------------------------
# 中栏：今日议程清单（一天的行动顺序，不是正式周课表）
# ---------------------------------------------------------------------------

class TimelineView(tk.Canvas):
    """今日议程清单：一天的真实执行顺序，不再使用按小时拉伸的周课表网格。"""

    ROW_GAP = 2
    ROW_X0 = 2
    TIME_X = 16
    ROW_PAD_R = 10
    HEADER_LINE_Y = 55
    CONTENT_Y = 60

    def __init__(self, master, app):
        super().__init__(master, bg=PANEL, highlightthickness=0, bd=0)
        self.app = app
        self._items = []
        self._unplaced = []
        self._now_hint = ""
        self._hover_key = None
        self._tip_key = None
        self._job = None
        self.TIME_W = FT.mc10.measure("00:00–00:00")
        self.bind("<Configure>", self._schedule)
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", self._leave)
        self.bind("<Button-1>", self._click)

    def _schedule(self, _e=None):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(16, self._do_redraw)

    def _do_redraw(self):
        self._job = None
        self.redraw()

    # -- style -------------------------------------------------------------
    def _block_style(self, it):
        """保留旧的 kind 配色源（任务色/自定义等）；议程只用它作左侧状态条与类别文字。"""
        kind = it["kind"]
        if kind == "task":
            c = self.app.task_color(it.get("task_id"))
            return c, lighten(c, 0.35), darken(c, 0.42), "#ffffff", "#f2e7c9", "task"
        if kind == "class":
            return "#3a4c63", "#607897", "#1a2534", "#e7eef7", "#b6c7db", "class"
        if kind == "meeting":
            return "#9c3a30", "#d06254", "#491610", "#fff1e7", "#f1c4b7", "meeting"
        if kind == "completed":
            return "#2b4a36", "#446a50", "#102218", "#bfdcc0", "#8eaf94", "completed"
        if kind == "rest":
            return "#2a2c31", "#43464e", "#111216", "#bcc0c9", "#8c909a", "rest"
        return (CUSTOM_KIND_FILL, CUSTOM_KIND_LIGHT, CUSTOM_KIND_DARK,
                CUSTOM_KIND_TEXT, CUSTOM_KIND_SUB, "custom")

    def _node_title(self, node, busy_titles):
        if node.kind == "task":
            return self.app.task_title(node.ref)
        title = busy_titles.get(node.ref, "")
        return title or kind_label(node.kind)

    @staticmethod
    def _is_pure_rest(node, title):
        return node.kind == "rest" and str(title).strip() in ("", "休息")

    # -- draw --------------------------------------------------------------
    def redraw(self):
        self.delete("all")
        self._items = []
        self._unplaced = []
        self._now_hint = ""
        self._hover_key = None
        self._tip_key = None
        w, h = self.winfo_width(), self.winfo_height()
        if w < 120 or h < 100:
            return
        result = self.app.result
        day = self.app.day
        now = int(getattr(result, "now", 248))
        now_day = slot_day(now)
        same_day = day == now_day
        day_past = day < now_day
        lo = day * SLOTS_PER_DAY + DAY_START_SLOT
        hi = day * SLOTS_PER_DAY + DAY_END_SLOT
        all_nodes = [n for n in (getattr(result, "timeline_nodes", ()) or ())
                     if n.end > lo and n.start < hi]
        busy_titles = self.app.busy_titles()

        entries, free_nodes = [], []
        for node in all_nodes:
            title = self._node_title(node, busy_titles)
            if node.kind == "free":
                free_nodes.append(node)
                continue
            if self._is_pure_rest(node, title):
                continue
            entries.append((node, title))

        # 只统计当天 07:00–23:00 窗口内；无休息/占用边的合法自定义数据里
        # free 节点可能是整周 0–672，不能直接把整段算成“今日空档”。
        free_min = sum(
            max(0, min(int(n.end), hi) - max(int(n.start), lo)) * 15
            for n in free_nodes
        )
        free_count = len(free_nodes)
        unique_tasks = []
        seg_totals = {}
        for node, _title in entries:
            if node.kind == "task":
                if node.ref not in unique_tasks:
                    unique_tasks.append(node.ref)
                seg_totals[node.ref] = seg_totals.get(node.ref, 0) + 1
        fixed_count = sum(1 for node, _title in entries if node.kind != "task")
        summary_info = self.app.summary()
        summary = (f"今日任务 {len(unique_tasks)} 项 · 固定 {fixed_count} 项 · "
                   f"空档 {free_count} 段 {int(free_min)} 分钟 · "
                   f"已排 {summary_info['placed']}/{summary_info['active']}")

        # 顶部紧凑日期/状态/汇总条
        self.create_text(0, 2, text=f"{DAYS[day]} {DAY_DATES[day]}", anchor="nw",
                         fill=INK_WHITE, font=FT.title)
        if same_day:
            status, scol = f"今天 · 现在 {slot_time(now)}", GOLD
        elif day_past:
            status, scol = f"已过 · 现在 {DAYS[now_day]} {slot_time(now)}", "#aeb6bf"
        else:
            status, scol = f"未到 · 现在 {DAYS[now_day]} {slot_time(now)}", CYAN
        self.create_text(w, 7, text=status, anchor="ne", fill=scol, font=FT.small)
        sfont = FT.small if FT.small.measure(summary) <= w else FT.tiny
        self.create_text(0, 33, text=ellipsize(sfont, summary, w), anchor="nw",
                         fill="#adb6be", font=sfont)
        self.create_line(0, self.HEADER_LINE_Y, w, self.HEADER_LINE_Y, fill="#3a3d46", width=1)

        content_y = self.CONTENT_Y
        cover = next((n for n in all_nodes if n.start <= now < n.end), None) if same_day else None
        cover_title = self._node_title(cover, busy_titles) if cover is not None else ""
        now_free = same_day and (
            cover is None or cover.kind == "free" or self._is_pure_rest(cover, cover_title)
        )
        if now_free:
            nxt = next(((n, t) for n, t in entries if n.start > now), None)
            if nxt is not None:
                self._now_hint = f"现在空着 · 下一项：{nxt[1]}（{slot_time(nxt[0].start)}）"
            else:
                self._now_hint = "现在空着 · 今日余下没有安排"
            self.create_rectangle(self.ROW_X0, content_y, w - 2, content_y + 26,
                                  fill="#193035", outline="")
            self.create_rectangle(self.ROW_X0, content_y, self.ROW_X0 + 3, content_y + 26,
                                  fill=CYAN, outline="")
            self.create_text(12, content_y + 4, text=ellipsize(FT.small, self._now_hint, w - 24),
                             anchor="nw", fill="#a7ece3", font=FT.small)
            content_y += 32

        row_x0, row_x1 = self.ROW_X0, w - 2
        time_x = self.TIME_X
        title_x = time_x + self.TIME_W + 9
        right = w - 12
        lh_task = FT.body13.metrics("linespace")
        lh_meta = FT.tiny.metrics("linespace")
        lh_fixed = FT.small.metrics("linespace")
        row_y = content_y
        seen = {}

        for node, title in entries:
            is_task = node.kind == "task"
            view = self.app.views_by_id.get(node.ref) if is_task else None
            task = getattr(view, "task", None) if is_task else None
            is_now = same_day and node.start <= now < node.end
            is_past = day_past or (same_day and node.end <= now)
            selected = is_task and node.ref == self.app.selected_task_id
            style = self._block_style({"kind": node.kind, "task_id": node.ref,
                                       "start": node.start, "end": node.end})
            base_accent = style[0]
            if is_now:
                bg, accent = "#173538", base_accent
                title_col, meta_col, time_col = INK_WHITE, "#d4eae7", GOLD
            elif is_past:
                bg, accent = "#1b1d22", mix(base_accent, "#1b1d22", 0.55)
                title_col, meta_col, time_col = "#9aa2ab", "#858e97", "#858e97"
            else:
                if is_task:
                    bg, accent = "#1c2027", base_accent
                    title_col, meta_col, time_col = INK_WHITE, "#b9c3cb", "#aab6be"
                else:
                    bg, accent = "#1c1f24", base_accent
                    title_col, meta_col, time_col = INK2, MUTED, "#939da6"
            t0, t1 = slot_time(node.start), slot_time(node.end)
            dur = fmt_duration((int(node.end) - int(node.start)) * 15)

            if is_task:
                total = seg_totals.get(node.ref, 1)
                seen[node.ref] = seen.get(node.ref, 0) + 1
                seg = seen[node.ref]
                continuous = bool(getattr(task, "continuous", False))
                deadline = day_time(getattr(task, "deadline", 0)) if task is not None else "—"
                bits = []
                if total > 1:
                    bits.append(f"第{seg}/{total}段")
                bits.extend(["连续" if continuous else "可拆分", dur, f"截止 {deadline}"])
                meta = " · ".join(bits)
                now_text = f"NOW {slot_time(now)}"
                now_w = FT.mc11.measure(now_text) if is_now else 0
                title_avail = max(50, right - title_x - (now_w + 10 if is_now else 0))
                tlines = wrap_text(FT.body13, title, int(title_avail)) or [title]
                mlines = wrap_text(FT.tiny, meta, int(right - title_x)) or [meta]
                row_h = 3 + len(tlines) * lh_task + 1 + len(mlines) * lh_meta + 4
                self.create_rectangle(row_x0, row_y, row_x1, row_y + row_h, fill=bg, outline="")
                self.create_rectangle(row_x0, row_y, row_x0 + 4, row_y + row_h, fill=accent, outline="")
                if selected:
                    self.create_rectangle(row_x0 + 1, row_y + 1, row_x1 - 1, row_y + row_h - 1,
                                          outline=CYAN, width=2)
                self.create_text(time_x, row_y + 6, text=f"{t0}–{t1}", anchor="nw",
                                 fill=time_col, font=FT.mc10)
                for i, line in enumerate(tlines):
                    self.create_text(title_x, row_y + 3 + i * lh_task, text=line, anchor="nw",
                                     fill=title_col, font=FT.body13)
                my = row_y + 3 + len(tlines) * lh_task + 1
                for j, line in enumerate(mlines):
                    self.create_text(title_x, my + j * lh_meta, text=line, anchor="nw",
                                     fill=meta_col, font=FT.tiny)
                if is_now:
                    self.create_text(right, row_y + 5, text=now_text, anchor="ne",
                                     fill=GOLD, font=FT.mc11)
                item = {
                    "row": "task", "kind": node.kind, "title": title, "task_id": node.ref,
                    "start": node.start, "end": node.end, "status": getattr(view, "status", ""),
                    "segment": seg, "segments": total, "is_now": is_now, "past": is_past,
                    "meta": meta, "x0": row_x0, "y0": row_y, "x1": row_x1, "y1": row_y + row_h,
                }
            else:
                meta = f"{kind_label(node.kind)} · {dur}"
                if is_now:
                    meta += " · 现在"
                meta_w = FT.tiny.measure(meta)
                title_avail = max(50, right - title_x - meta_w - 10)
                tlines = wrap_text(FT.small, title, int(title_avail)) or [title]
                row_h = 4 + len(tlines) * lh_fixed + 4
                self.create_rectangle(row_x0, row_y, row_x1, row_y + row_h, fill=bg, outline="")
                self.create_rectangle(row_x0, row_y, row_x0 + 3, row_y + row_h, fill=accent, outline="")
                self.create_text(time_x, row_y + 6, text=f"{t0}–{t1}", anchor="nw",
                                 fill=time_col, font=FT.mc10)
                for i, line in enumerate(tlines):
                    self.create_text(title_x, row_y + 4 + i * lh_fixed, text=line, anchor="nw",
                                     fill=title_col, font=FT.small)
                self.create_text(right, row_y + 5, text=meta, anchor="ne",
                                 fill=GOLD if is_now else meta_col, font=FT.tiny)
                item = {
                    "row": "fixed", "kind": node.kind, "title": title, "task_id": None,
                    "start": node.start, "end": node.end, "status": node.kind,
                    "is_now": is_now, "past": is_past, "meta": meta,
                    "x0": row_x0, "y0": row_y, "x1": row_x1, "y1": row_y + row_h,
                }
            self._items.append(item)
            row_y += row_h + self.ROW_GAP

        if not entries:
            self._draw_empty(w, content_y, free_min)
            row_y = content_y + 128

        # 未排入任务：不属于当天时间顺序，明确放在清单尾部的红色提示区（不画成时间块）
        unplaced_views = [v for v in self.app.views
                          if getattr(v, "status", "") not in ("scheduled", "done")]
        if unplaced_views:
            uy = row_y + (6 if entries else 2)
            if uy + 20 <= h - 4:
                self.create_text(0, uy, text="未排入（不占时间）", anchor="nw", fill="#ff9a9a", font=FT.tiny)
                uy += 20
                for view in unplaced_views:
                    title = getattr(getattr(view, "task", None), "title", "任务")
                    reason = zh_text(getattr(view, "reason", "") or "未能按时排入")
                    line = f"{title} · {reason}"
                    lines = wrap_text(FT.small, line, max(80, w - 28)) or [line]
                    rh = max(24, len(lines) * lh_fixed + 4)
                    if uy + rh > h - 4:
                        break
                    self.create_rectangle(self.ROW_X0, uy + 2, self.ROW_X0 + 3, uy + rh - 3, fill=RED, outline="")
                    for i, ln in enumerate(lines):
                        self.create_text(16, uy + 1 + i * lh_fixed, text=ln, anchor="nw",
                                         fill="#ffb0b0", font=FT.small)
                    self._unplaced.append({"title": title, "reason": reason,
                                           "status": getattr(view, "status", ""),
                                           "x0": self.ROW_X0, "y0": uy, "x1": w - 2, "y1": uy + rh})
                    uy += rh

    def _draw_empty(self, w, content_y, free_min):
        cy = content_y + 74
        self.create_text(w / 2, cy, text="今天没有固定安排或任务", fill=INK,
                         font=FT.body13, anchor="center")
        if free_min > 0:
            sub = f"07:00–23:00 全天可排 · 空档 {fmt_duration(int(free_min))}"
        else:
            sub = "当前没有可排空档"
        self.create_text(w / 2, cy + 29, text=ellipsize(FT.small, sub, w - 24), fill=MUTED,
                         font=FT.small, anchor="center")

    # -- hover / tooltip / select (kept from old timeline) -----------------
    def _hit(self, e):
        for it in reversed(self._items):
            if it["x0"] <= e.x <= it["x1"] and it["y0"] <= e.y <= it["y1"]:
                return it
        return None

    def _motion(self, e):
        it = self._hit(e)
        key = id(it) if it else None
        if key != self._hover_key:
            self._hover_key = key
            self.delete("hover")
            if it:
                self.create_rectangle(it["x0"] - 1, it["y0"] - 1, it["x1"] + 1, it["y1"] + 1,
                                      outline=CYAN, width=2, tags="hover")
                self.tag_raise("hover")
                self.configure(cursor="hand2" if it["task_id"] else "")
            else:
                self.configure(cursor="")
        if it and key != self._tip_key:
            self._tip_key = key
            self._draw_tip(it, e)
        elif not it and self._tip_key is not None:
            self._tip_key = None
            self.delete("tip")

    def _leave(self, _e):
        self._hover_key = None
        self._tip_key = None
        self.delete("hover")
        self.delete("tip")
        self.configure(cursor="")

    def _draw_tip(self, it, e):
        self.delete("tip")
        kind = kind_label(it["kind"])
        title = it["title"] or kind
        line2 = (f"{DAYS[self.app.day]} {slot_time(it['start'])}–{slot_time(it['end'])} · "
                 f"{fmt_duration((it['end'] - it['start']) * 15)}")
        if it.get("task_id"):
            view = self.app.views_by_id.get(it["task_id"])
            st = STATUS_INFO.get(getattr(view, "status", ""), (kind, CYAN))[0]
            line3 = f"任务 · {st}"
        else:
            line3 = kind
        max_title_w = min(338, max(220, self.winfo_width() - 34))
        title_lines = wrap_text(FT.body, title, max_title_w)
        lh = FT.body.metrics("linespace")
        lh2 = FT.small.metrics("linespace")
        lh3 = FT.tiny.metrics("linespace")
        widths = [FT.body.measure(t) for t in title_lines] + [FT.small.measure(line2), FT.tiny.measure(line3)]
        tw = max(220, min(360, max(widths) + 22))
        inner = tw - 22
        if any(FT.body.measure(t) > inner for t in title_lines):
            title_lines = wrap_text(FT.body, title, inner)
            widths = [FT.body.measure(t) for t in title_lines] + [FT.small.measure(line2), FT.tiny.measure(line3)]
            tw = max(220, min(360, max(widths) + 22))
        th = 8 + len(title_lines) * lh + 4 + lh2 + 4 + lh3 + 8
        x = min(max(6, e.x + 16), max(6, self.winfo_width() - tw - 6))
        y = it["y0"] - th - 6
        if y < 4:
            y = it["y1"] + 6
        y = min(y, max(4, self.winfo_height() - th - 4))
        self.create_rectangle(x, y, x + tw, y + th, fill="#0d1013", outline=CYAN, width=1, tags="tip")
        cy = y + 8
        for t in title_lines:
            self.create_text(x + 11, cy, text=t, anchor="nw", fill=INK_WHITE, font=FT.body, tags="tip")
            cy += lh
        cy += 4
        self.create_text(x + 11, cy, text=ellipsize(FT.small, line2, tw - 22), anchor="nw",
                         fill=INK2, font=FT.small, tags="tip")
        cy += lh2 + 4
        self.create_text(x + 11, cy, text=ellipsize(FT.tiny, line3, tw - 22), anchor="nw",
                         fill=CYAN, font=FT.tiny, tags="tip")
        self.tag_raise("tip")

    def _click(self, e):
        it = self._hit(e)
        self.app.select_task(it["task_id"] if it else None)


# ---------------------------------------------------------------------------
# 右栏：三个课程知识视图公共部件
# ---------------------------------------------------------------------------


def console_title(cv: tk.Canvas, w: int, title: str, y: int = 0) -> int:
    """具体结构/算法名标题直接开始（v6 的章节/复杂度徽标已撤掉）；返回内容起点 y。"""
    cv.create_text(0, y + 1, text=title, anchor="nw", fill=INK, font=FT.body)
    return y + 24


def cell_title(title: str) -> str:
    t = str(title or "")
    for suffix in ("练习", "报告", "准备", "排版", "复习"):
        if t.endswith(suffix) and len(t) - len(suffix) >= 2:
            t = t[: -len(suffix)]
            break
    if len(t) <= 3:
        return t
    return t[:2] + "…"


class ConsoleTabs(tk.Canvas):
    TABS = (("heap", "最小堆"), ("graph", "邻接图"), ("chain", "双向链"))

    def __init__(self, master, app, bg=BG):
        super().__init__(master, bg=bg, highlightthickness=0, bd=0, height=40, cursor="hand2")
        self.app = app
        self._boxes = []
        self._hover = None
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._set_hover(None))
        self.bind("<ButtonRelease-1>", self._click)

    def _index_at(self, x):
        for i, b in enumerate(self._boxes):
            if b[0] <= x <= b[2]:
                return i
        return None

    def _set_hover(self, idx):
        if idx != self._hover:
            self._hover = idx
            self.redraw()

    def _motion(self, e):
        self._set_hover(self._index_at(e.x))

    def _click(self, e):
        idx = self._index_at(e.x)
        if idx is not None:
            self.app._set_tab(self.TABS[idx][0])

    def redraw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 40 or h < 10:
            return
        self.delete("all")
        self._boxes = []
        counts = self.app.tab_counts()
        gap = 4
        n = len(self.TABS)
        tw = (w - gap * (n - 1)) / n
        y0, y1 = 1, h - 2
        for i, (key, label) in enumerate(self.TABS):
            x0 = i * (tw + gap)
            x1 = x0 + tw
            self._boxes.append((x0, y0, x1, y1))
            active = key == self.app.active_tab
            hover = self._hover == i
            if active:
                fill, fg, cnt = CYAN, BLACK, BLACK
            elif hover:
                fill, fg, cnt = "#3d4046", CYAN, GOLD
            else:
                fill, fg, cnt = "#2f3136", INK2, GOLD
            self.create_rectangle(x0, y0, x1, y1, fill=fill, outline="")
            ctext = str(counts.get(key, 0))
            lw = FT.small.measure(label)
            cw = FT.mc11.measure(ctext)
            total = lw + 5 + cw
            tx = (x0 + x1) / 2 - total / 2
            self.create_text(tx, (y0 + y1) / 2, text=label, anchor="w", fill=fg, font=FT.small)
            self.create_text(tx + lw + 5, (y0 + y1) / 2, text=ctext, anchor="w", fill=cnt, font=FT.mc11)


class ProgressBar(tk.Canvas):
    def __init__(self, master, app, bg=PANEL):
        super().__init__(master, bg=bg, highlightthickness=0, bd=0)
        self.app = app
        self.bind("<Configure>", lambda e: self.redraw())

    def redraw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 80 or h < 8:
            return
        self.delete("all")
        s = self.app.summary()
        cy = h / 2
        x = 0
        self.create_text(x, cy, text="本周进度", anchor="w", fill=CYAN, font=FT.subtitle)
        x += FT.subtitle.measure("本周进度") + 14
        self.create_text(x, cy, text="已排", anchor="w", fill=MUTED, font=FT.small)
        x += FT.small.measure("已排") + 5
        val = f"{s['placed']}/{s['active']}"
        self.create_text(x, cy, text=val, anchor="w", fill=GOLD, font=FT.body13)
        x += FT.body13.measure(val) + 18
        right = f"已完成 {s['done']}"
        rw = FT.small.measure(right)
        self.create_text(w, cy, text=right, anchor="e", fill="#9bb99b", font=FT.small)
        seg_end = w - rw - 18
        seg_start = max(x, 160)
        if seg_end - seg_start < 40:
            return
        n = max(6, len(s["active_list"]))
        gap = 3
        cw = min(30.0, (seg_end - seg_start - gap * (n - 1)) / max(1, n))
        if cw < 3:
            gap = 1
            cw = max(2.0, (seg_end - seg_start - gap * (n - 1)) / max(1, n))
        total_w = n * cw + (n - 1) * gap
        sx = seg_start + (seg_end - seg_start - total_w) / 2
        ch = min(16, max(8, h - 8))
        sy = cy - ch / 2
        for i in range(n):
            if i < s["placed"]:
                fill, lite, dark = GREEN, GREEN_LIGHT, "#2b7a31"
            elif i < len(s["active_list"]):
                fill, lite, dark = RED, "#ffb3b3", "#7a1e1e"
            else:
                fill, lite, dark = "#3a3d44", "#5a5c63", "#202126"
            bx = sx + i * (cw + gap)
            self.create_rectangle(bx, sy, bx + cw, sy + ch, fill=fill, outline="")


class FooterBar(tk.Canvas):
    def __init__(self, master, app, bg=PANEL):
        super().__init__(master, bg=bg, highlightthickness=0, bd=0)
        self.app = app
        self.bind("<Configure>", lambda e: self.redraw())

    def redraw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 80 or h < 8:
            return
        self.delete("all")
        s = self.app.summary()
        cy = h / 2
        x = 0
        items = [
            ("已排", f"{s['placed']}/{s['active']}", GOLD),
            ("未排入", str(s["unplaced"]), RED if s["unplaced"] else GOLD),
            ("空闲", f"{s['free']} 分钟", GOLD),
            ("已完成", str(s["done"]), "#a9c9a9"),
        ]
        for caption, value, color in items:
            self.create_text(x, cy, text=caption, anchor="w", fill=MUTED, font=FT.small)
            x += FT.small.measure(caption) + 5
            self.create_text(x, cy, text=value, anchor="w", fill=color, font=FT.body13)
            x += FT.body13.measure(value) + 18
        # legend at right
        legend = (("class", "课表"), ("task", "任务"), ("meeting", "会议"),
                  ("completed", "已完成"), ("rest", "休息"), ("free", "空闲"),
                  ("custom", "其他占用"))
        legend_w = 0
        for _k, label in legend:
            legend_w += 11 + 3 + FT.tiny.measure(label) + 12
        legend_w -= 12
        lx = w - legend_w
        for kind, label in legend:
            sw = 10
            sy = cy - sw / 2
            if kind == "task":
                for j, c in enumerate((TASK_COLORS[0], TASK_COLORS[2], TASK_COLORS[4])):
                    self.create_rectangle(lx + j * 3.33, sy, lx + (j + 1) * 3.33, sy + sw, fill=c, outline="")
            elif kind == "free":
                self.create_rectangle(lx, sy, lx + sw, sy + sw, fill=SLOT_DARK, outline=BEVEL_LIGHT2, width=1, dash=(2, 2))
            else:
                colors = {"class": "#3a4c63", "meeting": "#9c3a30", "completed": "#3b5e45",
                          "rest": "#3a3d44", "custom": CUSTOM_KIND_FILL}
                pixel_swatch(self, lx, sy, sw, colors[kind])
            self.create_text(lx + 14, cy, text=label, anchor="w", fill=MUTED, font=FT.tiny)
            lx += 11 + 3 + FT.tiny.measure(label) + 12
        # rule mnemonic (if it fits before the legend) — 文案来自当前规则的
        # RulePresentation（快照里的只读字段），界面不按规则 id 分支。
        presentation = self.app.rule_presentation
        rule = presentation.mnemonic if presentation is not None else ""
        if not rule:
            rule = getattr(self.app.result, "rule_label", "") or ""
        rw = FT.small.measure(rule)
        if rule and x + 20 + rw < w - legend_w - 20:
            self.create_line(x + 2, cy - 7, x + 2, cy + 7, fill=CYAN_DIM, width=1)
            self.create_text(x + 12, cy, text=rule, anchor="w", fill="#8fc7c0", font=FT.small)


class WeekTabs(tk.Canvas):
    """单行日切换条：只切七天（日期/状态/汇总交给今日议程头部），不再像周课表表头。"""

    def __init__(self, master, app, bg=PANEL):
        super().__init__(master, bg=bg, highlightthickness=0, bd=0, height=34, cursor="hand2")
        self.app = app
        self._boxes = []
        self._hover = None
        self.bind("<Configure>", lambda e: self.redraw())
        self.bind("<Motion>", self._motion)
        self.bind("<Leave>", lambda e: self._set_hover(None))
        self.bind("<ButtonRelease-1>", self._click)

    def redraw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 120 or h < 20:
            return
        self.delete("all")
        self._boxes = []
        gap = 4
        tw = (w - gap * 6) / 7
        now_day = slot_day(getattr(self.app.result, "now", 248))
        y0, y1 = 1, h - 2
        for i in range(7):
            x0 = i * (tw + gap)
            x1 = x0 + tw
            self._boxes.append((x0, y0, x1, y1))
            active = i == self.app.day
            is_now = i == now_day
            hover = self._hover == i and not active
            if active:
                fill, fg = CYAN, BLACK
            elif hover:
                fill, fg = "#3d4046", CYAN
            elif is_now:
                fill, fg = "#2b3c38", GOLD
            else:
                fill, fg = "#2f3136", INK2
            self.create_rectangle(x0, y0, x1, y1, fill=fill, outline="")
            if is_now and not active:
                self.create_rectangle(x0 + 5, y1 - 3, x1 - 5, y1 - 1, fill=GOLD, outline="")
            self.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=DAYS[i], anchor="center",
                             fill=fg, font=FT.small)

    def _index_at(self, x):
        for i, b in enumerate(self._boxes):
            if b[0] <= x <= b[2]:
                return i
        return None

    def _set_hover(self, idx):
        if idx != self._hover:
            self._hover = idx
            self.redraw()

    def _motion(self, e):
        idx = self._index_at(e.x)
        self._set_hover(None if idx == self.app.day else idx)

    def _click(self, e):
        idx = self._index_at(e.x)
        if idx is not None and idx != self.app.day:
            self.app.set_day(idx)


# ---------------------------------------------------------------------------
# 右栏视图 1：索引最小堆（完全二叉树 + 顺序数组 + 索引）
# ---------------------------------------------------------------------------


class HeapView(tk.Canvas):
    def __init__(self, master, app):
        super().__init__(master, bg=BG, highlightthickness=0, bd=0)
        self.app = app
        self._job = None
        self.bind("<Configure>", self._schedule)

    def _schedule(self, _e=None):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(16, self._run)

    def _run(self):
        self._job = None
        self.redraw()

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 120 or h < 120:
            return
        top = console_title(self, w, "索引最小堆")
        decisions = self.app.decisions
        if not decisions:
            self._draw_empty(w, h, top)
            return
        dec = decisions[0]
        entries = list(getattr(dec, "heap_before", []) or [])
        if not entries:
            self._draw_empty(w, h, top)
            return
        shown = min(len(entries), 7)
        root_y = top + 26
        node_h = 62
        gap_y = 68
        max_lv = 0
        pos = {}
        for i in range(shown):
            lv = (i + 1).bit_length() - 1
            max_lv = max(max_lv, lv)
            slots = 1 << lv
            slot = i - (slots - 1)
            sw = (w - 8) / slots
            nw = min(120, max(50, sw - 8))
            cx = w / 2 + (slot - (slots - 1) / 2) * sw
            pos[i] = (cx, root_y + lv * gap_y, nw)
        tree_bottom = root_y + max_lv * gap_y + node_h
        # edges
        for i in range(1, shown):
            p = (i - 1) // 2
            px, py, _pw = pos[p]
            cx, cy, _nw = pos[i]
            self.create_line(px, py + node_h, cx, cy, fill=CYAN, width=2)
        # root tag
        rcx = pos[0][0]
        tag_w = FT.tiny.measure("堆顶") + 14
        self.create_rectangle(rcx - tag_w / 2, top + 1, rcx + tag_w / 2, top + 22,
                              fill=GOLD, outline="")
        self.create_text(rcx, top + 11.5, text="堆顶", fill=BLACK, font=FT.tiny, anchor="center")
        if len(entries) > shown:
            self.create_text(w, top + 4, text=f"另 {len(entries) - shown} 项未展开", anchor="ne",
                             fill=DIM, font=FT.tiny)
        # nodes
        for i in range(shown):
            e = entries[i]
            cx, y0, nw = pos[i]
            x0, x1, y1 = cx - nw / 2, cx + nw / 2, y0 + node_h
            root = i == 0
            fill = "#182a28" if root else SLOT_DARK
            pixel_box(self, x0, y0, x1, y1, fill)
            self.create_rectangle(x0, y0, x0 + 3, y1, fill=GOLD if root else "#3f8a8a", outline="")
            tf = FT.body if nw >= 86 else FT.small
            title = short_title(getattr(e, "title", getattr(e, "task_id", "")), 4)
            self.create_text(x0 + 7, y0 + 3, text=f"[{i}]", fill=GOLD if root else "#7fd17f",
                             font=FT.mc9, anchor="nw")
            self.create_text(cx, y0 + 30, text=ellipsize(tf, title, nw - 12), fill=INK_WHITE,
                             font=tf, anchor="center")
            # 键文本与是否警示色都问当前规则的 RulePresentation；
            # 界面不按规则 id 分支（新增规则只要带 presentation 就能显示）。
            presentation = self.app.rule_presentation
            if presentation is not None:
                kt = presentation.heap_text(e)
                kc = RED if presentation.heap_warn(e) else GOLD
            else:
                kt = f"截止 {slot_time(getattr(e, 'deadline', 0))}"
                kc = GOLD
            self.create_text(cx, y0 + 50, text=ellipsize(FT.small, kt, nw - 8), fill=kc,
                             font=FT.small, anchor="center")
        # heap array slots
        y = tree_bottom + 8
        n = len(entries)
        self.create_text(0, y, text=f"堆数组 a[0..{n - 1}] · 层序 · 索引 = 下标", fill=MUTED, font=FT.small, anchor="nw")
        self.create_text(w, y, text="a[0] = 堆顶", fill=GOLD_DIM, font=FT.tiny, anchor="ne")
        y += 20
        m = min(n, 7)
        gapc = 4
        cw = min(48.0, (w - gapc * (m - 1)) / max(1, m))
        ch = 42
        for j in range(m):
            e = entries[j]
            xx = j * (cw + gapc)
            root = j == 0
            pixel_box(self, xx, y, xx + cw, y + ch, "#15261a",
                      light=GOLD if root else "#3f8a4f", dark="#0a160d", ow=2)
            self.create_text(xx + 5, y + 4, text=f"[{j}]", fill=GOLD if root else "#7fd17f",
                             font=FT.mc9, anchor="nw")
            self.create_text(xx + cw / 2, y + 29, text=ellipsize(FT.tiny, cell_title(getattr(e, "title", "")), cw - 6),
                             fill="#d8ffd8", font=FT.tiny, anchor="center")
        if n > m:
            self.create_text(w, y + ch / 2, text=f"+{n - m}", fill=MUTED, font=FT.tiny, anchor="e")
        y += ch + 10
        # why first
        self.create_text(0, y, text="为什么先做它", fill=GOLD, font=FT.subtitle, anchor="nw")
        y += 25
        note = zh_text(getattr(dec, "note", "") or self._fallback_note(dec))
        lines = wrap_text(FT.body, note, w, max_lines=3)
        for line in lines:
            if y + 20 > h - 4:
                break
            self.create_text(0, y, text=line, fill="#d6f5f0", font=FT.body, anchor="nw")
            y += 20
        y += 3
        step = self._step_text(dec)
        if step and y + 19 < h:
            self.create_text(0, y, text=ellipsize(FT.small, step, w), fill=MUTED, font=FT.small, anchor="nw")
            y += 23
        # candidates if room (3 rows max; keep space for diagnosis)
        cands = list(getattr(dec, "candidates", []) or [])
        row_h = 24
        rows = min(3, len(cands), max(0, (h - y - 44) // row_h))
        if rows > 0 and y + 18 < h:
            self.create_text(0, y, text="候选排序", fill=DIM, font=FT.tiny, anchor="nw")
            y += 20
            for i in range(rows):
                e = cands[i]
                chosen = getattr(e, "task_id", None) == getattr(dec, "chosen_task_id", None)
                if chosen:
                    self.create_rectangle(0, y - 1, w, y + 21, fill="#152a2b", outline="")
                    self.create_rectangle(0, y - 1, 2, y + 21, fill=CYAN, outline="")
                self.create_text(9, y + 10, text=str(i + 1), fill=GOLD, font=FT.mc10, anchor="w")
                kt = self._candidate_key(e)
                kw = FT.tiny.measure(kt)
                title = ellipsize(FT.small, getattr(e, "title", ""), max(30, w - 30 - kw - 10))
                self.create_text(24, y + 10, text=title, anchor="w", fill=CYAN if chosen else INK2, font=FT.small)
                self.create_text(w, y + 10, text=kt, anchor="e", fill=GOLD if chosen else GOLD_DIM, font=FT.tiny)
                y += row_h
        y += 2
        y_end = self._draw_issues(w, h, y)
        self._draw_addendum(w, h, y_end)

    def _fallback_note(self, dec):
        title = getattr(dec, "chosen_title", "") or "候选任务"
        presentation = self.app.rule_presentation
        if presentation is not None:
            return presentation.fallback_note(title)
        label = getattr(self.app.result, "rule_label", "") or getattr(self.app, "rule", "")
        return f"按{label}排序，先排 {title}。"

    def _step_text(self, dec):
        gap = getattr(dec, "gap", None)
        placed = getattr(dec, "placed", None)
        if not gap or not placed or len(gap) < 2 or len(placed) < 2:
            return ""
        return (f"本步空档 {slot_time(gap[0])}–{slot_time(gap[1])} → "
                f"落块 {slot_time(placed[0])}–{slot_time(placed[1])}")

    def _candidate_key(self, e):
        presentation = self.app.rule_presentation
        if presentation is not None:
            return presentation.candidate_text(e)
        mins = getattr(e, "slack_minutes", None)
        if mins is None:
            mins = int(getattr(e, "slack", 0)) * 15
        dt = slot_time(getattr(e, "deadline", 0))
        return f"截止 {dt} · 裕 {int(mins)} 分"

    def _draw_issues(self, w, h, y):
        issues = self.app.issues()
        if y + 19 > h - 2:
            return y
        self.create_text(0, y, text="诊断", fill=DIM, font=FT.tiny, anchor="nw")
        y += 19
        if not issues:
            if y + 19 <= h:
                self.create_rectangle(0, y + 5, 5, y + 11, fill=GREEN, outline="")
            self.create_text(10, y, text="无冲突：议程与忙块无重叠", fill=GREEN, font=FT.small, anchor="nw")
            return y + 22
        for text in issues[:2]:
            if y + 19 > h:
                break
            self.create_rectangle(0, y + 5, 5, y + 11, fill=RED, outline="")
            self.create_text(10, y, text=ellipsize(FT.small, text, w - 12), fill=RED, font=FT.small, anchor="nw")
            y += 21
        if len(issues) > 2 and y + 16 <= h:
            self.create_text(w, y, text=f"+{len(issues) - 2} 条", fill=DIM, font=FT.tiny, anchor="ne")
        return y

    def _draw_addendum(self, w, h, y):
        """底部空白处的堆操作速记（空间不足时自动省略）。"""
        top = h - 88
        if top < y + 12:
            return
        pixel_recess(self, 0, top, w, h - 4, SLOT_DARK, light=BEVEL_LIGHT, dark=BLACK)
        self.create_text(10, top + 5, text="堆操作 · 索引最小堆", fill=CYAN, font=FT.small, anchor="nw")
        presentation = self.app.rule_presentation
        keyline = presentation.keyline if presentation is not None else ""
        self.create_text(10, top + 25, text=ellipsize(FT.tiny, keyline, w - 20), fill=INK2, font=FT.tiny, anchor="nw")
        self.create_text(10, top + 42, text=ellipsize(FT.tiny, "取最小：a[0] → 试放；插入 / 改键后上浮或下沉 O(log n)。", w - 20),
                         fill=MUTED, font=FT.tiny, anchor="nw")
        self.create_text(10, top + 59, text=ellipsize(FT.tiny, "索引表 item → index，支持 O(log n) 定位改键。", w - 20),
                         fill=DIM, font=FT.tiny, anchor="nw")

    def _draw_empty(self, w, h, top):
        box_y0, box_y1 = top + 6, top + 180
        pixel_recess(self, 0, box_y0, w, box_y1, SLOT_DARK, light=BEVEL_LIGHT, dark=BLACK)
        cx = w / 2
        cy = (box_y0 + box_y1) / 2
        self.create_rectangle(cx - 16, cy - 46, cx + 16, cy - 6, fill=SLOT, outline="")
        self.create_rectangle(cx - 5, cy - 34, cx + 5, cy - 24, fill="#3a3d44", outline="")
        self.create_text(cx, cy + 18, text="就绪堆为空", fill=CYAN, font=FT.subtitle, anchor="center")
        self.create_text(cx, cy + 44, text="没有待排任务", fill=MUTED, font=FT.small, anchor="center")
        y = box_y1 + 14
        if y + 26 > h:
            return
        self.create_text(0, y, text="为什么先做它", fill=GOLD, font=FT.subtitle, anchor="nw")
        y += 25
        self.create_text(0, y, text="暂无排程决策：所有任务已完成，或没有可放入的任务。", fill=INK2,
                         font=FT.body, anchor="nw")
        y += 24
        self._draw_issues(w, h, y)


# ---------------------------------------------------------------------------
# 右栏视图 2：邻接表 + Kahn 拓扑 + FIFO 队列
# ---------------------------------------------------------------------------


def kahn_fifo_trace(adjacency, node_ids):
    """视图侧演示用：按邻接表真实跑一遍「入度 0 入队 → 出队 → 解锁后继入队」。

    不改 Session 契约；用 FIFO 队列（“队列”课程知识）生成初始就绪队列、
    每步出队/入队和最终出队顺序。空图、环、重复/未知边与非映射邻接都安全返回
    （环中/下游结点留在 remaining）。用头指针代替 list.pop(0)，不保存每步
    队列副本，整体 O(V+E)；重复的节点 id 按首次出现只保留一次。
    """
    ids = list(dict.fromkeys(node_ids or ()))
    valid = set(ids)
    getter = adjacency.get if hasattr(adjacency, "get") else None
    adj = {
        u: [v for v in ((getter(u, ()) if getter is not None else ()) or ()) if v in valid]
        for u in ids
    }
    indeg = {u: 0 for u in ids}
    for u in ids:
        for v in adj[u]:
            indeg[v] += 1
    initial = [u for u in ids if indeg[u] == 0]
    queue = list(initial)
    head = 0
    dequeue = []
    steps = []
    while head < len(queue):
        u = queue[head]
        head += 1
        dequeue.append(u)
        enqueued = []
        for v in adj.get(u, ()):
            indeg[v] -= 1
            if indeg[v] == 0:
                enqueued.append(v)
                queue.append(v)
        steps.append({"id": u, "enqueued": tuple(enqueued)})
    done = set(dequeue)
    remaining = [u for u in ids if u not in done]
    return {"initial": tuple(initial), "steps": tuple(steps),
            "dequeue": tuple(dequeue), "remaining": tuple(remaining)}


class GraphView(tk.Canvas):
    def __init__(self, master, app):
        super().__init__(master, bg=BG, highlightthickness=0, bd=0)
        self.app = app
        self._job = None
        self.bind("<Configure>", self._schedule)

    def _schedule(self, _e=None):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(16, self._run)

    def _run(self):
        self._job = None
        self.redraw()

    @staticmethod
    def _cycle_path(adj, cycle):
        cyc = set(cycle)
        if not cyc:
            return []
        start = sorted(cyc)[0]

        def dfs(u, path, seen):
            for v in adj.get(u, []):
                if v not in cyc:
                    continue
                if v == start:
                    return path + [start]
                if v not in seen:
                    res = dfs(v, path + [v], seen | {v})
                    if res:
                        return res
            return None

        return dfs(start, [start], {start}) or [start]

    def redraw(self):
        self.delete("all")
        w, h = self.winfo_width(), self.winfo_height()
        if w < 120 or h < 120:
            return
        top = console_title(self, w, "邻接表 + Kahn 拓扑")
        graph = getattr(self.app.result, "graph", None)
        nodes = tuple(getattr(graph, "nodes", ()) or ())
        if not nodes:
            pixel_recess(self, 0, top + 8, w, top + 176, SLOT_DARK, light=BEVEL_LIGHT, dark=BLACK)
            self.create_text(w / 2, top + 82, text="依赖图为空", fill=CYAN, font=FT.subtitle, anchor="center")
            self.create_text(w / 2, top + 112, text="添加任务后展示邻接表与 Kahn 拓扑", fill=MUTED,
                             font=FT.small, anchor="center")
            return
        edges = tuple(getattr(graph, "edges", ()) or ())
        adjacency = getattr(graph, "adjacency", {}) or {}
        topo = tuple(getattr(graph, "topo", ()) or ())
        cycles = tuple(getattr(graph, "cycle_nodes", ()) or ())
        node_by_id = {node.id: node for node in nodes}
        layers = {}
        for node in nodes:
            layers.setdefault(int(getattr(node, "layer", 0)), []).append(node)
        layer_ids = sorted(layers)
        n_layers = (max(layer_ids) + 1) if layer_ids else 1
        maxc = max(len(v) for v in layers.values())
        nw = min(110.0, max(60.0, (w - 12 - 10 * (maxc - 1)) / maxc))
        nh = 48
        start_y = top + 8
        if n_layers > 1:
            layer_gap = int(max(56, min(130, (h - start_y - nh - 300) / (n_layers - 1))))
        else:
            layer_gap = 90
        pos = {}
        for lv in layer_ids:
            layer_nodes = layers[lv]
            total = len(layer_nodes) * nw + (len(layer_nodes) - 1) * 10
            sx = (w - total) / 2
            for j, node in enumerate(layer_nodes):
                pos[node.id] = (sx + j * (nw + 10), start_y + lv * layer_gap)
        # edges (underlay + colored arrow)
        for u, v in edges:
            if u not in pos or v not in pos:
                continue
            ux, uy = pos[u]
            vx, vy = pos[v]
            pxc, pyc = ux + nw / 2, uy + nh
            cxc, cyc = vx + nw / 2, vy
            dest = node_by_id.get(v)
            st = getattr(dest, "status", "pending")
            if st == "done":
                color = "#5b8a5e"
            elif st in ("late", "blocked"):
                color = RED_DIM
            elif int(getattr(dest, "remaining_deps", 0) or 0) == 0:
                color = CYAN
            else:
                color = "#646873"
            if abs(pxc - cxc) < 1:
                pts = [pxc, pyc + 1, cxc, cyc - 2]
            else:
                midy = (pyc + cyc) / 2
                pts = [pxc, pyc + 1, pxc, midy, cxc, midy, cxc, cyc - 2]
            self.create_line(*pts, fill=color, width=2, arrow="last", arrowshape=(8, 10, 4),
                             joinstyle="miter", capstyle="butt")
        # nodes
        bottom_y = start_y
        for node in nodes:
            x0, y0 = pos[node.id]
            x1, y1 = x0 + nw, y0 + nh
            bottom_y = max(bottom_y, y1)
            st = getattr(node, "status", "pending")
            if st == "done":
                color, fill = "#7fa57f", "#1d2b22"
            elif st in ("scheduled", "partial"):
                color, fill = CYAN, "#1a2b2c"
            elif st in ("late", "blocked"):
                color, fill = RED, "#2b1818"
            else:
                color, fill = GOLD, "#24211a"
            pixel_box(self, x0, y0, x1, y1, fill)
            self.create_rectangle(x0, y0, x0 + 3, y1, fill=color, outline="")
            tf = FT.body if nw >= 96 else FT.small
            self.create_text(x0 + 8, y0 + 7, text=ellipsize(tf, getattr(node, "title", node.id), nw - 16),
                             anchor="nw", fill=INK_WHITE, font=tf)
            if st == "done":
                sub, sc = "已完成", "#a7c8a8"
            else:
                sub = (f"入度 {int(getattr(node, 'remaining_deps', 0) or 0)}"
                       f"/{int(getattr(node, 'total_deps', 0) or 0)}")
                sc = color
            self.create_text(x0 + 8, y0 + 29, text=ellipsize(FT.tiny, sub, nw - 16), anchor="nw",
                             fill=sc, font=FT.tiny)
        y = bottom_y + 12
        self.create_line(0, y, w, y, fill="#3a3d46", width=1)
        y += 10
        # Kahn FIFO 队列轨迹：视图侧从 snapshot.graph.adjacency 重新跑一遍；
        # 不只写“拓扑序”三个字，而是展示初始就绪队列、出队→解锁/入队和最终顺序。
        title_map = {node.id: getattr(node, "title", node.id) for node in nodes}
        trace = kahn_fifo_trace(adjacency, [node.id for node in nodes])
        if y + 19 < h:
            self.create_text(0, y, text="Kahn FIFO 队列（入度 0 入队）", fill=CYAN, font=FT.small, anchor="nw")
            y += 22
        if y + 18 < h:
            self.create_text(0, y, text="初始就绪队列", fill=INK2, font=FT.tiny, anchor="nw")
            self.create_text(w, y, text="队头 → 队尾", fill=MUTED, font=FT.tiny, anchor="ne")
            y += 18
        ready = [title_map.get(tid, tid) for tid in trace["initial"]]
        if ready:
            x = 0
            row_y = y
            for j, name in enumerate(ready):
                label = ellipsize(FT.tiny, name, 104)
                bw = FT.tiny.measure(label) + 12
                if x + bw > w and x > 0:
                    x = 0
                    row_y += 26
                self.create_rectangle(x, row_y, x + bw, row_y + 22, fill="#153c3a", outline="")
                self.create_text(x + bw / 2, row_y + 11, text=label, fill=CYAN_LIGHT, font=FT.tiny, anchor="center")
                x += bw
                if j < len(ready) - 1:
                    aw = FT.tiny.measure(" → ") + 2
                    if x + aw + FT.tiny.measure(ellipsize(FT.tiny, ready[j + 1], 104)) + 12 > w:
                        x = 0
                        row_y += 26
                    else:
                        self.create_text(x + aw / 2, row_y + 11, text="→", fill=MUTED, font=FT.tiny, anchor="center")
                        x += aw
            y = row_y + 27
        else:
            self.create_text(0, y, text="（初始没有入度 0 的结点）", fill=RED, font=FT.tiny, anchor="nw")
            y += 18
        events = [(title_map.get(st["id"], st["id"]),
                   [title_map.get(t, t) for t in st["enqueued"]])
                  for st in trace["steps"] if st["enqueued"]]
        for parent, kids in events:
            if y + 17 > h:
                break
            line = f"出队 {parent} → 解锁/入队 " + "、".join(kids)
            self.create_text(0, y, text=ellipsize(FT.tiny, line, w), fill=INK2, font=FT.tiny, anchor="nw")
            y += 18
        if not events and trace["dequeue"]:
            if y + 17 <= h:
                self.create_text(0, y, text="出队时没有新结点需要入队", fill=MUTED, font=FT.tiny, anchor="nw")
                y += 18
        if y + 18 < h:
            self.create_text(0, y, text="出队顺序（FIFO）", fill=MUTED, font=FT.tiny, anchor="nw")
            y += 18
            parts = [short_title(title_map.get(tid, tid), 4) for tid in trace["dequeue"]]
            seq_lines = wrap_joined_tokens(FT.tiny, parts, " → ", w) if parts else ["（无可输出结点）"]
            for line in seq_lines:
                if y + 17 > h:
                    break
                self.create_text(0, y, text=ellipsize(FT.tiny, line, w), fill=INK2, font=FT.tiny, anchor="nw")
                y += 18
        if cycles:
            path = self._cycle_path(adjacency, cycles)
            cytext = " → ".join(short_title(title_map.get(x, x), 4) for x in path)
            if y + 17 <= h:
                self.create_text(0, y, text=ellipsize(FT.small, f"发现环: {cytext}", w),
                                 fill=RED, font=FT.small, anchor="nw")
                y += 21
            blocked = [getattr(node, "title", node.id) for node in nodes if getattr(node, "status", "") == "blocked"]
            down = "、".join(short_title(x, 4) for x in blocked[:4]) if blocked else "无"
            if y + 17 <= h:
                self.create_text(0, y, text=ellipsize(FT.tiny, f"下游受阻: {down}", w),
                                 fill=RED, font=FT.tiny, anchor="nw")
                y += 18
            if trace["remaining"] and y + 17 <= h:
                rem = "、".join(short_title(title_map.get(x, x), 4) for x in trace["remaining"][:5])
                self.create_text(0, y, text=ellipsize(FT.tiny, f"未出队: {rem}（环中或下游）", w),
                                 fill=RED, font=FT.tiny, anchor="nw")
                y += 18
        else:
            if y + 17 <= h:
                self.create_text(0, y, text=f"队空 · {len(trace['dequeue'])}/{len(nodes)} 个结点依次出队，无环",
                                 fill=GREEN, font=FT.tiny, anchor="nw")
                y += 18
        # adjacency list (if space)
        if y + 36 <= h:
            self.create_text(0, y, text=f"邻接表 |V|={len(nodes)} · |E|={len(edges)}", fill=CYAN_DIM,
                             font=FT.tiny, anchor="nw")
            y += 19
            adj_lines = []
            for node in nodes:
                kids = adjacency.get(node.id, ())
                if kids:
                    adj_lines.append(
                        f"{short_title(getattr(node, 'title', node.id), 4)} → ["
                        + ", ".join(short_title(title_map.get(k, k), 4) for k in kids) + "]"
                    )
            if not adj_lines:
                adj_lines = ["（无边：所有任务都没有前置）"]
            for s in adj_lines:
                if y + 17 > h - 4:
                    break
                self.create_text(0, y, text=ellipsize(FT.tiny, s, w), fill="#aeb6bd", font=FT.tiny, anchor="nw")
                y += 18
# ---------------------------------------------------------------------------
# 右栏视图 3：双向链表时间轴（来自快照 timeline_nodes，当前所选星期的真实节点）
# ---------------------------------------------------------------------------


class ChainView(tk.Frame):
    """双向链表（真实 timeline_nodes）：固定 HEAD/TAIL 哨兵 + 双节点窗口，滚动只翻整卡。"""

    NODE_W = 160
    NODE_H = 124
    NODE_Y = 32
    SENT_W = 40
    SENT_H = 58
    SENT_GAP = 14
    NODE_GAP = 42

    def __init__(self, master, app):
        super().__init__(master, bg=BG)
        self.app = app
        self._chain = []
        self._head_boxes = {}
        self._head_hover = None
        self._window_start = 0
        self._window_key = None
        self._job = None
        self.head = tk.Canvas(self, height=34, bg=BG, highlightthickness=0, bd=0)
        self.head.pack(fill="x")
        self.canvas = tk.Canvas(self, height=160, bg=BG, highlightthickness=0, bd=0)
        self.canvas.pack(fill="x", pady=(2, 2))
        self.info = tk.Canvas(self, bg=BG, highlightthickness=0, bd=0)
        self.info.pack(fill="both", expand=True)
        self.head.bind("<Configure>", self._schedule)
        self.canvas.bind("<Configure>", self._schedule)
        self.info.bind("<Configure>", self._schedule)
        self.head.bind("<Motion>", self._head_motion)
        self.head.bind("<Leave>", lambda e: self._set_head_hover(None))
        self.head.bind("<Button-1>", self._head_click)
        self.canvas.bind("<MouseWheel>", self._wheel)

    def _schedule(self, _e=None):
        if self._job:
            self.after_cancel(self._job)
        self._job = self.after(16, self._run)

    def _run(self):
        self._job = None
        self.redraw()

    # -- data helpers -----------------------------------------------------
    def _focus_index(self):
        if not self._chain:
            return None
        focus = self.app.chain_focus_slot
        if focus is not None:
            for i, d in enumerate(self._chain):
                if d["cs"] <= focus < d["ce"]:
                    return i
        now = self.app.now_slot()
        if slot_day(now) == self.app.day:
            for i, d in enumerate(self._chain):
                if d["cs"] <= now < d["ce"]:
                    return i
        return 0

    def _kind_label(self, node):
        return kind_label(node.kind)

    def _node_name(self, node):
        if node.kind == "free":
            return "可排空档"
        if node.kind == "task":
            return self.app.task_title(node.ref)
        busy_titles = self.app.busy_titles()
        t = busy_titles.get(node.ref, "")
        if t.endswith("（已完成）"):
            t = t[: -len("（已完成）")]
        return t or self._kind_label(node)

    def _style(self, node):
        kind = node.kind
        if kind == "task":
            c = self.app.task_color(node.ref)
            return c, lighten(c, 0.35), darken(c, 0.42), "#fff1c9", INK_WHITE, INK_WHITE
        if kind == "free":
            return "#15161a", "#4a4c52", BLACK, CYAN, "#b9bdc6", "#d2d5db"
        if kind == "class":
            return "#3a4c63", "#607897", "#1a2534", "#c5d8ec", INK_WHITE, "#e5edf7"
        if kind == "meeting":
            return "#9c3a30", "#d06254", "#491610", "#ffd6c9", INK_WHITE, "#fff1e7"
        if kind == "completed":
            return "#2b4a36", "#446a50", "#102218", "#a9cfae", "#d8ead9", "#bcdac0"
        if kind == "rest":
            return "#2a2c31", "#43464e", "#111216", "#9a9ca3", "#c3c6cc", "#d9dbe1"
        return (CUSTOM_KIND_FILL, CUSTOM_KIND_LIGHT, CUSTOM_KIND_DARK,
                CUSTOM_KIND_COL, CUSTOM_KIND_TEXT, CUSTOM_KIND_SUB)

    # -- drawing ----------------------------------------------------------
    def redraw(self):
        nodes = self.app.chain_nodes_for_day(self.app.day)
        day_base = self.app.day * SLOTS_PER_DAY
        self._chain = [
        {"node": n, "cs": max(n.start, day_base + DAY_START_SLOT),
         "ce": min(n.end, day_base + DAY_END_SLOT)}
            for n in nodes
        ]
        n = len(self._chain)
        key = (self.app.day, self.app.chain_focus_slot, n,
               tuple((x["node"].start, x["node"].end, x["node"].kind) for x in self._chain))
        if key != self._window_key:
            self._window_key = key
            idx = self._focus_index() or 0
            self._window_start = max(0, min(idx, max(0, n - min(2, n))))
        self._window_start = max(0, min(self._window_start, max(0, n - min(2, n))))
        self._draw_head()
        self._draw_chain()
        self._draw_info()

    def _draw_head(self):
        cv = self.head
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 80:
            return
        cv.delete("all")
        title = "双向链表时间轴"
        cv.create_text(0, 2, text=title, anchor="nw", fill=INK, font=FT.body)
        # NOW / prev / next navigation
        boxes = {
            "NOW": (w - 96, 2, w - 50, 26),
            "<": (w - 46, 2, w - 26, 26),
            ">": (w - 22, 2, w - 2, 26),
        }
        self._head_boxes = boxes
        for key, (x0, y0, x1, y1) in boxes.items():
            hov = self._head_hover == key
            fill = "#3d4046" if hov else "#2f3136"
            cv.create_rectangle(x0, y0, x1, y1, fill=fill, outline="")
            cv.create_text((x0 + x1) / 2, (y0 + y1) / 2, text=key,
                           fill=CYAN if (hov or key != "NOW") else GOLD, font=FT.mc10, anchor="center")
        cv.create_text(w - 108, 4, text=f"{DAYS[self.app.day]} · 共 {len(self._chain)} 段",
                       anchor="ne", fill=INK2, font=FT.small)

    def _head_key_at(self, x, y):
        for key, (x0, y0, x1, y1) in self._head_boxes.items():
            if x0 <= x <= x1 and y0 <= y <= y1:
                return key
        return None

    def _head_motion(self, e):
        self._set_head_hover(self._head_key_at(e.x, e.y))

    def _set_head_hover(self, key):
        if key != self._head_hover:
            self._head_hover = key
            self.head.configure(cursor="hand2" if key else "")
            self._draw_head()

    def _head_click(self, e):
        key = self._head_key_at(e.x, e.y)
        if key == "<":
            self._shift_window(-1)
        elif key == ">":
            self._shift_window(1)
        elif key == "NOW":
            self._jump_to_now()

    def _jump_to_now(self):
        if not self._chain:
            return
        idx = self._focus_index() or 0
        self._window_start = max(0, min(idx, max(0, len(self._chain) - min(2, len(self._chain)))))
        self._draw_chain()

    def _shift_window(self, delta):
        n = len(self._chain)
        if n <= 0:
            return
        max_start = max(0, n - min(2, n))
        new = max(0, min(max_start, self._window_start + delta))
        if new != self._window_start:
            self._window_start = new
            self._draw_chain()

    def _draw_chain(self):
        cv = self.canvas
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 80 or h < 60:
            return
        cv.delete("all")
        nodes = self._chain
        if not nodes:
            cv.create_text(w / 2, h / 2, text="这一天没有链表节点", fill=MUTED, font=FT.small, anchor="center")
            return
        n = len(nodes)
        v = min(2, n)
        start = self._window_start
        vis = nodes[start:start + v]
        node_w = int(min(self.NODE_W, max(110, (w - 2 * self.SENT_W - 2 * self.SENT_GAP
                                                 - (v - 1) * self.NODE_GAP) / v)))
        nodes_total = v * node_w + (v - 1) * self.NODE_GAP
        span = w - 2 * self.SENT_W - 2 * self.SENT_GAP
        x_first = self.SENT_W + self.SENT_GAP + (span - nodes_total) / 2
        xs = [x_first + j * (node_w + self.NODE_GAP) for j in range(v)]
        ny, nh = self.NODE_Y, self.NODE_H
        ym = ny + nh // 2 + 4
        sy = ny + (nh - self.SENT_H) // 2
        # 哨兵端块：始终可见
        for sent_x, lab, sub, fill, fg in (
                (0, "HEAD", "哨兵", "#28251a", GOLD),
                (w - self.SENT_W, "TAIL", "哨兵", "#1a282c", CYAN)):
            cv.create_rectangle(sent_x, sy, sent_x + self.SENT_W, sy + self.SENT_H, fill=fill, outline="")
            cv.create_rectangle(sent_x, sy, sent_x + 3, sy + self.SENT_H, fill=fg, outline="")
            cv.create_text(sent_x + self.SENT_W / 2 + 1.5, sy + 18, text=lab, fill=fg,
                           font=FT.mc9, anchor="center")
            cv.create_text(sent_x + self.SENT_W / 2 + 1.5, sy + 38, text=sub, fill=fg,
                           font=FT.tiny, anchor="center")
        # 连接线：切开处用 … 表示中间节点，只翻整卡
        if start == 0:
            cv.create_line(self.SENT_W + 1, ym, xs[0] - 1, ym, fill=GOLD, width=2,
                           arrow="both", arrowshape=(6, 8, 3))
        else:
            cv.create_text((self.SENT_W + xs[0]) / 2, ym, text="…", fill=MUTED, font=FT.tiny, anchor="center")
        for j in range(v - 1):
            x1, x2 = xs[j] + node_w, xs[j + 1]
            cv.create_line(x1 + 1, ym, x2 - 1, ym, fill=CYAN, width=2,
                           arrow="both", arrowshape=(6, 8, 3))
        end = start + v
        tail_x = w - self.SENT_W
        if end == n:
            cv.create_line(xs[-1] + node_w + 1, ym, tail_x - 1, ym, fill=CYAN, width=2,
                           arrow="both", arrowshape=(6, 8, 3))
        else:
            cv.create_text((xs[-1] + node_w + tail_x) / 2, ym, text="…", fill=MUTED, font=FT.tiny, anchor="center")
        # 索引（只用于显示 prev/next 指向）
        by_id = {id(d["node"]): j for j, d in enumerate(nodes)}

        def ref(nbr, fallback):
            if nbr is None:
                return fallback
            j = by_id.get(id(nbr))
            return f"#{j + 1:02d}" if j is not None else "跨日"

        now = self.app.now_slot()
        for j, d in enumerate(vis):
            i = start + j
            node = d["node"]
            x = xs[j]
            y = ny
            fill, light, dark, kcol, ncol, tcol = self._style(node)
            pixel_box(cv, x, y, x + node_w, y + nh, fill, light=light, dark=dark, ow=2)
            selected = node.kind == "task" and node.ref == self.app.selected_task_id
            now_here = slot_day(now) == self.app.day and d["cs"] <= now < d["ce"]
            if selected:
                cv.create_rectangle(x + 3, y + 3, x + node_w - 3, y + nh - 3, outline=CYAN, width=2)
            if now_here:
                cv.create_rectangle(x + 2, y + 2, x + node_w - 2, y + nh - 2, outline=GOLD, width=2)
                tag = f"NOW {slot_time(now)}"
                tgw = FT.mc10.measure(tag) + 14
                tag_h = FT.mc10.metrics("linespace") + 6
                cv.create_rectangle(x + 6, 7, x + 6 + tgw, 7 + tag_h, fill="#302611", outline="")
                cv.create_text(x + 6 + tgw / 2, 7 + tag_h / 2, text=tag, fill=GOLD, font=FT.mc10, anchor="center")
            draw_shadow_text(cv, x + 8, y + 4, self._kind_label(node), FT.tiny, kcol, "nw")
            cv.create_text(x + node_w - 7, y + 5, text=f"#{i + 1:02d}", anchor="ne",
                           fill=lighten(fill, 0.55) if node.kind != "free" else "#6f747c", font=FT.mc9)
            draw_shadow_text(cv, x + 8, y + 22, f"{slot_time(node.start)}–{slot_time(node.end)}",
                             FT.small, tcol, "nw")
            draw_shadow_text(cv, x + 8, y + 43,
                             ellipsize(FT.body13, self._node_name(node), node_w - 16), FT.body13, ncol, "nw")
            draw_shadow_text(cv, x + 8, y + 65, f"槽 {node.start}–{node.end}", FT.tiny, tcol, "nw")
            draw_shadow_text(cv, x + 8, y + 83, f"prev ← {ref(getattr(node, 'prev', None), 'HEAD')}",
                             FT.tiny, kcol, "nw")
            draw_shadow_text(cv, x + 8, y + 101, f"next → {ref(getattr(node, 'next', None), 'TAIL')}",
                             FT.tiny, kcol, "nw")
        # 标签放在最后画，完整显示在卡间留白上，不被后画的节点盖住
        for j in range(v - 1):
            mid = (xs[j] + node_w + xs[j + 1]) / 2
            cv.create_text(mid, ym - 15, text="next", fill=MUTED, font=FT.mc9, anchor="center")
            cv.create_text(mid, ym + 15, text="prev", fill=MUTED, font=FT.mc9, anchor="center")

    def _draw_info(self):
        cv = self.info
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 80 or h < 40:
            return
        cv.delete("all")
        cv.create_line(0, 0, w, 0, fill=GRID_DIM)
        x = 2
        if not self._chain:
            cv.create_text(w / 2, h / 2, text="此日没有可展示的链表节点", fill=MUTED, font=FT.small, anchor="center")
            return
        idx = self._focus_index()
        if idx is None:
            idx = 0
        node = self._chain[idx]["node"]
        focus = self.app.chain_focus_slot
        focus_txt = f"焦点 {slot_time(focus)}" if (focus is not None and slot_day(focus) == self.app.day) else f"NOW {slot_time(self.app.now_slot())}"
        cv.create_text(x, 8, text="焦点节点字段", anchor="nw", fill=CYAN, font=FT.small)
        cv.create_text(w - x, 10, text=f"#{idx + 1:02d} · {focus_txt} 所在节点", anchor="ne", fill=DIM, font=FT.tiny)
        cv.create_text(x, 30, text=ellipsize(FT.tiny, f"start: {node.start}   end: {node.end}   kind: '{node.kind}'", w - 2 * x),
                       anchor="nw", fill=INK2, font=FT.tiny)
        cv.create_text(x, 48, text=ellipsize(FT.tiny, f"ref: '{node.ref if node.ref is not None else '—'}'", w - 2 * x),
                       anchor="nw", fill=INK2, font=FT.tiny)

        def nbr(n, direction):
            if n is None:
                return "HEAD" if direction == "prev" else "TAIL"
            return f"槽 {n.start}–{n.end} ({n.kind})"

        cv.create_text(x, 66, text=ellipsize(FT.tiny, f"prev ← {nbr(node.prev, 'prev')}", w - 2 * x),
                       anchor="nw", fill=MUTED, font=FT.tiny)
        cv.create_text(x, 84, text=ellipsize(FT.tiny, f"next → {nbr(node.next, 'next')}", w - 2 * x),
                       anchor="nw", fill=MUTED, font=FT.tiny)
        cv.create_text(x, 102, text=ellipsize(FT.tiny, "HEAD / TAIL 哨兵 · prev / next 双向指针（跨日仍相连）", w - 2 * x),
                       anchor="nw", fill=DIM, font=FT.tiny)
        cv.create_line(x, 124, w - x, 124, fill="#3a3d46")
        legend = (("class", "课程", "#3a4c63"), ("task", "任务", TASK_COLORS[0]), ("meeting", "会议", "#9c3a30"),
                  ("completed", "已完成", "#2b4a36"), ("rest", "休息", "#2a2c31"), ("free", "空闲", "#15161a"),
                  ("custom", "其他占用", CUSTOM_KIND_FILL))
        lx = x
        ly = 132
        cv.create_text(lx, ly, text="kind 配色", anchor="nw", fill=DIM, font=FT.tiny)
        ly += 20
        for kind, label, color in legend:
            if kind == "free":
                cv.create_rectangle(lx, ly + 1, lx + 10, ly + 11, fill=SLOT_DARK, outline=BEVEL_LIGHT2, width=1, dash=(2, 2))
            else:
                pixel_swatch(cv, lx, ly + 1, 10, color)
            cv.create_text(lx + 14, ly + 6, text=label, anchor="w", fill=MUTED, font=FT.tiny)
            lx += 14 + FT.tiny.measure(label) + 10
        total_nodes = self.app.total_chain_nodes()
        yy = ly + 22
        for line in wrap_text(FT.tiny, f"完整周链表 {total_nodes} 个节点 · {DAYS[self.app.day]} 07:00–23:00 片段（{len(self._chain)} 段）", w - 2 * x, max_lines=2):
            cv.create_text(x, yy, text=line, anchor="nw", fill=DIM, font=FT.tiny)
            yy += 18
        yy += 3
        if h > yy + 17:
            for line in wrap_text(FT.tiny, "Node 字段来自 snapshot.timeline_nodes 的真实分段 · prev / next 指向相邻节点", w - 2 * x, max_lines=2):
                cv.create_text(x, yy, text=line, anchor="nw", fill="#62727c", font=FT.tiny)
                yy += 18

    def _wheel(self, e):
        delta = int(e.delta / 120) if e.delta else 0
        if delta:
            self._shift_window(-1 if delta > 0 else 1)


# ---------------------------------------------------------------------------
# 弹窗：暗色方块 Toplevel
# ---------------------------------------------------------------------------


class CloseButton(tk.Canvas):
    def __init__(self, master, command, bg="#202126"):
        super().__init__(master, width=30, height=28, bg=bg, highlightthickness=0, bd=0, cursor="hand2")
        self._command = command
        self._hover = False
        self.bind("<Enter>", self._enter)
        self.bind("<Leave>", self._leave)
        self.bind("<ButtonRelease-1>", lambda e: self._command())
        self._draw()

    def _enter(self, _e):
        self._hover = True
        self._draw()

    def _leave(self, _e):
        self._hover = False
        self._draw()

    def _draw(self):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 8 or h < 8:
            w, h = 30, 28
        self.delete("all")
        if self._hover:
            fill, line = "#8a2f2f", "#ffd9d9"
        else:
            fill, line = "#2f3136", INK2
        self.create_rectangle(0, 0, w, h, fill=fill, outline="")
        self.create_line(9, 8, w - 9, h - 8, fill=line, width=2)
        self.create_line(w - 9, 8, 9, h - 8, fill=line, width=2)


class BaseDialog(tk.Toplevel):
    def __init__(self, app, heading, subtitle, width, height):
        super().__init__(app.root)
        self.app = app
        self.heading = heading
        self.subtitle = subtitle
        self._width, self._height = width, height
        self.overrideredirect(True)
        self.configure(bg=PANEL)
        self.resizable(False, False)
        self.bind("<Escape>", lambda e: self.close())
        self.bind("<Return>", self._return_submit)
        rx, ry = app.root.winfo_rootx(), app.root.winfo_rooty()
        rw, rh = app.root.winfo_width(), app.root.winfo_height()
        x = rx + (rw - width) // 2
        y = ry + (rh - height) // 2
        x = max(10, min(x, self.winfo_screenwidth() - width - 10))
        y = max(10, min(y, self.winfo_screenheight() - height - 40))
        self.geometry(f"{width}x{height}+{x}+{y}")
        self.shell = tk.Frame(self, bg=PANEL)
        self.shell.place(x=0, y=0, width=width, height=height)
        self.titlebar = tk.Canvas(self.shell, height=42, bg=PANEL_MID, highlightthickness=0, bd=0)
        self.titlebar.pack(fill="x")
        tk.Frame(self.shell, bg=GRID, height=1).pack(fill="x")
        self.titlebar.bind("<Configure>", lambda e: self._draw_titlebar())
        self.titlebar.bind("<ButtonPress-1>", self._drag_start)
        self.titlebar.bind("<B1-Motion>", self._drag_move)
        self.titlebar.bind("<ButtonRelease-1>", lambda e: setattr(self, "_drag", None))
        self._drag = None
        self._initial_focus = None
        self.close_btn = CloseButton(self.shell, self.close)
        self.close_btn.place(x=width - 38, y=7, width=30, height=28)
        self.footer = tk.Frame(self.shell, bg=PANEL, height=66)
        self.footer.pack(side="bottom", fill="x")
        self.footer.pack_propagate(False)
        tk.Frame(self.footer, bg=GRID, height=1).pack(fill="x")
        self.footrow = tk.Frame(self.footer, bg=PANEL)
        self.footrow.pack(fill="both", expand=True, padx=22)
        self.content = tk.Frame(self.shell, bg=PANEL)
        self.content.pack(fill="both", expand=True, padx=22, pady=(8, 0))
        self.after(25, self._activate)

    def _activate(self):
        try:
            self.grab_set()
        except tk.TclError:
            pass
        try:
            self.lift()
        except tk.TclError:
            pass
        fw = self._initial_focus
        if fw is not None:
            try:
                fw.focus_set()
            except tk.TclError:
                pass

    def _draw_titlebar(self):
        cv = self.titlebar
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 40:
            return
        cv.delete("all")
        cv.create_rectangle(0, 0, w, h, fill=PANEL_MID, outline="")
        cy = h / 2
        cv.create_rectangle(10, cy - 10, 28, cy + 10, fill="#172a2e", outline="")
        cv.create_rectangle(14, cy - 6, 24, cy - 3, fill=CYAN, outline="")
        cv.create_rectangle(16, cy - 2, 22, cy + 1, fill=GOLD, outline="")
        cv.create_rectangle(14, cy + 2, 24, cy + 5, fill=CYAN, outline="")
        cv.create_text(40, cy, text=self.heading, anchor="w", fill=INK_WHITE, font=FT.body13)
        cv.create_text(w - 76, cy, text="ESC", anchor="e", fill=DIM, font=FT.mc9)

    def _drag_start(self, e):
        self._drag = (e.x_root - self.winfo_rootx(), e.y_root - self.winfo_rooty())

    def _drag_move(self, e):
        if self._drag is not None:
            self.geometry(f"+{e.x_root - self._drag[0]}+{e.y_root - self._drag[1]}")

    def _label(self, parent, text):
        return tk.Label(parent, text=text, bg=PANEL, fg=MUTED, font=FT.small, anchor="w")

    def _return_submit(self, _event=None):
        submit = getattr(self, "_submit", None)
        if callable(submit):
            submit()
            return "break"
        return None

    def _footer_hint(self, text):
        tk.Label(self.footrow, text=text, bg=PANEL, fg=DIM, font=FT.tiny).pack(side="left")

    def _footer_buttons(self, primary_text, command):
        primary = PixelButton(self.footrow, primary_text, command, style="primary", width=110, height=36)
        primary.pack(side="right")
        cancel = PixelButton(self.footrow, "取消", self.close, style="normal", width=72, height=36)
        cancel.pack(side="right", padx=(0, 8))
        return primary

    def close(self):
        try:
            self.grab_release()
        except tk.TclError:
            pass
        try:
            self.destroy()
        except tk.TclError:
            pass


class BusyDialog(BaseDialog):
    def __init__(self, app):
        super().__init__(app, "插入占用", "临时占用一段时间，随后自动重排剩余任务", 500, 500)
        content = self.content
        w = 452
        self._label(content, "占用标题").pack(anchor="w", pady=(0, 3))
        self.title_field = TextField(content, width=w, value="临时占用")
        self.title_field.pack(fill="x", pady=(0, 8))
        self._label(content, "类别（kind）").pack(anchor="w", pady=(0, 3))
        self.kind_field = TextField(content, width=w, value="临时事务")
        self.kind_field.pack(fill="x", pady=(0, 4))
        tk.Label(content, text="可填：会议 / 外出 / 设备检修 / 医院预约 等；留空记为其他占用",
                 bg=PANEL, fg="#8f949c", font=FT.tiny, anchor="w", justify="left", wraplength=w).pack(anchor="w", pady=(0, 6))
        self._label(content, "时间").pack(anchor="w", pady=(0, 3))
        row = tk.Frame(content, bg=PANEL)
        row.pack(fill="x", pady=(0, 8))
        day_cell = tk.Frame(row, bg=PANEL)
        day_cell.pack(side="left", padx=(0, 10))
        tk.Label(day_cell, text="星期", bg=PANEL, fg=MUTED, font=FT.tiny).pack(anchor="w", pady=(0, 3))
        now_day = slot_day(getattr(app.result, "now", 248))
        self.day_box = SelectBox(day_cell, width=140, options=[(i, DAYS[i]) for i in range(7)], value=now_day,
                                 command=lambda _v: self._update_preview())
        self.day_box.pack()
        start_cell = tk.Frame(row, bg=PANEL)
        start_cell.pack(side="left", padx=(0, 10))
        tk.Label(start_cell, text="开始", bg=PANEL, fg=MUTED, font=FT.tiny).pack(anchor="w", pady=(0, 3))
        self.start_picker = TimePicker(start_cell, width=138, value="16:00", on_change=self._update_preview)
        self.start_picker.pack()
        end_cell = tk.Frame(row, bg=PANEL)
        end_cell.pack(side="left")
        tk.Label(end_cell, text="结束", bg=PANEL, fg=MUTED, font=FT.tiny).pack(anchor="w", pady=(0, 3))
        self.end_picker = TimePicker(end_cell, width=138, value="17:00", on_change=self._update_preview)
        self.end_picker.pack()
        self.preview = tk.Canvas(content, height=56, bg=PANEL, highlightthickness=0, bd=0)
        self.preview.pack(fill="x", pady=(0, 6))
        tk.Label(content, text="与课表/占用重叠会给出提示；与任务时段重叠会自动重排。",
                 bg=PANEL, fg="#8f949c", font=FT.tiny, anchor="w", justify="left", wraplength=w).pack(anchor="w")
        self._footer_hint("15 分钟步长 · 确认后立即重排")
        self._footer_buttons("插入占用", self._submit)
        self._update_preview()
        self._initial_focus = self.title_field.entry

    def _update_preview(self):
        if not hasattr(self, "preview"):
            return
        cv = self.preview
        w = cv.winfo_width()
        if w < 20:
            w = 452
        h = cv.winfo_height()
        if h < 10:
            h = 56
        cv.delete("all")
        pixel_recess(cv, 0, 0, w, h, SLOT, light=BEVEL_LIGHT, dark=BLACK)
        try:
            start = parse_day_time(self.day_box.value, self.start_picker.get())
            end = parse_day_time(self.day_box.value, self.end_picker.get())
            if end <= start:
                raise ValueError("结束必须晚于开始")
            text = f"{DAYS[self.day_box.value]}  {slot_time(start)} – {slot_time(end)}"
            right = fmt_duration((end - start) * 15)
            color, dot = INK_WHITE, CYAN
        except ValueError:
            text, right, color, dot = "时间待确认", "结束需晚于开始", RED, RED
        cv.create_rectangle(14, h / 2 - 3, 20, h / 2 + 3, fill=dot, outline="")
        cv.create_text(30, h / 2, text=text, anchor="w", fill=color, font=FT.body)
        cv.create_text(w - 14, h / 2, text=right, anchor="e", fill=GOLD if color == INK_WHITE else RED,
                       font=FT.small)

    def _submit(self):
        title = self.title_field.get().strip()
        if not title:
            messagebox.showwarning("标题为空", "请填写占用标题。", parent=self)
            return
        kind = self.kind_field.get().strip() or "custom"
        if kind.casefold() in ("free", "task"):
            messagebox.showwarning("类别不可用", "类别不能使用保留值 free 或 task，请改用其他名称。", parent=self)
            return
        try:
            start = parse_day_time(self.day_box.value, self.start_picker.get())
            end = parse_day_time(self.day_box.value, self.end_picker.get())
        except ValueError as exc:
            messagebox.showwarning("时间格式不对", str(exc), parent=self)
            return
        if end <= start:
            messagebox.showwarning("时间顺序不对", "结束时间必须晚于开始时间。", parent=self)
            return
        try:
            res = self.app.session.add_busy(title, start, end, kind=kind)
        except ValueError:
            messagebox.showwarning("无法添加占用", "占用与已有安排重叠，或时间不合法。", parent=self)
            return
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("添加占用失败", f"调度器返回错误：{exc}", parent=self)
            return
        self.app.apply_busy(res, start)
        self.close()


class TaskDialog(BaseDialog):
    def __init__(self, app):
        super().__init__(app, "添加任务", "补一项待办，调度器会把它放进本周空档", 600, 660)
        content = self.content
        w = 540
        self._label(content, "任务标题").pack(anchor="w", pady=(0, 3))
        self.title_field = TextField(content, width=w, value="新任务")
        self.title_field.pack(fill="x", pady=(0, 10))
        row = tk.Frame(content, bg=PANEL)
        row.pack(fill="x", pady=(0, 10))
        dur_cell = tk.Frame(row, bg=PANEL)
        dur_cell.pack(side="left", padx=(0, 12))
        tk.Label(dur_cell, text="时长（分钟，15 的倍数）", bg=PANEL, fg=MUTED, font=FT.small).pack(anchor="w", pady=(0, 4))
        self.dur_field = TextField(dur_cell, width=180, value="60", justify="center")
        self.dur_field.pack()
        day_cell = tk.Frame(row, bg=PANEL)
        day_cell.pack(side="left", padx=(0, 12))
        tk.Label(day_cell, text="截止星期", bg=PANEL, fg=MUTED, font=FT.small).pack(anchor="w", pady=(0, 4))
        now_day = slot_day(getattr(app.result, "now", 248))
        self.day_box = SelectBox(day_cell, width=156, options=[(i, DAYS[i]) for i in range(7)], value=now_day)
        self.day_box.pack()
        time_cell = tk.Frame(row, bg=PANEL)
        time_cell.pack(side="left")
        tk.Label(time_cell, text="截止时间", bg=PANEL, fg=MUTED, font=FT.small).pack(anchor="w", pady=(0, 4))
        self.time_picker = TimePicker(time_cell, width=150, value="18:00")
        self.time_picker.pack()
        tier_row = tk.Frame(content, bg=PANEL)
        tier_row.pack(fill="x", pady=(0, 10))
        imp_cell = tk.Frame(tier_row, bg=PANEL)
        imp_cell.pack(side="left", padx=(0, 18))
        tk.Label(imp_cell, text="重要度（5 最高）", bg=PANEL, fg=MUTED, font=FT.small).pack(anchor="w", pady=(0, 4))
        self.importance_box = SelectBox(
            imp_cell, width=154, height=38,
            options=[(i, ("1 最低", "2 较低", "3 中等", "4 较高", "5 最高")[i - 1]) for i in range(1, 6)],
            value=3, font=FT.small,
        )
        self.importance_box.pack()
        diff_cell = tk.Frame(tier_row, bg=PANEL)
        diff_cell.pack(side="left")
        tk.Label(diff_cell, text="难度", bg=PANEL, fg=MUTED, font=FT.small).pack(anchor="w", pady=(0, 4))
        self.diff_picker = DifficultyPicker(diff_cell, value=2, width=250, height=38)
        self.diff_picker.pack()
        self.toggle = ToggleSwitch(content, width=w, height=44, value=False, text="必须连续完成",
                                   sub="勾选后不会被拆成两段（例如写一份需要一气呵成的报告）")
        self.toggle.pack(fill="x", pady=(0, 10))
        head = tk.Frame(content, bg=PANEL)
        head.pack(fill="x", pady=(0, 5))
        tk.Label(head, text="前置任务", bg=PANEL, fg=MUTED, font=FT.small).pack(side="left")
        tk.Label(head, text="可多选 · 只列未完成任务", bg=PANEL, fg=DIM, font=FT.tiny).pack(side="right")
        items = []
        for view in app.views:
            if getattr(view, "status", "") == "done":
                continue
            t = view.task
            items.append((t.id, t.title, getattr(t, "deadline", None)))
        items.sort(key=lambda it: (it[2] if it[2] is not None else 10**9, it[0]))
        self.deps = MultiChecks(content, width=w, height=208, items=items)
        self.deps.pack(fill="x")
        self._footer_hint("所有时间按 15 分钟对齐")
        self._footer_buttons("添加任务", self._submit)
        self._initial_focus = self.title_field.entry

    def _submit(self):
        title = self.title_field.get().strip()
        if not title:
            messagebox.showwarning("标题为空", "请给任务起一个名字。", parent=self)
            return
        raw = self.dur_field.get().strip()
        if not re.fullmatch(r"\d+", raw):
            messagebox.showwarning("时长格式不对", "时长请填正整数分钟数，例如 60。", parent=self)
            return
        minutes = int(raw)
        if minutes <= 0:
            messagebox.showwarning("时长不对", "任务时长必须大于 0 分钟。", parent=self)
            return
        if minutes % 15 != 0:
            messagebox.showwarning("时长不对", "时长需为 15 分钟的倍数，例如 45、60、90。", parent=self)
            return
        try:
            deadline = parse_day_time(self.day_box.value, self.time_picker.get())
        except ValueError as exc:
            messagebox.showwarning("截止时间格式不对", str(exc), parent=self)
            return
        deps = tuple(sorted(self.deps.selected_ids()))
        try:
            res = self.app.session.add_task(
                title=title, duration=minutes // 15, deadline=deadline,
                difficulty=int(self.diff_picker.value), importance=int(self.importance_box.value),
                continuous=bool(self.toggle.value),
                deps=deps, release=self.app.now_slot(), category="study",
            )
        except ValueError as exc:
            messagebox.showwarning("无法添加任务", f"调度器无法处理这个任务：{exc}", parent=self)
            return
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("添加失败", f"调度器无法处理这个任务：{exc}", parent=self)
            return
        task_id = getattr(res, "last_added_task_id", None)
        if not task_id:
            messagebox.showerror("添加失败", "调度器没有返回新任务 id。", parent=self)
            return
        self.app.apply_new_task(res, task_id)
        self.close()


# ---------------------------------------------------------------------------
# 主程序
# ---------------------------------------------------------------------------


class SlotApp:
    TABS = ("heap", "graph", "chain")

    def __init__(self, root: tk.Tk, state: str = "initial", tab: str | None = None):
        self.root = root
        self.session = None
        self.rule = DEFAULT_RULE
        self.day = 0
        self.selected_task_id = None
        self.views = []
        self.views_by_id = {}
        self.blocks = []
        self.decisions = []
        self.unscheduled = []
        self.metrics = {}
        self.color_map = {}
        self.console_views = {}
        self.exit_code = 0
        self.fullscreen = False
        self._windowed_geometry = None
        if state not in PRESET_STATES:
            state = "initial"
        self.state = state
        self.active_tab = tab if tab in self.TABS else ("chain" if state == "meeting" else "heap")
        self.chain_focus_slot = None
        init_fonts(root)
        self._setup_window()
        self._init_state(state)
        if state in ("meeting", "slack"):
            # 占用落在当前 now 日的 16:00–17:00（新数据即 day2 base192+64=256）。
            self.chain_focus_slot = self.day * SLOTS_PER_DAY + 16 * SLOTS_PER_HOUR
        self._build_ui()
        self._refresh_all()
        self.root.after(10, self._layout_ui)

    # -- window -----------------------------------------------------------
    def _setup_window(self):
        self.root.title(APP_TITLE)
        self.root.configure(bg=BG)
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        w, h = window_size_for_screen(sw, sh)
        self._window_size = (w, h)
        x = max(0, (sw - w) // 2)
        y = max(0, (sh - h) // 2 - 16)
        self.root.geometry(f"{w}x{h}+{x}+{y}")
        self.root.minsize(*WINDOW_MIN)
        try:
            icon = tk.PhotoImage(master=self.root, width=32, height=32)
            icon.put(BG, to=(0, 0, 32, 32))
            icon.put(CYAN, to=(3, 3, 29, 5))
            icon.put(CYAN, to=(3, 5, 5, 27))
            icon.put(CYAN_DARK, to=(27, 5, 29, 27))
            icon.put(CYAN_DARK, to=(5, 27, 29, 29))
            icon.put(GOLD, to=(12, 8, 20, 11))
            icon.put(GOLD, to=(14, 14, 18, 18))
            icon.put(GOLD, to=(12, 21, 20, 24))
            self.root.iconphoto(True, icon)
            self._icon = icon
        except tk.TclError:
            pass
        self.bg_canvas = tk.Canvas(self.root, bg=BG, highlightthickness=0, bd=0)
        self.bg_canvas.place(x=0, y=0, relwidth=1, relheight=1)
        self._checker = self._make_checker()
        self.bg_canvas.bind("<Configure>", self._draw_bg)
        self.root.bind("<Configure>", self._on_root_configure)
        self.root.bind("<KeyPress>", self._on_hotkey, add="+")
        self._bg_job = None

    def _make_checker(self):
        img = tk.PhotoImage(master=self.root, width=64, height=64)
        img.put(BG, to=(0, 0, 64, 64))
        for gy in range(8):
            for gx in range(8):
                if (gx + gy) % 2 == 1:
                    img.put(BG_CHECK, to=(gx * 8, gy * 8, gx * 8 + 8, gy * 8 + 8))
        return img

    def _draw_bg(self, _e=None):
        cv = self.bg_canvas
        w, h = cv.winfo_width(), cv.winfo_height()
        if w < 8 or h < 8:
            return
        cv.delete("tile")
        for y in range(0, h, 64):
            for x in range(0, w, 64):
                cv.create_image(x, y, image=self._checker, anchor="nw", tags="tile")

    def _on_root_configure(self, event):
        if event.widget is self.root:
            self._layout_ui()

    # -- keyboard / fullscreen -------------------------------------------
    def _has_open_toplevel(self):
        """是否有弹窗 / 下拉 Toplevel 打开（递归查找）。"""
        def walk(widget):
            try:
                children = widget.winfo_children()
            except tk.TclError:
                return False
            for child in children:
                if isinstance(child, tk.Toplevel):
                    return True
                if walk(child):
                    return True
            return False

        return walk(self.root)

    def _focus_in_text_input(self):
        try:
            widget = self.root.focus_get()
        except (KeyError, tk.TclError):
            return False
        if widget is None:
            return False
        try:
            cls = widget.winfo_class()
        except tk.TclError:
            return False
        return cls in ("Entry", "TEntry", "Text", "Spinbox", "TSpinbox", "TCombobox", "Listbox")

    def _hotkey_blocked(self):
        return self._has_open_toplevel() or self._focus_in_text_input()

    def _toggle_fullscreen(self):
        self._set_fullscreen(not self.fullscreen)

    def _set_fullscreen(self, on):
        on = bool(on)
        if on == self.fullscreen:
            return
        try:
            if on:
                self._windowed_geometry = self.root.geometry()
            self.root.attributes("-fullscreen", on)
        except tk.TclError:
            return
        self.fullscreen = on
        if not on and self._windowed_geometry:
            try:
                self.root.geometry(self._windowed_geometry)
            except tk.TclError:
                pass
        try:
            self.root.after_idle(self._layout_ui)
        except tk.TclError:
            pass

    def _on_hotkey(self, event):
        """只从根窗口的 KeyPress 绑定进入；弹窗/下拉/Entry 独占键盘时不抢键。"""
        keysym = getattr(event, "keysym", "")
        try:
            state = int(getattr(event, "state", 0))
        except (TypeError, ValueError):
            state = 0
        if keysym == "Escape":
            # 弹窗自己的 <Escape> 绑定不受影响；这里只在根窗口且无 Toplevel/Entry 时退出全屏。
            if self.fullscreen and not self._hotkey_blocked():
                self._set_fullscreen(False)
                return "break"
            return None
        if self._hotkey_blocked():
            return None
        if keysym == "F11":
            self._toggle_fullscreen()
            return "break"
        if state & 0x4 or state & 0x8:  # Ctrl / Alt 组合键不当作热键
            return None
        if keysym in ("1", "2", "3"):
            self._set_tab(self.TABS[int(keysym) - 1])
            return "break"
        key = keysym.lower()
        if key == "d":
            self._cycle_rule()
            return "break"
        if key in ("b", "m"):
            self._open_busy()
            return "break"
        if key == "t":
            self._open_task()
            return "break"
        return None

    def _layout_ui(self):
        if not hasattr(self, "topbar"):
            return
        w, h = self.root.winfo_width(), self.root.winfo_height()
        if w < 200 or h < 200:
            return
        m, gap = 8, 6
        top_h, prog_h, foot_h = 64, 32, 36
        wide = w >= 1500
        # 从 1500 到 1600 平滑加宽两翼；中心列随窗口单调变宽，不会在阈值处回缩。
        grow = min(1.0, max(0.0, (w - 1500) / 100)) if wide else 0.0
        left_w, right_w = round(316 + 24 * grow), round(430 + 40 * grow)
        self._apply_wide_topbar(wide)
        self.topbar.place(x=m, y=m, width=w - 2 * m, height=top_h)
        self.progress_panel.place(x=m, y=m + top_h + gap, width=w - 2 * m, height=prog_h)
        footer_y = h - m - foot_h
        main_y = m + top_h + gap + prog_h + gap
        main_h = footer_y - gap - main_y
        self.left_panel.place(x=m, y=main_y, width=left_w, height=main_h)
        self.center_panel.place(x=m + left_w + gap, y=main_y,
                                width=w - 2 * m - left_w - right_w - 2 * gap, height=main_h)
        self.right_panel.place(x=w - m - right_w, y=main_y, width=right_w, height=main_h)
        self.footer_panel.place(x=m, y=footer_y, width=w - 2 * m, height=foot_h)

    def _apply_wide_topbar(self, wide: bool):
        """宽屏给顶栏按钮多一点间距和点击面；窄窗口恢复紧凑值。"""
        if getattr(self, "_wide_topbar", None) == wide:
            return
        self._wide_topbar = wide
        if wide:
            sizes = ((self.rule_switch, 200), (self.btn_busy, 104),
                     (self.btn_task, 104), (self.btn_demo, 96))
            pads = ((self.rule_switch, (0, 18)), (self.btn_busy, (0, 12)),
                    (self.btn_task, (0, 12)), (self.now_chip, (14, 16)))
        else:
            sizes = ((self.rule_switch, 190), (self.btn_busy, 96),
                     (self.btn_task, 96), (self.btn_demo, 90))
            pads = ((self.rule_switch, (0, 10)), (self.btn_busy, (0, 6)),
                    (self.btn_task, (0, 6)), (self.now_chip, (8, 0)))
        for widget, width in sizes:
            widget.configure(width=width)
        for widget, padx in pads:
            widget.pack_configure(padx=padx)

    # -- state ------------------------------------------------------------
    def _init_state(self, state: str):
        try:
            self.session = PlanSession(data_path=None, state=state)
        except Exception:
            # 启动兜底：任何预设数据异常都回到干净 initial，而不是留下半初始化界面。
            self.session = PlanSession(data_path=None, state="initial")
            self.state = "initial"
        self.result = self.session.snapshot()
        self.rule = getattr(self.result, "rule", "") or DEFAULT_RULE
        self.day = slot_day(getattr(self.result, "now", 248))

    # -- build ------------------------------------------------------------
    def _build_ui(self):
        self._build_topbar()
        self._build_progress()
        self._build_left()
        self._build_center()
        self._build_right()
        self._build_footer()

    def _build_topbar(self):
        self.topbar = PixelPanel(self.root, padx=10, pady=4)
        body = self.topbar.body
        brand = tk.Frame(body, bg=PANEL)
        brand.pack(side="left")
        logo = tk.Canvas(brand, width=36, height=36, bg=PANEL, highlightthickness=0, bd=0)
        logo.pack(side="left", padx=(0, 9))
        draw_hourglass(logo, 1, 1, 34)
        self.brand_title = tk.Label(brand, text="个人时间规划与动态重排", bg=PANEL, fg=INK_WHITE, font=FT.brand)
        self.brand_title.pack(side="left")

        btns = tk.Frame(body, bg=PANEL)
        btns.pack(side="right")
        self.now_chip = NowChip(body, width=184, height=36, bg=PANEL)
        self.now_chip.pack(side="right", padx=(8, 0))
        self.rule_switch = RuleTabs(
            btns, value=self.rule, command=self._on_rule, width=190, height=36,
            options=getattr(self.result, "rule_options", None),
        )
        self.rule_switch.pack(side="left", padx=(0, 10))
        self.btn_busy = PixelButton(btns, "插入占用", self._open_busy, style="primary", width=96, height=36)
        self.btn_busy.pack(side="left", padx=(0, 6))
        self.btn_task = PixelButton(btns, "添加任务", self._open_task, style="normal", width=96, height=36)
        self.btn_task.pack(side="left", padx=(0, 6))
        self.btn_demo = PixelButton(btns, "载入示例", self._load_demo, style="normal", width=90, height=36)
        self.btn_demo.pack(side="left")

    def _build_progress(self):
        self.progress_panel = PixelPanel(self.root, padx=10, pady=2)
        self.progress = ProgressBar(self.progress_panel.body, self)
        self.progress.pack(fill="both", expand=True)

    def _build_left(self):
        self.left_panel = PixelPanel(self.root, padx=10, pady=8)
        body = self.left_panel.body
        head = tk.Frame(body, bg=PANEL, height=34)
        head.pack(fill="x")
        head.pack_propagate(False)
        tk.Label(head, text="任务清单", bg=PANEL, fg=CYAN, font=FT.title).pack(side="left")
        self.task_count = tk.Label(head, text="7 项", bg=PANEL, fg=MUTED, font=FT.small)
        self.task_count.pack(side="right")
        tk.Frame(body, bg=GRID, height=1).pack(fill="x", pady=(2, 7))
        self.task_list = TaskList(body, self)
        self.task_list.pack(fill="both", expand=True)

    def _build_center(self):
        self.center_panel = PixelPanel(self.root, padx=10, pady=8)
        body = self.center_panel.body
        self.week_cv = WeekTabs(body, self)
        self.week_cv.pack(fill="x", pady=(0, 2))
        self.timeline = TimelineView(body, self)
        self.timeline.pack(fill="both", expand=True)

    def _build_right(self):
        # 右栏直接铺在 BG 上，不再有外卖大框标题；三个视图就是三块课程知识。
        self.right_panel = PixelPanel(self.root, padx=10, pady=8, bg=BG)
        body = self.right_panel.body
        self.console_tabs = ConsoleTabs(body, self, bg=BG)
        self.console_tabs.pack(fill="x", pady=(0, 4))
        self.tab_host = tk.Frame(body, bg=BG)
        self.tab_host.pack(fill="both", expand=True)
        self.console_views = {
            "heap": HeapView(self.tab_host, self),
            "graph": GraphView(self.tab_host, self),
            "chain": ChainView(self.tab_host, self),
        }

    def _build_footer(self):
        self.footer_panel = PixelPanel(self.root, padx=10, pady=3)
        self.footer_bar = FooterBar(self.footer_panel.body, self)
        self.footer_bar.pack(fill="both", expand=True)

    # -- helpers ----------------------------------------------------------
    def now_slot(self) -> int:
        try:
            return int(getattr(self.result, "now", 248))
        except Exception:
            return 248

    @property
    def rule_presentation(self):
        """当前规则的只读展示元数据（来自 snapshot；缺省 None 时调用方兜底）。"""
        return getattr(self.result, "rule_presentation", None)

    def task_title(self, task_id) -> str:
        view = self.views_by_id.get(task_id)
        if view is not None:
            return getattr(view.task, "title", str(task_id))
        for task in getattr(self.result, "tasks", ()) or ():
            if getattr(task, "id", None) == task_id:
                return getattr(task, "title", str(task_id))
        return str(task_id) if task_id is not None else "任务"

    def task_color(self, task_id) -> str:
        return self.color_map.get(task_id, TASK_COLORS[0])

    def busy_titles(self):
        try:
            busy = getattr(self.result, "busy", None) or []
            return {getattr(b, "id", None): getattr(b, "title", "") for b in busy}
        except Exception:
            return {}

    def issues(self):
        out = []
        for warning in getattr(self.result, "warnings", []) or []:
            text = zh_text(warning).strip()
            if text:
                out.append(text)
        for view in self.unscheduled:
            title = getattr(getattr(view, "task", None), "title", "任务")
            reason = zh_text((getattr(view, "reason", "") or "").strip())
            out.append(f"{title}：{reason}" if reason else f"{title}：未排入")
        seen, uniq = set(), []
        for text in out:
            if text not in seen:
                seen.add(text)
                uniq.append(text)
        return uniq

    def summary(self):
        active = [v for v in self.views if getattr(v, "status", "") != "done"]
        placed = sum(1 for v in active if getattr(v, "status", "") == "scheduled")
        done = len(self.views) - len(active)
        free = self.metrics.get("free_minutes", None)
        if free is None:
            free = self.metrics.get("free", 0)
        try:
            free = int(free or 0)
        except (TypeError, ValueError):
            free = 0
        return {
            "active": len(active), "active_list": active, "placed": placed,
            "unplaced": max(0, len(active) - placed), "done": done, "free": free,
        }

    def chain_nodes_for_day(self, day: int):
        try:
            lo = day * SLOTS_PER_DAY + DAY_START_SLOT
            hi = day * SLOTS_PER_DAY + DAY_END_SLOT
            nodes = getattr(self.result, "timeline_nodes", ()) or ()
            return [n for n in nodes if n.end > lo and n.start < hi]
        except Exception:
            return []

    def total_chain_nodes(self) -> int:
        try:
            return int(getattr(self.result, "total_chain_nodes", 0) or 0)
        except Exception:
            return 0

    def tab_counts(self):
        heap = 0
        if self.decisions:
            heap = len(getattr(self.decisions[0], "heap_before", []) or [])
        return {
            "heap": heap,
            "graph": len(getattr(self.result, "tasks", ()) or ()),
            "chain": len(self.chain_nodes_for_day(self.day)),
        }

    # -- state transitions ------------------------------------------------
    def _refresh_all(self):
        self.rule = getattr(self.result, "rule", self.rule) or self.rule
        self.views = list(getattr(self.result, "task_views", []) or [])
        self.views_by_id = {
            getattr(v.task, "id", ""): v for v in self.views if getattr(v, "task", None) is not None
        }
        self.blocks = list(getattr(self.result, "blocks", []) or [])
        self.decisions = list(getattr(self.result, "decisions", []) or [])
        self.unscheduled = list(getattr(self.result, "unscheduled", []) or [])
        self.metrics = dict(getattr(self.result, "metrics", {}) or {})
        self.color_map = {
            getattr(v.task, "id", ""): TASK_COLORS[i % len(TASK_COLORS)] for i, v in enumerate(self.views)
        }
        if self.selected_task_id not in self.views_by_id:
            self.selected_task_id = None
        if not 0 <= self.day <= 6:
            self.day = slot_day(self.now_slot())
        now = self.now_slot()
        d = min(6, max(0, slot_day(now)))
        self.now_chip.set_text(f"{DAYS[d]} {slot_time(now) if now < WEEK_SLOTS else '24:00'}")
        self.rule_switch.set_options(getattr(self.result, "rule_options", None))
        self.rule_switch.set_value(self.rule)
        self.task_count.configure(text=f"共 {len(self.views)} 项")
        self.week_cv.redraw()
        self.timeline.redraw()
        self.task_list.redraw(keep_view=True)
        self.console_tabs.redraw()
        self.progress.redraw()
        self.footer_bar.redraw()
        self._set_tab(self.active_tab, redraw=True)

    def _set_tab(self, tab: str, redraw: bool = True):
        if tab not in self.console_views:
            return
        self.active_tab = tab
        for key, view in self.console_views.items():
            if key == tab:
                view.pack(fill="both", expand=True)
            else:
                view.pack_forget()
        self.console_tabs.redraw()
        if redraw:
            self.console_views[tab].redraw()
            self.root.after_idle(lambda n=tab: self._redraw_tab_later(n))

    def _redraw_tab_later(self, name):
        if self.active_tab == name and name in self.console_views:
            self.console_views[name].redraw()

    def set_day(self, idx):
        if idx == self.day or not (0 <= idx <= 6):
            return
        self.day = idx
        self._refresh_all()

    def select_task(self, task_id):
        if task_id is not None and task_id == self.selected_task_id:
            task_id = None
        self.selected_task_id = task_id
        self.task_list.redraw(keep_view=True)
        self.timeline.redraw()
        if task_id is not None and task_id in self.views_by_id:
            self.task_list.reveal(task_id)

    def _on_rule(self, rule):
        if rule == self.rule:
            return
        try:
            result = self.session.set_rule(rule)
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("重排失败", f"切换规则时出错：{exc}", parent=self.root)
            self.rule_switch.set_value(self.rule)
            return
        self.result = result
        self.active_tab = "heap"
        self.chain_focus_slot = None
        self._refresh_all()

    def _cycle_rule(self):
        """D 键：按当前快照 rule_options 的顺序切到下一条规则。

        不写死 deadline / slack 两条——注册了第三条规则时也会轮换到它。
        """
        options = getattr(self.result, "rule_options", ()) or ()
        ids = [getattr(option, "id", "") for option in options]
        ids = [rule_id for rule_id in ids if rule_id]
        if len(ids) < 2:
            return
        try:
            index = ids.index(self.rule)
        except ValueError:
            index = -1
        self._on_rule(ids[(index + 1) % len(ids)])

    def _load_demo(self):
        try:
            result = self.session.reset("initial")
        except Exception as exc:  # noqa: BLE001
            messagebox.showerror("载入失败", f"无法载入演示数据：{exc}", parent=self.root)
            return
        self.state = "initial"
        self.result = result
        self.day = slot_day(getattr(result, "now", 248))
        self.selected_task_id = None
        self.active_tab = "heap"
        self.chain_focus_slot = None
        self._refresh_all()

    def apply_busy(self, result, start):
        if result is not None:
            self.result = result
        self.day = slot_day(start)
        self.selected_task_id = None
        self.active_tab = "chain"
        self.chain_focus_slot = start
        self._refresh_all()

    def apply_new_task(self, result, task_id):
        if result is not None:
            self.result = result
        blocks = [b for b in getattr(self.result, "blocks", []) or [] if getattr(b, "task_id", None) == task_id]
        if blocks:
            self.day = slot_day(min(getattr(b, "start", 0) for b in blocks))
        self.selected_task_id = task_id
        self.active_tab = "graph"
        self._refresh_all()
        self.task_list.reveal(task_id)

    def _open_busy(self):
        BusyDialog(self)

    def _open_task(self):
        TaskDialog(self)

    # -- screenshot -------------------------------------------------------
    def take_screenshot(self, path):
        try:
            from PIL import ImageGrab
        except Exception as exc:  # noqa: BLE001
            print(f"[screenshot] 需要 Pillow：{exc}", file=sys.stderr)
            self.exit_code = 2
            self.root.destroy()
            return
        try:
            self.root.lift()
            self.root.update_idletasks()
            self.root.update()
            time.sleep(0.25)
            self.root.update()
            full = ImageGrab.grab()
            sx = full.width / max(1, self.root.winfo_screenwidth())
            sy = full.height / max(1, self.root.winfo_screenheight())
            x0 = self.root.winfo_rootx()
            y0 = self.root.winfo_rooty()
            w = self.root.winfo_width()
            h = self.root.winfo_height()
            box = (int(round(x0 * sx)), int(round(y0 * sy)),
                   int(round((x0 + w) * sx)), int(round((y0 + h) * sy)))
            img = full.crop(box)
            out = Path(path)
            if out.parent and str(out.parent) not in ("", "."):
                out.parent.mkdir(parents=True, exist_ok=True)
            img.save(str(out))
            print(f"[screenshot] {out} {img.width}x{img.height}")
        except Exception as exc:  # noqa: BLE001
            import traceback

            traceback.print_exc()
            print(f"[screenshot] 截图失败：{exc}", file=sys.stderr)
            self.exit_code = 2
        try:
            self.root.destroy()
        except tk.TclError:
            pass


def launch(state="initial", screenshot=None, autoclose_ms=None, tab=None):
    root = tk.Tk()
    app = SlotApp(root, state=state, tab=tab)
    if screenshot:
        try:
            root.attributes("-topmost", True)
        except tk.TclError:
            pass
        root.lift()
        root.after(900, lambda: app.take_screenshot(screenshot))
    if autoclose_ms is not None:
        try:
            root.after(max(1, int(autoclose_ms)), root.destroy)
        except (TypeError, ValueError):
            pass
    try:
        root.mainloop()
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass
    return app.exit_code

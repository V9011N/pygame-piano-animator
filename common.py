"""
common.py - Pieces shared by the falling-notes player, the fingering editor
and the main menu: colours, the on-screen keyboard, sound output, playback
transport, file dialogs and a few small widgets.
"""
from __future__ import annotations

import bisect
import math
import os
import threading

import pygame

import progress
from midi_loader import HIGHEST_PIANO_KEY, LEFT, LOWEST_PIANO_KEY, RIGHT, SOFT, SOSTENUTO, SUSTAIN, is_black_key

# --------------------------------------------------------------------------- #
# Settings
# --------------------------------------------------------------------------- #
WINDOW_SIZE = (1280, 800)
FPS = 60
MAX_FRAME_DT = 1 / 15        # a slow frame (loading, a big redraw) never skips the song ahead
LEAD_IN = 2.0                # seconds of empty time before the first note
TOP_BAR_H = 34
FELT_H = 6
HAND_AREA_MIN_H = 150
SPEED_MIN, SPEED_MAX = 0.1, 2.0

# Colours
BG = (24, 24, 30)
LANE_LINE = (36, 36, 45)
BAR_LINE = (58, 58, 72)
FELT = (150, 22, 34)
WHITE_KEY = (242, 242, 238)
WHITE_KEY_EDGE = (150, 150, 150)
BLACK_KEY = (22, 22, 26)
BLACK_KEY_BEVEL = (58, 58, 64)
HAND_AREA_BG = (30, 30, 38)
TEXT = (220, 220, 228)
TEXT_DIM = (120, 120, 136)
BAR_BG = (44, 44, 54)
BAR_FILL = (116, 196, 64)
ACCENT = (255, 206, 84)      # selection / highlights
PANEL = (40, 40, 50)
PANEL_EDGE = (78, 78, 96)
BUTTON = (54, 54, 68)
BUTTON_HOVER = (74, 74, 94)

# Note colours per hand: (white-key note, black-key note)
HAND_COLORS = {
    RIGHT: ((116, 196, 64), (74, 146, 38)),
    LEFT: ((84, 152, 232), (48, 104, 190)),
}
HAND_NAMES = {RIGHT: "Right hand", LEFT: "Left hand"}
FINGER_NAMES = {1: "Thumb", 2: "Index", 3: "Middle", 4: "Ring", 5: "Little"}


def mix(c1, c2, amount):
    """Blend colour c1 toward c2 by amount (0..1)."""
    return tuple(int(a + (b - a) * amount) for a, b in zip(c1, c2))


def fmt_time(seconds, frac=False):
    neg = seconds < 0
    seconds = abs(seconds)
    m, s = divmod(seconds, 60)
    text = f"{int(m)}:{s:05.2f}" if frac else f"{int(m)}:{int(s):02d}"
    return ("-" if neg else "") + text


# The app's typeface, bundled (assets/fonts, SIL Open Font License): the same on every computer. Fonts
# looked up by name (pygame.font.SysFont) came out differently from one system to the next - another
# face, or an italic one where a bold was asked for. Only if the files are missing is the system asked.
# The user can choose another (Settings > Font): one installed on the computer, or a font file.
FONT_FILES = {False: "SourceSansPro-Regular.ttf", True: "SourceSansPro-Bold.ttf"}
FONT_SCALE = 1.05            # (Source Sans runs a little smaller than Segoe UI at the same size)
DEFAULT_FONT_NAME = "Source Sans Pro"
FONT_TYPES = [("Font files", "*.ttf *.otf *.ttc"), ("All files", "*.*")]
_FALLBACK_FACE = "segoeui,arial,helvetica"
_ui_fonts = {}
_font_choice = None          # None: the bundled typeface; {"system": name} or {"file": path}
_font_paths = None           # (regular file, bold file or None - made bold by pygame -, scale) for the choice


def font_files(choice):
    """
    (regular path, bold path or None, scale) for a font choice, or raise
    FileNotFoundError: the bundled typeface (None), an installed font by its
    name ({"system": name}, as pygame.font.get_fonts() lists them) or a font
    file ({"file": path}). Without a bold face of its own, pygame makes one.
    """
    from paths import resource
    if not choice:
        return resource("assets", "fonts", FONT_FILES[False]), resource("assets", "fonts", FONT_FILES[True]), FONT_SCALE
    if choice.get("file"):
        path = choice["file"]
        if not os.path.isfile(path):
            raise FileNotFoundError(path)
        return path, None, 1.0
    name = choice.get("system") or ""
    regular = pygame.font.match_font(name)
    if not regular:
        raise FileNotFoundError(name)
    bold = pygame.font.match_font(name, bold=True)
    if bold and ("italic" in os.path.basename(bold).lower() or bold == regular):
        bold = None                              # (not a true bold face: made bold from the regular)
    return regular, bold, 1.0


def has_letters(font, text="Aaegmors1"):
    """
    Can `font` draw ordinary letters and digits? Not a symbol or emoji font:
    each glyph there, has ink, and they aren't all one shape (a font of boxes).
    """
    try:
        if not all(m is not None and m[1] > m[0] for m in font.metrics(text)):
            return False
        shapes = {pygame.image.tobytes(font.render(ch, False, (255, 255, 255), (0, 0, 0)), "RGB") for ch in text}
        return len(shapes) >= len(text) - 1
    except (pygame.error, TypeError, AttributeError):
        return False


def font_choice_name(choice):
    """A font choice's name to show."""
    if not choice:
        return DEFAULT_FONT_NAME
    if choice.get("file"):
        return os.path.splitext(os.path.basename(choice["file"]))[0]
    return choice.get("system") or DEFAULT_FONT_NAME


def set_font_choice(choice):
    """
    Use `choice` (see font_files) for every font from now on; "" if fine, or
    why not (the bundled typeface is used then). ui_font's cache starts over:
    the caller reloads its fonts (load_fonts).
    """
    global _font_choice, _font_paths
    problem = ""
    try:
        if not pygame.font.get_init():
            pygame.font.init()
        paths = font_files(choice)
        font = pygame.font.Font(paths[0], 12)
        if all(m is None for m in font.metrics("Aa1")):
            raise pygame.error("not a font")             # (pygame opens any file; it has no glyphs at all)
        if not has_letters(font):
            raise ValueError("no letters")
    except (OSError, pygame.error, AttributeError, TypeError, ValueError) as exc:
        problem = ("not found" if isinstance(exc, FileNotFoundError) else
                   "has no letters" if isinstance(exc, ValueError) else "couldn't be loaded")
        choice, paths = None, None
    _font_choice = choice or None
    _font_paths = paths if _font_choice else None        # (None: the bundled typeface, which lacks nothing)
    _ui_fonts.clear()
    return problem


def font_choice():
    return _font_choice


def drawable(text):
    """`text` without its NUL characters - which pygame refuses to draw (ValueError): a MIDI file's track name,
    say ("Piano\\0": many sequencers end names with one)."""
    if isinstance(text, str):
        return text.replace("\0", "") if "\0" in text else text
    if isinstance(text, (bytes, bytearray)):
        return bytes(text).replace(b"\0", b"") if b"\0" in text else text
    return text


class UIFont(pygame.font.Font):
    """The interface's fonts (ui_font): text is measured and drawn without its NUL characters (`drawable`), so a
    stray one from a file can never stop a frame."""

    def size(self, text):
        return super().size(drawable(text))

    def render(self, text, antialias, color, background=None, *args):
        return super().render(drawable(text), antialias, color, background, *args)


class FallbackFont(UIFont):
    """
    A chosen font (Settings > Font) that borrows from the bundled typeface
    each character it hasn't got - the arrows, the minus sign, the ellipsis
    the interface uses - instead of drawing a box. Measured and drawn run by
    run (a run of characters it has, a run it hasn't), on one baseline.
    """

    def __init__(self, path, size, fallback):
        super().__init__(path, size)
        self.fallback = fallback
        self._has = {}

    MISSING_PROBE = "\ue000"      # a private-use character: no ordinary font has it, so it draws the "missing" box

    def _shape(self, ch):
        return pygame.image.tobytes(pygame.font.Font.render(self, ch, False, (255, 255, 255), (0, 0, 0)), "RGB")

    def has(self, ch):
        """Has the font a glyph of its own for ch? (Missing ones still measure - as its box - so they're compared.)"""
        got = self._has.get(ch)
        if got is None:
            m = pygame.font.Font.metrics(self, ch)
            if not m or m[0] is None:
                got = False
            else:
                if not hasattr(self, "_missing"):
                    self._missing = self._shape(self.MISSING_PROBE)
                got = self._shape(ch) != self._missing
            self._has[ch] = got
        return got

    def _runs(self, text):
        """[(text, font)]: the text in runs this font or the fallback draws."""
        runs = []
        for ch in text:
            f = self if ch.isspace() or self.has(ch) else self.fallback
            if runs and runs[-1][1] is f:
                runs[-1][0].append(ch)
            else:
                runs.append(([ch], f))
        return [("".join(chars), f) for chars, f in runs]

    def _plain(self, text):
        return all(ch.isspace() or self.has(ch) for ch in text)

    def size(self, text):
        text = drawable(text)
        if self._plain(text):
            return super().size(text)
        sizes = [pygame.font.Font.size(f, t) for t, f in self._runs(text)]
        return sum(w for w, _ in sizes), self._line_height()

    def _line_height(self):
        """Each font's line on the shared baseline: as tall as the lower of the two reaches."""
        ascent = max(self.get_ascent(), self.fallback.get_ascent())
        return max(ascent - f.get_ascent() + f.get_height() for f in (self, self.fallback))

    def render(self, text, antialias, color, background=None, *args):
        text = drawable(text)
        if self._plain(text):
            return super().render(text, antialias, color, background, *args)
        ascent = max(self.get_ascent(), self.fallback.get_ascent())
        imgs = []
        for t, f in self._runs(text):
            img = pygame.font.Font.render(f, t, antialias, color, background)
            imgs.append((img, ascent - f.get_ascent()))
        out = pygame.Surface((sum(i.get_width() for i, _ in imgs), self._line_height()), pygame.SRCALPHA)
        if background is not None:
            out.fill(background)
        x = 0
        for img, y in imgs:
            out.blit(img, (x, y))
            x += img.get_width()
        return out


def ui_font(size, bold=False):
    """The chosen typeface (the bundled one by default) at `size` (as a Segoe UI size), regular or bold; cached."""
    key = (size, bool(bold))
    font = _ui_fonts.get(key)
    if font is None:
        if not _ui_fonts:
            # a font kept past pygame.quit() crashes when used: forget them all then (pygame calls a quit
            # function once, so it's registered again each time the cache starts over)
            pygame.register_quit(_ui_fonts.clear)
        try:
            regular, bold_file, scale = _font_paths or font_files(None)
            px = max(1, round(size * scale))
            if _font_paths is None:
                font = UIFont(bold_file if bold else regular, px)
            else:                                    # (a chosen font: the bundled one fills in what it lacks)
                fallback = pygame.font.Font(font_files(None)[1 if bold else 0], px)
                font = FallbackFont(bold_file if bold and bold_file else regular, px, fallback)
            if bold and not bold_file:
                font.set_bold(True)
        except (OSError, FileNotFoundError, pygame.error):
            font = pygame.font.SysFont(_FALLBACK_FACE, size, bold=bold)
        _ui_fonts[key] = font
    return font


def load_fonts():
    return {
        "small": ui_font(15),
        "normal": ui_font(17),
        "big": ui_font(30, bold=True),
        "title": ui_font(54, bold=True),
        "finger": ui_font(13, bold=True),
        "label": ui_font(11, bold=True),
        "button": ui_font(22, bold=True),
    }


KEY_LEN_WW = 5.6            # white key length, in white-key widths (the keys' true proportions)
HAND_LEN_WW = 7.0           # room below the keys for the hands and forearms, in white-key widths
BOTTOM_MAX_SHARE = 0.5      # the keys + hand area never take more than this share of the height


_kb_place = None             # where the keyboard sits (Settings): None = the default, else 0 (highest) .. 1 (lowest)


def keyboard_place():
    return _kb_place


def set_keyboard_place(place):
    global _kb_place
    _kb_place = None if place is None else min(1.0, max(0.0, float(place)))


def keyboard_y_range(size, kb_h):
    """
    (highest, lowest) top edge for a keyboard kb_h tall in a window `size`:
    the top of the keys at the window's centre, or the keys' bottom edge half
    a keyboard height above the window's bottom.
    """
    h = size[1]
    hi = h // 2
    lo = h - kb_h - kb_h // 2
    return hi, max(hi, lo)


def bottom_layout(size):
    """
    (keyboard rect, hand-area rect) for a window size: the keys and the hand
    area always sit at the bottom, in every mode - the keys as high as the
    Settings put them (set_keyboard_place), the hand area below them.

    Everything down here is drawn to one scale (pixels per white key), so it
    keeps its proportions at any window shape: the key length and the hand
    area follow the key width, never the window height. A window too wide for
    its height (wider than about 16:9) gets a keyboard that no longer spans
    the full width, centred, rather than squashed keys and cramped hands; a
    tall window just leaves more room for the notes above.
    """
    w, h = size
    ww = w / 52.0
    budget = BOTTOM_MAX_SHARE * h
    if ww * (KEY_LEN_WW + HAND_LEN_WW) > budget:
        ww = budget / (KEY_LEN_WW + HAND_LEN_WW)
    kb_w = int(round(ww * 52))
    kb_h = int(round(ww * KEY_LEN_WW))
    hand_h = max(int(round(ww * HAND_LEN_WW)), min(HAND_AREA_MIN_H, int(h * 0.2)))
    kb_x = (w - kb_w) // 2
    kb_y = h - hand_h - kb_h
    if _kb_place is not None:                   # placed in the Settings: the hand area is what's left below
        top, low = keyboard_y_range(size, kb_h)
        kb_y = int(round(top + (low - top) * _kb_place))
    return pygame.Rect(kb_x, kb_y, kb_w, kb_h), pygame.Rect(0, kb_y + kb_h, w, h - kb_y - kb_h)


# --------------------------------------------------------------------------- #
# Keyboard geometry and drawing
# --------------------------------------------------------------------------- #
# Small sideways nudges that make black keys sit like they do on a real piano.
_BLACK_OFFSETS = {1: -0.12, 3: 0.12, 6: -0.14, 8: 0.0, 10: 0.14}

# Key styles: "realistic" (a real piano's proportions) or "equal" (PASHKULI's
# equal lanes: every key's back, black or white, is the same width, so every
# falling note is too; white key fronts are C-E = 5 lanes / 3, F-B = 7 / 4).
KEY_STYLES = ("realistic", "equal")
_key_style = "realistic"
LANE_WHITE = (33, 33, 42)        # equal keys: the lanes above white keys, a shade lighter
KEY_GAP = (44, 44, 50)           # equal keys: the gaps between keys
EQUAL_A0_MAX = 2.0               # equal keys: A0's back is the width's remainder, at most this many lanes


def key_style():
    return _key_style


def set_key_style(style):
    global _key_style
    _key_style = style if style in KEY_STYLES else "realistic"


def _equal_head(p):
    """(left, right) of white key p's front, in lanes from its octave's C."""
    i = p % 12
    if i <= 4:
        k = i // 2
        return k * 5 / 3, (k + 1) * 5 / 3
    k = (i - 5) // 2
    return 5 + k * 7 / 4, 5 + (k + 1) * 7 / 4


class Keyboard:
    def __init__(self, rect: pygame.Rect, low=LOWEST_PIANO_KEY, high=HIGHEST_PIANO_KEY, style=None):
        self.low, self.high = low, high
        self.style = style or key_style()
        self.layout(rect)

    def layout(self, rect: pygame.Rect):
        self.rect = pygame.Rect(rect)
        self._base = None
        self.tails = {}              # equal keys: pitch -> Rect of a white key's back (between the blacks)
        self.lane_shade = []         # equal keys: (x, width) of the lanes above white keys
        if self.style == "equal" and self.low == LOWEST_PIANO_KEY and self.high == HIGHEST_PIANO_KEY:
            return self._layout_equal(rect)
        self.style = "realistic"
        whites = [p for p in range(self.low, self.high + 1) if not is_black_key(p)]
        self.white_w = rect.w / len(whites)
        self.black_w = self.white_w * 0.6
        self.black_h = int(rect.h * 0.63)

        self.key_rects = {}          # pitch -> pygame.Rect of the key itself
        self.lanes = {}              # pitch -> (x, width) for falling notes
        self.lane_lines = []         # x positions of faint guides at each C and F
        white_index = 0
        for p in range(self.low, self.high + 1):
            if is_black_key(p):
                boundary = rect.x + white_index * self.white_w
                x = boundary - self.black_w / 2 + _BLACK_OFFSETS[p % 12] * self.black_w
                r = pygame.Rect(round(x), rect.y, round(self.black_w), self.black_h)
                self.key_rects[p] = r
                self.lanes[p] = (r.x, r.w)
            else:
                x0 = round(rect.x + white_index * self.white_w)
                x1 = round(rect.x + (white_index + 1) * self.white_w)
                self.key_rects[p] = pygame.Rect(x0, rect.y, x1 - x0, rect.h)
                pad = max(1, round(self.white_w * 0.08))
                self.lanes[p] = (x0 + pad, x1 - x0 - 2 * pad)
                if p % 12 in (0, 5):
                    self.lane_lines.append(x0)
                white_index += 1

    def _layout_equal(self, rect):
        """
        PASHKULI's equal keys, in whole pixels: 88 lanes of one pitch P (px,
        an integer), each a lane L = P - gap wide with the gap between; every
        black key and every white key's back fills its lane exactly, so every
        falling note is the same width and every gap is too. The white fronts
        share their group's lanes: C-E's three in 5 lanes, F-B's four in 7, all
        exactly the same width within a group - the pixel or two left over
        goes to the gaps between them (so those may be a pixel wider). C8's
        front is its back (one lane); A0's back takes what's left of the width
        (at most EQUAL_A0_MAX lanes - beyond that the keyboard is centred, the
        rest left as a margin each side). The average white key keeps the
        realistic width (`white_w`), so the hands keep their scale.
        """
        whites = [p for p in range(self.low, self.high + 1) if not is_black_key(p)]
        self.white_w = rect.w / len(whites)
        n = self.high - self.low + 1                          # 88
        P = max(2, rect.w // n)
        g = self.gap = max(1, round(P / 15))
        L = P - g
        back = rect.w - (n - 1) * P                           # A0's back: what's left (P at least)
        margin = max(0, back - int(EQUAL_A0_MAX * P))
        back -= margin
        left = rect.x + margin // 2                            # the keyboard's left edge
        x0 = left + back - P                                   # A0's lane (its lane pitch's left edge)
        self.pitch = P
        self.keys_x = (left, x0 + n * P)                      # the keys' left and right edges
        self.black_w = L
        self.black_h = int(rect.h * 0.63)
        self.key_rects, self.lanes, self.lane_lines = {}, {}, []
        self.fronts = {}             # white key -> (left, right) of its front, exact
        lane = lambda p: x0 + (p - self.low) * P               # the left of p's lane pitch (gap halves either side)
        gl, gr = g // 2, g - g // 2

        # the white fronts within a C-E or F-B group: exactly equal, every gap exactly g - so the edges
        # inside a group fall between pixels (drawn with partly covered edge columns: _white); the group's
        # outer edges are the lanes' own, whole pixels
        heads = {}
        for first, keys, lanes_n in ((0, (0, 2, 4), 5), (5, (5, 7, 9, 11), 7)):
            k = len(keys)
            h = (lanes_n * P - k * g) / k
            for i, pc in enumerate(keys):
                heads[pc] = (first * P + gl + i * (h + g), h)          # from the C's lane pitch's left edge

        for p in range(self.low, self.high + 1):
            a = lane(p)
            lane_rect = pygame.Rect(a + gl, rect.y, L, self.black_h)
            if is_black_key(p):
                self.key_rects[p] = lane_rect
                self.lanes[p] = (lane_rect.x, L)
                continue
            off, h = heads[p % 12]
            hx = lane(p - p % 12) + off
            tail = pygame.Rect(lane_rect.x, rect.y, L, self.black_h + g)
            if p == self.high:                                 # C8: its front is its back
                hx, h = tail.x, L
            if p == self.low:                                  # A0: its back and front reach the left edge
                tail.width += tail.x - left
                tail.x = left
                h += hx - left
                hx = left
            self.fronts[p] = (hx, hx + h)                      # exact (may fall between pixels)
            rx0, rx1 = round(hx), round(hx + h)
            self.key_rects[p] = pygame.Rect(rx0, rect.y, rx1 - rx0, rect.h)   # the front (where it is played)
            self.tails[p] = tail
            self.lanes[p] = (lane_rect.x, L)
            self.lane_shade.append((lane_rect.x, L))

    # ----- drawing -------------------------------------------------------------
    # The keyboard at rest is drawn once and cached (_base); each frame it is
    # blitted and only the pressed keys (and the keys they touch) are drawn
    # again over it, so a frame costs a blit instead of 88 keys.

    def _white(self, surf, p, pressed):
        color = WHITE_KEY
        if p in pressed:
            color = mix(HAND_COLORS[pressed[p]][0], (255, 255, 255), 0.15)
        r = self.key_rects[p]
        if self.style == "equal":
            # the front: its whole pixels, then any edge column it only partly covers, in between
            # the key's and the gap's colours as much as it covers (so every gap reads the same width)
            fx0, fx1 = self.fronts[p]
            top = self.rect.y + self.black_h + self.gap
            h = r.h - self.black_h - self.gap
            c0, c1 = math.ceil(fx0 - 1e-6), math.floor(fx1 + 1e-6)
            head = pygame.Rect(c0, top, c1 - c0, h)
            pygame.draw.rect(surf, color, head, border_bottom_left_radius=3, border_bottom_right_radius=3)
            for col, cover in ((c0 - 1, c0 - fx0), (c1, fx1 - c1)):
                if cover > 1e-6:
                    pygame.draw.line(surf, mix(KEY_GAP, color, cover), (col, top), (col, top + h - 3))
            pygame.draw.rect(surf, color, self.tails[p])
        else:
            pygame.draw.rect(surf, color, r, border_bottom_left_radius=3, border_bottom_right_radius=3)
            pygame.draw.line(surf, WHITE_KEY_EDGE, r.topleft, (r.left, r.bottom - 1))

    def _black(self, surf, p, pressed):
        r = self.key_rects[p]
        if p in pressed:
            pygame.draw.rect(surf, HAND_COLORS[pressed[p]][1], r, border_bottom_left_radius=2,
                             border_bottom_right_radius=2)
            return
        pygame.draw.rect(surf, BLACK_KEY, r, border_bottom_left_radius=2, border_bottom_right_radius=2)
        if self.style == "equal" and r.w <= 6:
            return
        bevel = pygame.Rect(r.x + 2, r.y, r.w - 4, r.h - max(4, r.h // 9))
        pygame.draw.rect(surf, BLACK_KEY_BEVEL, bevel, border_bottom_left_radius=2,
                         border_bottom_right_radius=2)
        inner = bevel.inflate(-2, 0)
        inner.h -= 2
        pygame.draw.rect(surf, BLACK_KEY, inner)

    def _white_area(self, p):
        """The rects a white key covers."""
        r = self.key_rects[p]
        if self.style == "equal":
            fx0, fx1 = self.fronts[p]
            c0, c1 = math.floor(fx0 + 1e-6), math.ceil(fx1 - 1e-6)
            return [pygame.Rect(c0, self.rect.y + self.black_h + self.gap, c1 - c0, r.h - self.black_h - self.gap),
                    self.tails[p]]
        return [r]

    def _overlaps(self):
        """{pitch: keys of the other colour its rect overlaps} (cached per layout)."""
        key = tuple(self.rect)
        if getattr(self, "_overlap_key", None) != key:
            whites = [p for p in self.key_rects if not is_black_key(p)]
            blacks = [p for p in self.key_rects if is_black_key(p)]
            touch = {p: [] for p in self.key_rects}
            for w in whites:
                for b in blacks:
                    if self.key_rects[w].colliderect(self.key_rects[b]):
                        touch[w].append(b)
                        touch[b].append(w)
            self._touch, self._overlap_key = touch, key
        return self._touch

    def _shade(self):
        shade = getattr(self, "_shade_surf", None)
        if shade is None or shade.get_width() != self.rect.w:
            shade = self._shade_surf = pygame.Surface((self.rect.w, 6), pygame.SRCALPHA)
            for y in range(6):
                pygame.draw.line(shade, (0, 0, 0, 110 - y * 18), (0, y), (self.rect.w, y))
        return shade

    def _draw_all(self, surf, pressed):
        if self.style == "equal":
            pygame.draw.rect(surf, KEY_GAP, pygame.Rect(self.keys_x[0], self.rect.y,
                                                        self.keys_x[1] - self.keys_x[0], self.rect.h))
        for p in self.key_rects:
            if not is_black_key(p):
                self._white(surf, p, pressed)
        for p in self.key_rects:
            if is_black_key(p):
                self._black(surf, p, pressed)
        # Shadow cast by the felt strip onto the top of the keys.
        surf.blit(self._shade(), self.rect.topleft)

    def draw(self, surf, pressed):
        """pressed: dict pitch -> hand for keys currently held."""
        r = self.rect
        # what shows through the rounded corners: the background under the keyboard
        under = tuple(surf.get_at((r.x, r.bottom - 1))) if r.w and r.h else None
        base = getattr(self, "_base", None)
        if base is None or self._base_key != (tuple(r), self.style, under) or surf.get_clip() != surf.get_rect():
            if surf.get_clip() != surf.get_rect():
                return self._draw_all(surf, pressed)
            self._draw_all(surf, {})
            self._base = surf.subsurface(r).copy()
            self._base_key = (tuple(r), self.style, under)
        else:
            surf.blit(base, r)
        if not pressed:
            return
        # the pressed keys, and every key they touch, drawn again in the original order
        whites = {p for p in pressed if p in self.key_rects and not is_black_key(p)}
        blacks = {p for p in pressed if p in self.key_rects and is_black_key(p)}
        if self.style != "equal":
            # a realistic white key runs under its black neighbours: redraw those
            # (and the white keys under them) so the overlaps come out the same
            touch = self._overlaps()
            todo = list(whites | blacks)
            while todo:
                p = todo.pop()
                for q in touch[p]:
                    if q not in whites and q not in blacks:
                        (blacks if is_black_key(q) else whites).add(q)
                        todo.append(q)
        back = KEY_GAP if self.style == "equal" else under
        dirty = []
        for p in sorted(whites):
            for a in self._white_area(p):
                pygame.draw.rect(surf, back, a)
                dirty.append(a)
            self._white(surf, p, pressed)
        for p in sorted(blacks):
            kr = self.key_rects[p]
            if self.style == "equal":
                pygame.draw.rect(surf, back, kr)
            dirty.append(kr)
            self._black(surf, p, pressed)
        # the felt's shadow again over what was redrawn under it - once per column
        spans = sorted((a.left, a.right) for a in dirty if a.top < r.top + 6)
        merged = []
        for x0, x1 in spans:
            if merged and x0 <= merged[-1][1]:
                merged[-1][1] = max(merged[-1][1], x1)
            else:
                merged.append([x0, x1])
        shade = self._shade()
        for x0, x1 in merged:
            surf.set_clip(pygame.Rect(x0, r.top, x1 - x0, 6))
            surf.blit(shade, r.topleft)
        surf.set_clip(None)


def draw_felt(surf, rect):
    pygame.draw.rect(surf, FELT, rect)
    pygame.draw.line(surf, mix(FELT, (255, 255, 255), 0.3), rect.topleft, rect.topright)


def draw_hand_area(surf, rect):
    """Background for the space below the keys; the hands are drawn on top of it."""
    pygame.draw.rect(surf, HAND_AREA_BG, rect)
    pygame.draw.line(surf, (50, 50, 62), rect.topleft, rect.topright)


# --------------------------------------------------------------------------- #
# Optional sound through the system MIDI synth (e.g. Windows GS Wavetable Synth)
# --------------------------------------------------------------------------- #
DEFAULT_VOLUME = 0.8         # (the synth's channel volume 102 of 127, about General MIDI's default 100)


class MidiOut:
    def __init__(self, enabled=True):
        self.port = None
        self.muted = False
        self.volume = DEFAULT_VOLUME             # 0..1, for the synth and a synced recording alike
        self.path, self.name = None, ""          # (no soundfont: the system's synth - sf_synth.SoundfontOut has one)
        if not enabled:
            return
        try:
            import pygame.midi
            pygame.midi.init()
            device = pygame.midi.get_default_output_id()
            if device >= 0:
                self.port = pygame.midi.Output(device)
                for ch in (0, 1):
                    self.port.set_instrument(0, ch)   # acoustic grand piano
                self.set_volume(self.volume)
        except Exception as exc:  # no synth available: run silently
            print(f"Sound disabled ({exc})")
            self.port = None

    @property
    def available(self):
        return self.port is not None

    def status(self):
        return "no synth" if not self.available else ("muted" if self.muted else "sound on")

    def note_on(self, note):
        if self.port and not self.muted:
            self.port.note_on(note.pitch, note.velocity, 1 if note.hand == LEFT else 0)

    def note_off(self, note):
        if self.port:
            self.port.note_off(note.pitch, 0, 1 if note.hand == LEFT else 0)

    def all_off(self):
        if self.port:
            for ch in (0, 1):
                self.port.write_short(0xB0 | ch, 123, 0)   # "all notes off"

    def set_volume(self, v):
        """The volume (0..1): the synth's channel volume (CC 7) on both hands' channels."""
        self.volume = min(1.0, max(0.0, float(v)))
        if self.port:
            for ch in (0, 1):
                self.port.write_short(0xB0 | ch, 7, int(round(127 * self.volume)))

    def control_change(self, number, value):
        """Pedals (sustain 64, sostenuto 66, soft 67) go to both hands' channels."""
        if self.port:
            for ch in (0, 1):
                self.port.write_short(0xB0 | ch, number, value)

    def pedals_up(self):
        for c in (64, 66, 67):
            self.control_change(c, 0)

    def silence(self):
        """
        Stop every sound now: the pedals up (a held sustain pedal would keep
        notes ringing through "all notes off"), all notes off, and "all
        sound off" for whatever still rings. For leaving a performance.
        """
        if self.port:
            self.pedals_up()
            self.all_off()
            for ch in (0, 1):
                self.port.write_short(0xB0 | ch, 120, 0)   # "all sound off"

    def close(self):
        if self.port:
            self.silence()
            self.port.close()
            self.port = None
            import pygame.midi
            pygame.midi.quit()


# --------------------------------------------------------------------------- #
# Playback transport (shared by the player and the editor)
# --------------------------------------------------------------------------- #
class Performance:
    """
    What the hands actually play - [(press, release, note)] - which can differ
    from the MIDI notes: chords too wide for the pianist's hand are rolled,
    fingers let go early to jump, and notes a hand can't take (a sixth note in
    one hand) aren't played. Queried like MidiSong.
    """

    def __init__(self, items):
        self.items = sorted(items, key=lambda it: it[0])
        self._starts = [it[0] for it in self.items]
        self._max = max((it[1] - it[0] for it in self.items), default=0.0)

    @classmethod
    def from_animators(cls, animators):
        items = []
        for a in animators:
            items += a.performance
        return cls(items)

    @classmethod
    def from_notes(cls, notes):
        return cls([(n.start, n.end, n) for n in notes])

    def active(self, t):
        """[(press, release, note)] sounding (key down) at t."""
        lo = bisect.bisect_left(self._starts, t - self._max)
        hi = bisect.bisect_right(self._starts, t)
        return [it for it in self.items[lo:hi] if it[1] > t]

    def starting(self, t0, t1):
        """[(press, release, note)] with t0 < press <= t1."""
        lo = bisect.bisect_right(self._starts, t0)
        hi = bisect.bisect_right(self._starts, t1)
        return self.items[lo:hi]


END_PAD_T = 0.5             # s, playback stops this long after the end (Transport.end_time)


class Transport:
    """
    Song clock with play/pause, seek and speed, sending to the synth what
    the hands play (self.perf, a Performance) and the pedals in the file.
    """

    def _init_transport(self, midi, speed=1.0):
        self.midi = midi
        self.speed = speed
        self.song = None
        self.perf = None
        self.t = 0.0
        self.paused = True
        self.sounding = {}             # id(note) -> (release, note) currently sent to the synth

    def _performance(self):
        if self.perf is None and self.song is not None:
            self.perf = Performance.from_notes(self.song.notes)
        return self.perf

    def keys_down(self):
        """{pitch: hand} for the keys the hands are holding down right now."""
        perf = self._performance()
        return {n.pitch: n.hand for _, _, n in perf.active(self.t)} if perf else {}

    def sustain_down(self):
        return bool(self.song) and self.song.sustain_at(self.t)

    def _send_pedals(self):
        if self.song:
            for c, v in self.song.control_state(self.t).items():
                self.midi.control_change(c, v)

    def seek(self, t):
        if not self.song:
            return
        self.t = max(-LEAD_IN, min(t, self.song.duration))
        self.midi.all_off()
        self._send_pedals()
        # Treat notes already in progress as "already played" so they don't retrigger.
        perf = self._performance()
        self.sounding = {id(n): (r, n) for _, r, n in perf.active(self.t)}

    def toggle_pause(self):
        if not self.song:
            return
        if self.paused and self.t >= self.end_time() - END_PAD_T:
            self.seek(-LEAD_IN)
        self.paused = not self.paused
        if self.paused:
            self.midi.pedals_up()
            self.midi.all_off()
        else:
            self._send_pedals()

    def change_speed(self, delta):
        self.speed = max(SPEED_MIN, min(SPEED_MAX, round(self.speed + delta, 2)))

    def end_time(self):
        """When playback stops (song time): a moment after the last note."""
        return self.song.duration + END_PAD_T

    def update(self, dt):
        if not self.song or self.paused:
            return
        t0, t1 = self.t, self.t + dt * self.speed
        self.t = t1
        if t1 >= self.end_time():
            self.t = self.end_time() - END_PAD_T
            self.paused = True
            self.midi.pedals_up()
            self.midi.all_off()
            self.sounding = {}
            return
        perf = self._performance()
        # everything that happens in (t0, t1], in time order: releases,
        # pedal changes, then new notes
        events = [(r, 0, n) for r, n in self.sounding.values() if r <= t1]
        for p, r, n in perf.starting(t0, t1):
            events.append((p, 2, (r, n)))
            if r <= t1:
                events.append((r, 0, n))
        events += [(tc, 1, (c, v)) for tc, c, v in self.song.controls_between(t0, t1)]
        events.sort(key=lambda e: (e[0], e[1]))
        for _, kind, x in events:
            if kind == 0:
                if id(x) in self.sounding or not any(m.pitch == x.pitch for _, m in self.sounding.values()):
                    self.sounding.pop(id(x), None)
                    self.midi.note_off(x)
            elif kind == 1:
                self.midi.control_change(*x)
            else:
                r, n = x
                # a key struck again while still down: the old note ends here
                for k, (_, m) in list(self.sounding.items()):
                    if m.pitch == n.pitch:
                        del self.sounding[k]
                        self.midi.note_off(m)
                if r > t1:
                    self.sounding[id(n)] = (r, n)
                self.midi.note_on(n)


# --------------------------------------------------------------------------- #
# File dialogs (native, via tkinter)
# --------------------------------------------------------------------------- #
_MIDI_TYPES = [("MIDI files, scores or PIG files", "*.mid *.midi *.mxl *.musicxml *.xml *.txt"),
               ("MIDI files", "*.mid *.midi"), ("MusicXML scores", "*.mxl *.musicxml *.xml"),
               ("PIG fingering files", "*.txt"), ("All files", "*.*")]
_SAVE_MIDI = [("MIDI file", "*.mid"), ("PIG fingering file", "*.txt")]
_SAVE_PIG = [("PIG fingering file", "*.txt")]


def _tk_root():
    import tkinter as tk
    root = tk.Tk()
    root.withdraw()
    try:
        root.attributes("-topmost", True)   # open in front of the pygame window
    except Exception:
        pass
    return root


def pick_file(title="Open MIDI file", initialdir=None, filetypes=None):
    """Native open dialog (MIDI files, or `filetypes`); returns '' if cancelled or unavailable."""
    try:
        from tkinter import filedialog
        root = _tk_root()
        path = filedialog.askopenfilename(parent=root, title=title, filetypes=filetypes or _MIDI_TYPES,
                                          initialdir=initialdir or None)
        root.destroy()
        return path or ""
    except Exception as exc:
        print(f"File dialog unavailable ({exc})")
        return ""
    finally:
        _after_dialog()


def save_file_dialog(title="Export MIDI file", initialdir=None, initialfile=None, pig_only=False):
    """Native save dialog (MIDI or PIG; PIG only for PIG sources); '' if cancelled or unavailable."""
    try:
        from tkinter import filedialog
        root = _tk_root()
        path = filedialog.asksaveasfilename(parent=root, title=title,
                                            filetypes=_SAVE_PIG if pig_only else _SAVE_MIDI,
                                            defaultextension=".txt" if pig_only else ".mid",
                                            initialdir=initialdir or None,
                                            initialfile=initialfile or None)
        root.destroy()
        return path or ""
    except Exception as exc:
        print(f"File dialog unavailable ({exc})")
        return ""
    finally:
        _after_dialog()


def save_video_dialog(initialdir=None, initialfile=None):
    """Native save dialog for an .mp4 video; '' if cancelled or unavailable."""
    try:
        from tkinter import filedialog
        root = _tk_root()
        path = filedialog.asksaveasfilename(parent=root, title="Export video",
                                            filetypes=[("MP4 video", "*.mp4")], defaultextension=".mp4",
                                            initialdir=initialdir or None, initialfile=initialfile or None)
        root.destroy()
        if path and not path.lower().endswith(".mp4"):
            path += ".mp4"
        return path or ""
    except Exception as exc:
        print(f"File dialog unavailable ({exc})")
        return ""
    finally:
        _after_dialog()


def _after_dialog():
    # Clicks and key presses made in the dialog must not reach the app.
    try:
        pygame.event.clear()
    except Exception:
        pass


def default_export_name(path):
    base, ext = os.path.splitext(os.path.basename(path or "song"))
    return f"{base} (fingered){'.txt' if ext.lower() == '.txt' else '.mid'}"


# --------------------------------------------------------------------------- #
# Small widgets
# --------------------------------------------------------------------------- #
def fit_text(font, text, width):
    """`text`, shortened with an ellipsis if it's wider than `width` in `font` (any font the user chooses)."""
    if width <= 0 or font.size(text)[0] <= width:
        return text
    while text and font.size(text + "…")[0] > width:
        text = text[:-1]
    return text.rstrip() + "…"


class Button:
    def __init__(self, label, action, font="normal", sub=None, key_hint=None):
        self.label, self.action, self.font, self.sub, self.key_hint = label, action, font, sub, key_hint
        self.rect = pygame.Rect(0, 0, 0, 0)
        self.enabled = True
        self.active = False            # drawn highlighted (a toggle that's on)

    def hit(self, pos):
        return self.enabled and self.rect.collidepoint(pos)

    def draw(self, surf, fonts, mouse):
        hover = self.hit(mouse)
        base = BUTTON_HOVER if hover else BUTTON
        if self.active:
            base = mix(base, ACCENT, 0.35)
        if not self.enabled:
            base = mix(BUTTON, BG, 0.5)
        pygame.draw.rect(surf, base, self.rect, border_radius=8)
        pygame.draw.rect(surf, mix(base, (255, 255, 255), 0.18), self.rect, 1, border_radius=8)
        color = TEXT if self.enabled else TEXT_DIM
        room = self.rect.w - 16 - (2 * fonts["small"].size(self.key_hint)[0] + 16 if self.key_hint else 0)
        img = fonts[self.font].render(fit_text(fonts[self.font], self.label, room), True, color)
        if self.sub:
            sub = fonts["small"].render(fit_text(fonts["small"], self.sub, self.rect.w - 24), True, TEXT_DIM)
            gap = 6
            total = img.get_height() + gap + sub.get_height()
            y = self.rect.centery - total // 2
            surf.blit(img, img.get_rect(midtop=(self.rect.centerx, y)))
            surf.blit(sub, sub.get_rect(midtop=(self.rect.centerx, y + img.get_height() + gap)))
        else:
            surf.blit(img, img.get_rect(center=self.rect.center))
        if self.key_hint:
            k = fonts["small"].render(self.key_hint, True, TEXT_DIM)
            surf.blit(k, k.get_rect(topright=(self.rect.right - 10, self.rect.top + 8)))


def blit_shadowed(surf, img_font, text, color, pos, shadow=(0, 0, 0)):
    """Draw text with a dark drop shadow (readable over any background); returns its width."""
    for d in ((2, 2), (1, 1)):
        surf.blit(img_font.render(text, True, shadow), (pos[0] + d[0], pos[1] + d[1]))
    img = img_font.render(text, True, color)
    surf.blit(img, pos)
    return img.get_width()


def center_text(surf, fonts, rect, text, font="big"):
    img = fonts[font].render(text, True, TEXT)
    box = img.get_rect(center=rect.center).inflate(40, 20)
    panel = pygame.Surface(box.size, pygame.SRCALPHA)
    panel.fill((0, 0, 0, 150))
    surf.blit(panel, box)
    surf.blit(img, img.get_rect(center=box.center))


class Dialog:
    """A small modal box with a message and buttons; `choice` is set when one is clicked."""

    def __init__(self, title, message, options):
        self.title, self.message = title, message
        self.buttons = [Button(label, value) for label, value in options]
        self.choice = None

    def handle_event(self, event):
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            for b in self.buttons:
                if b.hit(event.pos):
                    self.choice = b.action
        elif event.type == pygame.KEYDOWN and event.key == pygame.K_ESCAPE:
            self.choice = "cancel"

    def draw(self, surf, fonts):
        w, h = surf.get_size()
        shade = pygame.Surface((w, h), pygame.SRCALPHA)
        shade.fill((0, 0, 0, 140))
        surf.blit(shade, (0, 0))
        bw_box = min(560, w - 40)
        lines = wrap_text(fonts["normal"], self.message, bw_box - 48)
        line_h = fonts["normal"].get_linesize()
        box = pygame.Rect(0, 0, bw_box, 190 + max(0, len(lines) - 1) * line_h)
        box.center = (w // 2, h // 2)
        pygame.draw.rect(surf, PANEL, box, border_radius=12)
        pygame.draw.rect(surf, PANEL_EDGE, box, 1, border_radius=12)
        surf.blit(fonts["button"].render(self.title, True, TEXT), (box.x + 24, box.y + 20))
        for i, line in enumerate(lines):
            surf.blit(fonts["normal"].render(line, True, TEXT_DIM), (box.x + 24, box.y + 62 + i * line_h))
        bw, gap = 140, 12
        x = box.right - 24 - len(self.buttons) * bw - (len(self.buttons) - 1) * gap
        mouse = pygame.mouse.get_pos()
        for b in self.buttons:
            b.rect = pygame.Rect(x, box.bottom - 24 - 42, bw, 42)
            b.draw(surf, fonts, mouse)
            x += bw + gap


def draw_pianist_badge(surf, fonts, area, pianist, pedals=None, badge=True):
    """
    The active pianist, small, in the bottom-right corner of `area` (unless
    not `badge`) - and the pedals in the bottom-left (draw_pedals), given
    `pedals` ({controller: value} in force, MidiSong.control_state). Returns
    where the pedals went.
    """
    pad = 8
    if badge:
        img = fonts["small"].render(pianist.name, True, TEXT_DIM)
        w = img.get_width() + 30
        box = pygame.Rect(area.right - w - pad, area.bottom - img.get_height() - 10 - pad, w,
                          img.get_height() + 8)
        panel = pygame.Surface(box.size, pygame.SRCALPHA)
        panel.fill((0, 0, 0, 90))
        surf.blit(panel, box)
        pygame.draw.circle(surf, tuple(pianist.badge_color), (box.x + 12, box.centery), 6)
        pygame.draw.circle(surf, (150, 150, 160), (box.x + 12, box.centery), 6, 1)
        surf.blit(img, (box.x + 24, box.y + 4))
    if pedals is not None:
        # above the version in the window's corner (App.draw_version)
        bottom = min(area.bottom - pad, surf.get_height() - fonts["small"].get_height() - 10)
        scale = min(1.5, max(0.9, surf.get_height() / 800))
        scale = min(scale, (bottom - area.top - 4) / PEDAL_SIZE[1])      # (a short hand area: smaller, off the keys)
        if scale < 0.35:
            return None
        return draw_pedals(surf, (area.x + pad + 4, bottom), pedals, scale=scale)
    return None


# The pedals, as in a grand piano's pedal box seen from the front: soft (left),
# sostenuto (middle), sustain (right). A pedal that is down is lit red.
PEDAL_ORDER = (SOFT, SOSTENUTO, SUSTAIN)
PEDAL_SIZE = (120, 67)                    # unscaled drawing size...
PEDAL_TOP = 19                            # ...from the box's top down (y in the drawing below)
_BRASS, _BRASS_EDGE = (214, 192, 130), (150, 126, 74)
_PEDAL_ON, _PEDAL_ON_EDGE = (222, 88, 74), (140, 46, 38)
_BOX, _BOX_LIGHT, _BOX_EDGE = (62, 63, 70), (82, 83, 92), (104, 105, 116)   # (lighter than the dark background)
PEDAL_SUPERSAMPLE = 3                     # drawn this much bigger and scaled down: smooth edges
_pedal_cache = {}


def _bezier(p0, p1, p2, u):
    a, b, c = (1 - u) ** 2, 2 * (1 - u) * u, u * u
    return a * p0[0] + b * p1[0] + c * p2[0], a * p0[1] + b * p1[1] + c * p2[1]


def _pedal_image(down, scale):
    """The pedal box and its three pedals (`down`: which are pressed), drawn once per state and size."""
    key = (down, round(scale, 2))
    img = _pedal_cache.get(key)
    if img is not None:
        return img
    k = scale * PEDAL_SUPERSAMPLE
    big = pygame.Surface((int(PEDAL_SIZE[0] * k) + 4, int(PEDAL_SIZE[1] * k) + 4), pygame.SRCALPHA)

    def P(x, y):
        return round(x * k), round((y - PEDAL_TOP) * k)

    def rect(x, y, w, h, col, r=0.0):
        pygame.draw.rect(big, col, pygame.Rect(P(x, y), (round(w * k), round(h * k))), border_radius=round(r * k))

    def disc(x, y, r, col):
        pygame.draw.circle(big, col, P(x, y), max(1, round(r * k)))

    # the box, with a lighter front and a rounded lip
    rect(5, 19, 110, 14, _BOX_EDGE, 5)
    rect(6, 20, 108, 12, _BOX, 4)
    rect(11, 30, 98, 15, _BOX_EDGE, 3)
    rect(12, 30, 96, 14, _BOX_LIGHT, 2)
    # the brass rail
    rect(22, 43, 76, 3, _BRASS)
    # each pedal: a mount, then a stem curving out to a teardrop foot (the outer ones
    # turn outward), drawn as a chain of discs - its edge first, then its face
    paths = {SOFT: ((39, 44), (39, 58), (31, 70)), SOSTENUTO: ((60, 44), (60, 57), (60, 71)),
             SUSTAIN: ((81, 44), (81, 58), (89, 70))}
    for c, (p0, p1, p2) in paths.items():
        on = c in down
        fill, edge = (_PEDAL_ON, _PEDAL_ON_EDGE) if on else (_BRASS, _BRASS_EDGE)
        dy = 2.0 if on else 0.0                          # (a pressed pedal dips)
        mx = p0[0]
        rect(mx - 7.8, 37.2, 15.6, 8.6, _BRASS_EDGE, 1)
        rect(mx - 7, 38, 14, 7, _BRASS, 1)
        n = 40
        pts = [_bezier(p0, (p1[0], p1[1] + dy), (p2[0], p2[1] + dy), i / (n - 1)) for i in range(n)]
        radii = [2.6 + 6.0 * (i / (n - 1)) ** 2.2 for i in range(n)]
        for (x, y), r in zip(pts, radii):
            disc(x, y, r + 1.0, edge)
        for (x, y), r in zip(pts, radii):
            disc(x, y, r, fill)
        hx, hy = pts[-6]
        hr = radii[-6]
        disc(hx - hr * 0.35, hy - hr * 0.3, hr * 0.3, tuple(min(255, v + 30) for v in fill))   # a gleam on the foot
    size = (big.get_width() // PEDAL_SUPERSAMPLE, big.get_height() // PEDAL_SUPERSAMPLE)
    img = pygame.transform.smoothscale(big, size)
    if len(_pedal_cache) > 32:
        _pedal_cache.clear()
    _pedal_cache[key] = img
    return img


def draw_pedals(surf, bottomleft, state, scale=1.0):
    """The pedals clipart with its bottom-left corner at `bottomleft`; `state`: {controller: value} (64+ is down)."""
    down = frozenset(c for c in PEDAL_ORDER if state.get(c, 0) >= 64)
    img = _pedal_image(down, scale)
    r = img.get_rect(bottomleft=bottomleft)
    surf.blit(img, r)
    return r


class VolumeSlider:
    """
    A small volume control for a top bar: a speaker, a short track and a knob.
    Click or drag along it, or scroll over it. on_change(volume 0..1).
    """
    TRACK_W = 80

    def __init__(self, value, on_change):
        self.value, self.on_change = value, on_change
        self.rect = pygame.Rect(0, 0, 0, 0)
        self.dragging = False

    def width(self):
        return 20 + self.TRACK_W + 44

    def _track(self):
        return pygame.Rect(self.rect.x + 20, self.rect.centery - 2, self.TRACK_W, 4)

    def _set(self, v):
        v = min(1.0, max(0.0, v))
        if abs(v - self.value) > 1e-9:
            self.value = v
            self.on_change(v)

    def handle_event(self, event):
        """True if the event was the slider's."""
        if self.rect.w <= 0:
            return False
        tr = self._track()
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and self.rect.collidepoint(event.pos):
            self.dragging = True
            self._set((event.pos[0] - tr.x) / tr.w)
            return True
        if event.type == pygame.MOUSEMOTION and self.dragging:
            self._set((event.pos[0] - tr.x) / tr.w)
            return True
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1 and self.dragging:
            self.dragging = False
            return True
        if event.type == pygame.MOUSEWHEEL and self.rect.collidepoint(pygame.mouse.get_pos()):
            self._set(round((self.value + 0.05 * event.y) * 20) / 20)
            return True
        return False

    def draw(self, surf, fonts, muted=False):
        r = self.rect
        cx, cy = r.x + 8, r.centery
        col = TEXT_DIM if muted or self.value <= 0 else TEXT
        # a speaker: box and cone, and a wave or two by the volume
        pygame.draw.rect(surf, col, (cx - 6, cy - 3, 4, 6))
        pygame.draw.polygon(surf, col, [(cx - 2, cy - 3), (cx + 3, cy - 7), (cx + 3, cy + 7), (cx - 2, cy + 3)])
        if muted or self.value <= 0:
            pygame.draw.line(surf, ACCENT, (cx + 6, cy - 4), (cx + 11, cy + 4), 2)
            pygame.draw.line(surf, ACCENT, (cx + 6, cy + 4), (cx + 11, cy - 4), 2)
        else:
            for k in range(1 + (self.value > 0.5)):
                rr = 5 + 4 * k
                pygame.draw.arc(surf, col, (cx + 2 - rr, cy - rr, 2 * rr, 2 * rr), -0.9, 0.9, 1)
        tr = self._track()
        pygame.draw.rect(surf, (60, 60, 72), tr, border_radius=2)
        fill = tr.copy()
        fill.w = int(tr.w * self.value)
        pygame.draw.rect(surf, mix(ACCENT, (60, 60, 72), 0.3 if muted else 0.0), fill, border_radius=2)
        pygame.draw.circle(surf, TEXT, (tr.x + fill.w, tr.centery), 6)
        txt = fonts["small"].render(f"{int(round(self.value * 100))}%", True, TEXT_DIM)
        surf.blit(txt, txt.get_rect(midleft=(tr.right + 10, cy)))


def draw_arrow_keys(surf, rect, color, accent=None):
    """An arrow-keys icon (four keycaps in an inverted T, each with its arrow) centred in `rect`."""
    k = max(6, min((rect.w - 10) // 3, (rect.h - 9) // 2))         # a keycap's side
    gap = 1
    x0 = rect.centerx - (3 * k + 2 * gap) // 2
    y0 = rect.centery - (2 * k + gap) // 2
    caps = {"up": (x0 + k + gap, y0), "left": (x0, y0 + k + gap), "down": (x0 + k + gap, y0 + k + gap),
            "right": (x0 + 2 * (k + gap), y0 + k + gap)}
    a = max(2, k // 3)                                               # an arrowhead's half-size
    for name, (x, y) in caps.items():
        cap = pygame.Rect(x, y, k, k)
        pygame.draw.rect(surf, accent or color, cap, 1, border_radius=2)
        cx, cy = cap.center
        tri = {"up": [(cx, cy - a), (cx - a, cy + a // 2 + 1), (cx + a, cy + a // 2 + 1)],
               "down": [(cx, cy + a), (cx - a, cy - a // 2 - 1), (cx + a, cy - a // 2 - 1)],
               "left": [(cx - a, cy), (cx + a // 2 + 1, cy - a), (cx + a // 2 + 1, cy + a)],
               "right": [(cx + a, cy), (cx - a // 2 - 1, cy - a), (cx - a // 2 - 1, cy + a)]}[name]
        pygame.draw.polygon(surf, color, tri)


def draw_tooltip(surf, fonts, text, anchor):
    """A small box with `text` just below the rect `anchor` (kept inside the window)."""
    img = fonts["small"].render(text, True, TEXT)
    box = pygame.Rect(0, 0, img.get_width() + 16, img.get_height() + 8)
    box.midtop = (anchor.centerx, anchor.bottom + 6)
    box.clamp_ip(surf.get_rect())
    panel = pygame.Surface(box.size, pygame.SRCALPHA)
    panel.fill((22, 22, 28, 235))
    surf.blit(panel, box)
    pygame.draw.rect(surf, PANEL_EDGE, box, 1, border_radius=4)
    surf.blit(img, (box.x + 8, box.y + 4))
    return box


class Slider:
    """A horizontal slider with a label and a value readout. on_change(value) as it moves."""

    def __init__(self, label, lo, hi, value, on_change, fmt=None, color=None, lo_label=None,
                 hi_label=None, step=None):
        self.label, self.lo, self.hi, self.value = label, lo, hi, value
        self.on_change, self.fmt, self.color = on_change, fmt or (lambda v: f"{v:.2f}"), color
        self.lo_label, self.hi_label, self.step = lo_label, hi_label, step
        self.rect = pygame.Rect(0, 0, 0, 0)       # whole widget
        self.track = pygame.Rect(0, 0, 0, 0)
        self.dragging = False
        self.enabled = True

    def layout(self, rect):
        self.rect = pygame.Rect(rect)
        top = 22
        self.track = pygame.Rect(self.rect.x + 8, self.rect.y + top + 8, self.rect.w - 16, 6)

    def _frac(self):
        return 0.0 if self.hi == self.lo else (self.value - self.lo) / (self.hi - self.lo)

    def _set_from_x(self, x):
        f = min(1.0, max(0.0, (x - self.track.x) / max(1, self.track.w)))
        v = self.lo + f * (self.hi - self.lo)
        if self.step:
            v = round(v / self.step) * self.step
        v = min(self.hi, max(self.lo, v))
        if v != self.value:
            self.value = v
            self.on_change(v)

    def handle_event(self, event):
        """True if the event was the slider's."""
        if not self.enabled or self.track.w <= 0:
            return False                  # not laid out (drawn) yet
        hit = self.track.inflate(16, 22)
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1 and hit.collidepoint(event.pos):
            self.dragging = True
            self._set_from_x(event.pos[0])
            return True
        if event.type == pygame.MOUSEMOTION and self.dragging:
            self._set_from_x(event.pos[0])
            return True
        if event.type == pygame.MOUSEBUTTONUP and event.button == 1 and self.dragging:
            self.dragging = False
            return True
        if event.type == pygame.MOUSEWHEEL and self.rect.collidepoint(pygame.mouse.get_pos()):
            step = self.step or (self.hi - self.lo) / 100.0
            v = min(self.hi, max(self.lo, self.value + step * event.y))
            if v != self.value:
                self.value = v
                self.on_change(v)
            return True
        return False

    def draw(self, surf, fonts):
        f = fonts
        col = TEXT if self.enabled else TEXT_DIM
        surf.blit(f["small"].render(self.label, True, col), (self.rect.x + 8, self.rect.y))
        val = f["small"].render(self.fmt(self.value), True, ACCENT if self.enabled else TEXT_DIM)
        surf.blit(val, val.get_rect(topright=(self.rect.right - 8, self.rect.y)))
        tr = self.track
        pygame.draw.rect(surf, (58, 58, 72), tr, border_radius=3)
        fill = pygame.Rect(tr.x, tr.y, int(tr.w * self._frac()), tr.h)
        pygame.draw.rect(surf, self.color or mix(ACCENT, BG, 0.3), fill, border_radius=3)
        kx = tr.x + int(tr.w * self._frac())
        pygame.draw.circle(surf, (235, 235, 240) if self.enabled else TEXT_DIM, (kx, tr.centery), 8)
        pygame.draw.circle(surf, (30, 30, 36), (kx, tr.centery), 8, 1)
        if self.lo_label or self.hi_label:
            if self.lo_label:
                surf.blit(f["label"].render(self.lo_label, True, TEXT_DIM), (tr.x, tr.bottom + 8))
            if self.hi_label:
                img = f["label"].render(self.hi_label, True, TEXT_DIM)
                surf.blit(img, img.get_rect(topright=(tr.right, tr.bottom + 8)))


class TextInput:
    """A one-line text box. on_submit(text) on Enter; typing needs the box to have focus."""

    def __init__(self, text="", placeholder="", max_len=40, on_change=None, on_submit=None):
        self.text, self.placeholder, self.max_len = text, placeholder, max_len
        self.on_change, self.on_submit = on_change, on_submit
        self.rect = pygame.Rect(0, 0, 0, 0)
        self.focus = False

    def set_focus(self, on):
        if on == self.focus:
            return
        self.focus = on
        try:
            (pygame.key.start_text_input if on else pygame.key.stop_text_input)()
        except Exception:
            pass

    def handle_event(self, event):
        if event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            self.set_focus(self.rect.collidepoint(event.pos))
            return self.focus
        if not self.focus:
            return False
        if event.type == pygame.TEXTINPUT:
            add = "".join(ch for ch in event.text if ch.isprintable())
            if add and len(self.text) < self.max_len:
                self.text = (self.text + add)[:self.max_len]
                if self.on_change:
                    self.on_change(self.text)
            return True
        if event.type == pygame.KEYDOWN:
            mod = getattr(event, "mod", 0)
            if event.key == pygame.K_BACKSPACE:
                if mod & (pygame.KMOD_CTRL | pygame.KMOD_META):
                    self.text = self.text.rstrip()
                    self.text = self.text[:self.text.rfind(" ") + 1] if " " in self.text else ""
                else:
                    self.text = self.text[:-1]
                if self.on_change:
                    self.on_change(self.text)
            elif event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                if self.on_submit:
                    self.on_submit(self.text)
            elif event.key == pygame.K_ESCAPE:
                self.set_focus(False)
                return True
            return True        # typing never reaches the app's shortcuts
        return False

    def draw(self, surf, fonts, font="normal"):
        r = self.rect
        pygame.draw.rect(surf, (30, 30, 38), r, border_radius=6)
        pygame.draw.rect(surf, ACCENT if self.focus else PANEL_EDGE, r, 1, border_radius=6)
        f = fonts[font]
        if self.text:
            img = f.render(self.text, True, TEXT)
        else:
            img = f.render(self.placeholder, True, TEXT_DIM)
        clip = surf.get_clip()
        surf.set_clip(r.inflate(-12, 0))
        x = r.x + 10
        if self.text and img.get_width() > r.w - 24:
            x = r.right - 14 - img.get_width()
        surf.blit(img, (x, r.centery - img.get_height() // 2))
        surf.set_clip(clip)
        if self.focus and (pygame.time.get_ticks() // 530) % 2 == 0:
            cx = min(r.right - 10, x + (img.get_width() if self.text else 0) + 2)
            pygame.draw.line(surf, TEXT, (cx, r.y + 7), (cx, r.bottom - 8), 2)


def wrap_text(font, text, width):
    """`text` broken into lines no wider than `width` pixels in `font`."""
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}" if cur else word
        if cur and font.size(trial)[0] > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    return lines + ([cur] if cur else [])


def shade_screen(surf):
    """A copy of what's on `surf`, darkened (behind a notice)."""
    out = surf.copy()
    shade = pygame.Surface(out.get_size(), pygame.SRCALPHA)
    shade.fill((0, 0, 0, 150))
    out.blit(shade, (0, 0))
    return out


def show_loading(surf, fonts, text, frac=None, backdrop=None):
    """
    Draw a 'Loading...' notice right away (before a slow load), over whatever
    is on screen shaded (or over `backdrop`, shaded already: shade_screen),
    with a progress bar when `frac` (0..1) is given.
    """
    try:
        w, h = surf.get_size()
        if backdrop is not None:
            surf.blit(backdrop, (0, 0))
        else:
            surf.blit(shade_screen(surf), (0, 0))
        img = fonts["big"].render(text, True, TEXT)
        box = img.get_rect(center=(w // 2, h // 2)).inflate(48, 28 if frac is None else 52)
        box.width = max(box.width, 320)
        box.centerx = w // 2
        pygame.draw.rect(surf, PANEL, box, border_radius=12)
        pygame.draw.rect(surf, PANEL_EDGE, box, 1, border_radius=12)
        if frac is None:
            surf.blit(img, img.get_rect(center=box.center))
        else:
            surf.blit(img, img.get_rect(midtop=(box.centerx, box.y + 12)))
            bar = pygame.Rect(box.x + 24, box.bottom - 26, box.w - 48, 10)
            pygame.draw.rect(surf, BAR_BG, bar, border_radius=5)
            fill = bar.copy()
            fill.w = int(bar.w * min(1.0, max(0.0, frac)))
            if fill.w > 0:
                pygame.draw.rect(surf, BAR_FILL, fill, border_radius=5)
        pygame.display.flip()
        pygame.event.pump()
    except Exception:
        pass


BUSY_FRAME_T = 0.05      # s, how often the progress bar is redrawn while a job runs


def run_busy(surf, fonts, text, job):
    """
    job() run in a worker thread while the window shows `text` and a progress
    bar (progress.py), staying responsive; returns job's result, or raises
    its exception here. Closing the window or resizing it meanwhile is
    passed on once the job is done; other input is dropped.
    """
    result = {}

    def work():
        try:
            result["value"] = job()
        except BaseException as exc:          # handed to the caller below
            result["error"] = exc

    backdrop = shade_screen(surf)
    kept = []
    progress.begin()
    worker = threading.Thread(target=work, daemon=True)
    worker.start()
    try:
        while worker.is_alive():
            surf = pygame.display.get_surface() or surf
            show_loading(surf, fonts, text, progress.value(), backdrop)
            try:
                kept += [e for e in pygame.event.get() if e.type in (pygame.QUIT, pygame.VIDEORESIZE)]
            except pygame.error:
                pass
            worker.join(BUSY_FRAME_T)
    finally:
        progress.end()
        for e in kept:
            pygame.event.post(e)
    if "error" in result:
        raise result["error"]
    return result.get("value")
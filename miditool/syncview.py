"""
syncview.py - A recording synced to the document, in the roll (the top bar's "Sync…"; recording.py, aligner.py).

The bar at the top of the editor says which recording it is, how sure the sync is ("Audio synced with 93%
confidence!" and the reference's verdict), and holds its controls; the waveform strip between the ruler and the
notes shows the recording laid onto the document's timeline - through the alignment while it's reviewed, by
the document's own seconds once applied - with the sync's confidence behind it (red where it's unsure, through
amber, to green: the Sheet Music Animator's heat map). Click or drag the strip to move the cursor.

    Review    the way to apply it (rewrite the tempo map / move the notes), ◀ ▶ to the unsure stretches, Apply
              (one undo step: undo takes it back to the review), Close (nothing changed)
    Applied   ◀ ▶, the heat map, the recording or the synth for playback, Player (the player on the synced MIDI
              with the recording lined up), Remove (the timing stays as it is)

Dragging a note's start, it snaps to an attack of the recording within SNAP_PX (Alt: no snapping), as the
reference's roll does; else to the grid.
"""
from __future__ import annotations

import numpy as np
import pygame

from . import recording as rc
from . import theme as th
from .render import fmt_time
from .theme import TEXT, TEXT_DIM, fit_text, px
from .widgets import Button

BAR_H = 40
WAVE_H = 56
SNAP_PX = 8                      # a dragged note's start snaps to an attack of the recording this close (pixels)
WAVE_BG = (26, 26, 34)
WAVE_COLOR = (205, 214, 232)     # over the heat map...
WAVE_PLAIN = (96, 150, 210)      # ...and without it (audio_sync's colour)
WAVE_OUT = (52, 52, 64)          # the strip where the recording isn't (before it, after its end)
HEAT_ALPHA = 0.55
SNAP_MARK = (255, 255, 255)


def heat_rgb(c):
    """Colours (n x 3, 0..255) for confidences c (0..1): red (unsure) through amber to green - the reference's
    heat_color: hue (c - 0.45) / 0.5 of the way to 118 degrees, saturation 210, value 240."""
    h = np.clip((np.asarray(c, float) - 0.45) / 0.5, 0.0, 1.0) * 118.0 / 60.0   # 0..1.97 (sextants)
    v, s = 240.0, 210.0 / 255.0
    lo = v * (1.0 - s)
    up = h < 1.0
    r = np.where(up, v, v * (1.0 - s * (h - 1.0)))
    g = np.where(up, v * (1.0 - s * (1.0 - h)), v)
    b = np.full_like(h, lo)
    return np.stack([r, g, b], axis=-1)


def level_color(level):
    return {"good": th.GOOD, "some": th.WARN, "many": th.BAD}[level]


class SyncMixin:
    def _init_sync(self):
        self.sync = None                 # recording.SyncSession (in review, or applied), or None
        self.sync_bar = None
        self.wave = None                 # the waveform strip
        self.wave_gutter = None
        self._sync_buttons = []
        self._sync_text_right = 0
        self._wave_cache = None          # (key, surface)
        self._sync_focus = None          # the unsure stretch ◀ ▶ went to
        self._snap_mark = None           # (seconds into the recording) the attack a dragged note snapped to

    # ----- the session ----------------------------------------------------------------
    def open_sync(self, session):
        """Show `session` (just worked out, or a project's) - replacing any other recording."""
        old = self.sync
        if old is not None and old is not session:
            self.app.player.stop()
            if old.audio is not None:
                old.audio.stop()
        self.sync = session
        self._sync_focus = None
        self._wave_cache = None
        self.layout(self.area)

    def close_sync(self):
        """No recording shown any more (another document, the review closed)."""
        if self.sync is not None:
            if self.app.player.sync is self.sync:
                self.app.player.stop()
            if self.sync.audio is not None:
                self.sync.audio.stop()
            self.sync = None
            self._wave_cache = None
            self.layout(self.area)

    def sync_applied(self):
        return self.sync.applied(self.doc) if self.sync is not None else None

    def _sync_follow(self):
        """After undo / redo: the recording the document's timing now follows is the one shown (an applied sync
        taken back stays in review; one removed and brought back is shown again)."""
        rec = self.doc.recording
        if rec is not None and rec[0] is not self.sync:
            self.open_sync(rec[0])
            self.app.recording_shown(rec[0])
        self._wave_cache = None

    def apply_sync(self):
        """The sync made the document's timing, the chosen way - one undo step."""
        s = self.sync
        if s is None or s.applied(self.doc):
            return
        self.app.player.stop()
        doc = self.doc
        doc.begin(f"Sync to {s.name}")
        try:
            moves = rc.apply(doc, s, s.way)
        except ValueError as exc:
            doc.cancel()
            self.say(f"Couldn't apply the sync: {exc}")
            return
        edit = doc.commit()
        if edit is not None and moves is not None:
            edit.retime = moves
            self._retimed(moves[0])
        self._sync_focus = None
        self._wave_cache = None
        how = ("the tempo map follows the recording - every note kept its bar and beat" if s.way == rc.TEMPO else
               "the notes, pedals and other events moved to where the recording plays them")
        self.say(f"Synced to {s.name}: {how} - Ctrl+Z takes it back")

    def remove_recording(self):
        """The recording let go of (the timing stays as it is) - undoable when it was applied."""
        s = self.sync
        if s is None:
            return
        if s.applied(self.doc):
            self.doc.begin(f"Remove {s.name}")
            self.doc.set_recording(None)
            self.doc.commit()
            self.close_sync()
            self.say(f"{s.name} removed - the notes keep their timing (Ctrl+Z brings it back)")
        else:
            self.close_sync()
            self.say("Sync closed - nothing was changed")

    # ----- the unsure stretches -----------------------------------------------------------
    def goto_unsure(self, d):
        s = self.sync
        st = s.stretches() if s is not None else []
        if not st:
            self.say("No unsure stretches: the sync is sure of itself everywhere")
            return
        if self._sync_focus is not None and 0 <= self._sync_focus < len(st):
            i = (self._sync_focus + d) % len(st)
        else:
            cur = s.rec_of(self.doc, self.vx.lo + self.vx.span * 0.4)
            starts = [float(s.actual[a]) for a, _ in st]
            i = next((j for j, t in enumerate(starts) if t > cur), 0) if d > 0 else \
                max((j for j, t in enumerate(starts) if t < cur), default=len(st) - 1)
        self._sync_focus = i
        a, b = st[i]
        tick = max(0, int(round(s.tick_of(self.doc, float(s.actual[a])))))
        self._set_cursor(tick)                         # (playing: on from there)
        self.reveal(tick, center=True)
        k = b - a + 1
        self.say(f"Unsure stretch {i + 1} of {len(st)}: {k} onset{'s' if k != 1 else ''} from "
                 f"{fmt_time(float(s.actual[a]))} in the recording (least sure {float(s.conf[a:b + 1].min()):.0%})")

    # ----- snapping to the recording's attacks ------------------------------------------------
    def _snap_to_recording(self, tick, free):
        """`tick` moved onto an attack of the recording within SNAP_PX, or None (no recording, Alt, none near)."""
        s = self.sync
        self._snap_mark = None
        if s is None or free or not len(s.attacks):
            return None
        reach = SNAP_PX * self.ticks_per_px()
        lo, mid, hi = s.rec_at(self.doc, [max(0.0, tick - reach), max(0.0, tick), tick + reach])
        a = s.snap(mid, max(mid - lo, hi - mid))
        if a is None:
            return None
        t = int(round(s.tick_of(self.doc, a)))
        if abs(t - tick) > reach:
            return None
        self._snap_mark = a
        return max(0, t)

    # ----- layout and drawing ------------------------------------------------------------
    def _layout_sync_bar(self):
        b = self.sync_bar
        s = self.sync
        f = self.fonts
        applied = s.applied(self.doc) is not None
        specs = []
        if applied:
            specs.append(("Remove", "remove", "Let go of the recording (the notes keep their timing; Ctrl+Z brings "
                                              "it back)", False))
            specs.append(("Player", "player", "Open the player on the synced MIDI, the recording lined up with it",
                          False))
        else:
            specs.append(("Close", "close", "Close the sync (nothing is changed)", False))
            specs.append(("Apply", "apply", "Make the document's timing the recording's, the way chosen (one undo "
                                            "step)", False))
        specs += [("▶", "next", "Next stretch the sync is unsure of", False),
                  ("◀", "prev", "Previous stretch the sync is unsure of", False)]
        if not applied:
            specs += [("Move notes", "way_move", "Apply moves the notes, pedals and other events to where the "
                                                 "recording plays them - the tempo map and bars stay", True),
                      ("Tempo map", "way_tempo", "Apply rewrites the tempo map to follow the recording - every note "
                                                 "keeps its bar and beat", True)]
        specs += [("Heat map", "heat", "Show how sure the sync is behind the waveform (green: sure, red: not)", True),
                  ("Recording", "sound", "Play the recording (in time with the notes and hands) - off: the synth",
                   True)]
        if s.missing:
            specs.insert(0 if not applied else 1, ("Locate…", "locate", "Find the recording's file", False))
        x = b.right - px(8)
        self._sync_buttons = []
        for label, action, tip, toggle in specs:
            btn = Button(label, action, tip=tip, toggle=toggle)
            w = btn.width(f) + (px(14) if action == "apply" else 0)
            btn.rect = pygame.Rect(x - w, b.y + px(6), w, b.h - px(12))
            x -= w + px(6)
            self._sync_buttons.append(btn)
        self._sync_text_right = x
        self._sync_layout_key = (applied, s.missing, b.size)

    def _draw_sync_bar(self, surf, mouse):
        b = self.sync_bar
        s = self.sync
        applied = s.applied(self.doc)
        if getattr(self, "_sync_layout_key", None) != (applied is not None, s.missing, b.size):
            self._layout_sync_bar()
        surf.fill((34, 34, 44), b)
        surf.fill((60, 60, 76), (b.x, b.bottom - 1, b.w, 1))
        for btn in self._sync_buttons:
            a = btn.action
            if a == "heat":
                btn.active = s.heat
            elif a == "sound":
                btn.active = s.use_recording and s.audio is not None
                btn.enabled = s.audio is not None
            elif a == "way_tempo":
                btn.active = s.way == rc.TEMPO
                btn.enabled = not self.doc.division & 0x8000
            elif a == "way_move":
                btn.active = s.way == rc.MOVE
            elif a == "apply":
                btn.active = True
            elif a in ("next", "prev"):
                btn.enabled = bool(s.stretches())
            elif a == "player":
                btn.enabled = s.audio is not None
            btn.draw(surf, self.fonts, mouse)
        x = b.x + px(10)
        right = self._sync_text_right - px(8)
        title = fit_text(self.fonts["bold"], f"Recording: {s.name}", int((right - x) * 0.4))
        img = self._label(title, "bold", TEXT)
        surf.blit(img, img.get_rect(midleft=(x, b.centery)))
        x += img.get_width() + px(12)
        color = level_color(rc.verdict_level(s.overall))
        img = self._label(f"{s.pct}% · {s.verdict}", "small", color)
        if x + img.get_width() >= right:
            img = self._label(f"{s.pct}%", "small", color)          # (no room: the confidence, at least)
        if x + img.get_width() < right:
            surf.blit(img, img.get_rect(midleft=(x, b.centery)))
            x += img.get_width() + px(12)
        k = len(s.stretches())
        unsure = f"{k} unsure stretch{'es' if k != 1 else ''}" if k else "no unsure stretches"
        if s.missing:
            stats = "the recording's file wasn't found - Locate… it"
        elif applied:
            stats = ("synced: tempo map" if applied[0] == rc.TEMPO else "synced: notes moved") + f" · {unsure}"
        else:
            stats = f"{len(s.actual):,} onsets · {unsure} · not applied yet"
        if s.audio is None and not s.missing:
            stats += " · loading the sound…"
        if x < right:
            img = self._label(fit_text(self.fonts["small"], stats, right - x), "small", TEXT_DIM)
            surf.blit(img, img.get_rect(midleft=(x, b.centery)))
        for btn in self._sync_buttons:
            if btn.rect.collidepoint(mouse) and btn.tip and self.press is None and self.menu is None:
                self.tip = (btn.tip, btn.rect)

    def _sync_bar_click(self, pos):
        s = self.sync
        for btn in self._sync_buttons:
            if not btn.hit(pos):
                continue
            a = btn.action
            if a == "close" or a == "remove":
                self.remove_recording()
            elif a == "apply":
                self.apply_sync()
            elif a == "next":
                self.goto_unsure(1)
            elif a == "prev":
                self.goto_unsure(-1)
            elif a == "heat":
                s.heat = not s.heat
                self._wave_cache = None
                self.say("Heat map: green where the sync is sure of itself, red where it isn't" if s.heat
                         else "Heat map hidden")
            elif a == "sound":
                s.use_recording = not s.use_recording
                if self.app.player.playing:
                    self.app.restart_playing()
                self.say("Playback: the recording, in time with the notes" if s.use_recording
                         else "Playback: the synth")
            elif a == "way_tempo":
                s.way = rc.TEMPO
                self.say("Apply will rewrite the tempo map: every note keeps its bar and beat")
            elif a == "way_move":
                s.way = rc.MOVE
                self.say("Apply will move the notes, pedals and other events; the tempo map stays")
            elif a == "player":
                self.app.play_with_recording()
            elif a == "locate":
                self.app.locate_recording()
            return

    def _wave_key(self, w, h):
        s = self.sync
        return (round(self.vx.lo, 3), round(self.vx.hi, 3), w, h, self.doc.serial, self.doc.timing_rev,
                s.applied(self.doc), s.heat, s.audio is not None, s.key)

    def _draw_wave(self, surf, mouse):
        r = self.wave
        s = self.sync
        g = self.wave_gutter
        surf.fill(th.LANE_HEAD_BG, g)
        lab = self._label("AUDIO", "tiny", TEXT_DIM)
        surf.blit(lab, lab.get_rect(center=g.center))
        surf.fill((60, 60, 72), (g.right - 1, g.y, 1, g.h))
        key = self._wave_key(r.w, r.h)
        if self._wave_cache is None or self._wave_cache[0] != key:
            self._wave_cache = (key, self._wave_surface(r.w, r.h))
        surf.blit(self._wave_cache[1], r.topleft)
        if s.audio is None:
            text = "Recording not found" if s.missing else "Loading the recording…"
            img = self._label(text, "small", TEXT_DIM)
            surf.blit(img, img.get_rect(midleft=(r.x + px(10), r.centery)))
        if self._snap_mark is not None and self.press is not None:
            x = int(self.x_of(s.tick_of(self.doc, self._snap_mark)))
            if r.x <= x < r.right:
                surf.fill(SNAP_MARK, (x, r.y, 1, r.h))
                surf.fill(SNAP_MARK, (x, self.roll.y, 1, self.roll.h))
        self._draw_cursor_line(surf, r)
        surf.fill((50, 50, 62), (self.area.x, r.bottom - 1, self.area.w, 1))
        if r.collidepoint(mouse) and self.press is None and self.menu is None:
            rec = s.rec_of(self.doc, self.t_of(mouse[0]))
            c = s.conf_at([rec])[0]
            text = f"{fmt_time(max(0.0, rec))} in the recording"
            if not np.isnan(c):
                text += f" · the sync {c:.0%} sure here"
            self.tip = (text + " - click or drag to move the cursor", pygame.Rect(mouse[0], r.y, 1, r.h))

    def _wave_surface(self, w, h):
        """The strip as an image: the heat map's colours behind the recording's waveform, a column per pixel."""
        s = self.sync
        surf = pygame.Surface((w, h))
        surf.fill(WAVE_BG)
        edges = self.vx.lo + np.arange(w + 1) * (self.vx.span / max(1, w))      # the tick at each column's edge
        rec = s.rec_at(self.doc, edges)
        mid = 0.5 * (rec[:-1] + rec[1:])
        length = s.audio.length if s.audio is not None else s.length
        inside = (rec[1:] > 0) & (rec[:-1] < length)
        if s.heat:
            c = s.conf_at(mid)
            ok = ~np.isnan(c) & inside
            if ok.any():
                bg = np.array(WAVE_BG, float)
                col = np.tile(bg, (w, 1))
                col[ok] = bg + (heat_rgb(c[ok]) - bg) * HEAT_ALPHA
                row = pygame.surfarray.make_surface(col.astype(np.uint8)[:, None, :])
                surf.blit(pygame.transform.scale(row, (w, h)), (0, 0))
        out = ~inside
        if out.any():                                  # before the recording starts, after it ends
            xs = np.nonzero(out)[0]
            breaks = np.nonzero(np.diff(xs) > 1)[0]
            for a, b in zip(np.r_[0, breaks + 1], np.r_[breaks, len(xs) - 1]):
                surf.fill(WAVE_OUT, (int(xs[a]), h // 2, int(xs[b] - xs[a] + 1), 1))
        if s.audio is not None and inside.any():
            from audio_sync import PEAK_T
            peaks = s.audio.peaks
            n = len(peaks)
            idx = np.clip((rec / PEAK_T).astype(np.int64), 0, n - 1)
            top = np.maximum.reduceat(peaks, idx[:-1])                      # (the last column: to the end...)
            top[-1] = peaks[idx[-2]:max(idx[-2] + 1, idx[-1])].max()        # (...so its own slices only)
            top = np.where(idx[1:] > idx[:-1], top, peaks[idx[:-1]])       # (a column narrower than a slice)
            half = np.maximum(1.0, top * (h / 2 - 3))
            xs = np.nonzero(inside)[0]
            cy = h / 2
            color = WAVE_COLOR if s.heat else WAVE_PLAIN
            # one polygon per stretch inside the recording: the loudest sample's envelope, mirrored
            breaks = np.nonzero(np.diff(xs) > 1)[0]
            for a, b in zip(np.r_[0, breaks + 1], np.r_[breaks, len(xs) - 1]):
                seg = xs[a:b + 1]
                if len(seg) == 1:
                    x = int(seg[0])
                    surf.fill(color, (x, int(cy - half[x]), 1, max(1, int(2 * half[x]))))
                    continue
                upper = list(zip(seg.tolist(), (cy - half[seg]).tolist()))
                lower = list(zip(seg[::-1].tolist(), (cy + half[seg[::-1]]).tolist()))
                pygame.draw.polygon(surf, color, upper + lower)
        return surf

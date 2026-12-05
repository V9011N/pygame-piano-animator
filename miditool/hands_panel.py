"""
hands_panel.py - Hand-thesia's keyboard and animated hands under the piano roll.

The hands play what the roll holds: every note of the piano parts with its own
fingering where it has one, else the planner's suggestion (fingering_ui's
`sugg`, worked out in a worker process), at the cursor - or the playhead while
it plays. They're built again (handsjob.build, in a worker process too: a long
piece takes seconds) whenever the notes, the timing, the fingering or the
active pianist change; until then the last ones stay on screen.

A small translucent arrow hides the panel (the roll then takes the whole
height, a thin strip with the arrow left at the bottom) and shows it again;
H does the same. The choice is kept (app setting "editor_hands").

On screen the hands go through hands.live_poses, like the player's: quick
while the cursor is dragged along the ruler or after a jump until the exact
pose is worked out (the frames' spare time: idle), and playback waits for
them meanwhile (hands_waiting).
"""
from __future__ import annotations

import itertools
import math
import time

import numpy as np
import pygame

import pianist as pianists
from common import (FELT_H, Keyboard, Performance, bottom_layout, draw_felt, draw_hand_area,
                    draw_pianist_badge)
from hands import HOLD_BUDGET, draw_hands, hands_waiting, live_poses, prepare_hands, retire_hands
from midi_loader import LEFT, RIGHT

from . import handsjob
from .document import HAND_CODE, _bulk
from .theme import TEXT_DIM, mix, px

STRIP_H = 20                 # the hidden panel's strip at the bottom (its arrow)
ARROW_W, ARROW_H = 46, 16
ARROW_ALPHA, ARROW_HOVER_ALPHA = 105, 215
REBUILD_DEBOUNCE = 0.25      # s after the last change before the hands are built again
LOAD_MIN_BUDGET = 0.002      # s of each frame at least, while new hands are taken in or old ones let go of


class HandsPanel:
    def __init__(self, mode):
        self.mode = mode
        self.shown = bool(pianists.app_setting("editor_hands", True))
        self.song = None
        self.anims = {}
        self.perf = None
        self.built_for = None            # the key (_key) the hands on screen were built for
        self._asked = None               # the key of the last build asked for (handsjob.build in a worker)
        self._sugg_arrays = None         # (Editor.sugg, its ids sorted, hands, fingers, gliss): _suggested
        self._loading = None             # (key, handsjob.Loader): new hands being taken in, a little each frame
        self._retiring = []              # the last hands (and their song...) being let go of, a little each frame
        self._wait = 0.0
        self._pose_state = {}            # (hands.live_poses)
        self.waiting = False             # (hands.hands_waiting: playback holds for the exact pose)
        self.keyboard = Keyboard(pygame.Rect(0, 0, 520, 60))
        self.arrow = pygame.Rect(0, 0, 1, 1)
        self.size = (0, 0)

    # ----- geometry ---------------------------------------------------------------
    def layout(self, size):
        """Where the panel goes in a window of `size`; returns the y where the editor above it must end."""
        self.size = w, h = size
        kb_rect, self.hand_rect = bottom_layout(size)
        self.keyboard.layout(kb_rect)
        self.felt_rect = pygame.Rect(0, kb_rect.y - FELT_H, w, FELT_H)
        aw, ah = px(ARROW_W), px(ARROW_H)
        if self.shown:
            self.strip = None
            self.arrow = pygame.Rect(w // 2 - aw // 2, self.felt_rect.bottom, aw, ah)
            return self.felt_rect.top
        sh = px(STRIP_H)
        self.strip = pygame.Rect(0, h - sh, w, sh)
        self.arrow = pygame.Rect(w // 2 - aw // 2, h - sh + (sh - ah) // 2, aw, ah)
        return self.strip.top

    def toggle(self):
        self.shown = not self.shown
        pianists.set_app_setting("editor_hands", self.shown)
        self.mode.layout()
        self.mode.say("Keyboard and hands shown (H or the arrow hides them)" if self.shown
                      else "Keyboard and hands hidden (H or the arrow shows them)")

    def handle_event(self, e):
        """True if the event was the panel's (a click on the arrow, or anywhere on the panel)."""
        if e.type == pygame.MOUSEBUTTONDOWN and e.button in (1, 3):
            if self.arrow.collidepoint(e.pos):
                if e.button == 1:
                    self.toggle()
                return True
            return self.top() <= e.pos[1]
        return False

    def top(self):
        return self.felt_rect.top if self.shown else self.strip.top

    # ----- the hands ----------------------------------------------------------------
    def wants_fingering(self):
        """The hands need the planner's suggestions (fingering_ui asks for them while this is True)."""
        return self.shown

    def _key(self):
        ed = self.mode.editor
        p = pianists.active()
        return (ed.doc.serial, ed.doc.notes_rev, ed.doc.timing_rev, ed.doc.events_rev, ed.sugg_rev, p.id,
                getattr(p, "modified", None))

    def _inputs(self):
        """
        What handsjob.build takes, from the document and the suggestions (this side: the document is here) - as
        columns (numpy arrays): made note by note, a performance's 25,000 took 25-50 ms after every edit, and as
        tuples they held the interpreter 10-20 ms more on their way to the worker.
        """
        ed = self.mode.editor
        doc = ed.doc
        c = doc.planner_columns()
        sh, sf, sg, has = self._suggested(c["id"])
        own = c["hand"]
        keep = (own != 0) | has                             # (a hand of its own, or one suggested)
        hand = np.where(own != 0, own, sh)
        hand = np.where(hand != 0, hand, np.where(c["pitch"] < 60, HAND_CODE[LEFT], HAND_CODE[RIGHT]))
        fingered = (c["finger"] != 0) | c["gliss"]          # (its own finger or glissando, else the suggestion's)
        rows = {"pitch": c["pitch"][keep], "start": c["start"][keep], "end": c["end"][keep],
                "velocity": c["velocity"][keep], "track": c["track"][keep], "hand": hand[keep].astype(np.int8),
                "finger": np.where(fingered, c["finger"], sf)[keep].astype(np.int8),
                "gliss": np.where(fingered, c["gliss"], sg)[keep]}
        tm = doc.tempo_map()
        ser = list(doc.pedal_series().items())             # (cached: the pedals as arrays)
        controls = {"time": np.concatenate([tm.to_seconds(t) for _, (t, _, _) in ser] + [np.zeros(0)]),
                    "cc": np.concatenate([np.full(len(v), cc, np.int16) for (_, cc), (_, v, _) in ser]
                                         + [np.zeros(0, np.int16)]),
                    "value": np.concatenate([v for _, (_, v, _) in ser] + [np.zeros(0, np.int16)])}
        duration = (float(rows["end"].max()) if len(rows["end"]) else 0.0) + 1.0
        return rows, controls, duration, pianists.active()

    def _suggested(self, ids):
        """The suggestions (Editor.sugg) for the notes `ids`, as arrays: hand (HAND_CODE), finger (0: none), gliss,
        and whether there's one - the suggestions made into arrays once each time they come."""
        sugg = self.mode.editor.sugg
        got = self._sugg_arrays
        if got is None or got[0] is not sugg:
            k = len(sugg)
            with _bulk():
                hs, fs, gs = zip(*sugg.values()) if k else ((), (), ())
                sid = np.fromiter(sugg.keys(), np.int64, k)
                order = np.argsort(sid)
                got = self._sugg_arrays = (sugg, sid[order],
                                           np.fromiter(map(HAND_CODE.get, hs, itertools.repeat(0, k)), np.int8, k)[order],
                                           np.fromiter((f or 0 for f in fs), np.int8, k)[order],
                                           np.fromiter(map(bool, gs), np.bool_, k)[order])
        _, sid, sh, sf, sg = got
        if not len(sid):
            none = np.zeros(len(ids), np.int8)
            return none, none, none.astype(bool), none.astype(bool)
        at = np.minimum(np.searchsorted(sid, ids), len(sid) - 1)
        has = sid[at] == ids
        return np.where(has, sh[at], 0), np.where(has, sf[at], 0), has & sg[at], has

    def update(self, dt):
        """Ask for the hands to be built (handsjob.build) once the suggestions are ready for what's on the roll."""
        ed = self.mode.editor
        if self.built_for is not None and self.built_for[0] != ed.doc.serial:
            # another document: the last one's hands go now (not shown playing this one's notes meanwhile)
            self._retiring += [x for x in [*self.anims.values(), self.song, self.perf] if x is not None]
            self.song, self.anims, self.perf, self.built_for = None, {}, None, None
            self._pose_state = {}
        if not self.shown or not ed.suggestions_ready() and ed.doc.notes:
            return
        key = self._key()
        if key == self.built_for or key == self._asked or ed.press is not None:
            return
        self._wait += dt
        if self._wait < REBUILD_DEBOUNCE and self.built_for is not None and self.built_for[0] == key[0]:
            return
        self._wait = 0.0
        if not ed.doc.notes:
            self.song, self.anims, self.perf, self.built_for = None, {}, None, key
            return
        self._asked = key
        self.mode.jobs.request("hands", handsjob.build, self._inputs, token=key)

    def on_built(self, token, result, error):
        """
        The hands built (EditorMode.on_job): taken in a little each frame (handsjob.Loader, in the frame's spare
        time: background) and then on screen - also when the roll changed meanwhile (they're asked for again
        then). Hands still being taken in give way to these.
        """
        if token[0] != self.mode.editor.doc.serial:
            return                                      # (another document's: one since closed)
        self._drop_loading()
        if error is not None:
            self.mode.say(f"Couldn't build the hands: {error}")
            self.built_for = token
        else:
            self._loading = (token, handsjob.Loader(result))
        if self._asked is not None and self._asked != token and not self.mode.jobs.busy("hands"):
            self._asked = None                          # (what was asked for later can't come: ask again)

    def _drop_loading(self):
        """New hands being taken in no longer wanted (newer ones came, another document): given up."""
        if self._loading is not None:
            self._loading[1].close()
            self._loading = None

    def _swap(self, token, loader):
        """The new hands in, the last ones (with their song and performance) to be let go of (background)."""
        self._retiring += [x for x in [*self.anims.values(), self.song, self.perf] if x is not None]
        self.song, self.anims = loader.song, loader.hands
        self.perf = Performance.from_animators(self.anims.values()) if self.anims else None
        self._pose_state = {}
        self.built_for = token

    def background(self, budget):
        """
        New hands taken in and old ones let go of, for about `budget` seconds (at least LOAD_MIN_BUDGET while
        there's any of it: without spare time they'd never come); returns what's left of the budget.
        """
        if self._loading is None and not self._retiring:
            return budget
        t0 = time.perf_counter()
        b = max(budget, LOAD_MIN_BUDGET)
        if self._loading is not None and self._loading[0][0] != self.mode.editor.doc.serial:
            self._drop_loading()                        # (another document's: one since closed)
        if self._loading is not None:
            token, loader = self._loading
            if loader.step(b):
                self._loading = None
                self._swap(token, loader)
        if self._retiring:
            retire_hands(self._retiring, b - (time.perf_counter() - t0))
        return budget - (time.perf_counter() - t0)

    def finish(self):
        """All of it now - new hands taken in, old ones let go of (EditorMode.settle: tests, a screenshot)."""
        while self._loading is not None or self._retiring:
            self.background(math.inf)

    @property
    def building(self):
        return self._asked is not None and self._asked != self.built_for

    def ready(self):
        return bool(self.shown and self.anims)

    def hold(self, t, scrubbing, playing):
        """Must playback wait this frame for the hands' exact pose after a jump (hands.hands_waiting)?"""
        self.waiting = bool(self.ready() and playing and not scrubbing and not self.building
                            and hands_waiting(self.anims.values(), t, self.keyboard, self._pose_state))
        return self.waiting

    def idle(self, t, budget, scrubbing):
        """
        The frame's spare time: the hands work ahead (not while scrubbed: each jump would start it over) - at least
        HOLD_BUDGET while playback waits for them (hold), as the player's. (Paused, the quick pose stands in until
        they're done: no hurry, the frame rate kept.)
        """
        budget = self.background(budget)
        if self.ready() and not scrubbing:
            prepare_hands(self.anims.values(), t, self.keyboard, max(budget, HOLD_BUDGET) if self.waiting else budget)

    # ----- drawing ------------------------------------------------------------------
    def draw(self, s, t, scrubbing, fonts, playing=False):
        mouse = pygame.mouse.get_pos()
        if self.shown:
            draw_felt(s, self.felt_rect)
            down = {n.pitch: n.hand for _, _, n in self.perf.active(t)} if self.perf else {}
            self.keyboard.draw(s, down)
            draw_hand_area(s, self.hand_rect)
            if self.anims:
                s.set_clip(pygame.Rect(0, self.felt_rect.top, s.get_width(), s.get_height() - self.felt_rect.top))
                # (paused, nothing moves: the quick pose until the exact one is worked out, however long - after
                # an edit the hands are new, and worked out in one frame it took 300-600 ms for a long piece)
                draw_hands(s, live_poses(self.anims.values(), t, self.keyboard, scrubbing, self._pose_state,
                                         patient=not playing))
                s.set_clip(None)
            pedals = self.song.control_state(t) if self.song is not None else None
            draw_pianist_badge(s, fonts, self.hand_rect, pianists.active(), pedals)
            ed = self.mode.editor
            note = None
            if ed.doc.notes and (self.building or not ed.suggestions_ready()) and not self.anims:
                note = "Planning the hands…"
            elif not ed.doc.notes:
                note = "The hands play the notes on the roll"
            if note:
                img = fonts["small"].render(note, True, TEXT_DIM)
                s.blit(img, img.get_rect(center=(self.hand_rect.centerx, self.hand_rect.y + self.hand_rect.h // 3)))
        else:
            s.fill((22, 22, 28), self.strip)
            s.fill((50, 50, 62), (0, self.strip.y, self.strip.w, 1))
        self._draw_arrow(s, self.arrow.collidepoint(mouse))

    def _draw_arrow(self, s, hot):
        """The little translucent tab: a chevron down (hide) while shown, up (show) while hidden."""
        r = self.arrow
        tab = pygame.Surface(r.size, pygame.SRCALPHA)
        a = ARROW_HOVER_ALPHA if hot else ARROW_ALPHA
        rad = px(6)
        if self.shown:
            pygame.draw.rect(tab, (18, 18, 24, a), tab.get_rect(), border_bottom_left_radius=rad,
                             border_bottom_right_radius=rad)
        else:
            pygame.draw.rect(tab, (60, 60, 76, a), tab.get_rect(), border_radius=rad)
        cx, cy = r.w // 2, r.h // 2
        dx, dy = px(7), px(3.5)
        col = (*mix((200, 200, 210), (255, 206, 84), 0.6 if hot else 0.0), min(255, a + 40))
        pts = [(cx - dx, cy - dy), (cx, cy + dy), (cx + dx, cy - dy)] if self.shown else \
            [(cx - dx, cy + dy), (cx, cy - dy), (cx + dx, cy + dy)]
        pygame.draw.lines(tab, col, False, pts, max(2, px(2)))
        s.blit(tab, r)

    def tooltip(self):
        return "Hide the keyboard and hands (H)" if self.shown else "Show the keyboard and hands (H)"

"""
recording.py - A recording synced to the document: the editor's "Sync to recording…".

The aligner (aligner.py, in a worker process) finds where every onset of the MIDI is heard in the recording, and
how sure it is of each. A SyncSession keeps that - each onset by its first tick in the document and its second in
the recording - and is reviewed before anything changes: the recording's waveform laid onto the document's
timeline through the alignment (rec_at / tick_at), coloured by the confidence. Applying it, one undo step, makes
the document's timing the recording's, one of two ways:

    tempo   the tempo map is rewritten - a tempo at every onset, so that each is heard where the recording has
            it: every note keeps its tick (its bar and beat), and every other event with it
    move    the notes, the pedals and every other event move to the ticks where they're heard; the tempo map, the
            time signatures (the bars) and anything at tick 0 stay as they are

Either way the recording then plays in time with the document: the document's time t is heard `offset + t`
seconds into it - 0 unless the music starts in the recording before the tempo can bring the first note (a file
whose first note is at its very start). The session's record (session, way, offset) goes into the document in the
same step (Document.set_recording), so undo takes the sync back to the review and redo brings it again; a
project keeps it (to_json / from_json).

No pygame here: the recording's sound (audio_sync.SyncAudio) is attached by the editor.
"""
from __future__ import annotations

import itertools
import os

import numpy as np

from . import aligner
from . import tempo as tempolib

TEMPO, MOVE = "tempo", "move"
WAYS = {TEMPO: "Rewrite the tempo map", MOVE: "Move the notes"}
UNSURE = 0.6             # onsets the sync is less sure of than this make the unsure stretches (◀ ▶)
HEAT_BEFORE = 0.5        # s the heat map reaches before the first onset...
HEAT_AFTER = 2.0         # ...and after the last (the final chord rings on)
SLOWEST_US = 0xFFFFFF    # the slowest tempo a file can hold (3.6 BPM: a long pause in the recording, held)
_keys = itertools.count(1)


def verdict_level(overall):
    """good / some / many: how the editor colours a fit's confidence (the reference's three verdicts)."""
    pct = int(round(overall * 100))
    return "good" if pct > 95 else "some" if pct >= 85 else "many"


class SyncSession:
    def __init__(self, path, result, name=None):
        """`result`: aligner.sync_job's dict (or from_json's)."""
        self.key = next(_keys)
        self.path = path
        self.name = name or os.path.basename(path)
        self.ticks = np.asarray(result["ticks"], np.int64)
        self.actual = np.asarray(result["actual"], float)
        self.conf = np.asarray(result["confidence"], float)
        self.overall = float(result["overall"])
        self.attacks = np.asarray(result.get("attacks", ()), float)
        self.length = float(result.get("length", self.actual[-1] if len(self.actual) else 0.0))
        self.snapped = float(result.get("snapped", 0.0))
        self.way = TEMPO                 # how Apply re-times the document (the sync bar's choice)
        self.heat = True                 # the confidence's colours behind the waveform
        self.use_recording = True        # playback: the recording (False: the synth)
        self.audio = None                # audio_sync.SyncAudio once it's loaded (the editor's)
        self.missing = False             # the recording's file wasn't found (a project reopened)
        self._nominal = None             # (timing_rev, the onsets' seconds in the document)
        self._stretches = None

    # ----- state -------------------------------------------------------------------
    @property
    def pct(self):
        return int(round(self.overall * 100))

    @property
    def verdict(self):
        return aligner.verdict(self.overall)

    def applied(self, doc):
        """(way, offset) when this session's sync is the document's timing now, else None."""
        rec = doc.recording
        return rec[1:] if rec is not None and rec[0] is self else None

    def offset(self, doc):
        a = self.applied(doc)
        return a[1] if a else 0.0

    # ----- the recording's time and the document's ticks -------------------------------------------
    def nominal(self, doc):
        """The onsets' seconds in the document now (the review's side of the alignment)."""
        if self._nominal is None or self._nominal[0] != (doc.serial, doc.timing_rev):
            self._nominal = ((doc.serial, doc.timing_rev), doc.tempo_map().to_seconds(self.ticks))
        return self._nominal[1]

    def rec_at(self, doc, ticks):
        """Seconds into the recording heard at the document's tick(s) (array in, array out)."""
        tm = doc.tempo_map()
        sec = tm.to_seconds(np.asarray(ticks, float))
        a = self.applied(doc)
        if a is not None:
            return sec + a[1]
        nom, act = self.nominal(doc), self.actual
        out = np.interp(sec, nom, act)
        out = np.where(sec < nom[0], sec + (act[0] - nom[0]), out)
        return np.where(sec > nom[-1], sec + (act[-1] - nom[-1]), out)

    def tick_at(self, doc, rec):
        """The document's tick(s) (float) heard at `rec` seconds into the recording."""
        tm = doc.tempo_map()
        rec = np.asarray(rec, float)
        a = self.applied(doc)
        if a is not None:
            return tm.to_ticks(np.maximum(rec - a[1], 0.0))
        nom, act = self.nominal(doc), self.actual
        sec = np.interp(rec, act, nom)
        sec = np.where(rec < act[0], rec - (act[0] - nom[0]), sec)
        sec = np.where(rec > act[-1], rec - (act[-1] - nom[-1]), sec)
        return tm.to_ticks(np.maximum(sec, 0.0))

    def rec_of(self, doc, tick):
        return float(self.rec_at(doc, [tick])[0])

    def tick_of(self, doc, rec):
        return float(self.tick_at(doc, [rec])[0])

    # ----- confidence ---------------------------------------------------------------------
    def conf_at(self, rec):
        """The confidence (0..1) at recording seconds `rec` (array), NaN where the alignment doesn't reach."""
        rec = np.asarray(rec, float)
        c = np.interp(rec, self.actual, self.conf)
        return np.where((rec < self.actual[0] - HEAT_BEFORE) | (rec > self.actual[-1] + HEAT_AFTER), np.nan, c)

    def stretches(self):
        """[(first, last) onset index] of every run of onsets the sync is unsure of (UNSURE), in time order."""
        if self._stretches is None:
            low = self.conf < UNSURE
            out, i, n = [], 0, len(low)
            while i < n:
                if low[i]:
                    j = i
                    while j + 1 < n and low[j + 1]:
                        j += 1
                    out.append((i, j))
                    i = j + 1
                else:
                    i += 1
            self._stretches = out
        return self._stretches

    def snap(self, rec, reach):
        """The recording's attack nearest `rec` (s) within `reach` (s), or None."""
        a = self.attacks
        if not len(a):
            return None
        i = int(np.searchsorted(a, rec))
        best = None
        for j in (i - 1, i):
            if 0 <= j < len(a) and abs(a[j] - rec) <= reach and (best is None or abs(a[j] - rec) < abs(best - rec)):
                best = float(a[j])
        return best

    # ----- projects ------------------------------------------------------------------------
    def to_json(self, doc):
        a = self.applied(doc)
        return {"path": self.path, "name": self.name, "ticks": self.ticks.tolist(),
                "actual": [round(float(v), 5) for v in self.actual],
                "confidence": [round(float(v), 4) for v in self.conf], "overall": round(self.overall, 5),
                "attacks": [round(float(v), 4) for v in self.attacks], "length": round(self.length, 4),
                "snapped": round(self.snapped, 4), "way": self.way, "heat": self.heat,
                "use_recording": self.use_recording,
                "applied": {"way": a[0], "offset": a[1]} if a else None}

    @classmethod
    def from_json(cls, obj):
        """(session, applied (way, offset) or None) from to_json's dict."""
        s = cls(obj["path"], obj, obj.get("name"))
        s.way = obj.get("way", TEMPO) if obj.get("way") in WAYS else TEMPO
        s.heat = bool(obj.get("heat", True))
        s.use_recording = bool(obj.get("use_recording", True))
        a = obj.get("applied")
        return s, ((a["way"], float(a["offset"])) if a else None)


# --------------------------------------------------------------------------- #
# Applying it (inside the caller's step: Editor.apply_sync)
# --------------------------------------------------------------------------- #
def apply(doc, session, way):
    """
    The document re-timed to the recording `way` (TEMPO / MOVE), its record set, inside the caller's transaction.
    Returns the tick maps (forward: old -> new, back: new -> old) when notes moved (MOVE), else None.
    """
    if way == TEMPO:
        offset = rewrite_tempo(doc, session)
        moves = None
    else:
        moves = move_to_recording(doc, session)
        offset = 0.0
    doc.set_recording((session, way, offset))
    return moves


def rewrite_tempo(doc, s):
    """
    A tempo at every onset (and one for the lead-in), so each onset is heard where the recording has it; every
    tempo event and ramp up to the last onset goes, those after it stay. Returns the offset (s): where in the
    recording the document's time 0 falls.
    """
    from .document import Event
    from .smf import META, META_TEMPO
    if doc.division & 0x8000:
        raise ValueError("a file timed in SMPTE frames has no tempo map to rewrite - move the notes instead")
    tm = doc.tempo_map()
    ppq = doc.ppq
    T = [int(t) for t in s.ticks]
    A = [float(a) for a in s.actual]
    fast, slow = tempolib.us_of(tempolib.MAX_BPM), SLOWEST_US
    changes = []                                     # (tick, microseconds per quarter)
    k0 = T[0]
    if k0 > 0:                                       # the lead-in: one tempo bringing the first onset to its place
        us = int(min(max(round(A[0] * 1e6 * ppq / k0), fast), slow))
        lead = us * k0 / ppq / 1e6
        changes.append((0, us))
    else:
        lead = 0.0
    offset = A[0] - lead
    at = lead                                        # the new seconds of the onset reached so far
    for i in range(len(T) - 1):
        dk = T[i + 1] - T[i]
        us = int(min(max(round((A[i + 1] - offset - at) * 1e6 * ppq / dk), fast), slow))
        at += us * dk / ppq / 1e6                    # (what rounding and the limits leave goes into the next one)
        changes.append((T[i], us))
    k = int(np.searchsorted(tm.ticks, T[-1], side="right")) - 1
    changes.append((T[-1], int(round(tm.us[max(0, k)]))))       # after the last onset: the tempo as it was
    track = doc.tempo_track()
    for e in [e for e in doc.events.values() if tempolib.is_tempo_data(e) and e.tick <= T[-1]]:
        doc.remove_event(e.id)
    last = None
    for tick, us in changes:
        if us != last:
            doc.put_event(Event(doc.new_id(), track, tick, META, bytes([META_TEMPO]) + us.to_bytes(3, "big")))
            last = us
    return offset


def move_to_recording(doc, s):
    """
    Every note, pedal and other event moved to the tick heard where the recording plays it (offset 0): the onsets
    exactly, what lies between them in proportion, what comes before the first and after the last shifted with it.
    The tempo map, the time signatures and whatever is at tick 0 stay. Returns the tick maps (forward, back).
    """
    from .document import event_with, notes_with
    tm = doc.tempo_map()
    nom = tm.to_seconds(s.ticks)
    act = s.actual

    def to_rec(sec):
        r = np.interp(sec, nom, act)
        r = np.where(sec < nom[0], sec + (act[0] - nom[0]), r)
        return np.maximum(np.where(sec > nom[-1], sec + (act[-1] - nom[-1]), r), 0.0)

    def from_rec(rec):
        sec = np.interp(rec, act, nom)
        sec = np.where(rec < act[0], rec - (act[0] - nom[0]), sec)
        return np.maximum(np.where(rec > act[-1], rec - (act[-1] - nom[-1]), sec), 0.0)

    def moved(ticks):
        ticks = np.asarray(ticks, np.int64)
        out = np.rint(tm.to_ticks(to_rec(tm.to_seconds(ticks)))).astype(np.int64)
        return np.where(ticks <= 0, 0, np.maximum(out, 0))

    notes = list(doc.notes.values())
    if notes:
        starts = np.fromiter((n.start for n in notes), np.int64, len(notes))
        ends = np.fromiter((n.end for n in notes), np.int64, len(notes))
        a = moved(starts)
        b = np.maximum(moved(ends), a + (ends > starts))             # (a note keeps some length)
        shifted = [(n, x, y) for n, x, y in zip(notes, a.tolist(), b.tolist()) if x != n.start or y != n.end]
        if shifted:                                  # (all at once: a performance's 25,000 one by one, 150+ ms)
            ns = [n for n, _, _ in shifted]
            doc.put_notes(notes_with(ns, start=[x for _, x, _ in shifted], end=[y for _, _, y in shifted],
                                     on_pos=[n.on_pos for n in ns], off_pos=[n.off_pos for n in ns]))
    evs = [e for e in doc.events.values() if not e.is_timing and e.tick > 0]
    for ev, t in zip(evs, moved([ev.tick for ev in evs]).tolist()):
        if t != ev.tick:
            doc.put_event(event_with(ev, tick=t, pos=ev.pos))
    for ti, info in enumerate(doc.tracks):
        doc.set_track_end(ti, int(moved([info.end_tick])[0]))
    return ((lambda t: tm.tick(float(to_rec(np.array([tm.sec(t)]))[0]))),
            (lambda t: tm.tick(float(from_rec(np.array([tm.sec(t)]))[0]))))

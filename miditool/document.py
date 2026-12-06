"""
document.py - The MIDI document being edited.

Reading a file pulls its notes out of the tracks as Note objects (a note-on,
its note-off, and the fingering marker in front of the note-on); every other
event stays an Event, untouched. Exporting puts them all back: each event at
its tick in the order the file had it (new ones in a sensible place among
them) and each note's fingering marker immediately before its note-on. An
unedited file comes back event for event.

Fingering is stored the way Hand-thesia stores it - a text meta event just
before the note-on, on the note's own track:
    "F1".."F5"               finger only (the Hanon set)
    "R1".."R5", "L1".."L5"   hand and finger (Hand-thesia's fingering editor writes these)
    "R", "L"                 hand only
    "Rg", "Lg"               hand, and the note is part of a glissando
A marker belongs to the next note-on of its track (Hand-thesia's
midi_loader.read_markers rule), so a note keeps its fingering through every
edit - moved, re-timed, re-voiced - and loses it only when it is deleted or
its fingering is cleared on purpose. Export re-reads what it wrote and refuses
to save if any note's fingering (or any other event) didn't come back.

All positions are in ticks. Edits go through transactions (begin / put /
remove / commit) and are undoable.
"""
from __future__ import annotations

import bisect
import contextlib
import gc
import itertools
import operator
import os
from collections import Counter, namedtuple
from dataclasses import dataclass, field, replace

import numpy as np

from . import smf as smflib
from . import tempo as tempolib
from .smf import META, MIDI, SYSEX
from .timing import MeterMap, TempoMap, ppq_of

LEFT, RIGHT = "L", "R"
NO_OFF = -2                  # Note.off_pos: the file had no note-off for it (the track's end closed it)
NEW = -1                     # Note.on_pos / off_pos / Event.pos: placed by the editor, not from the file
NEW_POS = 10 ** 12           # new events sort after the file's own at the same tick
DRUM_CHANNEL = 9
PEDAL_CCS = (64, 66, 67)     # sustain, sostenuto, soft
UNDO_LIMIT = 500


# --------------------------------------------------------------------------- #
# Fingering markers
# --------------------------------------------------------------------------- #
def parse_marker(data):
    """(hand, finger, gliss) for a fingering text event's bytes, or None (Hand-thesia's midi_loader._marker)."""
    if len(data) == 2 and data[:1] in (b"F", b"R", b"L") and data[1:2] in (b"1", b"2", b"3", b"4", b"5"):
        h = data[:1].decode()
        return (None if h == "F" else h, int(data[1:2]), False)
    if data in (b"Rg", b"Lg"):
        return (data[:1].decode(), None, True)
    if data in (b"R", b"L"):
        return (data.decode(), None, False)
    return None


def marker_bytes(hand, finger, gliss=False):
    """The text Hand-thesia reads for this fingering (None: no marker)."""
    if hand and gliss:
        return (hand + "g").encode()
    if hand and finger:
        return f"{hand}{finger}".encode()
    if finger:
        return f"F{finger}".encode()
    if hand:
        return hand.encode()
    return None


# --------------------------------------------------------------------------- #
# Notes and events
# --------------------------------------------------------------------------- #
NOTE_FIELDS = ("id", "track", "channel", "pitch", "start", "end", "velocity", "off_velocity", "off_status", "hand",
               "finger", "gliss", "on_pos", "off_pos")
_NoteFields = namedtuple("_NoteFields", NOTE_FIELDS, defaults=(0, 0x90, None, None, False, NEW, NEW))


class Note(_NoteFields):
    """
    A note - immutable, a tuple of its fields (a frozen dataclass until v26.1.22.SNAPSHOT-05: made three times as
    slowly, and a selection moved or changed makes a new note for each of its notes):

        id, track, channel, pitch
        start, end          ticks (end >= start)
        velocity            1..127
        off_velocity        the note-off's velocity (written when off_status is 0x80)       (default 0)
        off_status          0x80 note-off, or 0x90 (note-on at velocity 0)                  (0x90)
        hand                fingering: "R" / "L" / None                                     (None)
        finger              fingering: 1..5 / None                                          (None)
        gliss               fingering: slid in a glissando                                  (False)
        on_pos              its note-on's index in the source track (NEW: placed by the editor)
        off_pos             its note-off's index (NEW, or NO_OFF when the file had none)

    Equal to (and hashed as) another note with the same fields; changed copies come from note_with / notes_with /
    notes_moved / notes_retimed.
    """
    __slots__ = ()

    @property
    def length(self):
        return self.end - self.start

    @property
    def has_fingering(self):
        return bool(self.hand or self.finger or self.gliss)

    @property
    def marker(self):
        return marker_bytes(self.hand, self.finger, self.gliss)


def note_with(n, **kw):
    """A copy of note n with fields changed; where it now sits in its track is the editor's choice."""
    if "start" in kw and kw["start"] != n.start:
        kw.setdefault("on_pos", NEW)
    if "end" in kw and kw["end"] != n.end:
        kw.setdefault("off_pos", NEW)
    if "track" in kw and kw["track"] != n.track:
        kw.setdefault("on_pos", NEW)
        if n.off_pos != NO_OFF:
            kw.setdefault("off_pos", NEW)
    return n._replace(**kw)


BULK_FREEZE = 5000           # objects made by one change, at least: kept out of the garbage collector's passes after


@contextlib.contextmanager
def _bulk():
    """
    A change that makes thousands of objects (notes, the undo step's pairs): the garbage collector held off
    meanwhile - its passes over them, and every so often over everything alive (100,000-200,000 objects with a
    performance open), cost more than the change itself: moving 25,000 notes took 120 ms with it, 45 without - and
    what was made kept out of its passes after (gc.freeze, as the editor does after every edit: hands.retire_hands).
    Notes and undo steps make no reference cycles.
    """
    was = gc.isenabled()
    gc.disable()
    try:
        yield
    finally:
        if gc.get_count()[0] > BULK_FREEZE:
            gc.freeze()
        if was:
            gc.enable()


# Many notes at once (a selection moved or changed): each made as the tuple it is, its fields unpacked and put
# together again (notes_moved, notes_retimed: their order is NOTE_FIELDS') - note_with as a frozen dataclass took
# 4-6 us a note (a performance's 25,000 moved, 100-150 ms), made through its slots 0.75, as a tuple ~0.3.
_FIELD_AT = {f: i for i, f in enumerate(NOTE_FIELDS)}
_new_note = tuple.__new__


def notes_with(notes, **cols):
    """
    [note_with(n, **changes) for n in notes] for many notes at once, ~1 us a note: each value in `cols` is a list
    (a value for each note) or one value for them all. A note moved in time or to another track is placed anew in
    its track, as with note_with.
    """
    k = len(notes)
    col = {f: (list(v) if isinstance(v, (list, tuple)) else [v] * k) for f, v in cols.items()}
    st, en, tr = col.get("start"), col.get("end"), col.get("track")
    if "on_pos" not in col and (st is not None or tr is not None):
        moved = [a != n.start for n, a in zip(notes, st)] if st is not None else [False] * k
        other = [a != n.track for n, a in zip(notes, tr)] if tr is not None else [False] * k
        col["on_pos"] = [NEW if a or b else n.on_pos for n, a, b in zip(notes, moved, other)]
    if "off_pos" not in col and (en is not None or tr is not None):
        moved = [a != n.end for n, a in zip(notes, en)] if en is not None else [False] * k
        other = [a != n.track and n.off_pos != NO_OFF for n, a in zip(notes, tr)] if tr is not None else [False] * k
        col["off_pos"] = [NEW if a or b else n.off_pos for n, a, b in zip(notes, moved, other)]
    with _bulk():
        rows = [list(n) for n in notes]
        for f, vs in col.items():
            i = _FIELD_AT[f]
            for r, v in zip(rows, vs):
                r[i] = v
        return [_new_note(Note, r) for r in rows]


def notes_retimed(notes, starts=None, ends=None):
    """[note_with(n, start=s, end=e)] for each note and its new start and end (lists; None: as they are), made directly:
    a selection resized."""
    new = _new_note
    starts = starts if starts is not None else [n.start for n in notes]
    ends = ends if ends is not None else [n.end for n in notes]
    with _bulk():
        return [new(Note, (i, tr, ch, p, s2, e2, v, ov, os_, h, f, g, on if s2 == s else NEW, off if e2 == e else NEW))
                for (i, tr, ch, p, s, e, v, ov, os_, h, f, g, on, off), s2, e2 in zip(notes, starts, ends)]


def notes_moved(notes, dt=0, dp=0):
    """[note_with(n, start=n.start + dt, end=n.end + dt, pitch=n.pitch + dp) for n in notes], made directly (~0.3 us a
    note): a selection moved (Document.move_notes)."""
    new = _new_note
    with _bulk():
        if dt:
            return [new(Note, (i, tr, ch, p + dp, s + dt, e + dt, v, ov, os_, h, f, g, NEW, NEW))
                    for i, tr, ch, p, s, e, v, ov, os_, h, f, g, _, _ in notes]
        return [new(Note, (i, tr, ch, p + dp, s, e, v, ov, os_, h, f, g, on, off))
                for i, tr, ch, p, s, e, v, ov, os_, h, f, g, on, off in notes]


@dataclass(frozen=True, slots=True)
class Event:
    id: int
    track: int
    tick: int
    kind: int                    # smf.MIDI / META / SYSEX
    payload: bytes
    pos: int = NEW               # index in the source track (NEW: placed by the editor)

    @property
    def status(self):
        return self.payload[0] if self.kind == MIDI else None

    @property
    def is_cc(self):
        return self.kind == MIDI and self.payload[0] & 0xF0 == 0xB0

    @property
    def channel(self):
        return self.payload[0] & 0x0F if self.kind == MIDI else None

    @property
    def meta_type(self):
        return self.payload[0] if self.kind == META else None

    @property
    def is_tempo(self):
        return self.kind == META and self.payload[0] == smflib.META_TEMPO and len(self.payload) == 4

    @property
    def tempo_us(self):
        return int.from_bytes(self.payload[1:4], "big")

    @property
    def is_timesig(self):
        return self.kind == META and self.payload[0] == smflib.META_TIMESIG and len(self.payload) >= 3

    @property
    def is_ramp(self):
        """A tempo ramp marker (tempo.py): how the tempo gets from this keyframe to the next."""
        return self.kind == META and tempolib.parse_marker(self.payload) is not None

    @property
    def is_timing(self):
        return self.is_tempo or self.is_timesig or self.is_ramp


def event_with(e, **kw):
    if "tick" in kw and kw["tick"] != e.tick:
        kw.setdefault("pos", NEW)
    if "track" in kw and kw["track"] != e.track:
        kw.setdefault("pos", NEW)
    return replace(e, **kw)


def cc_payload(channel, number, value):
    return bytes([0xB0 | channel, number, max(0, min(127, int(value)))])


def file_midi(path):
    """The MIDI data of a file the editor opens: a MIDI file's bytes, or a MusicXML score (.mxl, .musicxml, .xml)
    made into the MIDI file it plays as (musicxml.midi_bytes - ScoreError if it can't be read)."""
    import musicxml
    if musicxml.is_musicxml(path):
        return musicxml.midi_bytes(path)
    with open(path, "rb") as fh:
        return fh.read()


def display_text(raw):
    """Text from the file (a track's name) as it can be shown: read as latin-1, each control character - the NUL
    many sequencers end a name with ("Piano\\0"), which pygame won't draw; a tab, a line break - a space, the
    spaces evened out."""
    text = raw.decode("latin-1") if isinstance(raw, (bytes, bytearray)) else str(raw)
    return " ".join("".join(c if c >= " " and not "\x7f" <= c <= "\x9f" else " " for c in text).split())


def tempo_payload(bpm):
    us = max(1, min(0xFFFFFF, int(round(60e6 / bpm))))
    return bytes([smflib.META_TEMPO]) + us.to_bytes(3, "big")


@dataclass
class TrackInfo:
    end_tick: int = 0            # the source's end-of-track tick (kept: a track may end after its last event)


@dataclass
class Edit:
    """One undoable step: {id: (before, after)} for notes and events (None = not there), {track: (before, after)}
    for where tracks end, `structure` (before, after) when tracks were added - each (format, layout, track count);
    `retime` (forward, back): the tick maps when the step moved everything in time; `moved` (dt, dp): every note in
    it moved alike, dt ticks and dp semitones (Document.move_notes) - undone and redone by shifting the index;
    `recording` (before, after): the synced recording it attached or let go of (Document.recording)."""
    label: str
    notes: dict
    events: dict
    tracks: dict = field(default_factory=dict)
    structure: tuple = None
    retime: object = None
    moved: tuple = None
    recording: tuple = None


@dataclass
class ExportReport:
    marked: int = 0              # notes written with a fingering marker
    dropped_markers: int = 0     # stray marker-like texts left out (they'd have fingered another note)
    dropped_ids: list = field(default_factory=list)
    problems: list = field(default_factory=list)


class ExportError(Exception):
    pass


# --------------------------------------------------------------------------- #
# Fast note lookups (patched or rebuilt after edits)
# --------------------------------------------------------------------------- #
INDEX_PATCH_MAX = 4096       # notes changed since the index was made: patched in (NoteIndex.patched) up to this many
INDEX_INSERT_MAX = 32        # ...one by one up to this many (else the kept and the changed ones sorted together)
HAND_CODE = {None: 0, RIGHT: 1, LEFT: 2}       # a note's hand in the index (NoteIndex.hand)
HAND_OF_CODE = (None, RIGHT, LEFT)
# (array, a note's value, dtype): the fingering ones too, for what's sent to the planner and the hands (fingering_ui,
# hands_panel) - made from the arrays, not note by note after every edit
_at = {f: operator.itemgetter(i) for i, f in enumerate(NOTE_FIELDS)}
INDEX_FIELDS = (("start", _at["start"], np.int64), ("end", _at["end"], np.int64), ("pitch", _at["pitch"], np.int16),
                ("channel", _at["channel"], np.int8), ("velocity", _at["velocity"], np.int16),
                ("ids", _at["id"], np.int64), ("track", _at["track"], np.int16),
                ("hand", lambda n: HAND_CODE.get(n.hand, 0), np.int8), ("finger", lambda n: n.finger or 0, np.int8),
                ("gliss", _at["gliss"], np.bool_))


def _index_order(n):
    return n.start, n.pitch, n.id


PEDAL_PATCH_MAX = 4096       # pedal events changed since the pedal series were made: patched in up to this many


def _is_pedal(e):
    return e is not None and e.is_cc and e.payload[1] in PEDAL_CCS


def _names_event(e):
    """A track name or a program change: what the tracks' names and programs (the planner's track info) come from."""
    return e is not None and bool(e.payload) and ((e.kind == META and e.payload[0] == smflib.META_TRACK_NAME)
                                                  or (e.kind == MIDI and e.payload[0] & 0xF0 == 0xC0))


def _pedal_arrays(events):
    """{(channel, cc): (ticks, values, ids, tracks, order keys)} arrays of the pedal events among `events`, each
    series in the document's order of events (tick, track, place in the track - new ones after): one plain pass
    (a performance's 73,000 events, ~30 ms)."""
    by = {}
    for e in events:
        if e.kind == MIDI:
            p = e.payload
            if p[0] & 0xF0 == 0xB0 and p[1] in PEDAL_CCS:
                k = (p[0] & 0x0F, p[1])
                c = by.get(k)
                if c is None:
                    c = by[k] = ([], [], [], [], [])
                c[0].append(e.tick)
                c[1].append(p[2])
                c[2].append(e.id)
                c[3].append(e.track)
                c[4].append(e.pos if e.pos >= 0 else NEW_POS + e.id)
    out = {}
    for k, (t, v, i, tr, pk) in by.items():
        t, v, i, tr, pk = (np.array(t, np.int64), np.array(v, np.int16), np.array(i, np.int64),
                           np.array(tr, np.int64), np.array(pk, np.int64))
        order = np.lexsort((pk, tr, t))
        out[k] = (t[order], v[order], i[order], tr[order], pk[order])
    return out


def _pedal_entry(e):
    return ((e.payload[0] & 0x0F, e.payload[1]), e.tick, e.payload[2], e.id, e.track,
            e.pos if e.pos >= 0 else NEW_POS + e.id)


def _patched_pedals(full, changed, events):
    """The pedal series `full` with the events `changed` (ids) as `events` holds them now - gone, changed or new -
    by numpy: made anew from every event, a performance's 70,000 pedal events took 30-40 ms after each pedal edit."""
    ids = np.fromiter(changed, np.int64, len(changed))
    out = {}
    for k, cols in full.items():
        gone = np.isin(cols[2], ids)
        out[k] = tuple(c[~gone] for c in cols) if gone.any() else cols
    add = {}
    for e in map(events.get, changed):
        if _is_pedal(e):
            ent = _pedal_entry(e)
            add.setdefault(ent[0], []).append(ent[1:])
    for k, rows in add.items():
        new = [np.array(c, d) for c, d in zip(zip(*rows), (np.int64, np.int16, np.int64, np.int64, np.int64))]
        t, v, i, tr, pk = (np.concatenate((a, b)) for a, b in zip(out[k], new)) if k in out else new
        order = np.lexsort((pk, tr, t))
        out[k] = (t[order], v[order], i[order], tr[order], pk[order])
    return {k: cols for k, cols in out.items() if len(cols[0])}


class NoteIndex:
    def __init__(self, notes):
        ns = list(notes)
        k = len(ns)
        for name, get, dtype in INDEX_FIELDS:
            setattr(self, name, np.fromiter(map(get, ns), dtype, k))
        self._sort(ns)
        self.max_len = int((self.end - self.start).max()) if k else 0

    def _sort(self, ns):
        """The arrays and .notes (ns, in the arrays' order) put in (start, pitch, id) order - by numpy: sorting the
        notes themselves by a key took 15 ms for a performance's 25,000."""
        order = np.lexsort((self.ids, self.pitch, self.start))
        for name, _, _ in INDEX_FIELDS:
            setattr(self, name, getattr(self, name)[order])
        self.notes = [ns[i] for i in order.tolist()]

    @property
    def pos(self):
        """{note id: its place in .notes} (made when first asked for)."""
        got = self.__dict__.get("_pos")
        if got is None:
            got = self._pos = {n.id: i for i, n in enumerate(self.notes)}
        return got

    def patched(self, changed, notes):
        """
        This index with the notes `changed` (ids) as `notes` (the document's) holds them now - gone, changed or
        new - in their order, in time for the changes rather than the whole piece: dragging a note changes it
        every frame, and making the index anew for a performance's 25,000 notes took longer than the frame.
        """
        gone = np.isin(self.ids, np.fromiter(changed, np.int64, len(changed)))
        new = [notes[i] for i in changed if i in notes]
        ix = NoteIndex.__new__(NoteIndex)
        if len(new) <= INDEX_INSERT_MAX:
            new.sort(key=_index_order)
            # a few: each into its place (a list's insert and delete move the rest along: for many, sorted below)
            drop = np.flatnonzero(gone)
            ns = list(self.notes)
            for i in reversed(drop.tolist()):
                del ns[i]
            at = [bisect.bisect_left(ns, _index_order(n), key=_index_order) for n in new]
            for i, n in reversed(list(zip(at, new))):     # (back to front: the places found stay right)
                ns.insert(i, n)
            ix.notes = ns
            for name, get, dtype in INDEX_FIELDS:
                kept = np.delete(getattr(self, name), drop)
                setattr(ix, name, np.insert(kept, at, np.array([get(n) for n in new], dtype)) if new else kept)
        else:
            keep = ~gone
            for name, get, dtype in INDEX_FIELDS:
                setattr(ix, name, np.concatenate((getattr(self, name)[keep], np.fromiter(map(get, new), dtype, len(new)))))
            ix._sort([n for n, k in zip(self.notes, keep.tolist()) if k] + new)
        # (the longest note may have gone: kept as it was, the window just looks a little further back)
        ix.max_len = max([self.max_len] + [n.end - n.start for n in new])
        return ix

    def shifted(self, ids, dt, dp, notes):
        """
        This index with the notes `ids` (an array) moved dt ticks and dp semitones - `notes`, the document's, holds
        them as moved - by numpy: patched note by note or made anew, a performance's 25,000 took 20-40 ms. None if
        it doesn't hold them all.
        """
        at = np.flatnonzero(np.isin(self.ids, ids))
        if len(at) != len(ids):
            return None
        ix = NoteIndex.__new__(NoteIndex)
        for name, _, _ in INDEX_FIELDS:
            setattr(ix, name, getattr(self, name))       # (never changed in place: shared)
        ix.start, ix.end, ix.pitch = self.start.copy(), self.end.copy(), self.pitch.copy()
        ix.start[at] += dt
        ix.end[at] += dt
        ix.pitch[at] += dp
        ns = list(self.notes)
        for i, nid in zip(at.tolist(), self.ids[at].tolist()):
            ns[i] = notes[nid]
        ix.max_len = self.max_len
        if len(at) == len(ns):                           # (all of them moved alike: still in order)
            ix.notes = ns
            if "_pos" in self.__dict__:
                ix._pos = self._pos
        else:
            ix._sort(ns)
        return ix

    def updated(self, ids, notes, names):
        """
        This index with the notes `ids` (an array) changed in the fields `names` only (INDEX_FIELDS' names) -
        `notes`, the document's, holds them as they are now: those arrays set, the notes swapped in, sorted again
        only if their order may have changed (a selection resized: patched note by note or made anew, 20-40 ms).
        None if it doesn't hold them all.
        """
        at = np.flatnonzero(np.isin(self.ids, ids))
        if len(at) != len(ids):
            return None
        ix = NoteIndex.__new__(NoteIndex)
        for name, _, _ in INDEX_FIELDS:
            setattr(ix, name, getattr(self, name))       # (never changed in place: shared)
        now = [notes[i] for i in self.ids[at].tolist()]
        for name, get, dtype in INDEX_FIELDS:
            if name in names:
                a = getattr(self, name).copy()
                a[at] = np.fromiter(map(get, now), dtype, len(now))
                setattr(ix, name, a)
        ns = list(self.notes)
        for i, n in zip(at.tolist(), now):
            ns[i] = n
        ix.max_len = int((ix.end - ix.start).max()) if len(ix.start) else 0
        if {"start", "pitch", "ids"} & set(names):
            ix._sort(ns)
        else:
            ix.notes = ns
            if "_pos" in self.__dict__:
                ix._pos = self._pos
        return ix

    def window(self, t0, t1):
        """Indices (into .notes) of the notes overlapping ticks [t0, t1)."""
        lo = int(np.searchsorted(self.start, t0 - self.max_len, "left"))
        hi = int(np.searchsorted(self.start, t1, "left"))
        if hi <= lo:
            return np.zeros(0, np.int64)
        e = self.end[lo:hi]
        s = self.start[lo:hi]
        return np.flatnonzero((e > t0) | (s >= t0)) + lo


# --------------------------------------------------------------------------- #
# The document
# --------------------------------------------------------------------------- #
class Document:
    _serials = itertools.count(1)

    def __init__(self):
        self.serial = next(Document._serials)   # (which document: an id() can come again once one is gone)
        self.fmt = 1
        self.division = 480
        self.header_extra = b""
        self.trailing = b""
        self.layout = []
        self.running_status = True
        self.tracks: list[TrackInfo] = []
        self.notes: dict[int, Note] = {}
        self.events: dict[int, Event] = {}
        self.path = None                  # the MIDI file it came from
        self.project_path = None          # the project file it was last saved to / opened from
        self.name = None                  # its title when it has no file (from_song)
        self.warnings: list[str] = []
        self._ids = itertools.count(1)
        self.version = 0                  # bumped by every change
        self.notes_rev = 0
        self.events_rev = 0
        self.pedals_rev = 0               # (the pedals' events only: pedal_series)
        self.names_rev = 0                # (the track names' and program changes only: track_name, the programs)
        self.timing_rev = 0
        self.undo_stack: list[Edit] = []
        self.redo_stack: list[Edit] = []
        self._tx = None
        self._saved_at = None
        self._cache = {}
        self._note_changes = None         # ids of the notes changed since the index was made (None: unknown)
        self._pedal_changes = None        # ids of the pedal events changed since pedal_series (None: unknown)
        # the recording the timing was synced to, once applied (recording.SyncSession's record: session, way, offset)
        # - set in a step of its own (set_recording), so undo and redo take it back and bring it again
        self.recording = None
        self._events_end = None           # the last event's tick (None: to be looked for)
        self._timing_ids = None           # ids of the tempo, time signature and ramp events (None: not looked for)

    # ----- construction -----------------------------------------------------
    @classmethod
    def new_empty(cls, division=480):
        doc = cls()
        doc.division = division
        doc.layout = [("track", 0), ("track", 1)]
        doc.tracks = [TrackInfo(0), TrackInfo(0)]
        doc._plain(0, 0, META, bytes([smflib.META_TRACK_NAME]) + b"Tempo", 0)
        doc._plain(0, 0, META, bytes([smflib.META_TIMESIG, 4, 2, 24, 8]), 1)
        doc._plain(0, 0, META, tempo_payload(120.0), 2)
        doc._plain(1, 0, META, bytes([smflib.META_TRACK_NAME]) + b"Piano", 0)
        doc._plain(1, 0, MIDI, bytes([0xC0, 0]), 1)
        doc.running_status = True
        return doc

    @classmethod
    def from_song(cls, song, division=480):
        """
        A new document of a song Hand-thesia loaded (midi_loader.MidiSong - a PIG file, say, or notes made in
        memory): at 120 BPM, so a second is two beats; the right hand on a track and channel 1, the left on
        channel 2, each note with its hand and finger; the pedals with the right hand.
        """
        doc = cls.new_empty(division)
        doc.name = getattr(song, "title", None)
        per_s = division * 2
        doc.layout.append(("track", 2))
        doc.tracks.append(TrackInfo(0))
        doc._plain(1, 0, META, bytes([smflib.META_TRACK_NAME]) + b"Right hand", 0)
        doc._plain(2, 0, META, bytes([smflib.META_TRACK_NAME]) + b"Left hand", 0)
        doc._plain(2, 0, MIDI, bytes([0xC1, 0]), 1)
        doc._timing_ids = None
        doc.events = {e.id: e for e in doc.events.values()
                      if not (e.track == 1 and e.kind == META and e.payload[0] == smflib.META_TRACK_NAME
                              and e.payload[1:] == b"Piano")}
        for n in song.notes:
            left = n.hand == LEFT
            start = max(0, int(round(n.start * per_s)))
            doc._add(Note(next(doc._ids), 2 if left else 1, 1 if left else 0, n.pitch, start,
                          max(start + 1, int(round(n.end * per_s))), max(1, min(127, n.velocity)),
                          hand=n.hand, finger=getattr(n, "finger", None), gliss=bool(getattr(n, "gliss", False))))
        for t, c, v in getattr(song, "raw_controls", None) or []:
            doc._plain(1, max(0, int(round(t * per_s))), MIDI, bytes([0xB0, c & 0x7F, v & 0x7F]), NEW)
        return doc

    @classmethod
    def from_bytes(cls, data, path=None):
        doc = cls.from_smf(smflib.parse_lenient(data))
        doc.path = path
        return doc

    @classmethod
    def from_file(cls, path):
        """A MIDI file - or a MusicXML score, as the MIDI file it plays as (file_midi)."""
        return cls.from_bytes(file_midi(path), path)

    @classmethod
    def from_smf(cls, s):
        doc = cls()
        doc.fmt, doc.division, doc.header_extra, doc.trailing = s.fmt, s.division, s.header_extra, s.trailing
        doc.layout = list(s.layout)
        doc.running_status = s.uses_running_status
        doc.warnings = list(s.notes)
        for ti, tr in enumerate(s.tracks):
            doc.tracks.append(TrackInfo(tr.end_tick))
            open_ = {}                     # (channel, pitch) -> [(start, velocity, on pos, mark)] first in, first out
            pending = None                 # (pos, tick, payload, mark): the marker waiting for the next note-on
            for pos, (tick, kind, p) in enumerate(tr.events):
                if kind == META and p[0] == smflib.META_TEXT:
                    mark = parse_marker(p[1:])
                    if mark is not None:
                        if pending is not None:          # superseded (the reader keeps the last): an ordinary text
                            doc._plain(ti, pending[1], META, pending[2], pending[0])
                        pending = (pos, tick, p, mark)
                        continue
                if kind == MIDI:
                    st = p[0] & 0xF0
                    if st == 0x90 and p[2] > 0:
                        mark = pending[3] if pending else (None, None, False)
                        pending = None
                        open_.setdefault((p[0] & 0x0F, p[1]), []).append((tick, p[2], pos, mark))
                        continue
                    if st == 0x80 or st == 0x90:
                        q = open_.get((p[0] & 0x0F, p[1]))
                        if q:
                            start, vel, on_pos, (hand, finger, gliss) = q.pop(0)
                            doc._add(Note(next(doc._ids), ti, p[0] & 0x0F, p[1], start, tick, vel,
                                          off_velocity=p[2] if st == 0x80 else 0, off_status=st,
                                          hand=hand, finger=finger, gliss=gliss, on_pos=on_pos, off_pos=pos))
                            continue
                doc._plain(ti, tick, kind, p, pos)
            if pending is not None:
                doc._plain(ti, pending[1], META, pending[2], pending[0])
            for (ch, pitch), q in open_.items():               # never released: the track's end closes them
                for start, vel, on_pos, (hand, finger, gliss) in q:
                    doc._add(Note(next(doc._ids), ti, ch, pitch, start, max(start, tr.end_tick), vel,
                                  hand=hand, finger=finger, gliss=gliss, on_pos=on_pos, off_pos=NO_OFF))
        doc._read_ramps()
        return doc

    def _read_ramps(self):
        """Tempo ramps written by this editor: the steps inside each go (they're worked out again), the marker
        keeps only its mode."""
        markers = [e for e in self.events.values() if e.is_ramp]
        if not markers:
            return
        tempos = {}
        for e in self.events.values():
            if e.is_tempo:
                tempos.setdefault(e.track, []).append(e)
        for m in markers:
            mode, end = tempolib.parse_marker(m.payload)
            if end is not None:
                for e in tempos.get(m.track, ()):
                    if m.tick < e.tick < end:
                        self.events.pop(e.id, None)
            self.events[m.id] = replace(m, payload=tempolib.marker_payload(mode))

    def _add(self, note):
        self.notes[note.id] = note
        self._note_changes = None

    def _plain(self, track, tick, kind, payload, pos):
        e = Event(next(self._ids), track, tick, kind, bytes(payload), pos)
        self.events[e.id] = e
        self._timing_ids = None
        return e

    def new_id(self):
        return next(self._ids)

    # ----- names -------------------------------------------------------------
    @property
    def title(self):
        p = self.project_path or self.path
        return os.path.splitext(os.path.basename(p))[0] if p else (self.name or "Untitled")

    @property
    def ppq(self):
        return ppq_of(self.division)

    def track_name(self, ti):
        def make():
            names = {}
            for e in self._sorted_events(lambda e: e.kind == META and e.payload[0] == smflib.META_TRACK_NAME):
                names.setdefault(e.track, display_text(e.payload[1:]))
            return names
        return self._cached("track_names", self.names_rev, make).get(ti) or f"Track {ti + 1}"

    # ----- transactions and undo ----------------------------------------------
    @property
    def in_transaction(self):
        return self._tx is not None

    def begin(self, label):
        if self._tx is None:
            self._tx = {"label": label, "notes": {}, "events": {}, "tracks": {}, "structure": None, "depth": 1}
        else:
            self._tx["depth"] += 1

    def relabel(self, label):
        if self._tx is not None:
            self._tx["label"] = label

    def commit(self):
        """End the transaction; returns its Edit (None if nothing changed)."""
        tx = self._tx
        if tx is None:
            return None
        tx["depth"] -= 1
        if tx["depth"] > 0:
            return None
        self._tx = None
        if len(tx["notes"]) + len(tx["events"]) > BULK_FREEZE:
            with _bulk():
                return self._commit(tx)
        return self._commit(tx)

    def _commit(self, tx):
        cur = self.notes
        txn = tx["notes"]
        moved = tx.get("moved")
        if moved and moved[1:] != (0, 0) and len(moved[0]) == len(txn):
            # only moves, all alike and somewhere: every one of them changed - paired without a look
            notes = dict(zip(txn, zip(txn.values(), map(cur.get, txn))))
        else:
            # (what's moved differs in its start, pitch or end: told apart without comparing every field - a
            # performance's 25,000 moved took 20-90 ms here)
            notes = {i: (old, new) for i, old in txn.items()
                     if (new := cur.get(i)) is not old and (old is None or new is None or old.start != new.start
                                                            or old.pitch != new.pitch or old.end != new.end
                                                            or old != new)}
        events = {i: (old, new) for i, old in tx["events"].items()
                  if (new := self.events.get(i)) is not old and old != new}
        tracks = {i: (old, self.tracks[i].end_tick) for i, old in tx["tracks"].items()
                  if old != self.tracks[i].end_tick}
        structure = (tx["structure"], self._structure()) if tx["structure"] not in (None, self._structure()) else None
        recording = (tx["recording"], self.recording) if tx.get("recording", self.recording) is not self.recording \
            else None
        if not notes and not events and not tracks and structure is None and recording is None:
            return None
        edit = Edit(tx["label"], notes, events, tracks, structure, recording=recording)
        if moved and moved[1:] != (0, 0) and len(moved[0]) == len(notes) and moved[0] == notes.keys():
            edit.moved = moved[1:]
        self.undo_stack.append(edit)
        del self.undo_stack[:-UNDO_LIMIT]
        self.redo_stack.clear()
        return edit

    def cancel(self):
        """Undo whatever the open transaction changed, and close it."""
        tx = self._tx
        if tx is None:
            return
        self._tx = None
        self._apply(Edit(tx["label"], {i: (old, self.notes.get(i)) for i, old in tx["notes"].items()},
                         {i: (old, self.events.get(i)) for i, old in tx["events"].items()},
                         {i: (old, self.tracks[i].end_tick) for i, old in tx["tracks"].items()},
                         (tx["structure"], self._structure()) if tx["structure"] is not None else None,
                         recording=(tx["recording"], self.recording) if "recording" in tx else None), back=True)

    def _auto(self):
        if self._tx is None:
            self.begin("Edit")
            return True
        return False

    def put_note(self, note):
        auto = self._auto()
        self._tx["notes"].setdefault(note.id, self.notes.get(note.id))
        self._tx["moved"] = False
        self.notes[note.id] = note
        self._touched_notes((note.id,))
        if auto:
            self.commit()

    def put_notes(self, notes, fields=None):
        """
        put_note for many notes at once (a selection changed): the bookkeeping done once for them all. `fields`:
        the only ones of INDEX_FIELDS that changed, if known (a selection resized: "start" or "end") - the note index
        then updated in just those (NoteIndex.updated) rather than patched note by note or made anew.
        """
        notes = list(notes)
        if not notes:
            return
        auto = self._auto()
        self._tx["moved"] = False
        ids = self._put_all(notes)
        got = self._cache.get("index")
        ix = None
        if fields and got is not None and got[0] == self.notes_rev and self._note_changes is not None \
                and not self._note_changes:
            ix = got[1].updated(np.fromiter(ids, np.int64, len(ids)), self.notes, fields)
        if ix is None:
            self._touched_notes(ids)
        else:
            self.notes_rev += 1
            self.version += 1
            self._cache["index"] = (self.notes_rev, ix)
        if auto:
            self.commit()

    def _put_all(self, notes):
        """The notes in, the transaction holding what they replace; their ids."""
        tx, cur = self._tx["notes"], self.notes
        ids = [n.id for n in notes]
        if tx:
            tx.update({i: cur.get(i) for i in ids if i not in tx})
        else:
            tx.update(zip(ids, map(cur.get, ids)))
        cur.update(zip(ids, notes))
        return ids

    def move_notes(self, moved, dt, dp):
        """
        Put `moved` - notes each dt ticks and dp semitones from where the document has it (notes_moved) - at once:
        the bookkeeping done once, and the note index shifted by numpy rather than patched note by note or made
        anew. Moving a performance's 25,000 notes took ~250 ms; a step that's only moves is undone and redone the
        same way (Edit.moved).
        """
        moved = list(moved)
        if not moved:
            return
        auto = self._auto()
        tx = self._tx
        was = tx.get("moved")
        ids = self._put_all(moved)
        if was is None and len(tx["notes"]) == len(ids):          # (the step's first change)
            tx["moved"] = (set(ids), dt, dp)
        elif was and len(was[0]) == len(ids) and was[0] == set(ids):
            tx["moved"] = (was[0], was[1] + dt, was[2] + dp)
        else:
            tx["moved"] = False
        self._shift_index(ids, dt, dp)
        if auto:
            self.commit()

    def _shift_index(self, ids, dt, dp):
        """Notes `ids` moved (dt, dp): the note index shifted with them if it's up to date, else patched later."""
        got = self._cache.get("index")
        ix = None
        if got is not None and got[0] == self.notes_rev and self._note_changes is not None and not self._note_changes:
            ix = got[1].shifted(np.fromiter(ids, np.int64, len(ids)), dt, dp, self.notes)
        if ix is None:
            self._touched_notes(ids)
            return
        self.notes_rev += 1
        self.version += 1
        self._cache["index"] = (self.notes_rev, ix)

    def remove_note(self, nid):
        if nid not in self.notes:
            return
        auto = self._auto()
        self._tx["notes"].setdefault(nid, self.notes.get(nid))
        self._tx["moved"] = False
        del self.notes[nid]
        self._touched_notes((nid,))
        if auto:
            self.commit()

    def remove_notes(self, ids):
        """remove_note for many notes at once (a selection deleted): the bookkeeping done once for them all."""
        cur = self.notes
        ids = [i for i in ids if i in cur]
        if not ids:
            return
        auto = self._auto()
        tx = self._tx["notes"]
        tx.update({i: cur[i] for i in ids if i not in tx})
        self._tx["moved"] = False
        for i in ids:
            del cur[i]
        self._touched_notes(ids)
        if auto:
            self.commit()

    def set_recording(self, record):
        """The synced recording's record (or None), as part of the open step (one of its own if none is open)."""
        auto = self._auto()
        self._tx.setdefault("recording", self.recording)
        self.recording = record
        self.version += 1
        if auto:
            self.commit()

    def put_event(self, ev):
        auto = self._auto()
        old = self.events.get(ev.id)
        self._tx["events"].setdefault(ev.id, old)
        self.events[ev.id] = ev
        self._touched_events(old, ev)
        if auto:
            self.commit()

    def remove_event(self, eid):
        old = self.events.get(eid)
        if old is None:
            return
        auto = self._auto()
        self._tx["events"].setdefault(eid, old)
        del self.events[eid]
        self._touched_events(old, None)
        if auto:
            self.commit()

    def add_track(self, name=None):
        """A new, empty track after the others - an edit like any other (undoable) - named `name` (bytes or str)
        if given; its index. A format 0 file becomes format 1 (one track is all format 0 can hold)."""
        auto = self._auto()
        if self._tx["structure"] is None:
            self._tx["structure"] = self._structure()
        ti = len(self.tracks)
        self.tracks.append(TrackInfo(0))
        self.layout.append(("track", ti))
        if self.fmt == 0:
            self.fmt = 1
        self.version += 1
        if name:
            raw = name if isinstance(name, bytes) else name.encode("latin-1", "replace")
            self.put_event(Event(self.new_id(), ti, 0, META, bytes([smflib.META_TRACK_NAME]) + raw))
        if auto:
            self.commit()
        return ti

    def _structure(self):
        return self.fmt, tuple(self.layout), len(self.tracks)

    def set_track_end(self, ti, tick):
        """Move track ti's end-of-track (an edit like any other: undoable)."""
        tick = int(tick)
        if self.tracks[ti].end_tick == tick:
            return
        auto = self._auto()
        self._tx["tracks"].setdefault(ti, self.tracks[ti].end_tick)
        self.tracks[ti].end_tick = tick
        self.version += 1
        if auto:
            self.commit()

    def _touched_notes(self, ids):
        self.notes_rev += 1
        self.version += 1
        self._notes_changed(ids)

    def _notes_changed(self, ids):
        """Remember which notes changed, for the index (NoteIndex.patched)."""
        ch = self._note_changes
        if ch is not None:
            ch.update(ids)
            if len(ch) > INDEX_PATCH_MAX:
                self._note_changes = None             # (so many: the index is made anew)

    def _touched_events(self, a, b):
        self.events_rev += 1
        self.version += 1
        if any(e is not None and e.is_timing for e in (a, b)):
            self.timing_rev += 1
            self._timing_moved(a, b)
        if _is_pedal(a) or _is_pedal(b):
            self.pedals_rev += 1
            self._pedals_changed((b or a).id)
        if _names_event(a) or _names_event(b):
            self.names_rev += 1
        self._event_moved(a, b)

    def _event_moved(self, a, b):
        """Keep the last event's tick (end_tick) up to date: event `a` now `b` - looked for again (every event) only
        when the last one went or moved back."""
        end = self._events_end
        if end is None:
            return
        if a is not None and a.tick >= end:
            self._events_end = None if b is None or b.tick < end else b.tick
        elif b is not None and b.tick > end:
            self._events_end = b.tick

    def _pedals_changed(self, *ids):
        """Remember which pedal events changed, for the pedal series (_patched_pedals)."""
        ch = self._pedal_changes
        if ch is not None:
            ch.update(ids)
            if len(ch) > PEDAL_PATCH_MAX:
                self._pedal_changes = None

    def _timing_moved(self, old, new):
        """Keep the timing events' ids (timing_events) up to date: `old` gone, `new` (now in the document) there."""
        ids = self._timing_ids
        if ids is not None:
            if old is not None:
                ids.discard(old.id)
            if new is not None and new.is_timing and self.events.get(new.id) is new:
                ids.add(new.id)

    def _apply(self, edit, back):
        if edit.recording is not None:
            self.recording = edit.recording[0 if back else 1]
            if not (edit.notes or edit.events or edit.tracks or edit.structure is not None):
                self.version += 1
                return
        if edit.structure is not None and not back:
            self._set_structure(edit.structure[1])           # (tracks first: what follows may be in them)
        if edit.moved is not None and edit.notes:
            # notes moved alike: back (or again) at once, the index shifted with them
            self.notes.update((nid, old if back else new) for nid, (old, new) in edit.notes.items())
            dt, dp = edit.moved
            self._shift_index(list(edit.notes), -dt if back else dt, -dp if back else dp)
            if not edit.events and not edit.tracks and edit.structure is None:
                self.version += 1
                return
            edit = replace(edit, notes={}, moved=None)       # (the rest as any step's)
        for nid, (old, new) in edit.notes.items():
            v = old if back else new
            if v is None:
                self.notes.pop(nid, None)
            else:
                self.notes[nid] = v
        timing = pedals = names = False
        for eid, (old, new) in edit.events.items():
            v = old if back else new
            was = new if back else old
            if _is_pedal(old) or _is_pedal(new):
                pedals = True
                self._pedals_changed(eid)
            names = names or _names_event(old) or _names_event(new)
            self._event_moved(was, v)
            if v is None:
                self.events.pop(eid, None)
            else:
                self.events[eid] = v
            if any(e is not None and e.is_timing for e in (old, new)):
                timing = True
                self._timing_moved(was, v)
        for ti, (old, new) in edit.tracks.items():
            self.tracks[ti].end_tick = old if back else new
        if edit.structure is not None and back:
            self._set_structure(edit.structure[0])           # (tracks last: they're empty again by now)
        if edit.notes:
            self.notes_rev += 1
            self._notes_changed(edit.notes)
        if edit.events:
            self.events_rev += 1
        if timing:
            self.timing_rev += 1
        if pedals:
            self.pedals_rev += 1
        if names:
            self.names_rev += 1
        self.version += 1

    def _set_structure(self, s):
        self.fmt, layout, n = s
        self.layout = list(layout)
        del self.tracks[n:]
        while len(self.tracks) < n:
            self.tracks.append(TrackInfo(0))

    def undo(self):
        if self._tx is not None or not self.undo_stack:
            return None
        e = self.undo_stack.pop()
        self._apply(e, back=True)
        self.redo_stack.append(e)
        return e

    def redo(self):
        if self._tx is not None or not self.redo_stack:
            return None
        e = self.redo_stack.pop()
        self._apply(e, back=False)
        self.undo_stack.append(e)
        return e

    @property
    def dirty(self):
        return (self.undo_stack[-1] if self.undo_stack else None) is not self._saved_at

    def mark_saved(self):
        self._saved_at = self.undo_stack[-1] if self.undo_stack else None

    # ----- derived data (cached) ------------------------------------------------
    def _cached(self, key, rev, make):
        got = self._cache.get(key)
        if got is None or got[0] != rev:
            got = self._cache[key] = (rev, make())
        return got[1]

    def index(self) -> NoteIndex:
        def make():
            old = self._cache.get("index")
            changed, self._note_changes = self._note_changes, set()
            # (more than an eighth of the notes changed - moving them all, say: made anew, which is then quicker)
            if old is not None and changed is not None and len(changed) <= max(INDEX_INSERT_MAX, len(self.notes) // 8):
                return old[1].patched(changed, self.notes)
            return NoteIndex(self.notes.values())
        return self._cached("index", self.notes_rev, make)

    def track_programs(self):
        """{track: its first program} (by time, then by its place in the track) - one pass, no sorting: a
        performance has tens of thousands of pedal events; made again only when a program change changes."""
        def make():
            first = {}
            for e in self.events.values():
                if e.kind == MIDI and e.payload[0] & 0xF0 == 0xC0:
                    k = (e.tick, e.pos)
                    if e.track not in first or k < first[e.track][0]:
                        first[e.track] = (k, e.payload[1])
            return {t: p for t, (_, p) in first.items()}
        return self._cached("programs", self.names_rev, make)

    def warm(self):
        """
        What the editor's first frames would otherwise make - the note index, the pedals, what the planner and the
        hands are sent, the tracks' names and programs - made now, when a file is opened (a pause anyway): in the
        first frame, a performance's took 100-150 ms.
        """
        self.index()
        self.pedal_series()
        self.planner_columns()
        self.track_name(0)
        self.track_programs()
        self.end_tick()

    def planner_columns(self):
        """
        The notes but drums, in time order, as columns: {id, pitch, start, end (s), velocity, track, hand
        (HAND_CODE), finger (0: none), gliss} - what the planner (fingerjob.suggest) and the hands (handsjob.build)
        are sent after every edit: made from the index's arrays (note by note, a performance's 25,000 took 25-50 ms)
        and quick to pickle to their worker (25,000 tuples held the interpreter 10-20 ms more).
        """
        def make():
            ix = self.index()
            keep = ix.channel != DRUM_CHANNEL
            tm = self.tempo_map()
            return {"id": ix.ids[keep], "pitch": ix.pitch[keep], "start": tm.to_seconds(ix.start[keep]),
                    "end": tm.to_seconds(ix.end[keep]), "velocity": ix.velocity[keep], "track": ix.track[keep],
                    "hand": ix.hand[keep], "finger": ix.finger[keep], "gliss": ix.gliss[keep]}
        return self._cached("planner_columns", (self.notes_rev, self.timing_rev), make)

    def _sorted_events(self, pred):
        evs = [e for e in self.events.values() if pred(e)]
        evs.sort(key=lambda e: (e.tick, e.track, e.pos if e.pos >= 0 else NEW_POS + e.id))
        return evs

    def timing_events(self):
        """The tempo, time signature and ramp events (unordered) - kept apart: what's worked out from them again
        when the tempo is dragged needn't look through a performance's 70,000 pedal events every frame."""
        def make():
            if self._timing_ids is None:
                self._timing_ids = {e.id for e in self.events.values() if e.is_timing}
            return [self.events[i] for i in self._timing_ids]
        return self._cached("timing_events", self.timing_rev, make)

    def _sorted_timing(self, pred):
        evs = [e for e in self.timing_events() if pred(e)]
        evs.sort(key=lambda e: (e.tick, e.track, e.pos if e.pos >= 0 else NEW_POS + e.id))
        return evs

    def tempo_events(self):
        return self._cached("tempo_events", self.timing_rev, lambda: self._sorted_timing(lambda e: e.is_tempo))

    def tempo_map(self) -> TempoMap:
        """Ticks <-> seconds, ramps (tempo.py) played as the steps they're written as."""
        return self._cached("tempo", self.timing_rev, lambda: TempoMap(self.division, tempolib.expanded(self)))

    def meter_map(self) -> MeterMap:
        def make():
            sigs = [(e.tick, e.payload[1], 2 ** e.payload[2])
                    for e in self._sorted_timing(lambda e: e.is_timesig) if e.payload[2] < 8]
            return MeterMap(self.ppq, sigs)
        return self._cached("meter", self.timing_rev, make)

    def pedal_series(self):
        """
        {(channel, controller): (ticks array, values array, ids)} for the pedals (64, 66, 67), in time order - after
        an edit, the series patched with the pedal events it changed (_patched_pedals) rather than made anew.
        """
        def make():
            old = self._cache.get("pedal_arrays")
            changed, self._pedal_changes = self._pedal_changes, set()
            if old is not None and changed is not None:
                full = _patched_pedals(old, changed, self.events) if changed else old
            else:
                full = _pedal_arrays(self.events.values())
            self._cache["pedal_arrays"] = full
            return {k: (t, v, i.tolist()) for k, (t, v, i, _, _) in full.items()}
        return self._cached("pedals", self.pedals_rev, make)

    def channel_counts(self):
        def make():
            ch = self.index().channel
            return Counter({c: int(k) for c, k in enumerate(np.bincount(ch.astype(np.int64), minlength=16)) if k})
        return self._cached("channels", self.notes_rev, make)

    def end_tick(self):
        """The last tick anything happens at."""
        def make():
            ix = self.index()
            last = int(ix.end.max()) if len(ix.end) else 0
            if self._events_end is None:
                self._events_end = max((e.tick for e in self.events.values()), default=0)
            return max(last, self._events_end)
        return self._cached("end", self.version, make)

    def pitch_range(self):
        ix = self.index()
        if not len(ix.pitch):
            return (48, 72)
        return int(ix.pitch.min()), int(ix.pitch.max())

    def track_for_channel(self, channel):
        """The track new events on this channel go to: the one with most of its notes (else the busiest)."""
        counts = Counter(n.track for n in self.notes.values() if n.channel == channel)
        if not counts:
            counts = Counter(n.track for n in self.notes.values())
        if counts:
            return counts.most_common(1)[0][0]
        for ti in range(len(self.tracks)):
            if any(e.track == ti and e.kind == MIDI for e in self.events.values()):
                return ti
        if not self.tracks:
            self.tracks.append(TrackInfo(0))
            self.layout.append(("track", 0))
        return len(self.tracks) - 1

    def tempo_track(self):
        evs = self.tempo_events()
        return evs[0].track if evs else 0

    def release_style(self):
        """(status, velocity) for new notes' note-offs: what the file mostly uses."""
        c = Counter(n.off_status for n in self.notes.values() if n.off_pos != NO_OFF)
        if c and c.most_common(1)[0][0] == 0x80:
            vels = Counter(n.off_velocity for n in self.notes.values() if n.off_status == 0x80)
            return 0x80, vels.most_common(1)[0][0]
        return (0x90, 0) if c else (0x80, 64)

    # ----- export -------------------------------------------------------------
    def build_smf(self):
        """(Smf, ExportReport): the document as a MIDI file, every note's fingering marker before its note-on."""
        report = ExportReport()
        per_track = [[] for _ in self.tracks]
        stray_ids = []
        keys = tempolib.keyframes(self)
        ramp_end = {}
        for i, k in enumerate(keys):
            if k.marker is not None:
                ramp_end[k.marker.id] = keys[i + 1].tick if i + 1 < len(keys) else k.tick
                if i + 1 < len(keys):
                    for j, (t, us) in enumerate(tempolib.ramp_steps(k, keys[i + 1], self.ppq)):
                        per_track[k.event.track].append(((t, 1, 3 * NEW_POS + j, 0, 0), META,
                                                         bytes([smflib.META_TEMPO]) + us.to_bytes(3, "big"), None, None))
        for e in self.events.values():
            key = (e.tick, 1, e.pos if e.pos >= 0 else NEW_POS + e.id, 0, 0)
            tag = "stray" if (e.kind == META and e.payload[0] == smflib.META_TEXT
                              and parse_marker(e.payload[1:]) is not None) else None
            payload = e.payload
            if e.kind == META and e.is_ramp:
                payload = tempolib.file_marker_payload(tempolib.parse_marker(e.payload)[0], ramp_end.get(e.id, e.tick))
            per_track[e.track].append((key, e.kind, payload, tag, e.id))
        for n in self.notes.values():
            items = per_track[n.track]
            base = (n.start, 1, n.on_pos, 0) if n.on_pos >= 0 else (n.start, 2, n.pitch, n.id)
            mk = marker_bytes(n.hand, n.finger, n.gliss)
            if mk:
                items.append((base + (0,), META, bytes([smflib.META_TEXT]) + mk, "mark", None))
                report.marked += 1
            items.append((base + (1,), MIDI, bytes([0x90 | n.channel, n.pitch, n.velocity]),
                          "on_marked" if mk else "on", None))
            if n.off_pos != NO_OFF:
                key = (n.end, 1, n.off_pos, 0, 0) if n.off_pos >= 0 else (n.end, 0, n.pitch, n.id, 0)
                off = bytes([n.off_status | n.channel, n.pitch, n.off_velocity if n.off_status == 0x80 else 0])
                items.append((key, MIDI, off, None, None))
        tracks = []
        for ti, items in enumerate(per_track):
            items.sort(key=lambda it: it[0])
            out = []
            out_ids = {}                   # index in `out` -> event id, for the marker-like texts
            strays = []                    # indices in `out` of marker-like texts since the last note-on
            for key, kind, payload, tag, eid in items:
                if tag == "on":
                    # a note-on without its own marker: the reader would hand it a waiting stray
                    for k in strays:
                        out[k] = None
                        report.dropped_markers += 1
                        stray_ids.append(out_ids[k])
                    strays = []
                elif tag == "on_marked":
                    strays = []            # (its own marker, right before it, wins)
                if tag == "stray":
                    strays.append(len(out))
                    out_ids[len(out)] = eid
                out.append((key[0], kind, payload))
            out = [ev for ev in out if ev is not None]
            last = out[-1][0] if out else 0
            tracks.append(smflib.Track(out, max(self.tracks[ti].end_tick, last)))
        s = smflib.Smf(fmt=self.fmt, division=self.division, tracks=tracks,
                       layout=list(self.layout), header_extra=self.header_extra, trailing=self.trailing)
        report.dropped_ids = stray_ids
        return s, report

    def to_bytes(self):
        s, report = self.build_smf()
        return smflib.serialize(s, running_status=self.running_status), report

    def verify(self, data, report):
        """Problems (empty if none) found reading `data` back: every note, its fingering, every event."""
        problems = []
        try:
            back = Document.from_bytes(data)
        except Exception as exc:
            return [f"the written file can't be read back ({exc})"]

        def ons(d):
            return Counter((n.track, n.channel, n.pitch, n.start, n.velocity, n.hand, n.finger, n.gliss)
                           for n in d.notes.values())

        def offs(d):
            return Counter((n.track, n.channel, n.pitch, n.end, n.off_status, n.off_velocity)
                           for n in d.notes.values() if n.off_pos != NO_OFF)

        def evs(d, skip=()):
            return Counter((e.track, e.tick, e.kind, e.payload) for e in d.events.values() if e.id not in skip)

        a, b = ons(self), ons(back)
        if a != b:
            lost = sum(((a - b)).values())
            fing = sum(1 for k in (a - b) if k[5] or k[6] or k[7])
            problems.append(f"{lost} note(s) didn't come back as written" +
                            (f" ({fing} with fingering)" if fing else ""))
        if offs(self) != offs(back):
            problems.append("some note endings didn't come back as written")
        if evs(self, set(report.dropped_ids)) != evs(back):
            problems.append("some non-note events didn't come back as written")
        return problems

    def export(self, path):
        """Write the MIDI file to `path` (atomically), checked by reading it back. Returns the ExportReport."""
        data, report = self.to_bytes()
        problems = self.verify(data, report)
        if problems:
            raise ExportError("Export cancelled - nothing was written: " + "; ".join(problems) + ".")
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(data)
        os.replace(tmp, path)
        return report

    # ----- seconds ------------------------------------------------------------
    def note_seconds(self, notes):
        """(onsets, offsets) in seconds for a list of notes."""
        tm = self.tempo_map()
        s = np.fromiter((n.start for n in notes), np.int64, len(notes))
        e = np.fromiter((n.end for n in notes), np.int64, len(notes))
        return tm.to_seconds(s), tm.to_seconds(e)

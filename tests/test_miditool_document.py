"""The document model: lossless round trips, and fingering that survives every edit and export."""
import os
import random

import pytest

from miditool_support import app, ht_read_markers  # noqa: F401
from miditool import smf
from miditool.document import (NEW, NO_OFF, Document, Event, ExportError, Note, marker_bytes, note_with,
                               notes_moved, notes_retimed, notes_with, parse_marker)
from miditool.smf import META, MIDI


def _events_by_track(data):
    s = smf.parse(data)
    return [[(t, k, p) for t, k, p in tr.events] for tr in s.tracks]


def test_marker_text_round_trip():
    for text in (b"F1", b"F5", b"R1", b"R5", b"L3", b"R", b"L", b"Rg", b"Lg"):
        assert marker_bytes(*parse_marker(text)) == text
    for text in (b"R6", b"X1", b"r1", b"", b"R12", b"Fg"):
        assert parse_marker(text) is None


def _edit_heavily(doc, seed=1):
    """Delete, move, stretch, re-pitch, re-channel, add notes; add pedal and tempo events."""
    rnd = random.Random(seed)
    ids = sorted(doc.notes)
    doc.begin("test edits")
    for nid in rnd.sample(ids, len(ids) // 10):
        doc.remove_note(nid)
    left = sorted(doc.notes)
    for nid in rnd.sample(left, len(left) // 5):
        n = doc.notes[nid]
        doc.put_note(note_with(n, start=n.start + 7, end=n.end + 20))
    for nid in rnd.sample(left, len(left) // 10):
        n = doc.notes[nid]
        doc.put_note(note_with(n, pitch=min(127, n.pitch + 1), velocity=max(1, n.velocity - 5)))
    tr = next(iter(doc.notes.values())).track
    for k in range(50):
        doc.put_note(Note(doc.new_id(), tr, 0, 60 + k % 12, 1000 + 240 * k, 1200 + 240 * k, 70))
    doc.put_note(Note(doc.new_id(), tr, 0, 64, 5000, 5400, 80, hand="R", finger=3))
    doc.put_event(Event(doc.new_id(), tr, 3000, MIDI, bytes([0xB0, 64, 127])))
    doc.put_event(Event(doc.new_id(), 0, 4000, META, bytes([0x51, 0x07, 0xA1, 0x20])))
    doc.commit()


def test_stray_marker_never_fingers_another_note():
    # a marker with no note after it (the track's end), then a note added after it
    doc = Document.new_empty()
    doc._plain(1, 100, META, b"\x01R4", 50)
    doc.put_note(Note(doc.new_id(), 1, 0, 60, 200, 300, 80))
    data, rep = doc.to_bytes()
    assert rep.dropped_markers == 1
    back = Document.from_bytes(data)
    assert all(not n.has_fingering for n in back.notes.values())
    assert doc.verify(data, rep) == []


def test_export_refuses_to_write_a_lossy_file(tmp_path, monkeypatch):
    doc = Document.new_empty()
    doc.put_note(Note(doc.new_id(), 1, 0, 60, 0, 480, 80, hand="R", finger=2))
    original = Document.build_smf

    def lossy(self):
        s, rep = original(self)
        for tr in s.tracks:                       # a writer that forgets the markers
            tr.events = [e for e in tr.events if not (e[1] == META and e[2][:1] == b"\x01")]
        return s, rep
    monkeypatch.setattr(Document, "build_smf", lossy)
    out = os.path.join(tmp_path, "x.mid")
    with pytest.raises(ExportError):
        doc.export(out)
    assert not os.path.exists(out)


def test_unclosed_and_orphan_events_are_kept():
    # a note never released, and a note-off with no note: both come back as they were
    body = smf.encode_track([(0, MIDI, b"\x90\x3c\x40"), (10, MIDI, b"\x80\x40\x00"), (20, MIDI, b"\x90\x3e\x40")],
                            end_tick=100, running_status=False)
    data = b"MThd" + (6).to_bytes(4, "big") + b"\x00\x00\x00\x01\x01\xe0" + b"MTrk" + len(body).to_bytes(4, "big") + body
    doc = Document.from_bytes(data)
    assert len(doc.notes) == 2 and all(n.off_pos == NO_OFF for n in doc.notes.values())
    out, rep = doc.to_bytes()
    assert out == data


def _same_index(a, b):
    import numpy as np
    from miditool.document import INDEX_FIELDS
    assert [n.id for n in a.notes] == [n.id for n in b.notes] and all(x is y for x, y in zip(a.notes, b.notes))
    for f, _, _ in INDEX_FIELDS:
        assert np.array_equal(getattr(a, f), getattr(b, f)) and getattr(a, f).dtype == getattr(b, f).dtype, f
    assert a.max_len >= b.max_len and a.pos == b.pos


@pytest.mark.parametrize("seed", [0, 1])
def test_the_index_is_patched_through_edits_undo_and_redo(seed):
    """A few notes changed: the index (NoteIndex) is patched rather than made anew - and always the same as anew."""
    from miditool.document import NoteIndex
    rnd = random.Random(seed)
    doc = Document.new_empty()
    doc.begin("notes")
    for _ in range(400):
        s = rnd.randint(0, 20000)
        doc.put_note(Note(doc.new_id(), 1, rnd.randint(0, 3), rnd.randint(30, 90), s, s + rnd.randint(1, 900), 80))
    doc.commit()
    for _ in range(250):
        _same_index(doc.index(), NoteIndex(doc.notes.values()))
        ids, r = list(doc.notes), rnd.random()
        if r < 0.4:
            doc.begin("move")
            for i in rnd.sample(ids, rnd.randint(1, 5)):
                n, d = doc.notes[i], rnd.randint(-300, 300)
                doc.put_note(note_with(n, start=max(0, n.start + d), end=max(0, n.start + d) + n.length,
                                       pitch=n.pitch + rnd.choice([-1, 0, 1])))
            doc.commit()
        elif r < 0.55:
            doc.remove_note(rnd.choice(ids))
        elif r < 0.7:
            s = rnd.randint(0, 20000)
            doc.put_note(Note(doc.new_id(), 1, 0, rnd.randint(30, 90), s, s + 100, 70))
        elif r < 0.85 and len(doc.undo_stack) > 1:
            doc.undo()
        elif r < 0.95:
            doc.redo()
        else:
            doc.begin("velocities")                      # (more than INDEX_PATCH_MAX: made anew)
            for i in ids:
                doc.put_note(note_with(doc.notes[i], velocity=rnd.randint(1, 127)))
            doc.commit()


def test_a_drag_patches_the_index_and_keeps_what_it_didnt_touch(monkeypatch):
    """Dragging a note changes it every frame: the index was made anew each time (O(n log n) over a performance's
    25,000 notes - longer than the frame), the events looked through for the end. Patched now, and the events'
    part of the end (and the pedals, the programs) kept."""
    from miditool import document as D
    doc = Document.new_empty()
    doc.begin("notes")
    for k in range(2000):
        doc.put_note(Note(doc.new_id(), 1, k % 2, 40 + k % 40, 120 * k, 120 * k + 100, 80))
        doc.put_event(Event(doc.new_id(), 1, 120 * k, MIDI, bytes([0xB0, 64, 127 if k % 2 else 0])))
    doc.commit()
    doc.index(), doc.end_tick()
    pedals = doc.pedal_series()
    made = []
    plain = D.NoteIndex.__init__
    monkeypatch.setattr(D.NoteIndex, "__init__", lambda self, notes: (made.append(1), plain(self, notes))[1])
    n = doc.notes[next(iter(doc.notes))]
    doc.begin("drag")
    for k in range(30):
        doc.put_note(note_with(n, start=n.start + 7 * k, end=n.end + 7 * k, pitch=n.pitch + k % 3))
        assert doc.index().start[0] <= doc.index().start[-1]
        doc.end_tick()
    doc.commit()
    assert not made                                       # (patched every time)
    assert doc.pedal_series() is pedals and doc._events_end is not None
    tempo = next(e for e in doc.events.values() if e.is_tempo)
    doc.put_event(Event(tempo.id, tempo.track, tempo.tick, META, bytes([0x51, 7, 161, 32]), tempo.pos))
    assert doc.pedal_series() is pedals                   # (a tempo change isn't a pedal's)
    first = next(e for e in doc.events.values() if e.is_cc)
    doc.put_event(Event(first.id, first.track, first.tick, MIDI, bytes([0xB0, 64, 90]), first.pos))
    assert doc.pedal_series() is not pedals
    doc.undo()
    assert doc.pedal_series()[(0, 64)][1][0] == first.payload[2]


def test_a_note_is_a_light_immutable_value():
    """The editor's Note is a tuple of its fields (lighter than the frozen dataclass it was): equal to and hashed as
    any note with the same fields, never changed in place, its defaults and keywords as before, pickled whole - and
    changed copies come from note_with, which refuses a field there isn't."""
    import pickle
    a = Note(7, 1, 0, 60, 480, 960, 90, hand="R", finger=3)
    b = Note(7, 1, 0, 60, 480, 960, 90, 0, 0x90, "R", 3, False, NEW, NEW)
    assert a == b and hash(a) == hash(b) and len({a, b}) == 1 and a != note_with(a, velocity=91)
    assert (a.off_velocity, a.off_status, a.gliss, a.on_pos, a.off_pos) == (0, 0x90, False, NEW, NEW)
    assert a.length == 480 and a.has_fingering and a.marker == marker_bytes("R", 3)
    with pytest.raises(AttributeError):
        a.start = 0
    assert pickle.loads(pickle.dumps(a)) == a and type(pickle.loads(pickle.dumps(a))) is Note
    assert repr(a).startswith("Note(id=7, track=1")
    with pytest.raises(ValueError):
        note_with(a, beat=2)
    moved = note_with(a, start=500, end=980)
    assert (moved.start, moved.end, moved.on_pos, moved.off_pos, moved.finger) == (500, 980, NEW, NEW, 3)
    assert note_with(Note(1, 0, 0, 60, 0, 10, 80, off_pos=NO_OFF), track=2).off_pos == NO_OFF


def _random_notes(rnd, k, first_id=1):
    out = []
    for i in range(k):
        s = rnd.randint(0, 9000)
        out.append(Note(first_id + i, rnd.randint(0, 3), rnd.randint(0, 15), rnd.randint(20, 100), s,
                        s + rnd.randint(1, 500), rnd.randint(1, 127), rnd.randint(0, 64), rnd.choice([0x80, 0x90]),
                        rnd.choice([None, "R", "L"]), rnd.choice([None, 1, 2, 3, 4, 5]), rnd.random() < 0.1,
                        rnd.choice([NEW, 3, 17]), rnd.choice([NEW, NO_OFF, 5])))
    return out


def test_many_notes_are_made_and_put_at_once_as_one_by_one():
    """notes_with / notes_moved make exactly what note_with makes (a note moved in time or to another track placed
    anew in its track), and put_notes / remove_notes leave the document - and its undo and redo - as put_note and
    remove_note one by one would."""
    from miditool.document import NoteIndex
    rnd = random.Random(3)
    ns = _random_notes(rnd, 400)
    for dt, dp in ((0, 1), (5, 0), (-3, -2), (0, 0)):
        assert notes_moved(ns, dt, dp) == [note_with(n, start=n.start + dt, end=n.end + dt, pitch=n.pitch + dp)
                                           for n in ns]
    starts = [n.start + rnd.choice([0, 0, 4]) for n in ns]
    ends = [n.end + rnd.choice([0, 9]) for n in ns]
    tracks = [rnd.choice([n.track, 2]) for n in ns]
    fingers = [rnd.choice([None, 1, 5]) for _ in ns]
    for cols in ({"start": starts}, {"end": ends}, {"start": starts, "end": ends, "pitch": [60] * len(ns)},
                 {"track": tracks}, {"track": tracks, "on_pos": 7}, {"velocity": 64}, {"channel": 3},
                 {"hand": "L", "finger": fingers, "gliss": False}, {}):
        one = [note_with(n, **{f: (v[i] if isinstance(v, list) else v) for f, v in cols.items()})
               for i, n in enumerate(ns)]
        assert notes_with(ns, **cols) == one, cols
    a, b = Document.new_empty(), Document.new_empty()
    for doc in (a, b):
        doc.put_notes(ns) if doc is a else [doc.put_note(n) for n in ns]
        doc.index()
    changed = notes_with(ns[::3], velocity=9, hand="R")
    gone = [n.id for n in ns[1::7]]
    a.begin("bulk")
    a.put_notes(changed)
    a.remove_notes(gone + [10 ** 9])                      # (one that isn't there: left alone)
    ea = a.commit()
    b.begin("one by one")
    for n in changed:
        b.put_note(n)
    for i in gone:
        b.remove_note(i)
    eb = b.commit()
    assert a.notes == b.notes and ea.notes == eb.notes and ea.moved is None
    for step in ("undo", "redo", "undo"):
        getattr(a, step)()
        getattr(b, step)()
        assert a.notes == b.notes
        _same_index(a.index(), NoteIndex(a.notes.values()))


@pytest.mark.parametrize("seed", [0, 1])
def test_a_moved_selection_shifts_the_index_and_is_undone_the_same_way(seed, monkeypatch):
    """Moving many notes (Document.move_notes: nudging or dragging a selection) shifts the note index by numpy
    rather than patching it note by note or making it anew - all of them moved, or some (sorted again) - and
    undo / redo shift it back (Edit.moved): always the same as made anew."""
    from miditool import document as D
    rnd = random.Random(seed)
    doc = Document.new_empty()
    doc.put_notes(_random_notes(rnd, 3000))
    doc.index()
    made = []
    plain = D.NoteIndex.__init__
    monkeypatch.setattr(D.NoteIndex, "__init__", lambda self, notes: (made.append(1), plain(self, notes))[1])

    def check():
        _same_index(doc.index(), plain_index(doc))

    def plain_index(d):
        ix = D.NoteIndex.__new__(D.NoteIndex)
        plain(ix, d.notes.values())
        return ix
    every = list(doc.notes.values())
    doc.begin("Transpose")
    doc.move_notes(notes_moved(every, 120, 1), 120, 1)
    e1 = doc.commit()
    assert e1.moved == (120, 1) and len(e1.notes) == len(every)
    check()
    some = rnd.sample(list(doc.notes.values()), 500)
    doc.begin("Move notes")
    doc.move_notes(notes_moved(some, -60, -2), -60, -2)
    e2 = doc.commit()
    assert e2.moved == (-60, -2)
    check()
    # a drag: each step made from where the notes were, the index shifted from where they are; back where they
    # started, nothing's changed
    orig = {n.id: n for n in rnd.sample(list(doc.notes.values()), 1200)}
    before = dict(doc.notes)
    doc.begin("Move notes")
    was = (0, 0)
    for dt, dp in ((10, 0), (25, 1), (25, 1), (-5, 3), (0, 0)):
        doc.move_notes(notes_moved(list(orig.values()), dt, dp), dt - was[0], dp - was[1])
        was = (dt, dp)
        check()
    assert doc.commit() is None and doc.notes == before
    for step in ("undo", "undo", "redo", "redo", "undo"):
        getattr(doc, step)()
        check()
    assert not made                                       # (shifted every time, never made anew)
    # a move with other changes in the same step: undone note by note
    doc.begin("Move and more")
    doc.move_notes(notes_moved(every[:50], 7, 0), 7, 0)
    doc.put_note(note_with(doc.notes[every[60].id], velocity=3))
    e3 = doc.commit()
    assert e3.moved is None
    doc.undo()
    check()
    # the index not made since the last change: patched later instead, the same in the end
    doc.put_note(note_with(doc.notes[every[70].id], velocity=4))
    doc.begin("Move notes")
    doc.move_notes(notes_moved([doc.notes[n.id] for n in every[:900]], 3, 0), 3, 0)
    doc.commit()
    check()


def test_a_resized_selection_updates_the_index_in_what_changed(monkeypatch):
    """A selection resized (its ends, or its starts) sets just those in the note index (put_notes with `fields`,
    NoteIndex.updated) rather than making it anew - sorted again only when the starts moved; always the same as made
    anew, and undone as any step."""
    from miditool import document as D
    rnd = random.Random(4)
    doc = Document.new_empty()
    doc.put_notes(_random_notes(rnd, 2500))
    doc.index()
    made = []
    plain = D.NoteIndex.__init__
    monkeypatch.setattr(D.NoteIndex, "__init__", lambda self, notes: (made.append(1), plain(self, notes))[1])

    def check():
        fresh = D.NoteIndex.__new__(D.NoteIndex)
        plain(fresh, doc.notes.values())
        _same_index(doc.index(), fresh)
        made.clear()
    ns = rnd.sample(list(doc.notes.values()), 1500)
    ends = [n.end + rnd.choice([0, 30, 200]) for n in ns]
    assert notes_retimed(ns, ends=ends) == [note_with(n, end=e) for n, e in zip(ns, ends)]
    doc.begin("Note length")
    doc.put_notes(notes_retimed(ns, ends=ends), ("end",))
    doc.commit()
    assert not made
    check()
    ns = [doc.notes[n.id] for n in ns]
    starts = [max(0, min(n.end - 1, n.start + rnd.choice([-50, 0, 40]))) for n in ns]
    assert notes_retimed(ns, starts=starts) == [note_with(n, start=s) for n, s in zip(ns, starts)]
    doc.begin("Note start")
    doc.put_notes(notes_retimed(ns, starts=starts), ("start",))
    doc.commit()
    assert not made
    check()
    for step in ("undo", "undo", "redo"):
        getattr(doc, step)()
        check()


@pytest.mark.parametrize("seed", [0, 1])
def test_the_pedal_series_are_patched_through_edits_undo_and_redo(seed, monkeypatch):
    """A pedal drawn changes a few of a performance's 70,000 pedal events: the series (pedal_series) are patched with
    them rather than made anew from every event - and always the same as made anew. The track names and programs
    follow only what changes them (names_rev), and the last event's tick is kept up to date (end_tick)."""
    from miditool import document as D
    rnd = random.Random(seed)
    doc = Document.new_empty()
    doc.begin("pedals")
    for k in range(3000):
        doc.put_event(Event(doc.new_id(), rnd.randint(1, 2), rnd.randint(0, 50000), MIDI,
                            bytes([0xB0 | rnd.randint(0, 1), rnd.choice([64, 66, 67, 7]), rnd.randint(0, 127)]),
                            rnd.choice([D.NEW, k])))
    doc.commit()

    def anew():
        out = {}
        for e in sorted((e for e in doc.events.values() if e.is_cc and e.payload[1] in D.PEDAL_CCS),
                        key=lambda e: (e.tick, e.track, e.pos if e.pos >= 0 else D.NEW_POS + e.id)):
            out.setdefault((e.payload[0] & 0x0F, e.payload[1]), []).append((e.tick, e.payload[2], e.id))
        return out

    def same():
        got, want = doc.pedal_series(), anew()
        assert set(got) == set(want)
        for k, rows in want.items():
            t, v, ids = got[k]
            assert (t.tolist(), v.tolist(), ids) == tuple(list(c) for c in zip(*rows)), k
        assert doc.end_tick() == max([e.tick for e in doc.events.values()] + [0])
    same()
    made = []
    plain = D._pedal_arrays
    monkeypatch.setattr(D, "_pedal_arrays", lambda entries: (made.append(1), plain(entries))[1])
    names = doc.track_name(1), doc.names_rev
    for _ in range(120):
        evs = [e for e in doc.events.values() if e.is_cc]
        r = rnd.random()
        if r < 0.3:
            doc.begin("draw")
            for _ in range(rnd.randint(1, 6)):
                doc.put_event(Event(doc.new_id(), 1, rnd.randint(0, 52000), MIDI,
                                    bytes([0xB0, rnd.choice([64, 67]), rnd.randint(0, 127)]), D.NEW))
            for e in rnd.sample(evs, 3):
                doc.remove_event(e.id)
            doc.commit()
        elif r < 0.5:
            e = rnd.choice(evs)                            # (moved, re-valued - or no longer a pedal, or now one)
            doc.put_event(Event(e.id, e.track, max(0, e.tick + rnd.randint(-900, 900)), MIDI,
                                bytes([e.payload[0], rnd.choice([64, 66, 7]), rnd.randint(0, 127)]), e.pos))
        elif r < 0.6:
            doc.remove_event(max(evs, key=lambda e: e.tick).id)     # (the last event gone)
        elif r < 0.8 and len(doc.undo_stack) > 1:
            doc.undo()
        else:
            doc.redo()
        same()
        assert (doc.track_name(1), doc.names_rev) == names     # (no name or program among them)
    assert not made                                       # (patched every time)
    named = next(e for e in doc.events.values() if e.track == 1 and e.kind == META and e.payload[0] == 0x03)
    doc.put_event(Event(named.id, 1, named.tick, META, bytes([0x03]) + b"Piano right", named.pos))
    assert doc.names_rev != names[1] and doc.track_name(1) == "Piano right"
    doc.undo()
    assert doc.track_name(1) == names[0]


def test_the_timing_events_are_kept_apart_through_edits_undo_and_redo():
    """The tempo, time signature and ramp events (timing_events) follow every edit - so dragging the tempo works
    out the tempo map from them, not from all of a performance's 70,000 events, every frame."""
    from miditool import tempo as T
    from miditool.document import tempo_payload
    rnd = random.Random(2)
    doc = Document.new_empty()
    for _ in range(400):
        r, evs = rnd.random(), list(doc.events.values())
        if r < 0.3:
            doc.put_event(Event(doc.new_id(), 0, rnd.randint(0, 20000), META, tempo_payload(rnd.randint(40, 200))))
        elif r < 0.4:
            doc.put_event(Event(doc.new_id(), 0, rnd.randint(0, 20000), META,
                                T.marker_payload(rnd.choice([T.LINEAR, T.COSINE]))))
        elif r < 0.5:
            doc.put_event(Event(doc.new_id(), 1, rnd.randint(0, 20000), MIDI, bytes([0xB0, 64, rnd.randint(0, 127)])))
        elif r < 0.65 and evs:
            doc.remove_event(rnd.choice(evs).id)
        elif r < 0.75 and evs:                            # a tempo becomes a pedal, a pedal a tempo
            e = rnd.choice(evs)
            doc.put_event(Event(e.id, e.track, e.tick, MIDI, bytes([0xB0, 64, 5]), e.pos) if e.is_timing else
                          Event(e.id, e.track, e.tick, META, tempo_payload(99), e.pos))
        elif r < 0.88 and doc.undo_stack:
            doc.undo()
        else:
            doc.redo()
        assert {e.id for e in doc.timing_events()} == {e.id for e in doc.events.values() if e.is_timing}
        assert [e.id for e in doc.tempo_events()] == [e.id for e in doc._sorted_events(lambda e: e.is_tempo)]

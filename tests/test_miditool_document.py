"""The document model: lossless round trips, and fingering that survives every edit and export."""
import os
import random

import pytest

from miditool_support import app, ht_read_markers  # noqa: F401
from miditool import smf
from miditool.document import (NO_OFF, Document, Event, ExportError, Note, marker_bytes, note_with,
                               parse_marker)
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
    assert [n.id for n in a.notes] == [n.id for n in b.notes]
    for f in ("start", "end", "pitch", "channel", "velocity", "ids"):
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
    assert doc.pedal_series() is pedals and doc._cache["events_end"][0] == doc.events_rev
    tempo = next(e for e in doc.events.values() if e.is_tempo)
    doc.put_event(Event(tempo.id, tempo.track, tempo.tick, META, bytes([0x51, 7, 161, 32]), tempo.pos))
    assert doc.pedal_series() is pedals                   # (a tempo change isn't a pedal's)
    first = next(e for e in doc.events.values() if e.is_cc)
    doc.put_event(Event(first.id, first.track, first.tick, MIDI, bytes([0xB0, 64, 90]), first.pos))
    assert doc.pedal_series() is not pedals
    doc.undo()
    assert doc.pedal_series()[(0, 64)][1][0] == first.payload[2]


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

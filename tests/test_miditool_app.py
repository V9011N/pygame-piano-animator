"""The app driven like a user would: clicks, drags, keys, the wheel - headless (SDL's dummy video driver)."""
import os
import time

import pygame
import pytest

from miditool_support import app, cell, click, drag, ev, key, note_pos, pump, settle  # noqa: F401
from miditool.document import Document, Event, Note
from miditool.smf import META, MIDI


# --------------------------------------------------------------------------- #
def test_opens_straight_to_an_empty_roll(app):
    pump(app, 5)
    app.render()
    assert app.editor.doc.notes == {}
    labels = [b.label for b in app.buttons if b]
    assert labels[:3] == ["Open MIDI…", "Save Project…", "Export MIDI"]
    assert {"sel_left", "sel_right", "menu"} <= {b.action for b in app.buttons if b}
    shown = [b.rect for b in app.buttons if b] + [app.play_btn.rect, app.volume.rect]
    assert not any(a.colliderect(b) for i, a in enumerate(shown) for b in shown[i + 1:])     # (all fit)


def test_add_notes_by_double_click_and_draw(app):
    ed = app.editor
    pos = cell(ed, ed.ppq * 2, 64)
    click(app, pos)
    click(app, pos)                                    # double-click
    assert len(ed.doc.notes) == 1
    n = next(iter(ed.doc.notes.values()))
    assert n.pitch == 64 and n.start == ed.ppq * 2 and n.length == ed.ppq // 4   # snapped to 1/16
    # draw mode: click and drag to set the length
    key(app, pygame.K_p)
    a = cell(ed, ed.ppq * 4, 60)
    b = (int(ed.x_of(ed.ppq * 6)), a[1])
    drag(app, a, b)
    assert len(ed.doc.notes) == 2
    m = [x for x in ed.doc.notes.values() if x.pitch == 60][0]
    assert m.start == ed.ppq * 4 and m.end == ed.ppq * 6
    ed.doc.undo()
    assert len(ed.doc.notes) == 1


def test_move_resize_delete_undo(app):
    ed = app.editor
    doc = ed.doc
    doc.begin("setup")
    for k in range(4):
        doc.put_note(Note(doc.new_id(), 1, 0, 60 + k, ed.ppq * (1 + k), ed.ppq * (2 + k), 80))
    doc.commit()
    pump(app, 2)
    n = min(doc.notes.values(), key=lambda n: n.start)
    # move one beat right and two semitones up
    a = note_pos(ed, n, dx=int(ed.x_of(n.end) - ed.x_of(n.start)) // 2)
    b = (a[0] + int(ed.x_of(ed.ppq) - ed.x_of(0)), int(ed.y_of(n.pitch + 2.5)))
    drag(app, a, b)
    m = doc.notes[n.id]
    assert (m.start, m.pitch) == (n.start + ed.ppq, n.pitch + 2)
    # stretch it by dragging its right edge
    r = (int(ed.x_of(m.end)) - 2, int(ed.y_of(m.pitch + 0.5)))
    drag(app, r, (int(ed.x_of(m.end + ed.ppq)), r[1]))
    assert doc.notes[n.id].end == m.end + ed.ppq
    # rubber band over everything, delete, undo
    drag(app, (ed.roll.x + 3, ed.roll.y + 3), (ed.roll.right - 3, ed.roll.bottom - 3))
    assert ed.selection == set(doc.notes)
    key(app, pygame.K_DELETE)
    assert not doc.notes
    key(app, pygame.K_z, pygame.KMOD_CTRL)
    assert len(doc.notes) == 4


def test_a_big_selection_moves_all_at_once_and_back(app, monkeypatch):
    """Select all, then the arrows and a drag (Ctrl: copies) - the notes moved all at once (Document.move_notes:
    one by one, a performance's 25,000 took 250 ms), the note index shifted with them rather than made anew - and
    undo brings them back."""
    import random
    from miditool import document as D
    ed, doc = app.editor, app.editor.doc
    rnd = random.Random(5)
    doc.begin("setup")
    for _ in range(600):
        s = ed.ppq * rnd.randint(0, 12) // 4
        doc.put_note(Note(doc.new_id(), 1, rnd.randint(0, 1), rnd.randint(57, 66), s, s + ed.ppq // 4, 80))
    doc.commit()
    pump(app, 2)
    before = dict(doc.notes)

    def same_index():
        ix, fresh = doc.index(), D.NoteIndex(doc.notes.values())
        assert [n.id for n in ix.notes] == [n.id for n in fresh.notes]
        for f, _, _ in D.INDEX_FIELDS:
            assert (getattr(ix, f) == getattr(fresh, f)).all(), f
    key(app, pygame.K_a, pygame.KMOD_CTRL)
    assert ed.selection == set(doc.notes)
    key(app, pygame.K_UP)
    key(app, pygame.K_RIGHT)
    step = doc.undo_stack[-1].moved[0]
    assert doc.undo_stack[-2].moved == (0, 1) and step > 0
    assert all((doc.notes[i].pitch, doc.notes[i].start) == (n.pitch + 1, n.start + step) for i, n in before.items())
    same_index()
    # one of them dragged a beat right: the whole selection goes
    now = dict(doc.notes)
    n = min(now.values(), key=lambda n: (n.start, abs(n.pitch - 61)))
    a = note_pos(ed, n)
    assert ed.note_at(a) is not None
    drag(app, a, (a[0] + int(ed.x_of(ed.ppq) - ed.x_of(0)), a[1]))
    assert doc.undo_stack[-1].moved == (ed.ppq, 0)
    assert all(doc.notes[i].start == m.start + ed.ppq and doc.notes[i].pitch == m.pitch for i, m in now.items())
    same_index()
    for _ in range(3):
        key(app, pygame.K_z, pygame.KMOD_CTRL)
        same_index()
    assert doc.notes == before
    # Ctrl+drag: copies of them all, moved; the first ones stay
    pump(app, 2)
    key(app, pygame.K_a, pygame.KMOD_CTRL)
    n = min(before.values(), key=lambda n: (n.start, abs(n.pitch - 61)))
    a = note_pos(ed, n)
    monkeypatch.setattr(pygame.key, "get_mods", lambda: pygame.KMOD_CTRL)
    drag(app, a, (a[0] + int(ed.x_of(ed.ppq) - ed.x_of(0)), a[1]))
    monkeypatch.setattr(pygame.key, "get_mods", lambda: 0)
    assert len(doc.notes) == 2 * len(before) and all(doc.notes[i] == m for i, m in before.items())
    copies = [m for i, m in doc.notes.items() if i not in before]
    assert sorted((m.start, m.pitch) for m in copies) == sorted((m.start + ed.ppq, m.pitch) for m in before.values())
    same_index()
    key(app, pygame.K_z, pygame.KMOD_CTRL)
    assert doc.notes == before
    same_index()


def test_the_planner_and_the_hands_get_what_they_got_note_by_note(app):
    """What the planner and the hands are sent after every edit comes as columns from the note index now
    (Document.planner_columns, FingeringMixin._job_inputs, HandsPanel._inputs): the same notes as made one by one -
    drums left out, a note's own fingering kept, else the suggestion's - only in time order, and quick to pickle."""
    import random
    from miditool import fingerjob, handsjob
    from miditool.document import DRUM_CHANNEL, tempo_payload
    ed, doc = app.editor, app.editor.doc
    rnd = random.Random(8)
    doc.begin("setup")
    for _ in range(500):
        s = rnd.randint(0, ed.ppq * 40)
        doc.put_note(Note(doc.new_id(), rnd.randint(0, 2), rnd.choice([0, 0, 1, DRUM_CHANNEL]), rnd.randint(30, 95),
                          s, s + rnd.randint(1, ed.ppq), rnd.randint(1, 127), hand=rnd.choice([None, None, "R", "L"]),
                          finger=rnd.choice([None, None, 2, 4]), gliss=rnd.random() < 0.05))
    for k in range(60):
        doc.put_event(Event(doc.new_id(), 1, rnd.randint(0, ed.ppq * 40), MIDI,
                            bytes([0xB0 | rnd.choice([0, 1]), rnd.choice([64, 66, 67]), rnd.choice([0, 127, 70])])))
    doc.put_event(Event(doc.new_id(), 0, ed.ppq * 9, META, tempo_payload(73)))
    doc.commit()
    ed.sugg = {n.id: (rnd.choice(["R", "L"]), rnd.choice([None, 1, 3, 5]), rnd.random() < 0.05)
               for n in doc.notes.values() if rnd.random() < 0.8}
    # the planner: as _rows made them
    assert sorted(fingerjob.as_rows(ed._job_inputs()[0])) == sorted(ed._rows())
    # the hands: as _inputs made them, note by note
    sugg = ed.sugg
    notes = [n for n in doc.notes.values() if n.channel != DRUM_CHANNEL and (n.hand or n.id in sugg)]
    on, off = doc.note_seconds(notes)
    rows = []
    for n, s, e in zip(notes, on.tolist(), off.tolist()):
        hand, finger, gliss = n.hand, n.finger, n.gliss
        sg = sugg.get(n.id)
        if sg is not None:
            hand = hand or sg[0]
            if not finger and not gliss:
                finger, gliss = sg[1], sg[2]
        rows.append((n.pitch, s, e, n.velocity, n.track, hand or ("L" if n.pitch < 60 else "R"), finger, gliss))
    tm = doc.tempo_map()
    controls = []
    for (ch, cc), (ticks, values, _) in doc.pedal_series().items():
        controls += zip(tm.to_seconds(ticks).tolist(), [cc] * len(values), values.tolist())
    got_rows, got_controls, duration, _ = app.panel._inputs()
    song, _ = handsjob.build_song(got_rows, got_controls, duration)
    assert sorted((n.pitch, n.start, n.velocity, n.track, n.hand, n.finger, n.gliss) for n in song.notes) == \
        sorted((p, s, max(1, min(127, v)), tr, h, f, g) for p, s, e, v, tr, h, f, g in rows)
    assert sorted(song.raw_controls) == sorted(controls)
    assert duration == max(e for _, _, e, *_ in rows) + 1.0 and len(song.notes) == len(rows)


def test_a_file_opened_has_what_the_first_frames_need(app):
    """Opening a document makes the note index, the pedals, what the planner and the hands are sent, and the tracks'
    names and programs there and then (Document.warm) - in the first frame, a performance's took 100-150 ms."""
    doc = Document.new_empty()
    doc.begin("setup")
    for k in range(50):
        doc.put_note(Note(doc.new_id(), 1, 0, 60 + k % 12, 120 * k, 120 * k + 100, 80))
        doc.put_event(Event(doc.new_id(), 1, 120 * k, MIDI, bytes([0xB0, 64, 127 if k % 2 else 0])))
    doc.commit()
    doc._cache.clear()
    app.editor.set_document(doc)
    assert {"index", "pedals", "planner_columns", "track_names", "programs", "end"} <= set(doc._cache)


def test_select_left_and_right_of_the_cursor(app):
    ed = app.editor
    doc = ed.doc
    doc.begin("setup")
    for k in range(8):
        doc.put_note(Note(doc.new_id(), 1, 0, 60, ed.ppq * k, ed.ppq * k + 100, 80))
    doc.commit()
    click(app, (int(ed.x_of(ed.ppq * 3)), ed.ruler.centery))       # the cursor, from the ruler
    assert ed.cursor == pytest.approx(ed.ppq * 3, abs=ed.ticks_per_px() * 2)
    ed.cursor = ed.ppq * 3
    left = next(b for b in app.buttons if b and b.action == "sel_left")
    right = next(b for b in app.buttons if b and b.action == "sel_right")
    click(app, left.rect.center)
    assert {doc.notes[i].start for i in ed.selection} == {0, ed.ppq, ed.ppq * 2}
    click(app, right.rect.center)
    assert {doc.notes[i].start for i in ed.selection} == {ed.ppq * k for k in range(3, 8)}


def test_zoom_and_scroll_ease_and_keep_the_mouse_point(app):
    ed = app.editor
    ed.vx.jump(0, ed.ppq * 32)
    x = ed.roll.x + ed.roll.w // 3
    t_under = ed.t_of(x)
    pygame.mouse.set_pos((x, ed.roll.centery))
    ev(app, pygame.KEYDOWN, key=pygame.K_LCTRL, mod=pygame.KMOD_CTRL)
    pygame.key.set_mods(pygame.KMOD_CTRL)
    app.handle_event(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1, precise_x=0.0, precise_y=1.0, flipped=False))
    pygame.key.set_mods(0)
    assert ed.vx.target_span == pytest.approx(ed.ppq * 32 * 0.8)
    for _ in range(3):                                   # animating, the point under the mouse stays put
        ed.update(1 / 120)
        assert ed.t_of(x) == pytest.approx(t_under, rel=1e-6, abs=1e-6)
    pump(app, 120)
    assert not ed.vx.moving and ed.vx.span == pytest.approx(ed.ppq * 32 * 0.8)
    # plain wheel scrolls time, Shift+wheel scrolls rows
    lo = ed.vx.tlo
    app.handle_event(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=-1, precise_x=0.0, precise_y=-1.0, flipped=False))
    assert ed.vx.tlo > lo
    ulo = ed.vy.tlo
    pygame.key.set_mods(pygame.KMOD_SHIFT)
    app.handle_event(pygame.event.Event(pygame.MOUSEWHEEL, x=0, y=1, precise_x=0.0, precise_y=1.0, flipped=False))
    pygame.key.set_mods(0)
    assert ed.vy.tlo == pytest.approx(ulo + 3)


def test_scroll_bars_and_middle_drag(app):
    ed = app.editor
    doc = ed.doc
    doc.put_note(Note(doc.new_id(), 1, 0, 60, ed.ppq * 200, ed.ppq * 201, 80))     # a long song
    pump(app, 2)
    ed.vx.jump(0, ed.ppq * 16)
    ed.vy.jump(40, 70)
    ed.sync_scrollbars()
    t = ed.hscroll.thumb()
    drag(app, t.center, (t.centerx + 200, t.centery))
    assert ed.vx.lo > ed.ppq * 16
    v = ed.vscroll.thumb()
    drag(app, v.center, (v.centerx, v.centery - 100))
    assert ed.vy.lo > 40
    lo, ulo = ed.vx.lo, ed.vy.lo
    drag(app, (ed.roll.centerx, ed.roll.centery), (ed.roll.centerx - 150, ed.roll.centery + 60), button=2)
    assert ed.vx.lo > lo and ed.vy.lo > ulo


def test_velocity_pedal_and_tempo_lanes(app):
    ed = app.editor
    doc = ed.doc
    doc.begin("setup")
    for k in range(8):
        doc.put_note(Note(doc.new_id(), 1, 0, 60, ed.ppq * k, ed.ppq * k + 200, 80))
    doc.commit()
    ed.vx.jump(-ed.ppq * 0.5, ed.ppq * 9)
    pump(app, 2)
    _, vel = ed.lane_rects["velocity"]
    y = vel.y + vel.h // 4
    drag(app, (int(ed.x_of(0)) + 1, y), (int(ed.x_of(ed.ppq * 7)) + 3, y))
    vels = {n.velocity for n in doc.notes.values()}
    assert len(vels) == 1 and 90 < vels.pop() < 110
    # pedal: draw a press, then lift part of it
    _, ped = ed.lane_rects["pedal"]
    drag(app, (int(ed.x_of(ed.ppq)), ped.y + 5), (int(ed.x_of(ed.ppq * 4)), ped.y + 5))
    ser = doc.pedal_series()
    ticks, vals, _ = ser[(0, 64)]
    assert vals.max() == 127 and vals[-1] == 0
    drag(app, (int(ed.x_of(ed.ppq * 2)), ped.centery), (int(ed.x_of(ed.ppq * 3)), ped.centery), button=3)
    ticks, vals, _ = doc.pedal_series()[(0, 64)]
    on_at = lambda t: int(vals[max(0, int((ticks <= t).sum()) - 1)])
    assert on_at(ed.ppq * 1.5) == 127 and on_at(ed.ppq * 2.5) == 0 and on_at(ed.ppq * 3.5) == 127
    # tempo: drag the step up
    _, tmp = ed.lane_rects["tempo"]
    before = doc.tempo_map().bpm_at(ed.ppq * 4)
    drag(app, (int(ed.x_of(ed.ppq * 4)), int(ed._tempo_y(before, tmp))), (int(ed.x_of(ed.ppq * 4)), tmp.y + 6))
    assert doc.tempo_map().bpm_at(ed.ppq * 4) > before + 5
    key(app, pygame.K_z, pygame.KMOD_CTRL)
    assert doc.tempo_map().bpm_at(ed.ppq * 4) == pytest.approx(before)


def test_fingering_keys_menu_and_suggestions(app):
    ed = app.editor
    doc = ed.doc
    doc.begin("setup")
    for k, p in enumerate([60, 62, 64, 65, 67, 69, 71, 72]):                 # a C major scale, right hand
        doc.put_note(Note(doc.new_id(), 1, 0, p, ed.ppq * k // 2, ed.ppq * k // 2 + 200, 80))
    doc.commit()
    ed.vx.jump(-50, ed.ppq * 5)
    ed.vy.jump(55, 78)
    key(app, pygame.K_f)
    settle(app)
    assert ed.show_fingering and len(ed.sugg) == 8
    assert all(f for h, f, g in ed.sugg.values())
    # one note: 3
    n = min(doc.notes.values(), key=lambda n: n.start)
    click(app, note_pos(ed, n))
    planned = ed.hand_of(n)                              # (Hand-thesia's hand split decides)
    key(app, pygame.K_3)
    assert (doc.notes[n.id].hand, doc.notes[n.id].finger) == (planned, 3)
    # the menu: left hand, finger 2
    click(app, note_pos(ed, n), button=3)
    assert ed.menu is not None
    key(app, pygame.K_l)                       # opens "Left hand"
    key(app, pygame.K_2)
    assert (doc.notes[n.id].hand, doc.notes[n.id].finger) == ("L", 2)
    # apply the suggestions to the rest: every note then carries its own fingering
    settle(app)
    ed.apply_suggestions()
    assert all(m.finger for m in doc.notes.values())
    assert doc.notes[n.id].finger == 2                    # (its own finger untouched)


def test_sequential_fingering(app):
    ed = app.editor
    doc = ed.doc
    doc.begin("setup")
    for k, p in enumerate([64, 65, 67]):
        doc.put_note(Note(doc.new_id(), 1, 0, p, ed.ppq * k, ed.ppq * k + 200, 80, hand="R"))
    doc.commit()
    first = min(doc.notes.values(), key=lambda n: n.start)
    ed.show_fingering = True
    ed.start_sequential(first.id)
    for k in (pygame.K_1, pygame.K_2, pygame.K_3):
        key(app, k)
    assert [n.finger for n in sorted(doc.notes.values(), key=lambda n: n.start)] == [1, 2, 3]
    assert ed.seq is None                                   # (reached the end)


def test_project_round_trip(app, tmp_path):
    ed = app.editor
    doc = ed.doc
    doc.begin("setup")
    ids = []
    for k in range(5):
        n = Note(doc.new_id(), 1, 0, 60 + k, ed.ppq * k, ed.ppq * k + 100, 70 + k, hand="R", finger=k + 1)
        doc.put_note(n)
        ids.append(n.id)
    doc.put_event(Event(doc.new_id(), 1, 50, 0, bytes([0xB0, 64, 127])))
    doc.commit()
    ed.selection = {ids[1], ids[3]}
    ed.vx.jump(10, 5000)
    ed.cursor = 777
    from miditool import project
    path = os.path.join(tmp_path, "p.miditool")
    project.save(path, ed)
    app.open_path(path)
    ed2 = app.editor
    assert sorted((n.pitch, n.start, n.velocity, n.hand, n.finger) for n in ed2.doc.notes.values()) == \
        [(60 + k, ed.ppq * k, 70 + k, "R", k + 1) for k in range(5)]
    assert sorted(ed2.doc.notes[i].pitch for i in ed2.selection) == [61, 63]
    assert ed2.cursor == 777 and ed2.vx.lo == pytest.approx(10)
    assert not ed2.doc.dirty




def test_impose_a_perfect_source_keeps_fingering(app):
    """A played copy of a melody with one wrong note and one missing: impose the score on it."""
    import random
    rnd = random.Random(3)
    melody = [60 + rnd.choice([0, 2, 4, 5, 7, 9, 11, 12]) for _ in range(60)]
    perfect = Document.new_empty()
    perfect.begin("score")
    for k, p in enumerate(melody):
        perfect.put_note(Note(perfect.new_id(), 1, 0, p, 240 * k, 240 * k + 200, 80))
    perfect.commit()
    data = perfect.to_bytes()[0]
    doc = app.editor.doc
    doc.begin("played")
    for k, p in enumerate(melody):
        if k == 30:
            continue                                          # missing
        jitter = rnd.randint(-12, 12)
        doc.put_note(Note(doc.new_id(), 1, 0, p, 240 * k + jitter, 240 * k + 190, 70, hand="R", finger=1 + k % 5))
    doc.put_note(Note(doc.new_id(), 1, 0, 90, 240 * 20 + 60, 240 * 20 + 120, 40))     # a wrong note
    doc.commit()
    before = {n.id: n for n in doc.notes.values()}
    app._start_impose(Document.from_bytes(data, "score.mid"), data, "score")
    settle(app)
    s = app.editor.impose
    assert s is not None and s.allowed
    assert [doc.notes[i].pitch for i in s.removals] == [90] and len(s.additions) == 1
    app.render()
    click(app, next(b for b in app.editor._impose_buttons if b.action == "apply").rect.center)
    assert len(doc.notes) == len(before)                      # one out, one in
    assert all((doc.notes[i].hand, doc.notes[i].finger) == (n.hand, n.finger) for i, n in before.items()
               if i in doc.notes)
    key(app, pygame.K_z, pygame.KMOD_CTRL)                    # one undo takes it all back
    assert set(doc.notes) == set(before)


def test_a_track_name_ending_in_nul_shows_without_it(app):
    """Many sequencers end a track's name with a NUL ("Piano\\0"): pygame won't draw one, and hovering a note of
    such a track (its name in the status line) stopped the editor."""
    from miditool import smf
    from miditool.document import display_text, event_with
    doc = Document.new_empty()
    name = next(e for e in doc.events.values()
                if e.track == 1 and e.kind == META and e.payload[0] == smf.META_TRACK_NAME)
    doc.put_event(event_with(name, payload=bytes([smf.META_TRACK_NAME]) + b"Piano\x00"))
    n = Note(doc.new_id(), 1, 0, 60, 0, 480, 90)
    doc.put_note(n)
    doc.mark_saved()
    assert doc.track_name(1) == "Piano"
    ed = app.editor
    ed.set_document(doc)
    ed.hover = n.id
    text, _ = app._info_text()
    assert "Piano" in text and "\x00" not in text
    app.render()                                   # (raised "A null character was found in the text")
    assert display_text(b"Right\tHand\x00\x00") == "Right Hand" and display_text(b"\x00") == ""

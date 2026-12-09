"""
Syncing the MIDI Editor's document to a recording (miditool.aligner, recording, syncview): a recording of the same
music is trusted and lands every onset where it's heard, other music is rejected below 65%, a skipped stretch shows
up as unsure, one made from the MIDI keeps its timing; applying rewrites the tempo map (notes keep their ticks) or moves the notes (and pedals), one undo step
that undo takes back to the review; dragged notes snap to the recording's attacks; the recording plays in time,
goes into projects, and opens in the player lined up.
"""
import os

import numpy as np
import pygame
import pytest

import sync_support as ss
from miditool_support import app, drag, ev, pump  # noqa: F401
from miditool import aligner
from miditool import recording as rc


@pytest.fixture(scope="module")
def rec(tmp_path_factory):
    """The test recordings (performed: ss.warp) and what the aligner makes of them."""
    d = tmp_path_factory.mktemp("recordings")
    notes = ss.piece(1, bars=10)
    good = ss.write_wav(d / "good.wav", ss.synthesize(ss.performed(notes)))
    other = ss.write_wav(d / "waltz.wav", ss.synthesize(ss.performed(ss.waltz())))
    long = ss.piece(1, bars=16)
    gap = ss.write_wav(d / "gap.wav", ss.synthesize([n for n in ss.performed(long)
                                                      if not ss.warp(10) < n[1] < ss.warp(12)]))
    doc = ss.document_of(notes)
    long_doc = ss.document_of(long)
    return {"dir": d, "notes": notes, "good": good, "other": other, "long": long, "gap": gap,
            "result": aligner.sync_job(good, ss.columns(doc)),
            "gap_result": aligner.sync_job(gap, ss.columns(long_doc))}


def truth(tick, lead=1.0):
    """Where the recording plays the document's tick (ss.document_of's notes, performed by ss.warp)."""
    return ss.warp(np.asarray(tick, float) / ss.TPS - lead)


# --------------------------------------------------------------------------- the aligner
def test_a_recording_of_the_music_is_trusted(rec):
    r = rec["result"]
    assert r["overall"] > 0.95 and aligner.verdict(r["overall"]) == "Few adjustments need to be made"
    assert len(r["ticks"]) == len(r["actual"]) == len(r["confidence"]) == len(np.unique([s for _, s, _, _ in rec["notes"]]))
    err = np.abs(r["actual"] - truth(r["ticks"]))
    assert np.median(err) < 0.025 and err.max() < 0.04            # every onset where it's heard (the synth's
                                                                    # instant attacks are found ~20 ms early)
    a = r["attacks"]                                                # (and the attacks to snap to)
    near = np.array([np.abs(a - t).min() for t in truth(r["ticks"])])
    assert np.mean(near < 0.03) > 0.9
    assert abs(r["length"] - len(ss.synthesize(ss.performed(rec["notes"]))) / ss.SR) < 0.01


def test_other_music_and_noise_are_rejected(rec):
    doc = ss.document_of(rec["notes"])
    assert aligner.sync_job(rec["other"], ss.columns(doc))["overall"] < aligner.REJECT_BELOW
    noise = (np.random.default_rng(3).standard_normal(ss.SR * 25) * 0.05).astype(np.float32)
    assert aligner.align([(p, s, e) for p, s, e, _ in rec["notes"]], noise).overall < 0.5
    with pytest.raises(aligner.SyncError):
        aligner.align([(p, s, e) for p, s, e, _ in rec["notes"][:5]], noise)     # too few notes


def test_a_skipped_stretch_shows_up_locally(rec):
    s = rc.SyncSession(rec["gap"], rec["gap_result"])
    assert aligner.REJECT_BELOW < s.overall < 0.95
    lo, hi = ss.warp(10), ss.warp(12)
    hits = [(float(s.actual[a]), float(s.actual[b])) for a, b in s.stretches()]
    assert any(a < hi and b > lo for a, b in hits)                  # the stretch the performer skipped
    assert all(a > lo - 2.0 and b < hi + 2.0 for a, b in hits)      # ...and nowhere else


@pytest.mark.parametrize("hold, pause", [(5.0, 3.0), (6.0, 4.0)])
def test_a_long_final_chord_after_a_pause_is_found(hold, pause):
    """The performer pauses before a long final chord: the alignment held back to its attack finds it, and the path
    still runs from row to row (the corridor before the chord can end short of the attack: once that broke the path
    and put the final chord seconds off, or every onset at the end, at 99% confidence)."""
    notes = ss.piece(1, bars=10)
    end = max(s for _, s, _, _ in notes) + 0.5
    final = [(p, end, end + hold, 80) for p in (36, 48, 55, 60, 64)]
    late = ss.warp(end) + pause
    played = ss.performed(notes) + [(p, late, late + 1.3 * hold, v) for p, _, _, v in final]
    r = aligner.align([(p, s, e) for p, s, e, _ in notes + final], ss.synthesize(played))
    nominal = np.asarray(r.nominal)
    err = np.abs(np.asarray(r.actual) - np.where(nominal < end - 1e-6, ss.warp(nominal), late))
    assert np.median(err) < 0.025 and err.max() < 0.05


def test_a_recording_made_from_the_midi_keeps_its_timing(monkeypatch):
    """A recording made from the MIDI (rendered, or recorded with it) is told from a performance, and there onsets
    the attack search took to another note's attack go back on the line through their neighbours."""
    notes = ss.piece(1, bars=10)
    plain = [(p, s, e) for p, s, e, _ in notes]
    refine = aligner._refine

    def astray(*a, **k):                                   # five onsets snapped to someone else's attack
        est, strength, clarity = refine(*a, **k)
        est = est.copy()
        est[10:60:10] += np.array([0.09, -0.09, 0.09, -0.09, 0.09])
        return est, strength, clarity

    monkeypatch.setattr(aligner, "_refine", astray)
    made = aligner.align(plain, ss.synthesize(notes, lead=1.5))
    assert made.steady
    err = np.abs(np.asarray(made.actual) - (np.asarray(made.nominal) + 1.5))
    assert np.median(err) < 0.025 and err.max() < 0.04            # (the synth's attacks are found ~20 ms early)
    played = aligner.align(plain, ss.synthesize(ss.performed(notes)))
    assert not played.steady                                       # a performance keeps its own timing...
    err = np.abs(np.asarray(played.actual) - ss.warp(np.asarray(played.nominal)))
    assert np.all(err[10:60:10] > 0.05)                            # ...so nothing tells those snaps from its rubato


def test_a_steady_recordings_line():
    rng = np.random.default_rng(4)
    nominal = np.cumsum(rng.uniform(0.08, 0.5, 400))
    wrong = rng.choice(len(nominal), 12, replace=False)
    for rate in (1.0, 1.3):                                        # rendered as written, or at another tempo
        actual = 2.5 + rate * nominal + rng.normal(0, 0.004, len(nominal))
        snapped = actual.copy()
        snapped[wrong] += rng.choice([-1, 1], 12) * rng.uniform(0.1, 0.4, 12)
        assert np.abs(aligner.steady_line(nominal, snapped) - actual).max() < 0.025     # the wrong ones' places too
    gaps = np.diff(nominal, prepend=0.0)
    own = np.cumsum(gaps * np.exp(np.cumsum(rng.normal(0, 0.03, len(nominal))))) + rng.normal(0, 0.03, len(nominal))
    assert aligner.steady_line(nominal, own) is None               # another performance: its own tempo and timing
    assert aligner.steady_line(nominal, ss.warp(nominal)) is None  # (the tests' swaying one)
    assert aligner.steady_line(nominal[:30], 2.5 + nominal[:30]) is None                 # too few onsets to tell


def _hearing(monkeypatch, notes, calls=None, length=None):
    """transcriber.heard hears `notes` (performed; ss.heard_of) in any recording - the calls made go into `calls`."""
    from miditool import transcriber
    tx = ss.heard_of(notes, length or len(ss.synthesize(notes)) / ss.SR)

    def heard(path, report=None, cancelled=None, fetch=False):
        if calls is not None:
            calls.append({"path": path, "fetch": fetch})
        if report is not None:
            report("transcribe", 0.5)
        return tx
    monkeypatch.setattr(transcriber, "heard", heard)
    return tx


def test_a_transcription_puts_every_onset_where_it_is_heard(rec, monkeypatch):
    _hearing(monkeypatch, ss.performed(rec["notes"]))
    r = aligner.sync_job(rec["good"], ss.columns(ss.document_of(rec["notes"])), heard=True)
    assert r["heard"] and r["overall"] > 0.95
    err = np.abs(r["actual"] - truth(r["ticks"]))
    assert np.median(err) < 0.005 and err.max() < 0.015              # (the heard onsets: TX_LAG early)
    near = np.array([np.abs(r["attacks"] - t).min() for t in truth(r["ticks"])])
    assert near.max() < 0.005                                        # (and the attacks: the heard onsets)


def test_a_transcription_of_other_music_is_rejected(rec, monkeypatch):
    cols = ss.columns(ss.document_of(rec["notes"]))
    _hearing(monkeypatch, ss.performed(ss.waltz()))
    assert aligner.sync_job(rec["other"], cols, heard=True)["overall"] < aligner.REJECT_BELOW
    _hearing(monkeypatch, [], length=30.0)                           # (no piano heard at all)
    r = aligner.sync_job(rec["good"], cols, heard=True)
    assert r["overall"] < aligner.REJECT_BELOW and not len(r["attacks"])


def test_overall_confidence_penalises_lost_notes():
    good = np.full(40, 0.96)
    lost = good.copy()
    lost[:8] = 0.2
    assert aligner.overall_confidence(good) > 0.95
    assert aligner.overall_confidence(lost) < aligner.overall_confidence(good) - 0.2


def test_a_chord_played_a_little_apart_is_one_event():
    assert aligner.chord_rolls([0.0, 0.012, 0.03, 0.5, 0.6, 0.61]) == [(0.0, 0.012, 0.03), (0.6, 0.61)]
    assert aligner.chord_rolls([0.0, 0.03, 0.06, 0.09, 0.12]) == [(0.0, 0.03, 0.06, 0.09)]   # (no wider than 0.1 s)


# --------------------------------------------------------------------------- applying it
def test_rewriting_the_tempo_map_keeps_every_note_on_its_tick(rec):
    doc = ss.document_of(rec["notes"])
    s = rc.SyncSession(rec["good"], rec["result"])
    before = {n.id: (n.start, n.end) for n in doc.notes.values()}
    old_tempi = [(e.tick, e.tempo_us) for e in doc.tempo_events()]
    doc.begin("sync")
    assert rc.apply(doc, s, rc.TEMPO) is None
    doc.commit()
    way, offset = s.applied(doc)
    assert way == rc.TEMPO and abs(offset) < 0.01                    # (the lead-in's tempo brings the first onset)
    assert {n.id: (n.start, n.end) for n in doc.notes.values()} == before
    heard = doc.tempo_map().to_seconds(s.ticks) + offset
    assert np.abs(heard - s.actual).max() < 0.001                   # every onset where the recording has it
    assert len(doc.tempo_events()) > len(s.ticks) // 2
    assert np.allclose(s.rec_at(doc, s.ticks), s.actual, atol=0.001)
    doc.undo()
    assert s.applied(doc) is None and [(e.tick, e.tempo_us) for e in doc.tempo_events()] == old_tempi
    doc.redo()
    assert s.applied(doc) == (way, offset)


def test_moving_the_notes_keeps_the_tempo_map(rec):
    doc = ss.document_of(rec["notes"])
    s = rc.SyncSession(rec["good"], rec["result"])
    old_tempi = [(e.tick, e.tempo_us) for e in doc.tempo_events()]
    at_zero = {e.id for e in doc.events.values() if e.tick == 0}
    pedals = sorted(e.tick for e in doc.events.values() if e.kind == 0 and e.payload[0] == 0xB0)
    doc.begin("sync")
    forward, back = rc.apply(doc, s, rc.MOVE)
    doc.commit()
    assert s.applied(doc) == (rc.MOVE, 0.0)
    assert [(e.tick, e.tempo_us) for e in doc.tempo_events()] == old_tempi
    assert all(doc.events[i].tick == 0 for i in at_zero)
    tm = doc.tempo_map()
    starts = np.array(sorted({n.start for n in doc.notes.values()}))
    assert len(starts) == len(s.actual) and np.abs(tm.to_seconds(starts) - s.actual).max() < 0.002
    moved = sorted(e.tick for e in doc.events.values() if e.kind == 0 and e.payload[0] == 0xB0)
    assert np.abs(tm.to_seconds(moved) - truth(pedals)).max() < 0.03      # the pedals went with the music
    assert abs(back(forward(5000)) - 5000) < 1.0
    doc.undo()
    assert s.applied(doc) is None
    assert sorted(e.tick for e in doc.events.values() if e.kind == 0 and e.payload[0] == 0xB0) == pedals


def test_the_review_maps_both_ways(rec):
    doc = ss.document_of(rec["notes"])
    s = rc.SyncSession(rec["good"], rec["result"])
    ticks = np.linspace(0, doc.end_tick() + 2000, 50)
    assert np.allclose(s.tick_at(doc, s.rec_at(doc, ticks)), ticks, atol=0.5)
    assert np.all(np.diff(s.rec_at(doc, ticks)) > 0)


def test_smpte_files_can_only_move_their_notes(rec):
    doc = ss.document_of(rec["notes"])
    doc.division = 0xE728                                            # (25 fps, 40 ticks a frame)
    s = rc.SyncSession(rec["good"], rec["result"])
    doc.begin("sync")
    with pytest.raises(ValueError):
        rc.apply(doc, s, rc.TEMPO)
    doc.cancel()
    assert doc.recording is None


# --------------------------------------------------------------------------- in the editor
def _synced(app, path, doc):
    app.editor.set_document(doc)
    app.start_sync(path)
    pump(app)
    return app.editor.sync


def test_syncing_in_the_editor(app, rec):
    doc = ss.document_of(rec["notes"])
    s = _synced(app, rec["good"], doc)
    ed = app.editor
    assert s is not None and app.busy is None
    d = app.dialog
    assert d.title == "Sync complete" and "Audio synced with 100% confidence! Few adjustments need to be made" in d.message
    app.dialog = None
    assert ed.wave is not None and ed.sync_bar is not None and ed.ruler.bottom == ed.wave.y == ed.roll.y - ed.wave.h
    assert not doc.dirty                                             # (nothing changed yet)
    app.wait_for_recording()
    assert s.audio is not None and abs(s.audio.length - s.length) < 0.05
    app.update(1 / 60)
    app.render()
    btn = next(b for b in ed._sync_buttons if b.action == "apply")
    ev(app, pygame.MOUSEBUTTONDOWN, pos=btn.rect.center, button=1)
    assert s.applied(doc) is not None and doc.dirty
    app.render()
    assert [b.action for b in ed._sync_buttons][:2] == ["remove", "player"]
    ed.undo()
    assert s.applied(doc) is None and ed.sync is s                   # undo: back to the review
    ed.undo(redo=True)
    assert s.applied(doc) is not None
    ed.remove_recording()
    assert ed.sync is None and doc.recording is None and ed.wave is None
    ed.undo()                                                        # ...and back
    assert ed.sync is s and s.applied(doc) is not None


def test_a_recording_of_other_music_changes_nothing(app, rec):
    doc = ss.document_of(rec["notes"])
    assert _synced(app, rec["other"], doc) is None
    assert app.dialog.title == "Not similar enough" and "nothing was changed" in app.dialog.message
    assert not doc.dirty and doc.recording is None and app.editor.wave is None


def _answer(app, choice):
    app.dialog.choice = choice
    ev(app, pygame.MOUSEMOTION, pos=(1, 1), rel=(0, 0), buttons=(0, 0, 0))


def test_syncing_to_a_transcription_in_the_editor(app, rec, monkeypatch):
    import pianist
    from miditool import transcriber
    calls = []
    _hearing(monkeypatch, ss.performed(rec["notes"]), calls)
    monkeypatch.setattr(transcriber, "have_model", lambda path=None: True)
    app.editor.set_document(ss.document_of(rec["notes"]))
    app.choose_sync(rec["good"])
    assert app.dialog.title == "Sync to good.wav" and app.dialog.default == "heard"     # (transcribing, unless
    app.render()                                                                      # quick was chosen last)
    _answer(app, "heard")
    p = app.busy["progress"]
    assert os.path.exists(p.path) and app._busy_progress() == ("Syncing to good.wav…", None, None)
    app.render()
    pump(app)
    assert calls == [{"path": rec["good"], "fetch": False}]
    assert app.busy is None and not os.path.exists(p.path)          # (done: its progress file gone)
    assert app.dialog.title == "Sync complete" and "Few adjustments need to be made" in app.dialog.message
    assert app.editor.sync is not None and pianist.app_setting("sync_heard") is True


def test_the_model_is_downloaded_only_if_the_user_agrees(app, rec, monkeypatch):
    import pianist
    from miditool import transcriber
    calls = []
    _hearing(monkeypatch, ss.performed(rec["notes"]), calls)
    monkeypatch.setattr(transcriber, "have_model", lambda path=None: False)
    app.editor.set_document(ss.document_of(rec["notes"]))
    app.choose_sync(rec["good"])
    _answer(app, "heard")
    d = app.dialog
    assert d.title == "Download the transcription model?" and "172 MB" in d.message and d.default == "download"
    app.render()
    _answer(app, "cancel")                                           # not now: nothing happens
    assert app.busy is None and app.dialog is None and not calls
    app.choose_sync(rec["good"])
    _answer(app, "heard")
    _answer(app, "quick")                                            # the quick sync instead...
    pump(app)
    assert not calls and app.dialog.title == "Sync complete" and app.editor.sync is not None
    assert pianist.app_setting("sync_heard") is False                # ...the default next time
    app.dialog = None
    app.editor.set_document(ss.document_of(rec["notes"]))
    app.choose_sync(rec["good"])
    assert app.dialog.default == "quick"
    _answer(app, "heard")
    _answer(app, "download")                                         # agreed: downloaded first
    pump(app)
    assert calls == [{"path": rec["good"], "fetch": True}] and app.dialog.title == "Sync complete"


def test_esc_stops_a_transcription(app, rec, monkeypatch):
    from miditool.jobs import Progress
    _hearing(monkeypatch, ss.performed(rec["notes"]))
    app.editor.set_document(ss.document_of(rec["notes"]))
    app.start_sync(rec["good"], heard=True)
    p = app.busy["progress"]
    ev(app, pygame.KEYDOWN, key=pygame.K_ESCAPE)
    assert app.busy is None and Progress(p.path).cancelled()        # (the job, finding it gone, stops)
    pump(app)
    assert app.editor.sync is None and app.dialog is None
    app.busy = {"kind": "sync", "text": "Transcribing x.wav…", "t0": 0.0, "progress": Progress(), "name": "x.wav"}
    p = app.busy["progress"]
    Progress(p.path).report("download", 0.3)
    assert app._busy_progress() == ("Downloading the transcription model…", 0.3, None)
    Progress(p.path).report("transcribe", 0.25)
    app.busy["read_t"] = -1.0
    app._busy_progress()
    app.busy["read_t"], app.busy["stage_t0"] = -1.0, app.busy["stage_t0"] - 30.0
    text, frac, left = app._busy_progress()                          # (a quarter done in 30 s: 90 s to go)
    assert text == "Transcribing x.wav…" and frac == 0.25 and 89 < left < 92
    app.render()                                                     # (how far it has got: a bar, %, time left)
    app.leave()                                                      # (back to the menu: stopped too)
    assert app.busy is None and not os.path.exists(p.path)


def test_unsure_stretches_are_gone_through(app, rec):
    doc = ss.document_of(rec["long"])
    s = _synced(app, rec["gap"], doc)
    app.dialog = None
    assert s is not None and s.stretches()
    ed = app.editor
    ed.goto_unsure(1)
    sec = doc.tempo_map().sec(ed.cursor)
    assert 10 - 1.5 < sec - 1.0 < 12 + 1.5                           # (the document starts a second in)
    assert ed._sync_focus == 0


def test_a_dragged_note_snaps_to_the_recordings_attack(app, rec):
    doc = ss.document_of(rec["notes"])
    s = _synced(app, rec["good"], doc)
    app.dialog = None
    ed = app.editor
    ed.apply_sync()
    for _ in range(3):
        app.update(1 / 60)
        app.render()
    n = max((m for m in doc.notes.values() if ed.vx.lo + ed.vx.span * 0.3 < m.start < ed.vx.lo + ed.vx.span * 0.7),
            key=lambda m: m.end - m.start)
    ed.vy.jump(n.pitch - 6, n.pitch + 6)
    target = s.snap(s.rec_of(doc, n.start), 0.05)                     # the attack it's on
    assert target is not None
    x = ed.x_of((n.start + n.end) / 2)
    y = ed.y_of(n.pitch + 0.5)
    drag(app, (int(x), int(y)), (int(x + 5), int(y)))                   # 5 px off: back onto the attack
    moved = doc.notes[n.id]
    assert abs(s.rec_of(doc, moved.start) - target) < 0.002
    drag(app, (int(x), int(y)), (int(x + 40), int(y)))                  # far off: the grid's
    assert abs(s.rec_of(doc, doc.notes[n.id].start) - target) > 0.01


def test_the_recording_plays_in_time(app, rec, monkeypatch):
    doc = ss.document_of(rec["notes"])
    s = _synced(app, rec["good"], doc)
    app.dialog = None
    app.wait_for_recording()
    app.editor.apply_sync()
    sent = []
    monkeypatch.setattr(app.out, "note_on", lambda *a: sent.append(a))
    started = []
    monkeypatch.setattr(s.audio, "play_from", lambda pos: started.append(pos))
    app.editor.cursor = int(doc.tempo_map().tick(4.0))
    app.toggle_play()
    assert app.player.sync is s and started and abs(started[0] - (4.0 + s.offset(doc))) < 0.01
    for _ in range(20):
        app.player.update(0.02, doc)
    assert not sent                                                  # (the synth is silent: the recording plays)
    app.toggle_play()
    s.use_recording = False
    app.toggle_play()
    assert app.player.sync is None
    app.toggle_play()


def test_a_project_keeps_the_recording(app, rec, tmp_path):
    from miditool import project
    doc = ss.document_of(rec["notes"])
    s = _synced(app, rec["good"], doc)
    app.dialog = None
    ed = app.editor
    s.way, s.heat = rc.MOVE, False
    ed.apply_sync()
    path = str(tmp_path / "synced.miditool")
    project.save(path, ed)
    app.open_path(path)
    s2 = app.editor.sync
    assert s2 is not None and s2 is not s and s2.applied(app.editor.doc) == (rc.MOVE, 0.0)
    assert not s2.heat and s2.path == s.path and np.allclose(s2.conf, s.conf, atol=1e-4)
    assert not app.editor.doc.dirty and not app.editor.doc.undo_stack
    app.wait_for_recording()
    assert s2.audio is not None
    # in review, and its recording gone
    doc = ss.document_of(rec["notes"])
    s = _synced(app, rec["good"], doc)
    app.dialog = None
    project.save(path, app.editor)
    gone = str(tmp_path / "moved.wav")
    os.replace(rec["good"], gone)
    try:
        app.open_path(path)
        s3 = app.editor.sync
        assert s3 is not None and s3.applied(app.editor.doc) is None and s3.missing
        assert app.dialog.title == "Recording not found"
        app.dialog = None
        app.render()
        assert any(b.action == "locate" for b in app.editor._sync_buttons)
    finally:
        os.replace(gone, rec["good"])


def test_the_player_opens_lined_up_and_comes_back(app, rec):
    doc = ss.document_of(rec["notes"])
    s = _synced(app, rec["good"], doc)
    app.dialog = None
    app.wait_for_recording()
    app.editor.apply_sync()
    host = app.host
    app.play_with_recording()
    player = host.mode
    assert player is not app and player.audio is s.audio and player.speed == 1.0
    assert abs(player.audio.offset - s.offset(doc)) < 1e-9 and player.back_to is app
    host.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_ESCAPE, mod=0, unicode=""))
    assert host.mode is app and app.editor.doc is doc and app.editor.sync is s


def test_heat_colours_run_from_red_to_green():
    from miditool.syncview import heat_rgb
    red, amber, green = heat_rgb([0.2, 0.7, 1.0])
    assert red[0] > 200 and red[1] < 60
    assert amber[0] > 200 and 100 < amber[1] < 240
    assert green[1] > 200 and green[0] < 60

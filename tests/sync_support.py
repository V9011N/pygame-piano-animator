"""
Recordings for the sync tests (miditool.aligner / recording / syncview): a tiny additive piano-ish synth (as the
Sheet Music Animator's tests make theirs), made-up pieces, and a document of their notes.
"""
import wave

import numpy as np

SR = 22050
PARTIALS = (1.0, 0.55, 0.32, 0.2, 0.12, 0.07, 0.04)
TPS = 960                    # ticks a second at the documents' 120 BPM (480 ppq)


def _voice(pitch, hold):
    f0 = 440.0 * 2 ** ((pitch - 69) / 12)
    ring = 0.35 + 0.9 * max(0.0, (84 - pitch)) / 60               # low notes ring longer
    n = int((hold + ring * 2.2) * SR)
    t = np.arange(n, dtype=np.float32) / SR
    tau = 0.35 + ring
    env = np.exp(-t / tau)
    env *= np.where(t > hold, np.clip(1 - (t - hold) / 0.45, 0, 1) ** 2, 1.0)    # the damper
    env *= np.minimum(t / 0.004, 1.0)
    tone = np.zeros(n, dtype=np.float32)
    for k, a in enumerate(PARTIALS, start=1):
        f = f0 * k * (1 + 0.0004 * k * k)
        if f > SR / 2.2:
            break
        tone += a * np.exp(-t * (k - 1) * 1.6 / tau) * np.sin(2 * np.pi * f * t)
    return (0.35 * env * tone).astype(np.float32)


def synthesize(notes, tail=3.0, lead=0.0):
    """notes: (pitch, start, end, velocity) in seconds -> mono float32 at SR (`lead` s of silence first)."""
    dur = lead + max(e for _, _, e, _ in notes) + tail
    mix = np.zeros(int(dur * SR) + SR, np.float32)
    voices = {}
    for p, s, e, v in notes:
        key = (int(p), round(max(e - s, 0.05) / 0.02) * 0.02)
        if key not in voices:
            voices[key] = _voice(*key)
        w = voices[key]
        i = int((s + lead) * SR)
        mix[i:i + len(w)] += (v / 127.0) * w[:len(mix) - i]
    return (0.8 * mix / (float(np.abs(mix).max()) or 1.0)).astype(np.float32)


def write_wav(path, y):
    a = (np.clip(y, -1, 1) * 32767).astype(np.int16)
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(a.tobytes())
    return str(path)


def piece(seed=1, bars=10):
    """Quavers over a bass and fifth in crotchets, a scale run every sixth bar: [(pitch, start, end, velocity)]."""
    rng = np.random.default_rng(seed)
    notes, t, beat = [], 0.0, 0.5
    for b in range(bars):
        root = int(rng.choice([48, 50, 52, 53, 55, 57]))
        for k in range(4):
            notes.append((root, t + k * beat, t + k * beat + beat * 0.9, 70))
            notes.append((root + 7, t + k * beat, t + k * beat + beat * 0.9, 60))
        if b % 6 == 5:
            for k in range(16):
                p = 60 + [0, 2, 4, 5, 7, 9, 11, 12][k % 8] + 12 * (k // 8)
                notes.append((p, t + k * beat / 4, t + (k + 1) * beat / 4, 80))
        else:
            for k in range(8):
                notes.append((int(rng.integers(62, 82)), t + k * beat / 2, t + (k + 1) * beat / 2, 85))
        t += 4 * beat
    return notes


def waltz(seed=5, bars=14):
    """Other music: a waltz - a low bass, then two chords high up, a slow tune in triplets over it."""
    rng = np.random.default_rng(seed)
    notes, t, beat = [], 0.0, 0.42
    for b in range(bars):
        root = int(rng.choice([39, 41, 44, 46]))
        notes.append((root, t, t + beat * 0.95, 80))
        for k in (1, 2):
            for d in (24, 28, 31):
                notes.append((root + d, t + k * beat, t + k * beat + beat * 0.5, 55))
        for k in range(3):
            p = int(rng.integers(75, 92))
            notes.append((p, t + k * beat, t + k * beat + beat * 0.33, 90))
        t += 3 * beat
    return notes


def warp(t):
    """The performance's timing: slower, swaying, starting 2.5 s into the recording."""
    return 1.3 * t + 0.6 * np.sin(t / 3.0) + 2.5


def performed(notes, timing=warp):
    return [(p, timing(s), timing(e), v) for p, s, e, v in notes]


def document_of(notes, lead=1.0, pedal=True):
    """A document (120 BPM) of the notes, the first `lead` seconds in, with a sustain pedal down and up."""
    from miditool.document import Document, Event, Note
    from miditool.smf import MIDI
    doc = Document.new_empty()
    doc.begin("notes")
    for p, s, e, v in notes:
        doc.put_note(Note(doc.new_id(), 1, 0, p, int(round((s + lead) * TPS)), int(round((e + lead) * TPS)), v))
    if pedal:
        doc.put_event(Event(doc.new_id(), 1, int(round((lead + 2.3) * TPS)), MIDI, bytes([0xB0, 64, 127])))
        doc.put_event(Event(doc.new_id(), 1, int(round((lead + 3.1) * TPS)), MIDI, bytes([0xB0, 64, 0])))
    doc.commit()
    doc.mark_saved()
    return doc


def heard_of(notes, length, sure=0.9):
    """What the transcriber (miditool.transcriber) would hear in a recording of `notes` (pitch, start, end, velocity;
    s) `length` s long: each note a peak of the onset output - a triangle five frames either side, its top where the
    note starts, as the model was trained to give - and its key sounding till it ends."""
    from miditool import transcriber as tr
    n = int(np.ceil(length * tr.FPS)) + 1
    onset = np.zeros((n, tr.KEYS), np.float32)
    frame = np.zeros_like(onset)
    f = np.arange(n)
    for p, s, e, _ in notes:
        k = int(p) - 21
        onset[:, k] = np.maximum(onset[:, k], sure * np.clip(1 - np.abs(f - s * tr.FPS) / 5, 0, None))
        frame[int(s * tr.FPS):int(e * tr.FPS) + 1, k] = 0.95
    return tr.Heard(onset, frame, tr.onsets_from(onset), length)


def columns(doc):
    """What the editor sends aligner.sync_job: the pitched notes' {pitch, start, end (s), tick}."""
    cols = doc.planner_columns()
    ix = doc.index()
    return {"pitch": cols["pitch"], "start": cols["start"], "end": cols["end"], "tick": ix.start[ix.channel != 9]}

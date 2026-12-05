"""
handsjob.py - The editor's hands (hands_panel.py), built in a worker process (jobs.py).

Building a hand's HandAnimator for a long performance takes seconds of Python
work. In a thread of the app's own process it shared the interpreter's lock
with the frames, which got slow (up to 300-550 ms) until the build was done.
Here it runs in a worker process and sends back the song and its animators
pickled (HandAnimator.__getstate__ / __setstate__ key their id(note) tables
again): unpickled - in 60 ms for 20,000 notes - by the editor (load).
Whatever the hands work out about the whole song the first time they're drawn
(hands.crossing_episodes) is worked out here first.

No pygame drawing here (hands.py imports pygame, but nothing is drawn).
"""
from __future__ import annotations


def build_song(rows, controls, duration):
    """
    A MidiSong of the hands' notes and {id(note): finger}: rows = [(pitch, start s, end s, velocity, track,
    hand, finger, gliss)], controls = [(time s, controller, value)] (the pedals).
    """
    from midi_loader import HIGHEST_PIANO_KEY, LOWEST_PIANO_KEY, MidiSong, Note, TrackInfo
    notes = [Note(p, s, max(e, s + 0.02), max(1, min(127, v)), tr, h, f, g)
             for p, s, e, v, tr, h, f, g in rows if LOWEST_PIANO_KEY <= p <= HIGHEST_PIANO_KEY]
    tracks = sorted({n.track for n in notes})
    infos = [TrackInfo(i, f"Track {i + 1}", 0, sum(1 for n in notes if n.track == i), None) for i in tracks]
    song = MidiSong(notes, infos, duration, [], [], controls=controls)
    return song, {id(n): n.finger for n in song.notes if n.finger}


def build(rows, controls, duration, pianist=None):
    """
    (song, {hand: HandAnimator}) - paired - for build_song's input and `pianist` (None: the active one), pickled
    (load unpickles it).
    """
    import pickle

    import fingering
    import hands
    from midi_loader import LEFT, RIGHT
    if pianist is None:
        import pianist as pianists
        pianist = pianists.active()
    fingering.apply_pianist(pianist)             # (the worker's last job may have planned for a profile)
    song, fing = build_song(rows, controls, duration)
    anims = {h: hands.HandAnimator(song, h, fingering=fing, repair=False, pianist=pianist) for h in (RIGHT, LEFT)
             if any(n.hand == h for n in song.notes)}
    hands.pair_hands(anims.values())
    hands.crossing_episodes(song)                 # (cached on the song: not in the editor's first frame with them)
    return pickle.dumps((song, anims), protocol=pickle.HIGHEST_PROTOCOL)


def load(data):
    """(song, {hand: HandAnimator}) from build's bytes - the garbage collector held off meanwhile: it ran again
    and again over the new objects as they were made, doubling the time."""
    import gc
    import pickle
    was = gc.isenabled()
    gc.disable()
    try:
        return pickle.loads(data)
    finally:
        if was:
            gc.enable()

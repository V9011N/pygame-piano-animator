"""
handsjob.py - The editor's hands (hands_panel.py), built in a worker process (jobs.py), and taken in by the
editor a little at a time.

Building a hand's HandAnimator for a long performance takes seconds of Python
work. In a thread of the app's own process it shared the interpreter's lock
with the frames, which got slow (up to 300-550 ms) until the build was done.
Here it runs in a worker process, and whatever the hands work out about the
whole song the first time they're drawn (hands.crossing_episodes,
HandAnimator.song_tables) is worked out there first.

The hands come back as a stream of small pickles sharing one memo (pack): the
notes a few hundred at a time, then each attribute of the song and of each hand,
the elements of a big one first, a few hundred at a time - so an object met
again later is the same object, and no piece takes long to unpickle. The editor
takes them in a few pieces each frame, in the frame's spare time (Loader.step):
unpickled in one go, a long performance's hands held up a frame for 60-200 ms.
The hands' id(note) tables are keyed by the unpickled notes' ids as each comes
in, a few thousand entries at a time (as HandAnimator.__setstate__ does for a
plain pickle, hands._remap_ids).

No pygame drawing here (hands.py imports pygame, but nothing is drawn).
"""
from __future__ import annotations

import collections
import io
import math
import pickle
import time

PIECE = 400                  # objects per piece: each unpickled in well under a millisecond
REKEY = 3000                 # entries of an id(note) table keyed again at a time (Loader._rekey)
SCALARS = (int, float, str, bytes, bool, type(None))


def build_song(rows, controls, duration):
    """
    A MidiSong of the hands' notes and {id(note): finger}: rows = [(pitch, start s, end s, velocity, track,
    hand, finger, gliss)], controls = [(time s, controller, value)] (the pedals) - or each as columns, as the
    editor sends them (HandsPanel._inputs: quick to make and to pickle): {pitch, start, end, velocity, track, hand
    (document.HAND_CODE), finger (0: none), gliss} and {time, cc, value} arrays.
    """
    from midi_loader import HIGHEST_PIANO_KEY, LOWEST_PIANO_KEY, MidiSong, Note, TrackInfo
    if isinstance(rows, dict):
        from .document import HAND_OF_CODE
        rows = list(zip(rows["pitch"].tolist(), rows["start"].tolist(), rows["end"].tolist(),
                        rows["velocity"].tolist(), rows["track"].tolist(),
                        [HAND_OF_CODE[h] for h in rows["hand"].tolist()], [f or None for f in rows["finger"].tolist()],
                        rows["gliss"].tolist()))
    if isinstance(controls, dict):
        controls = list(zip(controls["time"].tolist(), controls["cc"].tolist(), controls["value"].tolist()))
    notes = [Note(p, s, max(e, s + 0.02), max(1, min(127, v)), tr, h, f, g)
             for p, s, e, v, tr, h, f, g in rows if LOWEST_PIANO_KEY <= p <= HIGHEST_PIANO_KEY]
    tracks = sorted({n.track for n in notes})
    infos = [TrackInfo(i, f"Track {i + 1}", 0, sum(1 for n in notes if n.track == i), None) for i in tracks]
    song = MidiSong(notes, infos, duration, [], [], controls=controls)
    return song, {id(n): n.finger for n in song.notes if n.finger}


def build(rows, controls, duration, pianist=None):
    """
    (song, {hand: HandAnimator}) - paired - for build_song's input and `pianist` (None: the active one), packed
    (pack) for the editor to take in (Loader; load in one go).
    """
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
    for a in anims.values():
        a.song_tables()
    return pack(song, anims)


# --------------------------------------------------------------------------- #
# In pieces
# --------------------------------------------------------------------------- #
def _bulk(v):
    """The big collection inside v to send ahead in pieces (its non-scalar elements), or None."""
    if isinstance(v, (list, tuple, set, frozenset)) and len(v) > PIECE:
        items = list(v)
    elif isinstance(v, dict) and len(v) > PIECE:
        items = [x for kv in v.items() for x in kv]
    else:
        return None
    items = [x for x in items if not isinstance(x, SCALARS)]
    return items if len(items) > PIECE else None


def _pieces_of(v, depth=0):
    """Lists of v's elements (and theirs, a level or two down) to pickle ahead of v, PIECE at a time."""
    items = _bulk(v)
    if items is None:
        return
    if depth < 2:
        for x in items[:PIECE]:                    # (a big collection of big collections: theirs first)
            yield from _pieces_of(x, depth + 1)
    for i in range(0, len(items), PIECE):
        yield items[i:i + PIECE]


def pack(song, anims):
    """bytes: the song and its hands as a stream of small pickles sharing one memo (see the module's text)."""
    buf = io.BytesIO()
    p = pickle.Pickler(buf, protocol=pickle.HIGHEST_PROTOCOL)
    owners = {id(song): ("song",)}
    owners.update({id(a): ("hand", h) for h, a in anims.items()})
    p.persistent_id = lambda obj: owners.get(id(obj))
    p.dump(("start", list(anims), [id(n) for n in song.notes]))
    for i in range(0, len(song.notes), PIECE):
        p.dump(("ahead", song.notes[i:i + PIECE]))
    for key, obj in [(("song",), song)] + [(("hand", h), a) for h, a in anims.items()]:
        for name, v in vars(obj).items():
            if name == "_pickled_ids":
                continue
            for part in _pieces_of(v):
                p.dump(("ahead", part))
            p.dump(("attr", key, name, v))
    p.dump(("end",))
    return buf.getvalue()


def _owners(song, hands):
    """The unpickler's persistent_load: the song and hands packed as persistent ids (pack) - not a method of the
    Loader, which would then be in a cycle with its unpickler."""
    return lambda pid: song if pid == ("song",) else hands[pid[1]]


class Loader:
    """
    pack's bytes taken in a little at a time (step, in the frame's spare time): a piece unpickled, or a part of the
    work on one - an id(note) table keyed again, REKEY entries at a time. When done, `song` and `hands` ({hand:
    HandAnimator}) are the song and hands that were packed.

    Nothing it leaves behind is in a reference cycle - when done, or given up (close) - so it's freed as soon as
    it's dropped: the editor keeps what's alive out of the garbage collector's passes (gc.freeze, after each edit:
    hands.retire_hands), and a cycle through it - its unpickler's memo holding every object it made - would have
    been kept with it.
    """

    def __init__(self, data):
        from midi_loader import MidiSong
        self.song = MidiSong.__new__(MidiSong)
        self.hands = {}
        self._u = pickle.Unpickler(io.BytesIO(data))
        self._u.persistent_load = _owners(self.song, self.hands)
        self._state = {("song",): {}}
        self._remap = {}
        self._old_ids = []
        self._jobs = collections.deque()          # the work on the pieces read, a part at a time
        self._read_all = False
        self.done = False

    def step(self, budget):
        """
        Take in pieces (and work on them) for about `budget` seconds - at least one part; True once it's all in. The
        garbage collector held off meanwhile (run again and again over the new objects, it doubled the time), and
        what was made kept out of its passes after (document._bulk: re-enabled with thousands of new objects
        waiting, its next pass over everything alive held up a frame 60 ms).
        """
        from .document import _bulk
        end = time.perf_counter() + budget
        with _bulk():
            while not self.done:
                if self._jobs:
                    try:
                        next(self._jobs[0])
                    except StopIteration:
                        self._jobs.popleft()
                elif not self._read_all:
                    self._take(self._u.load())
                if time.perf_counter() >= end:
                    break
        return self.done

    def _take(self, piece):
        kind = piece[0]
        if kind == "start":
            from hands import HandAnimator
            _, hand_names, self._old_ids = piece
            for h in hand_names:
                self.hands[h] = HandAnimator.__new__(HandAnimator)
                self._state[("hand", h)] = {}
        elif kind == "attr":
            _, key, name, v = piece
            if key == ("song",):
                self._state[key][name] = v
                if name == "notes":
                    self._jobs.append(self._map_ids(v))
            else:
                self._jobs.append(self._rekey(key, name, v))
        elif kind == "end":
            self._read_all = True
            self._jobs.append(self._assemble())

    def _map_ids(self, notes):
        """{packed id(note): this one's}, REKEY notes at a time."""
        old = self._old_ids
        for i in range(0, len(notes), REKEY):
            self._remap.update((o, id(n)) for o, n in zip(old[i:i + REKEY], notes[i:i + REKEY]) if o != id(n))
            yield
        self._old_ids = None

    def _rekey(self, key, name, v):
        """A hand's attribute, its id(note) keys (or values) as this side's ids (hands._remap_ids), in parts."""
        remap = self._remap
        if remap and isinstance(v, (dict, set, frozenset)):
            items = list(v.items()) if isinstance(v, dict) else list(v)
            pairs = isinstance(v, dict)
            hit = False
            for i in range(0, len(items), REKEY):
                part = items[i:i + REKEY]
                if pairs:
                    hit = any((type(k) is int and k in remap) or (type(x) is int and x in remap) for k, x in part)
                else:
                    hit = any(type(x) is int and x in remap for x in part)
                if hit:
                    break
                yield
            if hit:
                g = remap.get
                if pairs:
                    out = {}
                    for i in range(0, len(items), REKEY):
                        out.update((g(k, k) if type(k) is int else k, g(x, x) if type(x) is int else x)
                                   for k, x in items[i:i + REKEY])
                        yield
                else:
                    out = set()
                    for i in range(0, len(items), REKEY):
                        out.update(g(x, x) if type(x) is int else x for x in items[i:i + REKEY])
                        yield
                    out = type(v)(out) if not isinstance(v, set) else out
                v = out
        self._state[key][name] = v

    def _assemble(self):
        self.song.__dict__.update(self._state[("song",)])
        for h, a in self.hands.items():
            a.__dict__.update(self._state[("hand", h)])
            yield
        self._state = self._remap = None
        yield
        self._u = None                                  # (the unpickler, its memo of every object it made, let go of)
        self.done = True

    def close(self):
        """Given up before it was done (newer hands came, another document): the work still to do let go of - its
        steps hold this loader - and what was taken in so far with it."""
        while self._jobs:
            self._jobs.pop().close()
        self._state = self._u = self._remap = self._old_ids = None


def load(data):
    """(song, {hand: HandAnimator}) from build's bytes, in one go (tests, a screenshot: the editor uses Loader)."""
    ld = Loader(data)
    while not ld.step(math.inf):
        pass
    return ld.song, ld.hands

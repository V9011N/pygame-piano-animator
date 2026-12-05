"""Loading, fingering, pedals and hand crossings - no window needed."""
import math

from conftest import midi_path

import fingering as F
import hands
import midi_loader
from midi_loader import LEFT, RIGHT, MidiSong, Note, TrackInfo


def notes_at(pitches, hand=RIGHT, step=0.25, dur=0.24):
    return [Note(p, i * step, i * step + dur, 80, 0 if hand == RIGHT else 1, hand)
            for i, p in enumerate(pitches)]


def plan(notes, hand=RIGHT):
    vp = F.mirror_pitch if hand == LEFT else None
    g = F.group_notes(notes, vpitch=vp)
    r = F.plan_fingering(g, vp, hand=hand, context=notes)
    return [r.get(id(n)) for n in sorted(notes, key=lambda n: (n.start, n.pitch))]


def song_of(notes, duration=None):
    tracks = [TrackInfo(0, "Right", 0, 1, RIGHT), TrackInfo(1, "Left", 0, 1, LEFT)]
    return MidiSong(notes, tracks, duration or max(n.end for n in notes), [], [])


# ----- loading -------------------------------------------------------------------
def test_demo_song_loads_with_hands():
    s = midi_loader.load_song(midi_path("demo_song.mid"))
    assert len(s.notes) > 0
    assert {n.hand for n in s.notes} <= {RIGHT, LEFT}
    assert s.duration > 0


def test_pedals_are_switches():
    raw = [(0.0, 64, 44), (0.1, 64, 59), (0.2, 64, 70), (0.3, 64, 90), (0.4, 64, 30), (0.5, 67, 127)]
    assert midi_loader.pedal_switches(raw) == [(0.2, 64, 127), (0.4, 64, 0), (0.5, 67, 127)]
    s = song_of(notes_at([60, 62]))
    s2 = MidiSong(s.notes, s.tracks, s.duration, [], [], None, raw)
    assert s2.raw_controls == sorted(raw)
    assert not s2.sustain_at(0.15) and s2.sustain_at(0.25) and not s2.sustain_at(0.45)


# ----- fingering ---------------------------------------------------------------
def test_c_major_scale_right_hand():
    assert plan(notes_at([60, 62, 64, 65, 67, 69, 71, 72])) == [1, 2, 3, 1, 2, 3, 4, 5]


def test_thumb_and_pinky_pairs():
    assert F.thumb_pair(60, 62) and F.thumb_pair(64, 65)            # C-D, E-F
    assert F.thumb_pair(63, 66) and F.thumb_pair(70, 73)            # D#-F#, A#-C#
    assert not F.thumb_pair(60, 61) and not F.thumb_pair(60, 64)
    assert F.pinky_pair(71, 72) and not F.pinky_pair(61, 63)


def test_thumb_covers_two_black_keys_instead_of_rolling():
    chord = [Note(p, 0.0, 1.0, 80, 0, RIGHT) for p in (61, 63, 68, 73)]   # C#-D#-G#-C#
    assert plan(chord) == [1, 1, 3, 5]


def test_a_finger_takes_two_keys_only_when_nothing_else_reaches():
    # a free finger and every key in reach: one finger a key (not the thumb on the top two)
    chord = [Note(p, 0.0, 1.0, 80, 0, LEFT) for p in (53, 57, 62, 64)]     # LH F-A-D-E
    assert plan(chord, hand=LEFT) == [5, 4, 2, 1]
    chord = [Note(p, 0.0, 1.0, 80, 0, LEFT) for p in (48, 52, 57, 59)]     # LH C-E-A-B
    assert plan(chord, hand=LEFT).count(1) == 1
    # out of reach one finger a key: the thumb on two (test_thumb_covers_two_black_keys_instead_of_rolling)


def test_plain_chord_keeps_one_finger_per_note():
    chord = [Note(p, 0.0, 1.0, 80, 0, RIGHT) for p in (60, 62, 65, 69)]   # C-D-F-A
    assert plan(chord) == [1, 2, 3, 5]


def test_given_fingers_are_kept():
    ns = notes_at([60, 62, 64])
    ns[1] = Note(62, ns[1].start, ns[1].end, 80, 0, RIGHT, finger=4)
    assert plan(ns)[1] == 4


# ----- hands -------------------------------------------------------------------
def test_hand_pose_is_finite():
    import pygame
    from common import Keyboard, bottom_layout
    pygame.init()
    s = midi_loader.load_song(midi_path("demo_song.mid"))
    kb = Keyboard(bottom_layout((1600, 900))[0])
    for h in {n.hand for n in s.notes}:
        a = hands.HandAnimator(s, h)
        pose = a.pose(s.duration / 2, kb)
        pts = [p for c in pose["struct"]["chains"].values() for p in c]
        assert len(pose["struct"]["chains"]) == 5
        assert all(math.isfinite(v) for p in pts for v in p)


def test_crossing_hand_goes_over():
    def crossing(kind):
        ns = []
        for k in range(16):
            t = k * 0.25
            if kind == "L_up":
                ns.append(Note([60, 64, 67, 64][k % 4], t, t + 0.24, 70, 0, RIGHT))
            else:
                ns.append(Note([48, 52, 55, 52][k % 4], t, t + 0.24, 70, 1, LEFT))
        for k, t in enumerate([0, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0, 3.5]):
            if kind == "L_up":
                ns.append(Note([36, 43, 84, 86, 84, 43, 36, 43][k], t, t + 0.45, 80, 1, LEFT))
            else:
                ns.append(Note([79, 76, 36, 38, 36, 76, 79, 76][k], t, t + 0.45, 80, 0, RIGHT))
        return song_of(ns, 4.0)
    assert {e[2] for e in hands.crossing_episodes(crossing("L_up"))} == {LEFT}
    assert {e[2] for e in hands.crossing_episodes(crossing("R_down"))} == {RIGHT}


def test_repeated_chords_bounce_and_tremolo_rolls():
    rep = [Note(p, i * 0.2, i * 0.2 + 0.18, 80, 0, RIGHT) for i in range(8) for p in (60, 64)]
    a = hands.HandAnimator(song_of(rep), RIGHT)
    assert len(a.bounce_runs) == 1
    trem = []
    for i in range(12):
        ps = (64, 67) if i % 2 == 0 else (60,)
        trem += [Note(p, i * 0.1, i * 0.1 + 0.09, 80, 0, RIGHT) for p in ps]
    b = hands.HandAnimator(song_of(trem), RIGHT)
    assert len(b.roll_runs) == 1


def test_idle_hand_gets_out_of_the_way():
    import pygame
    from common import Keyboard, bottom_layout
    pygame.init()
    # the left hand plays a chord, rests while the right hand leaps down past
    # it and back up, then plays again
    ns = [Note(p, t, t + 0.6, 70, 1, LEFT) for t in (0.0, 7.0) for p in (48, 52, 55)]
    seq = [(0.0, 72), (0.4, 76), (1.6, 48), (1.9, 52), (2.5, 45), (3.0, 40), (3.3, 43),
           (4.2, 76), (4.5, 79), (5.2, 36), (5.5, 40), (6.2, 72), (6.5, 76)]
    ns += [Note(p, t, t + 0.28, 80, 0, RIGHT) for t, p in seq]
    s = song_of(ns, 8.0)
    assert hands.crossing_episodes(s) == []
    kb = Keyboard(bottom_layout((1600, 900))[0])
    an = {h: hands.HandAnimator(s, h) for h in (RIGHT, LEFT)}
    hands.pair_hands(an.values())
    xs = []
    for i in range(0, 8 * 30):
        t = i / 30
        x = {h: a.pose(t, kb)["wrist"][0] for h, a in an.items()}
        lx = 2 * an[LEFT].axis_x - x[LEFT]                      # back from the mirrored frame
        xs.append(lx)
        if 1.8 <= t <= 6.0:                                      # left hand idle: never crossed
            assert x[RIGHT] - lx > 0.6 * kb.white_w / 0.9 * hands.hand_span_inches()
    # it follows smoothly and is back on its chord in time
    assert max(abs(b - a) for a, b in zip(xs, xs[1:])) < 30
    assert abs(xs[int(7.0 * 30)] - xs[int(0.3 * 30)]) < 0.3 * kb.white_w


def test_fingers_stay_on_their_keys():
    import bisect
    import pygame
    from common import Keyboard, bottom_layout
    pygame.init()
    # left hand: 2 repeating on a white key between 5 and 1 on black keys, so
    # the hand sits forward and the index has to play its key further in
    ns = []
    for k in range(12):
        t = 0.5 + k * 0.3
        ns.append(Note(53, t, t + 0.27, 80, 1, LEFT, finger=2))
        ns.append(Note(46 if k % 2 == 0 else 56, t, t + 0.27, 80, 1, LEFT, finger=5 if k % 2 == 0 else 1))
    kb = Keyboard(bottom_layout((1600, 900))[0])
    a = hands.HandAnimator(song_of(ns, 4.5), LEFT)
    xs = []
    for i in range(4 * 60):
        t = i / 60
        pose = a.pose(t, kb)
        for f in (1, 2, 5):
            if a._pressing(f, t):
                n = a.by_finger[f][bisect.bisect_right(a.finger_starts[f], t) - 1]
                tip = pose["struct"]["chains"][f][-1]
                lo = kb.rect.h - kb.black_h if n.is_black else 0
                assert abs(tip[0] - kb.key_rects[n.pitch].centerx) < 0.1 * kb.white_w      # square across the key
                assert lo <= tip[1] <= kb.rect.h                                            # and on it
        if 1.0 < t < 4.0:
            xs.append((pose["struct"]["chains"][2][-1][0], a._pressing(2, t)))
    down = [x for x, p in xs if p]
    assert max(down) - min(down) < 0.1 * kb.white_w       # no twitching on the repeated key...
    air = [x for x, _ in xs]                              # ...nor lifted between (drawn back along the turned finger)
    assert max(air) - min(air) < 0.25 * kb.white_w


def test_impossible_given_fingering_is_repaired_for_playback():
    # an octave fingered 4-5 (as in a file): the player plays it 1-5, keeping
    # the 5; the editor (repair=False) keeps the file's fingers
    ns = []
    for k in range(4):
        t = k * 0.4
        ns += [Note(81, t, t + 0.3, 80, 0, RIGHT, finger=4), Note(93, t, t + 0.3, 80, 0, RIGHT, finger=5)]
    s = song_of(ns)
    a = hands.HandAnimator(s, RIGHT)
    assert [a.finger_for(n) for n in ns[:2]] == [1, 5]
    assert len(a.repaired) == 4
    b = hands.HandAnimator(s, RIGHT, repair=False)
    assert [b.finger_for(n) for n in ns[:2]] == [4, 5] and not b.repaired


def test_held_key_is_let_go_before_a_leap():
    # the octave is still down when the chord two octaves lower starts
    ns = [Note(72, 0.0, 0.52, 80, 0, RIGHT, finger=1), Note(84, 0.0, 0.52, 80, 0, RIGHT, finger=5),
          Note(48, 0.5, 0.8, 80, 0, RIGHT, finger=1), Note(52, 0.5, 0.8, 80, 0, RIGHT, finger=3)]
    a = hands.HandAnimator(song_of(ns), RIGHT)
    ends = {n.pitch: e for s, e, n in a.performance}
    assert ends[84] <= 0.5 - 0.1


def test_hand_split_keeps_to_the_top_speed():
    import hand_split
    import fingering as F
    # Liszt-style alternation (Dante Sonata): repeated high chords for the
    # right hand, low and middle chords for the left, ~0.11 s apart. The left
    # hand must not take the bottom of the high chords and then leap down.
    ns = []
    t = 0.0
    for _ in range(3):
        for chord in ([70, 76, 79, 82], [38, 43, 46, 52], [69, 76, 81], [55, 58, 64]):
            for _ in range(2):
                ns += [Note(p, t, t + 0.06, 80, 0, None) for p in chord]
                t += 0.11
    split = hand_split.split_hands(ns)
    for n in ns:
        if n.pitch >= 69:
            assert split[id(n)] == RIGHT
    # and no hand has to move faster than the top speed
    for h in (LEFT, RIGHT):
        mine = sorted((n for n in ns if split[id(n)] == h), key=lambda n: n.start)
        groups = F.group_notes(mine)
        for (t0, a), (t1, b) in zip(groups, groups[1:]):
            wk = lambda ps: (F.key_pos(max(ps)) - hand_split.HAND_WK, F.key_pos(min(ps)))
            ra, rb = wk([n.pitch for n in a]), wk([n.pitch for n in b])
            gap = max(0.0, rb[0] - ra[1], ra[0] - rb[1])
            assert F.travel_time(gap) <= F.MOVE_SHARE * (t1 - t0) + 1e-6


def test_hands_keep_to_the_top_speed_and_play_what_they_do():
    import math
    import pygame
    import fingering as F
    from common import Keyboard, Performance, bottom_layout
    pygame.init()
    # right hand: quick leaps between a middle chord and two octaves up, the
    # last of them too quick for the default top speed
    ns = []
    for k, (t, chord) in enumerate([(0.2, [60, 64, 67]), (0.6, [84, 88, 91]), (0.8, [60, 64, 67]),
                                    (1.1, [84, 88, 91]), (1.22, [60, 64, 67]), (1.8, [72])]):
        ns += [Note(p, t, t + 0.15, 80, 0, RIGHT) for p in chord]
    s = song_of(ns, 2.5)
    kb = Keyboard(bottom_layout((1600, 900))[0])
    a = hands.HandAnimator(s, RIGHT)
    # every finger lets go early enough to reach its next key at the top speed
    for f, fns in a.by_finger.items():
        st, en = a.finger_starts[f], a.finger_ends[f]
        for i in range(1, len(fns)):
            if fns[i].pitch != fns[i - 1].pitch:
                need = F.travel_time(F.key_pos(fns[i].pitch) - F.key_pos(fns[i - 1].pitch), a.max_speed)
                assert st[i] - en[i - 1] >= need - 1e-6
    assert a.delayed >= 1                       # the last leap is struck late rather than rushed
    # the animation never goes faster than that either
    ppm = None
    prev = None
    fps = 120
    for i in range(int(2.4 * fps)):
        pose = a.pose(i / fps, kb)
        ppm = pose["ppi"] / 0.0254
        st = pose["struct"]
        w = ((st["wrist"][0][0] + st["wrist"][1][0]) / 2, (st["wrist"][0][1] + st["wrist"][1][1]) / 2)
        tips = [c[-1] for c in st["chains"].values()]
        if prev:
            assert math.hypot(w[0] - prev[0][0], w[1] - prev[0][1]) * fps / ppm <= a.max_speed * 1.02
            for p, q in zip(tips, prev[1]):
                assert math.hypot(p[0] - q[0], p[1] - q[1]) * fps / ppm <= a.max_speed * 1.35
        prev = (w, tips)
    # what is heard is exactly what the hands play: their press / release times
    perf = Performance.from_animators([a])
    assert sorted((p, r, id(n)) for p, r, n in perf.items) == sorted((p, r, id(n)) for p, r, n in a.performance)
    late = [p - n.start for p, r, n in a.performance if p > n.start + 1e-6]
    assert late and max(late) <= hands.MAX_DELAY_T + 1e-6


def test_finger_anticipation_goes_down_to_just_in_time():
    import pianist
    # a C major scale at 8 notes a second: how early does the thumb set off
    # for the notes it passes under to?
    scale = [60, 62, 64, 65, 67, 69, 71, 72, 74, 76, 77]
    ns = [Note(p, 0.3 + i * 0.125, 0.3 + i * 0.125 + 0.12, 80, 0, RIGHT) for i, p in enumerate(scale)]
    head = {}
    for v in (-1.0, 0.0):
        p = pianist.Pianist("t")
        p.behavior["antic_fingers"] = v
        a = hands.HandAnimator(song_of(ns), RIGHT, pianist=p)
        k = len(a.by_finger[1])
        assert k >= 3                                  # the thumb passes under at least twice
        head[v] = [a.finger_starts[1][i + 1] - a._prep_window(1, i)[0] for i in range(k - 1)]
    assert all(h <= 0.1 for h in head[-1.0])            # just in time
    assert all(h >= 0.2 for h in head[0.0])             # the old lowest setting: two notes ahead


def _chromatic_octaves(velocity):
    ps = list(range(54, 66)) + list(range(66, 54, -1))
    ns = []
    for i, p in enumerate(ps):
        t = 0.3 + i * 0.14
        ns += [Note(p, t, t + 0.12, velocity, 0, RIGHT), Note(p + 12, t, t + 0.12, velocity, 0, RIGHT)]
    return ns


def test_chromatic_octaves_play_white_keys_up_among_the_black_ones():
    import pygame
    from common import Keyboard, bottom_layout
    pygame.init()
    # soft right-hand chromatic octaves up and down: white keys are played up
    # by the black keys, so the hand doesn't move in and out with every octave
    ns = _chromatic_octaves(45)
    kb = Keyboard(bottom_layout((1600, 900))[0])
    a = hands.HandAnimator(song_of(ns), RIGHT)
    front = kb.rect.h - kb.black_h
    ys = []
    for i in range(int(3.5 * 60)):
        t = 0.6 + i / 60
        pose = a.pose(t, kb)
        ys.append(pose["wrist"][1] / pose["ppi"])
    for n in ns:
        if not n.is_black:
            assert a.white_up[id(n)] == 1.0
            assert a.key_target(n.pitch, 5, n)[1] > front          # past the black keys' front
    travel = sum(abs(b - c) for b, c in zip(ys, ys[1:])) / 3.5
    assert travel < 4.0                                   # in/s in and out (it was ~8 before)


def test_loud_notes_are_played_near_the_front_of_the_keys():
    import pygame
    import pianist
    from common import Keyboard, bottom_layout
    pygame.init()
    kb = Keyboard(bottom_layout((1600, 900))[0])
    front = kb.rect.h - kb.black_h
    # fortissimo chromatic octaves: white keys stay below the black ones, for leverage
    ns = _chromatic_octaves(120)
    a = hands.HandAnimator(song_of(ns), RIGHT)
    a._ensure_layout(kb)
    for n in ns:
        lo, hi = a._key_depths(n.pitch, n, 5)
        y = a.key_target(n.pitch, 5, n)[1]
        assert lo <= y <= hi
        if not n.is_black:
            assert y < front
    assert hands.loudness(120) == 1.0 and hands.loudness(40) == 0.0 < hands.loudness(80) < 1.0
    # the pianist's playing area bounds it all: nothing past `key_area_far`
    p = pianist.Pianist("t")
    p.behavior["key_area_far"] = 0.5
    b = hands.HandAnimator(song_of(_chromatic_octaves(40)), RIGHT, pianist=p)
    b._ensure_layout(kb)
    for n in b.by_finger[5]:
        lo, hi = b._key_depths(n.pitch, n, 5)
        full = b._key_depths(n.pitch)
        assert abs(hi - full[1]) < 1e-9 and b.key_target(n.pitch, 5, n)[1] <= hi
    assert all(b.key_target(n.pitch, 5, n)[1] < front for n in b.by_finger[5] if not n.is_black)


def test_fingers_aim_where_they_are_going_without_snapping():
    import math
    import pygame
    from common import Keyboard, bottom_layout
    pygame.init()
    kb = Keyboard(bottom_layout((1600, 900))[0])
    a = hands.HandAnimator(song_of(notes_at([60, 64, 67, 72])), RIGHT)
    a._ensure_layout(kb)
    wx, wy, psi = 500.0, -60.0, 0.0
    blx, bly, blz = a.base_local[2]
    hmin, hmax = a._reach_range(2, blz - 20.0, 0.99)
    # a target within reach but 60 degrees out, far past the index finger's
    # splay: it is brought to the nearest point on the limit's line, not
    # swung round at full length (the old clamp: 0.9 of the reach)
    ang = math.radians(60)
    x, y = wx + blx + 0.9 * hmax * math.sin(ang), wy + bly + 0.9 * hmax * math.cos(ang)
    cx, cy = a._clamp_tip(2, x, y, 20.0, wx, wy, psi)
    assert math.hypot(cx - wx - blx, cy - wy - bly) < 0.75 * hmax
    # the spot along a key changes smoothly as the hand moves across (the old
    # choice jumped up to 1.5 in at once)
    kx = a.key_target(67, 2)[0]
    for p in (62, 64, 66, 68):
        for f in (2, 3, 4, 5):
            ys = [a._key_spot(p, f, (kx - 300 + i * 0.5, wy, psi))[1] for i in range(1200)]
            assert max(abs(b - c) for b, c in zip(ys, ys[1:])) < 0.3 * a.ppi


def test_a_held_middle_voice_stays_down_under_moving_octaves():
    import fingering as F
    # Op. 25 No. 10, 0:06: the right hand holds D5 with 2 while its octaves
    # move by step around it (1-5 / 1-4); then 2 steps down to B4
    ns = []
    octs = [71, 70, 71, 70, 69, 68, 69, 68, 69, 68, 67, 66, 67]
    for i, p in enumerate(octs):
        t = 0.2 + i * 0.139
        ns += [Note(p, t, t + 0.13, 90, 0, RIGHT), Note(p + 12, t, t + 0.13, 90, 0, RIGHT)]
    ns += [Note(74, 0.2, 1.03, 90, 0, RIGHT, finger=2), Note(71, 1.034, 1.6, 90, 0, RIGHT, finger=2)]
    a = hands.HandAnimator(song_of(ns), RIGHT)
    held = {n.pitch: r - p for p, r, n in a.performance if n.pitch in (74, 71) and n.finger}
    assert held[74] >= 0.8 * 0.83                   # kept down, not let go at the next octave
    assert a._jump_lift(ns[-2], ns[-1]) <= 0.05     # a step in the same voice stays legato
    # a stretch the hand can make is a range of places, not a point
    lo, hi = F.hand_range([70, 82], [1, 4])          # an octave with 1-4: wider than 1-4's spacing
    assert hi - lo > 0.5


def test_octaves_open_to_1_5_around_a_held_inner_note():
    import fingering as F
    # Op. 25 No. 10's middle voice: D5 held under moving octaves - without it
    # the black-key octaves take 4 on top (Hanon); with it, 1-5 around a 2
    def octaves(held):
        ns = []
        for i, p in enumerate([71, 70, 71, 70, 69, 68, 69, 68]):
            t = 0.2 + i * 0.139
            ns += [Note(p, t, t + 0.13, 90, 0, RIGHT), Note(p + 12, t, t + 0.13, 90, 0, RIGHT)]
        if held:
            ns.append(Note(74, 0.2, 1.03, 90, 0, RIGHT))
        return ns
    for held in (False, True):
        ns = octaves(held)
        fing = hands.HandAnimator(song_of(ns), RIGHT).fingering
        tops = [fing[id(n)] for n in ns if n.pitch >= 80 and n.start < 1.0]
        if held:
            assert all(f == 5 for f in tops)
            assert fing[id(ns[-1])] == 2
        else:
            assert 4 in tops
    # no pair of fingers in a chord is asked to reach further than it can,
    # neighbours or not: an octave can't be 1-3 with 2 between them
    assert F.inner_room_cost([(70, 1), (74, 2), (82, 4)]) > 0 == F.inner_room_cost([(70, 1), (74, 2), (82, 5)])


def test_the_hand_reaches_an_octave_with_a_held_middle_finger():
    import pygame
    from common import Keyboard, bottom_layout
    pygame.init()
    # A4-D5-A5 held with 1-3-5 (Op. 25 No. 10's middle voice): the hand fit
    # puts every finger on its key (with the middle finger's old +-12 degree
    # splay it fell 0.12 in short)
    ns = [Note(69, 0.2, 1.2, 90, 0, RIGHT, finger=1), Note(74, 0.2, 1.2, 90, 0, RIGHT, finger=3),
          Note(81, 0.2, 1.2, 90, 0, RIGHT, finger=5)]
    kb = Keyboard(bottom_layout((1600, 900))[0])
    a = hands.HandAnimator(song_of(ns), RIGHT)
    pose = a.pose(0.7, kb)
    for n in ns:
        f = a.fingering[id(n)]
        tip = pose["struct"]["chains"][f][-1]
        assert abs(tip[0] - kb.key_rects[n.pitch].centerx) < 0.1 * kb.white_w


def _smf(tracks, division=480):
    import struct

    def vlq(n):
        out = [n & 0x7F]
        n >>= 7
        while n:
            out.insert(0, (n & 0x7F) | 0x80)
            n >>= 7
        return bytes(out)
    body = b""
    for events in tracks:
        data = b"".join(vlq(d) + e for d, e in events) + b"\x00\xff\x2f\x00"
        body += b"MTrk" + struct.pack(">I", len(data)) + data
    return b"MThd" + struct.pack(">IHHH", 6, 1, len(tracks), division) + body


def test_damaged_midi_files_are_repaired(tmp_path):
    import pretty_midi
    # an impossible key signature, a data byte over 127, and a file cut off mid-event
    files = {
        "badkey": _smf([[(0, b"\xff\x59\x02\x14\x00"), (0, b"\x90\x3c\x50"), (480, b"\x80\x3c\x40")]]),
        "badbyte": _smf([[(0, b"\x90\x3c\xd0"), (480, b"\x80\x3c\x40"), (0, b"\x90\x40\x50"), (480, b"\x80\x40\x40")]]),
    }
    good = _smf([[(0, b"\x90\x3c\x50"), (480, b"\x80\x3c\x40"), (0, b"\x90\x40\x50"), (480, b"\x80\x40\x40")]])
    files["truncated"] = good[:-9]
    for name, data in files.items():
        p = tmp_path / (name + ".mid")
        p.write_bytes(data)
        s = midi_loader.load_song(str(p))
        assert s.notes and s.notes[0].pitch == 60, name
        assert s.cleanup, name
    # repairing an undamaged file changes nothing
    import io
    clean, fixed = midi_loader.repair_smf(open(midi_path("demo_song.mid"), "rb").read())
    a = pretty_midi.PrettyMIDI(midi_path("demo_song.mid"))
    b = pretty_midi.PrettyMIDI(io.BytesIO(clean))
    key = lambda pm: sorted((round(n.start, 4), n.pitch, n.velocity) for i in pm.instruments for n in i.notes)
    assert fixed == 0 and key(a) == key(b)


def test_repaired_and_sanitized_files_export_their_fingering(tmp_path):
    import struct
    good = _smf([[(0, b"\x90\x3c\x50"), (480, b"\x80\x3c\x40"), (0, b"\x90\x40\x50"), (480, b"\x80\x40\x40")]])
    riff = b"RIFF" + struct.pack("<I", len(good) + 12) + b"RMIDdata" + struct.pack("<I", len(good)) + good
    doubled = _smf([[(0, b"\x90\x3c\x50"), (480, b"\x80\x3c\x40")], [(0, b"\x91\x3c\x50"), (480, b"\x81\x3c\x40")]])
    files = {"badbyte": _smf([[(0, b"\x90\x3c\xd0"), (480, b"\x80\x3c\x40"),
                               (0, b"\x90\x40\x50"), (480, b"\x80\x40\x40")]]),
             "truncated": good[:-9], "riff": riff, "doubled": doubled}
    for name, data in files.items():
        src, dst = tmp_path / (name + ".mid"), tmp_path / (name + "_fingered.mid")
        src.write_bytes(data)
        s = midi_loader.load_song(str(src))
        fing = {id(n): 3 for n in s.notes}
        # every note marked, counted once even when it was doubled on two tracks
        assert midi_loader.save_fingered_midi(str(src), str(dst), s.notes, fing) == len(s.notes), name
        back = midi_loader.load_song(str(dst))
        assert [(n.pitch, n.hand, n.finger) for n in back.notes] == [(n.pitch, n.hand, 3) for n in s.notes], name


def test_only_the_piano_part_of_a_full_score_is_kept(tmp_path):
    # a concerto's full score: a piano solo track plus orchestra tracks
    piano = [(0, b"\xff\x03\x0aPIANO SOLO"), (0, b"\xc0\x00"),
             (0, b"\x90\x3c\x50"), (0, b"\x90\x3c\x50"),        # the same key struck twice at once
             (480, b"\x80\x3c\x40"), (0, b"\x90\x40\x50"), (960, b"\x80\x40\x40")]
    piano2 = [(0, b"\xff\x03\x05Piano"), (0, b"\xc1\x00"), (240, b"\x91\x40\x50"),   # E4 again while still down
              (480, b"\x81\x40\x40")]
    violin = [(0, b"\xff\x03\x09Violini I"), (0, b"\xc2\x30"), (0, b"\x92\x48\x50"), (480, b"\x82\x48\x40")]
    timp = [(0, b"\xff\x03\x07Timpani"), (0, b"\xc3\x2f"), (0, b"\x93\x28\x50"), (480, b"\x83\x28\x40")]
    p = tmp_path / "score.mid"
    p.write_bytes(_smf([piano, piano2, violin, timp]))
    s = midi_loader.load_song(str(p))
    assert sorted(n.pitch for n in s.notes) == [60, 64, 64]         # no violin (72) or timpani (40), C4 once
    first_e = min((n for n in s.notes if n.pitch == 64), key=lambda n: n.start)
    assert first_e.end <= 0.75 + 1e-6                               # ended where the key is struck again
    assert {t.name for t in s.tracks} == {"PIANO SOLO", "Piano"}
    assert any("dropped 2 other instrument" in line for line in s.cleanup)
    # a file with nothing recognisably piano keeps all its tracks
    q = tmp_path / "strings.mid"
    q.write_bytes(_smf([violin, timp]))
    assert len(midi_loader.load_song(str(q)).notes) == 2


def test_hand_split_with_voice_tracks_and_repeated_chords():
    import hand_split
    # two unlabelled tracks (voices) and a chord struck twice: the track
    # memory and the repeated-chord rule used the same variable (crashed)
    ns = []
    for k in range(6):
        t = k * 0.2
        ns += [Note(p, t, t + 0.18, 80, 0, None) for p in (72, 76)]
        ns += [Note(p, t, t + 0.18, 80, 1, None) for p in (48, 55)]
    split = hand_split.split_hands(ns)
    assert all(split[id(n)] == (RIGHT if n.pitch > 60 else LEFT) for n in ns)


def test_track_hands_give_way_only_where_a_hand_cant_keep_up():
    import hand_split
    # the ossia cadenza of Rachmaninoff 3 (0:57): one track holds both hands'
    # notes - a chord low and an octave high, alternating every 0.08 s
    ns, prefer = [], {}
    for k in range(16):
        t = k * 0.082
        ps = (48, 52, 55) if k % 2 == 0 else (84, 96)
        for p in ps:
            n = Note(p - (k // 2) % 3, t, t + 0.07, 80, 1, LEFT)
            ns.append(n)
            prefer[id(n)] = LEFT
    split = hand_split.split_hands(ns, prefer=prefer)
    high = [n for n in ns if n.pitch > 70]
    assert sum(split[id(n)] == RIGHT for n in high) >= len(high) - 2      # the free hand takes them
    # where the tracks are playable they are followed exactly - crossings included
    ns, prefer = [], {}
    for k in range(8):
        t = k * 0.25
        r = Note(60 + k % 3, t, t + 0.2, 80, 0, RIGHT)
        lft = Note(64 + k % 3, t + 0.12, t + 0.2, 80, 1, LEFT)          # the left hand crossed above
        ns += [r, lft]
        prefer[id(r)], prefer[id(lft)] = RIGHT, LEFT
    split = hand_split.split_hands(ns, prefer=prefer)
    assert all(split[id(n)] == prefer[id(n)] for n in ns)


def test_wrist_glides_through_scale_runs_and_arpeggios_are_left_alone():
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1600, 900))[0])
    major = [0, 2, 4, 5, 7, 9, 11]
    up = [60 + 12 * o + x for o in range(3) for x in major] + [96]
    scale = notes_at(up + up[-2::-1], step=0.08, dur=0.084)
    a = hands.HandAnimator(song_of(scale), RIGHT)
    a._ensure_layout(kb)
    assert len(a.runs) == 1
    xs, close = [], 0
    t = scale[0].start
    while t < scale[-1].end:
        wx, wy, psi = a._limited_at(t)
        xs.append(wx)
        a.pose(t, kb)
        c = a._run_w(t)
        tips = a._separate({f: a._limit_tip(f, p, wx, wy, psi, c) for f, p in a._limited_tips(t).items()},
                           wx, wy, psi, t, c)
        loc = {f: hands.HandAnimator._rot(x - wx, y - wy, -psi)[0] for f, (x, y, _) in tips.items()}
        close += any(loc[f + 1] - loc[f] < 0.5 * kb.white_w for f in (2, 3, 4))
        t += 1 / 60
    v = [b - x for x, b in zip(xs, xs[1:])]
    signs = [1 if d > 0.3 else -1 for d in v if abs(d) > 0.3]
    reversals = sum(1 for p, q in zip(signs, signs[1:]) if p != q)
    assert reversals <= 4, reversals          # up and back down: one turn (was 18)
    assert close == 0                          # fingers compress, but never overlap
    # arpeggios (thirds and wider) are not runs: their motion is untouched
    arp = [60, 64, 67, 72, 76, 79, 84, 88, 91, 96]
    b = hands.HandAnimator(song_of(notes_at(arp + arp[-2::-1], step=0.09)), RIGHT)
    assert b.runs == []


def test_hand_flattens_for_an_octave_and_spreads_like_a_real_hand():
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1600, 900))[0])
    # the span pose (thumb 72 deg out, little finger 45 deg) is the pianist's span
    geo = hands.HandGeometry()
    assert abs(geo.span_units() * hands.INCHES_PER_UNIT - hands.HAND_SPAN_IN) < 0.01
    octave = [Note(60, 1.0, 2.0, 80, 0, RIGHT, 1), Note(72, 1.0, 2.0, 80, 0, RIGHT, 5)]
    third = [Note(60, 1.0, 2.0, 80, 0, RIGHT, 1), Note(64, 1.0, 2.0, 80, 0, RIGHT, 3)]
    a = hands.HandAnimator(song_of(octave), RIGHT)
    b = hands.HandAnimator(song_of(third), RIGHT)
    for x in (a, b):
        x._ensure_layout(kb)
    assert abs(a._low(1.5) - (1 - hands.FLAT_DROP)) < 1e-6     # an octave: the hand drops and flattens
    assert b._low(1.5) == 1.0                                  # a third: its usual height
    # both keys of the octave under their fingers while held
    wx, wy, psi = a._limited_at(1.5)
    tips = a._limited_tips(1.5)
    for f, n in ((1, octave[0]), (5, octave[1])):
        kx, _ = a.key_target(n.pitch, f, n)
        tip = a._limit_tip(f, tips[f], wx, wy, psi, 0.0, a._key_weight(f, 1.5)[0], a._low(1.5))
        assert abs(tip[0] - kx) < 0.1 * kb.white_w
    # in the air the little finger keeps a comfortable spread, not its full stretch
    lo, hi = a._splay_at(5, 0.0, stretch=0.0)
    assert abs(math.degrees(hi) - hands.SPLAY_COMFORT_DEG[5][1]) < 1e-9


def test_a_short_thumb_still_rests_in_a_curve():
    import math
    import pianist
    from hands import HandGeometry, static_skeleton, NATURAL_THUMB_REACH
    for change in ({}, {"mc1": 3.6, "pp1": 2.5, "dp1": 2.1}):
        anatomy = dict(pianist.active().anatomy)
        anatomy.update(change)
        geo = HandGeometry(anatomy)
        th = static_skeleton(geo, "natural")["struct"]["chains"][1]
        assert math.dist(th[0], th[-1]) <= NATURAL_THUMB_REACH * sum(geo.bones[1]) + 1e-6, change


def test_a_tremolo_is_played_from_one_place(screen):
    # Dante Sonata's opening tremolo: Eb-A-Eb (5-3-1) over and over, the left hand
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    ps = [27, 33, 39] * 10
    notes = [Note(p, 1.0 + 0.08 * i, 1.0 + 0.08 * i + 0.07, 80, 1, LEFT) for i, p in enumerate(ps)]
    tracks = [TrackInfo(0, "Right", 0, 1, RIGHT), TrackInfo(1, "Left", 0, 1, LEFT)]
    a = hands.HandAnimator(MidiSong(notes, tracks, 5.0, [], []), LEFT)
    assert len(a.trems) == 1 and a.trems[0][0] == notes[0].start
    a._ensure_layout(kb)
    xs = [a._pose_wrist(a.pose(1.4 + 0.01 * i, kb))[0] for i in range(150)]
    assert (max(xs) - min(xs)) / a.ppi < 0.25, (max(xs) - min(xs)) / a.ppi      # the wrist holds still
    # and the figures that aren't tremolos aren't: a scale, an arpeggio, a repeated note
    for ps in (list(range(48, 72)), [48, 52, 55, 60, 64, 67, 72, 67, 64, 60, 55, 52, 48], [60] * 12):
        ns = [Note(p, 1.0 + 0.08 * i, 1.07 + 0.08 * i, 80, 0, RIGHT) for i, p in enumerate(ps)]
        b = hands.HandAnimator(MidiSong(ns, tracks, 5.0, [], []), RIGHT)
        assert b.trems == [], ps
    # a broken chord repeated over more than a hand can reach (Op. 25 No. 12) is played moving
    wide = [Note(p, 1.0 + 0.08 * i, 1.07 + 0.08 * i, 80, 0, RIGHT) for i, p in enumerate([43, 48, 64, 55] * 4)]
    assert hands.HandAnimator(MidiSong(wide, tracks, 5.0, [], []), RIGHT).trems == []
    # an octave tremolo still holds still
    octave = [Note(p, 1.0 + 0.08 * i, 1.07 + 0.08 * i, 80, 0, RIGHT) for i, p in enumerate([60, 72] * 6)]
    assert len(hands.HandAnimator(MidiSong(octave, tracks, 5.0, [], []), RIGHT).trems) == 1


def test_a_rolled_chord_too_wide_to_hold_is_let_go_in_time(screen):
    # a tenth with 3 and 5 can't be held: the lower key is let go so the hand reaches the top one
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    ns = [Note(48, 1.0, 1.3, 80, 0, RIGHT), Note(64, 1.004, 1.3, 80, 0, RIGHT), Note(60, 2.0, 2.3, 80, 0, RIGHT)]
    a = hands.HandAnimator(song_of(ns, 3.0), RIGHT, fingering={id(ns[0]): 3, id(ns[1]): 5, id(ns[2]): 1})
    assert a.rolled == 1
    heard = {id(n): (s, e) for s, e, n in a.performance}
    assert heard[id(ns[0])][1] < heard[id(ns[1])][0]                 # let go before the top is struck
    a._ensure_layout(kb)
    for n in ns[:2]:
        s, e = heard[id(n)]
        tip = a.pose(s + 0.01, kb)["struct"]["chains"][a.finger_for(n)][-1]
        r = kb.key_rects[n.pitch]
        assert r.left - 0.25 * kb.white_w <= tip[0] <= r.right + 0.25 * kb.white_w, n.pitch


def test_hands_start_uncrossed(screen):
    # Dante Sonata: the left hand starts alone, above where the right hand will come in much later
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    ns = [Note(p, t, t + 0.5, 80, 1, LEFT) for t in (1.0, 2.0, 3.0) for p in (57, 69)]
    ns += [Note(p, 6.0, 6.5, 80, 0, RIGHT) for p in (45, 48, 54)]
    s = song_of(ns, 7.0)
    an = {h: hands.HandAnimator(s, h) for h in (RIGHT, LEFT)}
    hands.pair_hands(an.values())
    for t in (0.0, 0.5, 1.0, 2.5):
        x = {h: an[h]._pose_wrist(an[h].pose(t, kb))[0] for h in an}
        assert x[RIGHT] > x[LEFT], t


def test_the_idle_pull_stops_at_the_next_notes(screen):
    # Op. 25 No. 6: the right hand rests far from the left one; drawn toward it,
    # it never passes the chord it plays next (and so never jerks back)
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    ns = [Note(p, 0.3 * i, 0.3 * i + 0.25, 70, 1, LEFT) for i in range(30) for p in (44, 51)]
    ns += [Note(p, 1.0, 1.4, 80, 0, RIGHT) for p in (91, 94)] + [Note(p, 4.0, 4.4, 80, 0, RIGHT) for p in (76, 80)]
    s = song_of(ns, 9.0)
    an = {h: hands.HandAnimator(s, h) for h in (RIGHT, LEFT)}
    hands.pair_hands(an.values())
    r = an[RIGHT]
    r._ensure_layout(kb)
    xn = r._hand_at(4.0)[0]
    xs = [r._limited_at(1.5 + 0.02 * i)[0] for i in range(125)]
    assert min(xs) > xn - 0.3 * kb.white_w, (min(xs), xn)


def test_a_hand_resting_where_it_plays_next_stays_put(screen):
    # Op. 25 No. 6 at 0:25: the right hand rests high up between two passages
    # there, while the left plays far below; it isn't drawn down and back
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    ns = [Note(p, 0.3 * i, 0.3 * i + 0.25, 70, 1, LEFT) for i in range(30) for p in (44, 51)]
    ns += [Note(p, 1.0, 1.4, 80, 0, RIGHT) for p in (94, 97)] + [Note(p, 4.0, 4.4, 80, 0, RIGHT) for p in (95, 98)]
    s = song_of(ns, 9.0)
    an = {h: hands.HandAnimator(s, h) for h in (RIGHT, LEFT)}
    hands.pair_hands(an.values())
    r = an[RIGHT]
    r._ensure_layout(kb)
    xs = [r._limited_at(1.5 + 0.02 * i)[0] for i in range(125)]
    assert min(xs) > r._limited_at(1.45)[0] - 0.3 * kb.white_w, (min(xs), max(xs))   # never drawn down


def test_chromatic_run_fingers_do_not_twitch():
    # 1-3 chromatic scale (1-2-3 at E-F-F#, B-C-C#): a finger heading for its next key
    # waits for the neighbour still on a key in its way instead of being held back by
    # it and hopping on, and isn't pushed back off its neighbour as it lets go of a
    # key next to that one's - no back-and-forth (was 5 or 6 for the index and middle)
    from common import Keyboard, bottom_layout
    fing = [1, 3, 1, 3, 1, 2, 3, 1, 3, 1, 3, 2]
    step = 0.06
    ns = [Note(60 + i, 0.5 + i * step, 0.5 + i * step + step * 0.95, 80, 0, RIGHT,
               finger=1 if i % 12 == 0 else fing[i % 12]) for i in range(25)]
    kb = Keyboard(bottom_layout((1600, 900))[0])
    a = hands.HandAnimator(song_of(ns, 2.5), RIGHT)
    xs = {f: [] for f in (2, 3)}
    t = 0.0
    while t < 0.6 + 25 * step:
        p = a.pose(t, kb)
        for f in xs:
            xs[f].append(p["struct"]["chains"][f][-1][0])
        t += 1 / 60
    for f, v in xs.items():
        d = [b - x for x, b in zip(v, v[1:])]
        d = [x for x in d if abs(x) > 2]                  # (still frames between don't hide a step back)
        back = sum(1 for p, q in zip(d, d[1:]) if p * q < 0)
        assert back == 0, (f, back)


def test_thumb_passing_under_is_hidden_by_the_hand():
    # C major scale, thumb under at F: wherever it would only show between the
    # fingers, the picture is the hand without its thumb
    import pygame
    import skins
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1600, 900))[0])
    ns = [Note(p, i * 0.15, i * 0.15 + 0.14, 80, 0, RIGHT, finger=f)
          for i, (p, f) in enumerate(zip((60, 62, 64, 65, 67, 69, 71, 72), (1, 2, 3, 1, 2, 3, 4, 5)))]
    a = hands.HandAnimator(song_of(ns), RIGHT)
    cartoon = skins.normalize({"style": "cartoon"})
    tucked = 0
    t = 0.2
    while t < 0.6:
        pose = dict(a.pose(t, kb), skin=cartoon)
        fy = pose["front_y"]
        h = skins._Hand(pose["struct"], lambda q: (q[0], fy - q[1], q[2]), pose["ppi"], cartoon)
        zone = skins._tuck_zone(h)
        t += 1 / 60
        if zone is None:
            continue
        tucked += 1
        shots = []
        for hide in (False, True):
            surf = pygame.Surface((1600, 900))
            surf.fill((40, 120, 40))
            if hide:                                  # the hand without its thumb, drawn plainly
                old = skins._tuck_zone
                skins._Hand.hide_thumb, skins._tuck_zone = True, (lambda h: None)
                try:
                    skins.draw_poses(surf, [pose])
                finally:
                    skins._Hand.hide_thumb = False
                    skins._tuck_zone = old
            else:
                skins.draw_poses(surf, [pose])
            shots.append(surf)
        cx = sum(p[0] for p in zone) / 4
        cy = sum(p[1] for p in zone) / 4
        for x, y, *_ in h.chains[1][1:]:              # thumb points inside the zone (pulled in off its edge)
            q = (x + 0.15 * (cx - x), y + 0.15 * (cy - y))
            if skins._inside((x, y), zone) and skins._inside(q, zone):
                c0, c1 = shots[0].get_at((int(q[0]), int(q[1]))), shots[1].get_at((int(q[0]), int(q[1])))
                assert max(abs(u - v) for u, v in zip(c0[:3], c1[:3])) <= 3, (t, c0, c1)
    assert tucked > 0


def test_chromatic_octaves_glide_as_a_run():
    # descending chromatic octaves, 1-4 on black keys and 1-5 on white: a run (the hand
    # glides, and the key fit moves it rather than turning it for each 4 and 5)
    import math
    from common import Keyboard, bottom_layout
    black = {1, 3, 6, 8, 10}
    ns = []
    for i in range(14):
        p, t = 82 - i, 0.3 + i * 0.12
        ns += [Note(p - 12, t, t + 0.1, 90, 0, RIGHT, finger=1),
               Note(p, t, t + 0.1, 90, 0, RIGHT, finger=4 if p % 12 in black else 5)]
    kb = Keyboard(bottom_layout((1600, 900))[0])
    a = hands.HandAnimator(song_of(ns), RIGHT)
    assert len(a.runs) == 1
    turns, t = [], 0.5
    while t < 0.3 + 13 * 0.12:
        a.pose(t, kb)
        turns.append(math.degrees(a._limited_at(t)[2]))
        t += 1 / 60
    turning = sum(abs(b - x) for x, b in zip(turns, turns[1:]))
    assert turning < 102, turning              # (112 when each octave was fitted on its own)


def test_split_keeps_a_repeated_chord_in_its_hand():
    # left hand repeating A#3-C#4-E4 under a fast right-hand chromatic scale, once with
    # F#4 on top: that F#4 stays with its chord, not taken by the scale's thumb mid-run
    import hand_split
    ns = [Note(67 + i, i * 0.08, i * 0.08 + 0.075, 80, 0, RIGHT) for i in range(20)]
    for k, t in enumerate((0.0, 0.16, 0.32, 0.48, 0.64, 0.80, 0.96, 1.12)):
        for p in (58, 61, 66 if k == 4 else 64):
            ns.append(Note(p, t + 0.012, t + 0.11, 70, 0, RIGHT))
    r = hand_split.split_hands(ns)
    assert all(r[id(n)] == (RIGHT if n.pitch >= 67 else LEFT) for n in ns)


def test_wide_chord_with_the_thumb_on_two_keys_is_rolled():
    # LH G1 + A#2-C3, the thumb on both top keys (as in Scriabin's Fantasy Op. 28): too
    # wide, so rolled - two notes with one finger have no stretch between them (KeyError)
    ns = [Note(p, 0.0, 1.0, 80, 1, LEFT, finger=f) for p, f in ((31, 5), (46, 1), (48, 1))]
    a = hands.HandAnimator(song_of(ns), LEFT)
    assert a.rolled == 1
    assert [a.fingering[id(n)] for n in ns] == [5, 1, 1]


def _tip_heights(ns, link, times):
    """{finger: [tip height]} at the given times, with the pianist's tendon link set to `link`."""
    import pianist
    from common import Keyboard, bottom_layout
    p = pianist.active()
    old = p.behavior.get("tendon_link")
    p.behavior["tendon_link"] = link
    try:
        kb = Keyboard(bottom_layout((1600, 900))[0])
        a = hands.HandAnimator(song_of(ns, 3.0), RIGHT)
        out = {f: [] for f in range(1, 6)}
        for t in times:
            pose = a.pose(t, kb)
            for f in out:
                out[f].append(pose["struct"]["chains"][f][-1][2])
        return out, a
    finally:
        if old is None:
            p.behavior.pop("tendon_link", None)
        else:
            p.behavior["tendon_link"] = old


def test_linked_tendons_of_3_4_and_5():
    # 3 curving down takes 4 with it (not 5, not 2); 5 takes 3 and 4
    times = [0.5 + i / 60 for i in range(150)]
    for leader, followers, still in ((3, (4,), (2, 5)), (4, (3,), (2, 5)), (5, (3, 4), (2,))):
        pitch = {3: 64, 4: 65, 5: 67}[leader]
        ns = [Note(pitch, 0.5 + 0.4 * i, 0.75 + 0.4 * i, 80, 0, RIGHT, finger=leader) for i in range(6)]
        free, _ = _tip_heights(ns, 0.0, times)
        linked, a = _tip_heights(ns, 1.0, times)
        floor = hands.TENDON_FLOOR_IN * a.ppi
        for f in followers:
            assert min(linked[f]) < min(free[f]) - 0.2 * a.ppi, (leader, f)      # went down with it...
            assert min(linked[f]) >= floor - 1.0                                  # ...but not onto the keys
        for f in still:
            assert max(abs(x - y) for x, y in zip(linked[f], free[f])) < 0.5, (leader, f)


def test_a_finger_reaching_for_its_key_is_not_pulled():
    # 3 holds a key; 4 strikes its own next to it - from its strike on, the link leaves it alone
    ns = [Note(64, 0.5, 2.5, 80, 0, RIGHT, finger=3), Note(65, 1.5, 1.8, 80, 0, RIGHT, finger=4)]
    _, a = _tip_heights(ns, 1.0, [1.0])
    _, strike_start, _ = a._prep_window(4, -1)
    times = [strike_start + 0.01, 1.6]
    free, _ = _tip_heights(ns, 0.0, times)
    linked, _ = _tip_heights(ns, 1.0, times)
    assert a._reaching(4, times[0]) == 1.0
    assert all(abs(x - y) < 1e-6 for x, y in zip(linked[4], free[4]))


def test_thumb_bridging_two_black_keys_reaches_from_the_far_one():
    # the thumb on A#3-C#4 lies across to A#3: the little finger's stretch is from there
    from fingering import IMPOSSIBLE, MAX_SPAN, bridge_from, key_pos, shape_cost
    assert bridge_from([58, 61, 70], [1, 1, 5], 1) == 58
    assert bridge_from([60, 62, 70], [1, 1, 5], 1) == 62           # (two white keys: no bridge)
    p5 = next(p for p in range(62, 100)
              if key_pos(p) - key_pos(61) <= MAX_SPAN[(1, 5)] < key_pos(p) - key_pos(58))
    assert shape_cost([(61, 1), (p5, 5)]) < IMPOSSIBLE              # from the near key it would reach...
    assert shape_cost([(58, 1), (61, 1), (p5, 5)]) >= IMPOSSIBLE    # ...but the thumb's tip is on the far one


def test_thumb_bridge_lies_straight_across_both_black_keys():
    import math
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1600, 900))[0])
    ns = [Note(p, 0.5, 2.0, 80, 0, RIGHT, finger=f) for p, f in ((82, 1), (85, 1), (90, 3), (94, 5))]
    a = hands.HandAnimator(song_of(ns), RIGHT)
    for t in [0.2 + i / 60 for i in range(40)]:
        a.pose(t, kb)
    ch = a.pose(1.0, kb)["struct"]["chains"][1]                     # CMC, MCP, IP, tip
    far, near = (a.key_target(p, 1)[0] for p in (82, 85))
    tip, ip, mcp = ch[3], ch[2], ch[1]
    assert abs(tip[0] - far) < 0.15 * a.ppi                          # the tip on the far key
    v1 = (ip[0] - tip[0], ip[1] - tip[1], ip[2] - tip[2])
    v2 = (mcp[0] - ip[0], mcp[1] - ip[1], mcp[2] - ip[2])
    cos = sum(x * y for x, y in zip(v1, v2)) / math.dist(ip, tip) / math.dist(mcp, ip)
    assert cos > math.cos(math.radians(3))                           # straight: no bend at the IP joint
    # the thumb lies over the near key, in along it from its front: its line crosses the key,
    # or its MCP joint (half the thumb's width either side) covers it
    from skins import FINGER_W_IN
    front = kb.rect.h - kb.black_h
    u = (near - tip[0]) / (mcp[0] - tip[0])
    assert u > 0.0
    if u <= 1.0:
        assert tip[1] + u * (mcp[1] - tip[1]) >= front
    else:
        assert near - mcp[0] <= 0.5 * FINGER_W_IN[1] * a.ppi and mcp[1] >= front


def test_export_puts_each_hand_on_its_own_channel(tmp_path):
    # one track, one channel: C4-E4 (right hand) and C2 (left hand) under the pedal
    src, dst = tmp_path / "one.mid", tmp_path / "one_fingered.mid"
    src.write_bytes(_smf([[(0, b"\xb0\x40\x7f"), (0, b"\x90\x24\x50"), (0, b"\x90\x3c\x50"),
                           (480, b"\x80\x3c\x40"), (0, b"\x90\x40\x50"), (480, b"\x80\x40\x40"),
                           (0, b"\x90\x24\x00"), (0, b"\xb0\x40\x00")]]))
    import dataclasses
    s = midi_loader.load_song(str(src))
    notes = [dataclasses.replace(n, hand=LEFT if n.pitch < 48 else RIGHT) for n in s.notes]
    midi_loader.save_fingered_midi(str(src), str(dst), notes, {id(n): 1 for n in notes})
    _, _, tracks = midi_loader._smf_tracks(str(dst))
    ons, offs, pedal = {}, {}, set()
    for t, kind, p in [e for evs in tracks.values() for e in evs]:
        if kind != 'midi':
            continue
        st, ch = p[0] & 0xF0, p[0] & 0x0F
        if st == 0x90 and p[2] > 0:
            ons[p[1]] = ch
        elif st in (0x80, 0x90):
            offs[p[1]] = ch
        elif st == 0xB0:
            pedal.add(ch)
    assert ons[0x3c] == ons[0x40] == 0 and ons[0x24] == 1            # right hand 1st channel, left 2nd
    assert offs == ons                                               # each note let go on its own channel
    assert pedal == {0, 1}                                           # the pedal for both hands
    back = midi_loader.load_song(str(dst))
    assert sorted((n.pitch, n.hand, n.finger) for n in back.notes) == [(36, LEFT, 1), (60, RIGHT, 1), (64, RIGHT, 1)]


def test_the_largest_hand_spans_at_least_a_thirteenth():
    """Bones up to 250%: a span of a 13th at least (Rachmaninoff's), played as a chord, not rolled."""
    import pianist as P
    assert P.clamp_bone("mc3", 99.0) == P.DEFAULT_ANATOMY["mc3"] * P.METACARPAL_MAX
    assert P.clamp_bone("pp3", 99.0) == P.DEFAULT_ANATOMY["pp3"] * P.BONE_MAX == P.DEFAULT_ANATOMY["pp3"] * 2.5
    big = P.default_pianist()
    big.anatomy = {b: P.clamp_bone(b, 99.0) for b in P.DEFAULT_ANATOMY}
    assert big.span_whites() >= 12.0
    try:
        F.apply_pianist(big)
        assert F.MAX_SPAN[(1, 5)] >= 12.0
        for hand in (RIGHT, LEFT):
            assert sorted(plan([Note(p, 0.0, 1.0, 80, 0, hand) for p in (48, 69)], hand=hand)) == [1, 5]   # C3-A4
    finally:
        F.apply_pianist(None)


def test_the_wrist_width_is_part_of_the_anatomy(screen):
    """Wrist width: 75%..200% of the default, kept with the pianist, moves the wrist's two sides."""
    import pianist as P
    from hands import HandGeometry, WRIST_SIDES
    assert P.clamp_wrist(9.0) == 2.0 and P.clamp_wrist(0.1) == 0.75
    p = P.default_pianist()
    p.anatomy[P.WRIST] = 1.6
    back = P.Pianist.from_json(p.id, p.to_json())
    assert back.anatomy[P.WRIST] == 1.6
    d = p.to_json()
    d["anatomy"] = dict(d["anatomy"], **{P.WRIST: 5.0})
    assert P.Pianist.from_json(p.id, d).anatomy[P.WRIST] == 2.0                   # (kept within its limits)
    assert P.WRIST not in P.Pianist.from_json("old", {"name": "Old"}).anatomy       # (older files: 100%)
    g, g0 = HandGeometry(back.anatomy), HandGeometry()
    assert g0.wrist_sides == WRIST_SIDES
    width = lambda geo: geo.wrist_sides[1][0] - geo.wrist_sides[0][0]
    assert abs(width(g) - 1.6 * width(g0)) < 1e-9 and g.span_units() == g0.span_units()   # (the span is the fingers')
    # the studio's slider
    import main
    app = main.App(screen, sound=False)
    app.studio()
    st = app.mode
    st._start_new("Wide")
    st._open_anatomy()
    st.render()
    assert st.g_wr.lo == 0.75 and st.g_wr.hi == 2.0 and st.g_wr.value == 1.0
    st.g_wr.on_change(1.8)
    assert st.work.anatomy[P.WRIST] == 1.8 and st.dirty
    st.render()


def test_a_bigger_hand_finds_spreads_comfortable(monkeypatch):
    """The comfort costs follow the hand's size (not only its limits): a 13th hand plays C#-D#-F#-A-C# 1-2-3-4-5."""
    import pianist as P
    chord = lambda: [Note(p, 0.0, 1.0, 80, 0, RIGHT) for p in (61, 63, 66, 69, 73)]     # C#4 D#4 F#4 A4 C#5
    big = P.default_pianist()
    big.anatomy = {b: v * (1.8 if b.startswith("mc") else 1.5) for b, v in P.DEFAULT_ANATOMY.items()}
    assert big.span_whites() >= 12.0
    try:
        F.apply_pianist(None)
        spread = F.chord_pair_cost(69, 4, 73, 5)            # A-C# with 4-5: a stretch for the default hand
        assert plan(chord()) == [1, 2, 3, 4, 5]             # (every inner finger taken: no "wrong" one)
        monkeypatch.setattr(P, "_active", big)              # (planning applies the active pianist)
        F.apply_pianist(big)
        assert F.chord_pair_cost(69, 4, 73, 5) < spread / 2   # ...not for the big one
        assert F.comfy(7.0, 1, 5) < 7.0 and F.REACH_SCALE[(1, 5)] > 1.3
        assert plan(chord()) == [1, 2, 3, 4, 5]             # no thumb on C# and D#
        assert F.REACH_SCALE[(1, 5)] > 1.3                  # (planned with the big hand)
    finally:
        monkeypatch.setattr(P, "_active", None)
        F.apply_pianist(None)
    assert F.REACH_SCALE == {} and F.comfy(7.0, 1, 5) == 7.0                  # (the default hand: as before)


def test_hand_split_keeps_notes_out_of_the_other_hands_chord():
    """A note struck inside the other hand's chord (struck with it) is a last resort; one passing through later isn't."""
    import hand_split as HS
    rh = HS._Hand(70.0).after(2.0, [Note(63, 2.01, 2.5, 80, 0, RIGHT), Note(75, 2.02, 2.5, 80, 0, RIGHT)])  # D#4 + D#5
    lh = HS._Hand(50.0)
    inside, below = [Note(66, 2.04, 2.3, 80, 0, LEFT)], [Note(57, 2.04, 2.3, 80, 0, LEFT)]               # F#4, A3
    assert HS._inside(rh, lh, 2.04, [], inside) == HS.INSIDE      # F#4 between the RH's D#4 and D#5, just struck
    assert HS._inside(rh, lh, 2.04, [], below) == 0.0             # A3: below it, fine
    assert HS._inside(rh, lh, 2.04, inside, []) == 0.0            # (the RH itself may take it)
    late = [Note(66, 2.15, 2.3, 80, 0, LEFT)]
    assert HS._inside(rh, lh, 2.15, [], late) == 0.0              # an arpeggio passing through the held chord later
    # a chord closing round a key the other hand has just struck
    lh2 = HS._Hand(50.0).after(2.0, [Note(66, 2.0, 2.5, 80, 0, LEFT)])
    closing = [Note(63, 2.03, 2.5, 80, 0, RIGHT), Note(75, 2.03, 2.5, 80, 0, RIGHT)]
    assert HS._inside(HS._Hand(70.0), lh2, 2.03, closing, []) == HS.INSIDE
    assert HS.INSIDE > HS.TRACK_SWITCH and HS.INSIDE > HS.REPEAT_SPLIT   # above every preference


def test_a_close_target_folds_the_finger_without_rearing_its_knuckle():
    # a fingertip pulled in close to its knuckle: the first bone stays below FINGER_LIFT_MAX, tip on target
    L = [2.0, 1.2, 0.9]
    for target in ((0.0, 1.2, -0.3), (0.2, 1.6, -0.2), (-0.3, 1.1, -0.1)):
        free = hands.solve_chain((0, 0, 0), target, L, (0, 0, 1), hands.FINGER_COUPLING, hands.FINGER_BEND_MAX)
        pts = hands.solve_chain((0, 0, 0), target, L, (0, 0, 1), hands.FINGER_COUPLING, hands.FINGER_BEND_MAX,
                                hands.FINGER_LIFT_MAX)
        rise = math.asin(pts[1][2] / L[0])
        assert rise <= hands.FINGER_LIFT_MAX + 1e-6 < math.asin(free[1][2] / L[0]), target
        assert math.dist(pts[-1], target) < 1e-6
        for a, b, l in zip(pts, pts[1:], L):
            assert math.isclose(math.dist(a, b), l, rel_tol=1e-9)


def test_playing_fingers_stay_below_their_knuckles(screen):
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    s = midi_loader.load_song(midi_path("demo_song.mid"))
    an = hands.build_hands(s)
    for a in an.values():
        t = 0.0
        while t < min(s.duration, 20.0):
            ch = a.pose(t, kb)["struct"]["chains"]
            for f in range(2, 6):
                mcp, j1, _, tip = ch[f][1:]
                assert tip[2] < mcp[2], (t, f)                    # never pointing up into the air
                rise = math.atan2(j1[2] - mcp[2], math.hypot(j1[0] - mcp[0], j1[1] - mcp[1]))
                assert rise <= hands.FINGER_LIFT_MAX + 0.02, (t, f, math.degrees(rise))
            t += 0.05


def test_a_chord_past_the_drawn_hands_reach_on_black_keys_is_rolled():
    # a thumb across C#4-D#4 (its tip on C#4), G4, A#4 and the little finger on D#5: within the planner's
    # thumb-to-little-finger span, but past the drawn hand - held together, a tip landed between keys
    import pianist
    geo = hands.HandGeometry(pianist.default_pianist().anatomy)
    assert hands.drawn_reach(geo, 0.0, 1, 5) < F.BASE_MAX_SPAN[(1, 5)]
    ns = [Note(p, 1.0 + 0.002 * i, 1.3, 80, 0, RIGHT) for i, p in enumerate((61, 63, 67, 70, 75))]
    a = hands.HandAnimator(song_of(ns, 2.0), RIGHT, fingering={id(n): f for n, f in zip(ns, (1, 1, 2, 3, 5))})
    assert a.rolled == 1
    # an octave on the same black keys is held as it is, and so is C#-D#-F#-C# (1-2-3-5): the drawn
    # hand holds it, though index to little finger is near the quick pairwise bound (it was rolled)
    for ps, fs in (((63, 70, 75), (1, 3, 5)), ((73, 75, 78, 85), (1, 2, 3, 5))):
        ns = [Note(p, 1.0 + 0.002 * i, 1.3, 80, 0, RIGHT) for i, p in enumerate(ps)]
        a = hands.HandAnimator(song_of(ns, 2.0), RIGHT, fingering={id(n): f for n, f in zip(ns, fs)})
        assert a.rolled == 0, ps


def test_chord_fits_is_kept_by_shape():
    # _chord_fits is searched once per shape (fingers and keys): a finger on a pair of keys and the same
    # finger on one key are told apart, and the answer is the search's
    ns = [Note(61, 1.0, 1.3, 80, 0, RIGHT), Note(63, 1.0, 1.3, 80, 0, RIGHT), Note(67, 1.0, 1.3, 80, 0, RIGHT),
          Note(60, 2.0, 2.3, 80, 0, RIGHT), Note(67, 2.0, 2.3, 80, 0, RIGHT)]
    a = hands.HandAnimator(song_of(ns, 3.0), RIGHT, fingering={id(n): f for n, f in zip(ns, (1, 1, 2, 1, 2))})
    assert isinstance(a._pk(ns[0]), tuple) and not isinstance(a._pk(ns[3]), tuple)
    for chord in ([ns[0], ns[3]], [ns[0], ns[2]], [ns[3], ns[4]], [ns[0], ns[2]]):
        got = a._chord_fits(chord)
        assert got == a._chord_fits_search(chord, 0.0, __import__("numpy"))
    geo = a.geo
    assert hands.drawn_reach(geo, 0.0, 1, 5) == hands._drawn_reach(geo, 0.0, 1, 5)


def test_a_finger_reaching_straight_down_curls_forward_not_sideways():
    # a target nearly under the knuckle: without the hand's forward, the chain's plane follows the target's
    # slightest sideways offset (the finger folded out sideways for a frame); with it, the finger curls forward
    L = [2.0, 1.2, 0.9]
    for target in ((0.05, 0.02, -2.0), (-0.04, -0.03, -2.2), (0.0, 0.1, -1.9)):
        pts = hands.solve_chain((0, 0, 0), target, L, (0, 0, 1), hands.FINGER_COUPLING, hands.FINGER_BEND_MAX,
                                hands.FINGER_LIFT_MAX, (0.0, 1.0))
        assert pts[1][1] > 3 * abs(pts[1][0]), (target, pts[1])
        assert math.dist(pts[-1], target) < 1e-6


def test_a_finger_lifted_far_above_its_knuckle_keeps_its_reach(screen):
    # lifted high (an arc over the thumb), the reach clamp once pulled the tip in under the knuckle
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    a = hands.HandAnimator(midi_loader.load_song(midi_path("demo_song.mid")), RIGHT)
    a._ensure_layout(kb)
    wx, wy, psi = 700.0, -40.0, 0.0
    for f in range(2, 6):
        rx, ry = a.rest_local[f]
        for z in (0.0, 2 * a.base_local[f][2], 5 * a.base_local[f][2]):
            x, y, _ = a._limit_tip(f, (wx + rx, wy + ry, z), wx, wy, psi)
            bx, by = wx + a.base_local[f][0], wy + a.base_local[f][1]
            assert math.hypot(x - bx, y - by) > 0.3 * a.length[f], (f, z)


def test_seen_from_above_a_finger_never_bends_sideways_at_its_middle_joints():
    # SNAPSHOT-04 leant the bending plane forward for steep targets, tilting it: the middle joints bowed sideways
    L = [2.0, 1.2, 0.9]
    # (nearer than a quarter of its length to straight under the knuckle, it curls forward on purpose)
    for target in ((1.0, 0.4, -2.4), (-0.9, 0.7, -2.2), (1.1, -0.4, -2.4), (1.2, 2.0, -1.0), (0.4, 1.0, -2.0)):
        pts = hands.solve_chain((0, 0, 0), target, L, (0, 0, 1), hands.FINGER_COUPLING, hands.FINGER_BEND_MAX,
                                hands.FINGER_LIFT_MAX, (0.0, 1.0))
        assert math.dist(pts[-1], target) < 1e-6
        tx, ty = target[0], target[1]
        h = math.hypot(tx, ty)
        for p in pts[1:3]:
            assert abs(p[0] * ty - p[1] * tx) / h < 0.01 * sum(L), (target, p)


def test_a_chord_just_past_the_planners_span_is_held_if_the_drawn_hand_can(monkeypatch):
    # F4-G#4-C#5-F5 (1-2-3-5): with a hand whose 2-3 span scales 0.99, G#4-C#5 was a hundredth of a key
    # past the planner's span and the chord was rolled, though the hand holds it easily
    monkeypatch.setattr(hands, "reach_scale", lambda anatomy: {k: 0.99 for k in F.BASE_MAX_SPAN})
    ns = [Note(p, 1.0 + 0.002 * i, 1.3, 80, 0, RIGHT) for i, p in enumerate((65, 68, 73, 77))]
    a = hands.HandAnimator(song_of(ns, 2.0), RIGHT, fingering={id(n): f for n, f in zip(ns, (1, 2, 3, 5))})
    assert a.rolled == 0


def test_interlocked_hands_lie_one_over_the_other_by_depth():
    # the hands trilling on top of each other: the LH on D5 / F5 (white keys, at their front), the RH on
    # D#5 / F#5 (black keys, further in). The LH moved in, but the RH's palm and fingers are over the
    # LH's fingertips: the RH is on top (the LH's thumb used to be drawn through the RH's fingers)
    def trill(lh, rh):
        ns = [Note(75, 0.5, 0.6, 80, 0, RIGHT)]                     # (the RH starts above)
        for i in range(16):
            t = 1.0 + 0.12 * i
            if i % 2:
                ns.append(Note(rh[(i // 2) % 2], t, t + 0.1, 80, 0, RIGHT))
            else:
                ns.append(Note(lh[(i // 2) % 2], t, t + 0.1, 80, 1, LEFT))
        return hands.crossing_episodes(song_of(ns, 4.0))
    eps = trill((62, 65), (63, 66))
    assert eps and all(e[2] == RIGHT for e in eps), eps
    # the black and white keys the other way round: the LH (further in) on top
    eps = trill((63, 66), (62, 65))
    assert eps and all(e[2] == LEFT for e in eps), eps


def test_the_hands_never_swap_layers_while_they_overlap(screen):
    # the LH leaps in from far below to trill on D5 / F5 against the RH's D#5 / F#5 (the RH on top, by depth):
    # the RH must be on top from before the hands touch, not rise through the LH once they overlap
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    ns = [Note(36, 0.5, 0.8, 80, 1, LEFT), Note(40, 0.9, 1.2, 80, 1, LEFT)]
    ns += [Note(p, 0.5 + 0.3 * i, 0.75 + 0.3 * i, 80, 0, RIGHT) for i, p in enumerate((63, 66, 63, 66, 63))]
    for i in range(14):
        t = 2.0 + 0.12 * i
        ns.append(Note((63, 66)[(i // 2) % 2], t, t + 0.1, 80, 0, RIGHT) if i % 2 else
                  Note((62, 65)[(i // 2) % 2], t, t + 0.1, 80, 1, LEFT))
    an = hands.build_hands(song_of(ns, 4.0))
    swaps, touched = [], False
    prev = None
    for i in range(int(3.8 * 60)):
        t = i / 60
        poses = [a.pose(t, kb) for a in an.values()]
        top = hands.arrange_crossing(poses)[-1]["hand"]
        xs = {p["hand"]: [q[0] for c in p["struct"]["chains"].values() for q in c] for p in poses}
        overlap = min(max(xs[RIGHT]), max(xs[LEFT])) - max(min(xs[RIGHT]), min(xs[LEFT]))
        touched = touched or overlap > 0
        if prev is not None and top != prev and overlap > 0:
            swaps.append((round(t, 3), prev, top))
        prev = top
    assert touched and not swaps, swaps
    assert top == RIGHT


def test_a_repeated_figure_wider_than_the_still_hand_is_played_swaying(screen):
    # a LH figure A#2-F3-(A#3+C#4)-F3 over and over: periodic like a tremolo and within the planner's stretch
    # plus a tremolo's extra, but a tenth the drawn hand can't hold still - held still, the little finger
    # missed A#2 and the thumb C#4. Played swaying, every finger lands on its key.
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    ns, fs = [], []
    for c in range(6):
        t = 1.0 + 0.44 * c
        for dt, ps, f in ((0.0, (46,), (5,)), (0.11, (53,), (3,)), (0.22, (58, 61), (2, 1)), (0.33, (53,), (3,))):
            for p, fi in zip(ps, f):
                ns.append(Note(p, t + dt, t + dt + 0.08, 80, 1, LEFT))
                fs.append(fi)
    a = hands.HandAnimator(song_of(ns, 4.5), LEFT, fingering={id(n): f for n, f in zip(ns, fs)})
    assert a.trems == []
    a._ensure_layout(kb)
    for n in ns[8:-4]:
        f = a.finger_for(n)
        tip = a.pose(n.start + 0.04, kb)["struct"]["chains"][f][-1]
        r = kb.key_rects[n.pitch]
        assert r.left - 3 <= tip[0] <= r.right + 3, (n.pitch, f, tip[0], r)


def test_every_held_key_has_its_fingertip_on_it(screen):
    # strict: whatever the solver did, a finger holding a key is drawn on it (the hand shifted if need be),
    # and what had to be done is on the pose for checking (anim_check)
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    s = midi_loader.load_song(midi_path("demo_song.mid"))
    an = hands.build_hands(s)
    checked = 0
    for a in an.values():
        a._ensure_layout(kb)
        for st, en, n in a.performance[:300]:
            if en - st < 0.02 or a.is_gliss(n):
                continue
            t = st + min(0.03, (en - st) / 2)
            p = a.pose(t, kb)
            assert "key_check" in p and "key_pulled" in p
            f = a.finger_for(n)
            if f is None or a._held_note(f, t) is not n or a._is_bridge(f, n):
                continue
            off = {g: after for g, m, _, after in p["key_check"] if m is n}
            r = kb.key_rects[n.pitch]
            x = p["struct"]["chains"][f][-1][0]
            assert r.left - 0.5 <= x <= r.right + 0.5 or off.get(f, 0) > 0, (n.pitch, f, x, r)
            checked += 1
    assert checked > 100


def test_notes_with_no_finger_are_logged_with_their_times(capsys):
    # seven notes at once in one hand: some can't be given a finger - they're said, with their time
    ns = [Note(p, 1.25, 1.75, 80, 0, RIGHT) for p in (60, 62, 64, 65, 67, 69, 71)]
    a = hands.HandAnimator(song_of(ns, 2.0), RIGHT)
    if not a.unplaced:
        return                                       # (the planner found fingers for all after all)
    out = capsys.readouterr().out
    assert "no finger" in out and "0:01.250" in out


def test_anim_check_reports_in_the_files_time(screen):
    import anim_check
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1400, 860))[0])
    s = midi_loader.load_song(midi_path("demo_song.mid"))
    res = anim_check.check_song(s, hands.build_hands(s), kb)
    assert res["notes"] > 0 and res["samples"] > 0 and not res["timed_out"]
    for i in res["incidents"]:
        assert i["cat"] in ("solver", "speed", "anatomy", "fingering", "timing")
        assert anim_check.describe(i)
    # incidents put problems together by hand, kind, being seen or not, and nearness; how far off is a
    # share of the key's width
    probs = [{"hand": "R", "t": t, "kind": "off", "cat": "solver", "notes": [("C4", t)], "off": 0.3}
             for t in (1.0, 1.2, 1.5, 4.0)]
    probs.append({"hand": "R", "t": 1.3, "kind": "aimed off", "cat": "solver", "notes": [("D4", 1.3)], "off": 0.7})
    incs = anim_check.incidents(probs)
    assert [(i["t0"], i["t1"], i["count"], i["visible"]) for i in incs] == \
        [(1.0, 1.5, 3, True), (1.3, 1.3, 1, False), (4.0, 4.0, 1, True)]
    assert "0:01.000 - 0:01.500" in anim_check.describe(incs[0]) and "drawn off by 30%" in anim_check.describe(incs[0])
    assert "aimed off by 70%" in anim_check.describe(incs[1])


def test_maestro_check_names_renamed_files_from_the_rename_map(tmp_path):
    # files renamed to their piece, "YYYY/MAESTRO - YYYY - Composer Piece.midi", with a map back to the originals
    import importlib.util
    import os
    path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools", "maestro_check.py")
    spec = importlib.util.spec_from_file_location("maestro_check", path)
    mc = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mc)
    renamed = "2004/MAESTRO - 2004 - Claude Debussy Image (Book II).midi"
    (tmp_path / "2004").mkdir()
    (tmp_path / renamed).write_bytes(b"")
    (tmp_path / "rename_map.csv").write_text(
        "﻿original,renamed\n2004/MIDI-Unprocessed_XP_08.midi,"
        "\"2004/MAESTRO - 2004 - Claude Debussy Image (Book II).midi\"\n", encoding="utf-8")
    root = str(tmp_path)
    found = mc.find_midis(root)
    assert [mc.file_key(f, root) for f in found] == [renamed]
    meta, info = mc.dataset_meta(root, mc.find_rename_map(root))
    assert meta[renamed]["original"] == "2004/MIDI-Unprocessed_XP_08.midi"
    assert mc.label(renamed, meta) == "Claude Debussy Image (Book II) (2004)"
    assert info["exact"] == 1 and not info["not_in_map"] and not info["not_on_disk"]
    # named a little differently on disk (accents, case, spacing, another folder): still found, by name
    (tmp_path / renamed).unlink()
    other = "Debussy/maestro - 2004 - claude debussy  image (book ii).MIDI"
    (tmp_path / "Debussy").mkdir()
    (tmp_path / other).write_bytes(b"")
    meta, info = mc.dataset_meta(root, mc.find_rename_map(root))
    assert info["loose"] == 1 and meta[other]["original"] == "2004/MIDI-Unprocessed_XP_08.midi"
    assert mc._loose("Frédéric Chopin Étude, Op. 10.midi") == mc._loose("frederic chopin etude op 10.mid")
    assert mc.piece_of("2011/MAESTRO - 2011 - J. S. Bach Fugue - 02.midi") == ("J. S. Bach Fugue - 02", "2011")


def test_any_finger_may_cover_a_semitone_neighbouring_whites_or_white_black_white():
    assert F.cluster_shape([60, 61]) == "pair" and F.cluster_shape([61, 62]) == "pair"     # C-C#, C#-D
    assert F.cluster_shape([64, 65]) == "pair" and F.cluster_shape([60, 62]) == "pair"     # E-F, C-D
    assert F.cluster_shape([60, 61, 62]) == "triple"                                      # C-C#-D
    assert F.cluster_shape([61, 62, 63]) is None and F.cluster_shape([64, 65, 66]) is None
    assert F.cluster_shape([60, 64]) is None
    for f in range(1, 6):
        assert F.cluster_ok([60, 61], f) and F.cluster_ok([60, 61, 62], f)
    assert F.cluster_ok([61, 63], 1) and not F.cluster_ok([61, 63], 3)                    # two blacks: the thumb only
    assert F.min_fingers([60, 61, 62, 64, 65, 67, 69]) == 3              # C-C#-D, E-F, G-A
    assert F.min_fingers([60, 64, 67, 71, 74, 77]) == 6


def _smudged_melody(smudge_vel):
    # a melody E4 G4 E4 C4 at 80; with the second E4, F4 caught 20 ms later
    ns = [Note(p, t, t + 0.4, 80, 0, RIGHT) for p, t in ((64, 0.0), (67, 0.5), (64, 1.0), (60, 1.5))]
    ns.append(Note(65, 1.02, 1.02 + (0.06 if smudge_vel < 60 else 0.38), smudge_vel, 0, RIGHT))
    return ns


def test_a_smudge_is_played_by_the_finger_of_its_note():
    ns = _smudged_melody(30)
    groups = F.group_notes(ns)
    assert any({n.pitch for n in g} == {64, 65} for _, g in groups)      # (struck 20 ms apart: one chord)
    fing = F.plan_fingering(groups)
    e4, f4 = ns[2], ns[4]
    assert fing[id(e4)] == fing[id(f4)]
    # struck as loud and as long, it's a real second: a finger each
    ns = _smudged_melody(80)
    fing = F.plan_fingering(F.group_notes(ns))
    assert fing[id(ns[2])] != fing[id(ns[4])]


def test_a_finger_on_a_smudge_holds_its_note_and_touches_both_keys(screen):
    from common import Keyboard, bottom_layout
    ns = _smudged_melody(30)
    a = hands.HandAnimator(song_of(ns, 2.0), RIGHT)
    e4, f4 = ns[2], ns[4]
    f = a.finger_for(e4)
    assert a.finger_for(f4) == f and a._pk(e4) == a._pk(f4) == (64, 65)   # (caught 20 ms in: both keys from the start)
    perf = {id(n): (s, e) for s, e, n in a.performance}
    assert perf[id(f4)][1] - perf[id(f4)][0] < 0.1               # the smudge sounds its own (short) length...
    assert perf[id(e4)][1] > 1.3                                  # ...its note its own
    kb = Keyboard(bottom_layout((1400, 860))[0])
    a._ensure_layout(kb)
    for t in (1.05, 1.2, 1.35):                                   # after the smudge is let go, still on E4
        assert a._held_note(f, t) in (e4, f4)
        p = a.pose(t, kb)
        x = p["struct"]["chains"][f][-1][0]
        r = kb.key_rects[64]
        assert r.left - 1 <= x <= r.right + 1 and abs(x - r.right) < 0.35 * r.w     # at E-F's boundary


def test_one_finger_on_white_black_white_aims_at_the_black_keys_front(screen):
    from common import Keyboard, bottom_layout
    ns = [Note(p, 0.5, 0.9, v, 0, RIGHT) for p, v in ((60, 30), (61, 80), (62, 30))]
    ns.append(Note(67, 0.5, 0.9, 80, 0, RIGHT))
    a = hands.HandAnimator(song_of(ns, 1.5), RIGHT)
    f = a.finger_for(ns[1])
    assert a.finger_for(ns[0]) == a.finger_for(ns[2]) == f and a._pk(ns[1]) == (60, 61, 62)
    kb = Keyboard(bottom_layout((1400, 860))[0])
    a._ensure_layout(kb)
    x, y = a.key_target((60, 61, 62), f, ns[1])
    r = kb.key_rects[61]
    assert abs(x - r.centerx) < 1e-6
    assert abs(y - (kb.rect.h - kb.black_h)) < 0.3 * a.ppi                # (world y of the black keys' front)


def test_a_finger_slips_onto_the_neighbouring_key_after_pressing_its_note(screen):
    from common import Keyboard, bottom_layout
    # E4 held; F4 caught quietly and briefly 0.25 s later, let go before E4: the same finger slips onto it
    ns = [Note(p, t, t + 0.4, 80, 0, RIGHT) for p, t in ((60, 0.0), (62, 0.5))]
    e4 = Note(64, 1.0, 1.8, 80, 0, RIGHT)
    f4 = Note(65, 1.25, 1.35, 35, 0, RIGHT)
    ns += [e4, f4, Note(67, 2.0, 2.4, 80, 0, RIGHT)]
    assert F.find_slips(ns) == {id(f4): e4}
    a = hands.HandAnimator(song_of(ns, 2.5), RIGHT)
    f = a.finger_for(e4)
    assert a.finger_for(f4) == f
    kb = Keyboard(bottom_layout((1400, 860))[0])
    a._ensure_layout(kb)
    r = kb.key_rects[64]

    def tip(t):
        return a.pose(t, kb)["struct"]["chains"][f][-1][0]
    assert abs(tip(1.1) - r.centerx) < 0.3 * r.w                  # firmly on E4 first...
    assert abs(tip(1.3) - r.right) < 0.35 * r.w                   # ...then at E-F's boundary, touching both
    perf = {id(n): (st, en) for st, en, n in a.performance}
    assert perf[id(e4)][1] > 1.7 and perf[id(f4)][1] - perf[id(f4)][0] < 0.15


def test_an_inner_voice_or_a_trill_is_not_a_slip():
    # a held melody note with a moving voice a second below, as loud: its own finger
    e5 = Note(76, 0.0, 2.0, 80, 0, RIGHT)
    d5 = Note(74, 0.3, 0.9, 70, 0, RIGHT)
    assert F.find_slips([e5, d5]) == {}
    # a trill: each note let go before the next - nothing is held across another
    tr = [Note(72 + (k % 2) * 2, 0.1 * k, 0.1 * k + 0.09, 70 if k % 2 else 80, 0, RIGHT) for k in range(10)]
    assert F.find_slips(tr) == {}


def test_settle_heap_keeps_the_song_out_of_gc_passes_and_frees_the_last_one():
    # a song's hands are frozen out of the garbage collector's full passes, and the next settle frees them
    # once nothing refers to them (two paired animators refer to each other: only the collector frees them)
    import gc
    import weakref
    ns = [Note(60 + i, 0.2 * i, 0.2 * i + 0.15, 80, 0, RIGHT if i % 2 else LEFT) for i in range(8)]
    an = hands.build_hands(song_of(ns, 2.0))
    ref = weakref.ref(an[RIGHT])
    hands.settle_heap()
    try:
        assert gc.get_freeze_count() > 0
        del an
        assert ref() is not None                    # (a cycle, frozen: waits for the next settle)
        hands.settle_heap()
        assert ref() is None
    finally:
        gc.unfreeze()


def test_a_full_cache_lets_go_of_far_steps_a_few_at_a_time():
    # the speed limit's chains go on from the step before; a full cache lets go of a few steps far from the one
    # being worked out (further than cap / 4), oldest stored first - but not of steps stored early near it (a
    # jump just ahead, then played on to it)
    cap = 40
    cache = {k: k for k in list(range(44, 48)) + list(range(0, 37))}        # (44-47: a jump ahead, stored first)
    for k in range(37, 100):
        if k not in cache:
            cache[k] = k
        hands._trim(cache, cap, k)
        assert len(cache) <= cap + 1
        assert all(j in cache for j in range(max(0, k - cap // 4), k + 1))
        if k == 47:
            assert all(j in cache for j in range(44, 48))


def test_the_shadow_layer_is_cleared_where_it_was_drawn():
    # shadows go through a window-sized translucent layer, cleared and blitted only where they were drawn
    # (skins._TrackPen): drawing one pose and then another leaves the second exactly as it is drawn alone
    import pygame
    import skins
    from common import Keyboard, bottom_layout
    kb = Keyboard(bottom_layout((1600, 900))[0])
    ns = [Note(p, i * 0.3, i * 0.3 + 0.25, 80, 0, RIGHT) for i, p in enumerate((48, 72, 55, 84, 60))]
    a = hands.HandAnimator(song_of(ns), RIGHT)
    cartoon = skins.normalize({"style": "cartoon", "shadow": True})
    first, second = (dict(a.pose(t, kb), skin=cartoon) for t in (0.3, 0.9))

    def shot(poses):
        surf = pygame.Surface((1600, 900))
        surf.fill((40, 120, 40))
        for p in poses:
            surf.fill((40, 120, 40))
            skins.draw_poses(surf, [p])
        return pygame.image.tostring(surf, "RGB")
    after = shot([first, second])
    skins._shadow_cache.clear()
    skins._shadow_dirty.clear()
    assert after == shot([second])


def _flat_pose(v):
    """A pose (hands.HandAnimator.pose) as plain nested lists, floats rounded - to compare two."""
    if isinstance(v, dict):
        return [(k, _flat_pose(x)) for k, x in sorted(v.items(), key=lambda kv: str(kv[0])) if k != "anim"]
    if isinstance(v, (list, tuple)):
        return [_flat_pose(x) for x in v]
    return round(v, 6) if isinstance(v, float) else v if isinstance(v, (int, str, bool, type(None))) else None


def test_hands_pickle_and_pose_as_they_did(monkeypatch):
    """The fingering editor builds its hands in a worker process and gets them pickled - as a stream of small
    pickles (handsjob.pack), taken in a little at a time (handsjob.Loader), or in one go: the tables keyed by
    id(note) are keyed again by the new notes' ids, and every pose (exact and quick) comes out the same."""
    import pickle
    import pygame
    import common
    from miditool import handsjob
    pygame.init()
    s = midi_loader.load_song(midi_path("demo_song.mid"))
    an = hands.build_hands(s)
    routes = [pickle.loads(pickle.dumps((s, an), protocol=pickle.HIGHEST_PROTOCOL)),     # (__setstate__)
              handsjob.load(handsjob.pack(s, an))]
    # small pieces (a long performance's are PIECE long): the notes, the big tables and their elements sent ahead
    # in many, the id tables keyed again a few entries at a time - one part a step, as in frames with no time spare
    monkeypatch.setattr(handsjob, "PIECE", 16)
    monkeypatch.setattr(handsjob, "REKEY", 40)
    loader = handsjob.Loader(handsjob.pack(s, an))
    steps = 1
    while not loader.step(0.0):
        steps += 1
    assert steps > 60
    routes.append((loader.song, loader.hands))
    kb = common.Keyboard(common.bottom_layout((1400, 860))[0])
    for s2, an2 in routes:
        assert len(s2.notes) == len(s.notes) and not set(map(id, s2.notes)) & set(map(id, s.notes))
        for h in an:
            assert set(an2[h].fingering) == {id(n) for n in s2.notes if n.hand == h} - set(an2[h].gliss_ids)
            assert an2[h].partner is an2[RIGHT if h == LEFT else LEFT] and an2[h].song is s2
        for t in (0.5, 3.0, 7.25, 11.0, 15.5):
            for h in an:
                assert _flat_pose(an[h].pose(t, kb)) == _flat_pose(an2[h].pose(t, kb))
                assert _flat_pose(an[h].pose(t, kb, quick=True)) == _flat_pose(an2[h].pose(t, kb, quick=True))
    # built as the editor builds them (handsjob.build: in a worker, the whole song's crossings and each hand's
    # tables over the song worked out first - not in the editor's first frame with them)
    rows = [(n.pitch, n.start, n.end, n.velocity, n.track, n.hand, an[n.hand].finger_for(n), n.gliss)
            for n in s.notes]
    s3, an3 = handsjob.load(handsjob.build(rows, s.raw_controls, s.duration))
    assert getattr(s3, "_crossings", None) is not None and set(an3) == {RIGHT, LEFT}
    ids = {id(n) for n in s3.notes}
    for a in an3.values():
        assert a._group_of and set(a._group_of) <= ids and set(a._end_of_f) <= ids and a._strike_list


def test_old_hands_are_let_go_of_a_little_at_a_time(monkeypatch):
    """The editor's last hands, replaced after an edit, are let go of a little each frame (hands.retire_hands:
    freed in one go, a long performance's took 5-20 ms) - at least a part each call, however short the time -
    until nothing is left of them; nothing of the hands that replaced them is touched."""
    import pygame
    import common
    from miditool import handsjob
    pygame.init()
    s = midi_loader.load_song(midi_path("demo_song.mid"))
    an = hands.build_hands(s)
    data = handsjob.pack(s, an)
    kb = common.Keyboard(common.bottom_layout((1400, 860))[0])
    old_song, old = handsjob.load(data)
    new_song, new = handsjob.load(data)
    for t in (2.0, 9.0):                                  # (the old ones drawn: their caches filled)
        for h in old:
            old[h].pose(t, kb)
    monkeypatch.setattr(hands, "RETIRE_PIECE", 16)         # (a long performance's tables are many pieces long)
    notes = old_song.notes
    pending = [*old.values(), old_song]
    calls = 1
    while not hands.retire_hands(pending, 0.0):
        calls += 1
    assert calls > 30 and not pending and not notes
    assert all(not vars(a) for a in old.values()) and not vars(old_song)
    for t in (0.5, 7.25, 15.5):
        for h in an:
            assert _flat_pose(an[h].pose(t, kb)) == _flat_pose(new[h].pose(t, kb))
    # given all the time it needs (no budget): all of it in one call
    pending = [*new.values(), new_song]
    assert hands.retire_hands(pending) and not pending and all(not vars(a) for a in new.values())


def test_the_hands_loader_leaves_nothing_behind():
    """A handsjob.Loader done, or given up partway (close: newer hands came, another document), is freed as soon as
    it's dropped, with what it made - the editor keeps what's alive out of the garbage collector's passes after
    every edit (gc.freeze in hands.retire_hands), so a cycle through it, its unpickler's memo holding every object
    it made, was kept for good: a whole copy of the hands for each edit."""
    import gc
    import weakref
    import pygame
    from miditool import handsjob
    pygame.init()
    s = midi_loader.load_song(midi_path("demo_song.mid"))
    data = handsjob.pack(s, hands.build_hands(s))
    gc.collect()
    gc.disable()                                          # (freed by reference counts alone, or not at all)
    try:
        ld = handsjob.Loader(data)
        while not ld.step(0.001):
            pass
        song, hs, gone = ld.song, ld.hands, weakref.ref(ld)
        del ld
        assert gone() is None
        note = weakref.ref(song.notes[0])
        pending = [*hs.values(), song]
        del song, hs
        assert hands.retire_hands(pending) and note() is None
        for parts in (1, 3, 40, 200):
            ld = handsjob.Loader(data)
            for _ in range(parts):
                ld.step(0.0)
            made = [weakref.ref(x) for x in ld._u.memo.copy().values() if isinstance(x, midi_loader.Note)][:5]
            if parts == 40:
                assert ld._jobs and made                  # (partway: work waiting - it holds the loader - notes made)
            ld.close()
            gone = weakref.ref(ld)
            del ld
            assert gone() is None and all(m() is None for m in made)
    finally:
        gc.unfreeze()
        gc.enable()


def test_paused_hands_wait_for_the_exact_pose():
    """After a jump the quick pose stands in until the exact one is worked out: playing, at most HOLD_MAX_T (then
    it's worked out in the frame); paused (`patient`) until it's done - the editor's hands, built again after every
    edit, would otherwise work it out in one frame (300-600 ms for a long piece) a second after each edit."""
    import time
    import pygame
    import common
    pygame.init()
    s = midi_loader.load_song(midi_path("demo_song.mid"))
    kb = common.Keyboard(common.bottom_layout((1400, 860))[0])
    for patient in (True, False):
        an = hands.build_hands(s)
        state = {}
        hands.live_poses(an.values(), 9.0, kb, False, state, patient=patient)
        assert state["exact"] is False and not all(a.exact_ready(9.0, kb) for a in an.values())
        state["since"] = time.perf_counter() - 10 * hands.HOLD_MAX_T          # (long ago)
        hands.live_poses(an.values(), 9.0, kb, False, state, patient=patient)
        assert state["exact"] is (not patient)
        if patient:
            for _ in range(2000):
                if all(a.exact_ready(9.0, kb) for a in an.values()):
                    break
                hands.prepare_hands(an.values(), 9.0, kb, 0.005)
            hands.live_poses(an.values(), 9.0, kb, False, state, patient=True)
            assert state["exact"] is True                                      # (once worked out: exact)


def test_editor_check_works_a_file_through_the_editor_and_reports_it(tmp_path):
    """tools/editor_check.py: a file opened in the fingering editor offscreen and worked through some situations
    (in its own process, as on a dataset); every situation's frames in results.jsonl and the report."""
    import json
    import os
    import shutil
    import subprocess
    import sys
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    data = tmp_path / "midi"
    data.mkdir()
    shutil.copy(midi_path("demo_song.mid"), data / "demo_song.mid")
    out = tmp_path / "out"
    env = dict(os.environ, SDL_VIDEODRIVER="dummy", SDL_AUDIODRIVER="dummy")
    run = subprocess.run([sys.executable, os.path.join(root, "tools", "editor_check.py"), str(data), "--out", str(out),
                          "--workers", "1", "--quick", "--size", "1280x800",
                          "--situations", "view,whole,drag-note,tempo,sequential"],
                         capture_output=True, text=True, timeout=300, env=env)
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    r = json.loads((out / "results.jsonl").read_text(encoding="utf-8").splitlines()[0])
    assert r["error"] is None, r.get("traceback")
    assert set(r["situations"]) == {"opening", "view", "whole", "drag-note", "tempo", "sequential"}
    assert r["notes"] > 100 and r["builds"] and all(s["n"] > 0 for s in r["situations"].values())
    report = (out / "report.md").read_text(encoding="utf-8")
    assert "| drag-note |" in report and "## What the slow frames were spent on" in report
    assert (out / "slow_frames.csv").exists()


def test_editor_check_sees_what_grows_with_the_document():
    import importlib.util
    import os
    import sys
    tools = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "tools")
    sys.path.insert(0, tools)
    try:
        spec = importlib.util.spec_from_file_location("editor_check", os.path.join(tools, "editor_check.py"))
        ec = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(ec)
    finally:
        sys.path.remove(tools)
    assert abs(ec.spearman([1, 2, 3, 4], [10, 20, 30, 40]) - 1.0) < 1e-9 and ec.spearman([1, 2, 3], [5, 5, 5]) == 0.0
    files = [{"notes": n, "events": 10, "tempos": t,
              "situations": {"view": {"median": 10.0}, "tempo": {"median": 5.0 + t / 100}}}
             for n, t in zip(range(100, 2100, 100), [1] * 10 + [2000] * 10)]
    rho, ratio = ec.growth(files, "tempo", "tempos")
    assert rho > 0.8 and ratio > 3                       # (the tempo lane growing with the tempo changes)
    rho, ratio = ec.growth(files, "view", "notes")
    assert abs(rho) < 0.1 and abs(ratio - 1.0) < 1e-9

"""
musicxml.py - MusicXML scores - MuseScore's compressed .mxl, .musicxml and .xml - read as MIDI.

A score becomes a Standard MIDI File (`midi_bytes`), which Hand-thesia then reads as it reads any - the player
(midi_loader.load_song), the MIDI Editor (miditool.document.Document.from_file) - so a score plays like the MIDI
file MuseScore would export, plus what a score knows that a MIDI file usually doesn't:

  - the hands: each part's upper staff on a track named "Right hand", its lower staff on "Left hand"
    (midi_loader's track-name rule, which still corrects a passage a hand couldn't keep up with). A note drawn on
    the other staff goes with its voice: a voice belongs to the staff most of its notes are on (MuseScore numbers
    a part's voices 1-4 on its first staff, 5-8 on its second);
  - its fingering: each <fingering> 1-5 as Hand-thesia's fingering marker ("F3": the finger, the hand from the
    rules);
  - its bars and tempo: time and key signatures, the tempo (<sound tempo>, else a metronome mark), dynamics as
    velocities (<sound dynamics>, the marks; sf and the like for one note), the sustain pedal (<pedal>,
    <sound damper-pedal>);
  - what's played rather than written: repeats and voltas taken, D.C. / D.S. al Fine / al Coda followed, ties
    joined, grace notes just before their note, arpeggiated chords rolled, measured tremolos played out, and a
    note written twice at the same moment (a hidden voice MuseScore plays instead of a visible one) played once.
    Small notes are played - MuseScore writes them as cue notes, and plays them.

Positions are exact (fractions of a quarter note) until the file is written, PPQ ticks a quarter. No pygame.
"""
from __future__ import annotations

import bisect
import os
import re
import zipfile
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from fractions import Fraction

PPQ = 480
EXTENSIONS = (".mxl", ".musicxml", ".xml")
DEFAULT_BPM = 120.0
DEFAULT_VELOCITY = 80            # (MuseScore's mf: the notes before any dynamic)
FORTE = 90                       # <sound dynamics> is a percentage of this velocity (the MusicXML standard)
GRACE_S = 0.07                   # s each grace note comes before its note
ROLL_S = 0.03                    # s between the notes of a rolled chord
PEDAL_LIFT_S = 0.06              # s a pedal change has the pedal up
MAX_XML_BYTES = 256 << 20        # (a score bigger than this unpacked is no score)
MAX_PLAYED = 40                  # measures played, at most this many times the score's (repeats gone wrong)
SNAP = Fraction(1, 32)           # quarters: a measure's length this near its time signature's, or 32nd notes', is that
STEPS = {"C": 0, "D": 2, "E": 4, "F": 5, "G": 7, "A": 9, "B": 11}
# MuseScore's velocities for the dynamics marks; the sudden ones (sf...) are for their note: (its velocity, the
# level after - None: the one before)
DYNAMICS = {"pppppp": 1, "ppppp": 5, "pppp": 10, "ppp": 16, "pp": 33, "p": 49, "mp": 64, "mf": 80, "f": 96,
            "ff": 112, "fff": 126, "ffff": 127, "fffff": 127, "ffffff": 127, "n": 1}
SUDDEN = {"sf": (112, None), "sfz": (112, None), "sffz": (126, None), "fz": (112, None), "rf": (112, None),
          "rfz": (112, None), "sfp": (112, 49), "sfpp": (112, 33), "sfzp": (112, 49), "fp": (96, 49)}
HANDS = (("R", "Right hand"), ("L", "Left hand"))


class ScoreError(ValueError):
    """Not a score that can be read (the message says why)."""


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #
def is_musicxml(path):
    """Is `path` a MusicXML score? .mxl and .musicxml by their names, .xml by its root element."""
    ext = os.path.splitext(path or "")[1].lower()
    if ext in (".mxl", ".musicxml"):
        return True
    if ext != ".xml":
        return False
    try:
        with open(path, "rb") as fh:
            head = fh.read(1 << 14)
    except OSError:
        return False
    return head[:2] == b"PK" or b"<score-partwise" in head or b"<score-timewise" in head


def score_bytes(path):
    """The score's XML: a compressed MusicXML archive's root file (META-INF/container.xml), or the file itself."""
    with open(path, "rb") as fh:
        head = fh.read(2)
    if head == b"PK":
        try:
            with zipfile.ZipFile(path) as z:
                name = _root_file(z)
                if z.getinfo(name).file_size > MAX_XML_BYTES:
                    raise ScoreError("its score is too big to be a score")
                return z.read(name)
        except zipfile.BadZipFile as exc:
            raise ScoreError(f"it's a damaged archive ({exc})") from exc
    if os.path.getsize(path) > MAX_XML_BYTES:
        raise ScoreError("it's too big to be a score")
    with open(path, "rb") as fh:
        return fh.read()


def _root_file(z):
    names = z.namelist()
    if "META-INF/container.xml" in names:
        try:
            for el in ET.fromstring(z.read("META-INF/container.xml")).iter():
                if _local(el.tag) == "rootfile":
                    path, media = el.get("full-path"), el.get("media-type") or ""
                    if path in names and (not media or "musicxml" in media):
                        return path
        except ET.ParseError:
            pass
    found = [n for n in names if not n.startswith("META-INF/") and n.lower().endswith((".xml", ".musicxml"))]
    if not found:
        raise ScoreError("the archive has no MusicXML score in it")
    return found[0]


def midi_bytes(path):
    """The score at `path` as a Standard MIDI File (bytes). ScoreError if it can't be read."""
    return to_midi(read(score_bytes(path), title=os.path.splitext(os.path.basename(path))[0]))


# --------------------------------------------------------------------------- #
# Reading the score
# --------------------------------------------------------------------------- #
def _local(tag):
    return tag.rsplit("}", 1)[-1] if isinstance(tag, str) else tag


def _strip_namespaces(root):
    for el in root.iter():
        if isinstance(el.tag, str) and el.tag.startswith("{"):
            el.tag = _local(el.tag)
    return root


def _partwise(root):
    """A <score-timewise> as <score-partwise>: each part's measures gathered from the measures' parts."""
    out = ET.Element("score-partwise", root.attrib)
    for child in root:
        if child.tag != "measure":
            out.append(child)
    parts = {}
    for m in root.findall("measure"):
        for p in m.findall("part"):
            pid = p.get("id")
            if pid not in parts:
                parts[pid] = ET.SubElement(out, "part", {"id": pid})
            pm = ET.SubElement(parts[pid], "measure", m.attrib)
            pm.extend(list(p))
    return out


def _int(text, default=0):
    try:
        return int(float(text))
    except (TypeError, ValueError):
        return default


def _float(text, default=None):
    try:
        return float(text)
    except (TypeError, ValueError):
        return default


class Note:
    """A note as written: where in its measure (quarters), how long, and what the score says of it."""
    __slots__ = ("start", "dur", "pitch", "voice", "staff", "tie_start", "tie_stop", "grace", "rank", "chord",
                 "finger", "arp", "trem", "vel", "part", "hand")

    def __init__(self, **kw):
        for k in self.__slots__:
            setattr(self, k, kw.get(k))


class Measure:
    def __init__(self, number):
        self.number = number
        self.length = Fraction(0)          # how long its music is (quarters)
        self.nominal = None                # ...and its time signature's (for an empty measure)
        self.notes = []
        self.tempos = []                   # (position, quarter notes a minute)
        self.dyns = []                     # (position, level after, velocity of the note there or None)
        self.pedals = []                   # (position, "start" / "stop" / "change" / velocity 0-127)
        self.time = None                   # (beats, beat type) starting here
        self.key = None                    # (fifths, mode)
        self.fwd = False                   # a repeat starts here...
        self.bwd = None                    # ...or ends here: how many times it's played
        self.endings = []                  # (numbers, "start" / "stop" / "discontinue")
        self.jumps = {}                    # segno / coda (names here), dacapo / dalsegno / tocoda / fine


def read(data, title=None):
    """The score in MusicXML `data` (bytes): {"title", "parts": [[Measure]], "names"}."""
    try:
        root = ET.fromstring(data)
    except ET.ParseError as exc:
        raise ScoreError(f"its MusicXML can't be read ({exc})") from exc
    root = _strip_namespaces(root)
    if root.tag == "score-timewise":
        root = _partwise(root)
    elif root.tag != "score-partwise":
        raise ScoreError("it isn't a MusicXML score")
    work = root.findtext("work/work-title") or root.findtext("movement-title")
    names = {sp.get("id"): (sp.findtext("part-name") or "").strip() for sp in root.iter("score-part")}
    parts, part_names = [], []
    for pi, part in enumerate(root.findall("part")):
        parts.append(_read_part(part, pi))
        part_names.append(names.get(part.get("id"), ""))
    if not parts or not any(m.notes for p in parts for m in p):
        raise ScoreError("the score has no notes")
    return {"title": (work or title or "").strip(), "parts": parts, "names": part_names}


def _read_part(part, pi):
    measures = []
    div = 1                                # divisions per quarter
    transpose = 0
    beats = None
    chord_id = 0
    for mel in part.findall("measure"):
        m = Measure(mel.get("number"))
        pos = end = Fraction(0)
        last_start = Fraction(0)
        graces = defaultdict(list)         # voice -> [[Note]] waiting for the note they lead to
        trem_open = {}                     # voice -> (chord id, strokes) of a two-note tremolo's first chord
        prev = None                        # the last note (for chords)

        def q(d):
            return Fraction(_int(d), div)

        for e in mel:
            tag = e.tag
            if tag == "attributes":
                d = _int(e.findtext("divisions"), 0)
                if d > 0:
                    div = d
                t = e.find("time")
                if t is not None and t.findtext("beats"):
                    b = sum(_int(x) for x in re.findall(r"\d+", t.findtext("beats") or "")) or 4
                    bt = _int(t.findtext("beat-type"), 4) or 4
                    beats = (b, bt)
                    if pos == 0:
                        m.time = beats
                k = e.find("key")
                if k is not None and k.findtext("fifths") is not None and pos == 0:
                    m.key = (_int(k.findtext("fifths")), 1 if (k.findtext("mode") or "") == "minor" else 0)
                tr = e.find("transpose")
                if tr is not None:
                    transpose = _int(tr.findtext("chromatic")) + 12 * _int(tr.findtext("octave-change"))
            elif tag == "note":
                is_chord = e.find("chord") is not None
                grace = e.find("grace") is not None
                dur = Fraction(0) if grace else q(e.findtext("duration"))
                start = last_start if is_chord else pos
                if not is_chord:
                    last_start = pos
                    if not grace:
                        pos += dur
                        end = max(end, pos)
                pitch_el = e.find("pitch")
                if pitch_el is None:                            # a rest, an unpitched note
                    prev = None
                    continue
                if not is_chord or prev is None:
                    chord_id += 1
                voice = (e.findtext("voice") or "1").strip()
                n = Note(start=start, dur=dur, voice=voice, staff=_int(e.findtext("staff"), 1) or 1, part=pi,
                         pitch=_pitch(pitch_el) + transpose, grace=grace, chord=chord_id,
                         tie_start=False, tie_stop=False, rank=0)
                for t in e.findall("tie"):
                    if t.get("type") == "start":
                        n.tie_start = True
                    elif t.get("type") == "stop":
                        n.tie_stop = True
                nd = _float(e.get("dynamics"))
                if nd is not None:
                    n.vel = nd * FORTE / 100.0
                for no in e.findall("notations"):
                    for f in no.iter("fingering"):
                        if f.get("substitution") == "yes" or n.finger:
                            continue
                        d = re.search(r"[1-5]", f.text or "")
                        if d:
                            n.finger = int(d.group())
                    a = no.find("arpeggiate")
                    if a is not None:
                        n.arp = (a.get("direction") or "up", a.get("number") or "")
                    t = no.find("ornaments/tremolo")
                    if t is not None:
                        n.trem = ((t.get("type") or "single"), max(1, min(8, _int(t.text, 3) or 3)))
                if not (0 <= n.pitch <= 127):
                    prev = None
                    continue
                if is_chord and prev is not None and prev.chord == chord_id:
                    n.trem = n.trem or prev.trem                 # (the chord's first note carries its tremolo)
                elif n.trem and n.trem[0] == "start":
                    trem_open[voice] = (chord_id, n.trem[1])
                elif n.trem and n.trem[0] == "stop":
                    first = trem_open.pop(voice, None)          # (two-note: the chord it alternates with)
                    n.trem = ("stop", n.trem[1], first[0]) if first else None
                prev = n
                if grace:
                    n.trem = None
                    slots = graces[voice]
                    if is_chord and slots:
                        slots[-1].append(n)
                    else:
                        slots.append([n])
                    m.notes.append(n)                           # (placed when its note comes: _lead)
                    continue
                if not is_chord and graces.get(voice):
                    _lead(graces.pop(voice), start)
                m.notes.append(n)
            elif tag == "backup":
                pos = max(Fraction(0), pos - q(e.findtext("duration")))
                prev = None
            elif tag == "forward":
                pos += q(e.findtext("duration"))
                end = max(end, pos)
                prev = None
            elif tag == "direction":
                at = pos
                off = e.find("offset")
                if off is not None and off.get("sound") == "yes":
                    at = max(Fraction(0), pos + q(off.text))
                _direction(m, e, at)
            elif tag == "sound":
                _sound(m, e, pos)
            elif tag == "barline":
                _barline(m, e)
        for slots in graces.values():                          # (grace notes after the last note: at the end)
            _lead(slots, end)
        m.length = end
        if beats:
            m.nominal = Fraction(4 * beats[0], beats[1])
        measures.append(m)
    return measures


def _pitch(p):
    alter = _float(p.findtext("alter"), 0.0) or 0.0
    return (_int(p.findtext("octave"), 4) + 1) * 12 + STEPS.get((p.findtext("step") or "C").strip().upper(), 0) \
        + int(round(alter))


def _lead(slots, start):
    """Grace notes (in groups: a chord a group) put before the note at `start` they lead to."""
    for i, group in enumerate(slots):
        for n in group:
            n.start = start
            n.rank = len(slots) - i            # (1: right before the note)
            n.dur = Fraction(0)


def _direction(m, e, at):
    marks = [_local(x.tag) for dt in e.findall("direction-type") for d in dt.findall("dynamics") for x in d
             if _local(x.tag) != "other-dynamics"]
    mark = marks[0] if marks else None
    sound = e.find("sound")
    tempo_set = False
    if sound is not None:
        tempo_set = _sound(m, sound, at, dynamics=mark not in SUDDEN)
    if mark in SUDDEN:                                  # (for its note: the level after it as it was, or as set)
        vel, after = SUDDEN[mark]
        m.dyns.append((at, after, vel))
    elif mark in DYNAMICS and (sound is None or sound.get("dynamics") is None):
        m.dyns.append((at, DYNAMICS[mark], None))
    for dt in e.findall("direction-type"):
        for c in dt:
            if c.tag == "pedal":
                kind = c.get("type")
                kind = {"resume": "start", "discontinue": "stop"}.get(kind, kind)
                if kind in ("start", "stop", "change"):
                    m.pedals.append((at, kind))
            elif c.tag == "metronome" and not tempo_set:
                bpm = _metronome(c)
                if bpm:
                    m.tempos.append((at, bpm))


def _metronome(c):
    """Quarter notes a minute for a metronome mark (its beat unit, dotted or not), or None."""
    unit = c.findtext("beat-unit")
    per = _float(c.findtext("per-minute"))
    if not unit or not per:
        return None
    q = {"breve": 8, "whole": 4, "half": 2, "quarter": 1, "eighth": 0.5, "16th": 0.25, "32nd": 0.125}.get(unit)
    if q is None:
        return None
    dots = len(c.findall("beat-unit-dot"))
    return per * q * (2 - 0.5 ** dots)


def _sound(m, s, at, dynamics=True):
    """A <sound>'s playback: tempo, dynamics, pedals, jumps. True if it set the tempo."""
    tempo = _float(s.get("tempo"))
    if tempo and tempo > 0:
        m.tempos.append((at, tempo))
    dyn = _float(s.get("dynamics"))
    if dyn is not None and dynamics:
        m.dyns.append((at, dyn * FORTE / 100.0, None))
    for attr, cc in (("damper-pedal", 64), ("soft-pedal", 67), ("sostenuto-pedal", 66)):
        v = s.get(attr)
        if v is None:
            continue
        level = 127 if v == "yes" else 0 if v == "no" else int(round(min(100.0, max(0.0, _float(v, 0.0))) * 1.27))
        if cc == 64:
            m.pedals.append((at, level))
    for attr in ("segno", "coda", "dalsegno", "tocoda"):
        if s.get(attr):
            m.jumps[attr] = s.get(attr)
    if s.get("dacapo") == "yes":
        m.jumps["dacapo"] = True
    if s.get("fine") is not None:
        m.jumps["fine"] = True
    return bool(tempo and tempo > 0)


def _barline(m, e):
    r = e.find("repeat")
    if r is not None:
        if r.get("direction") == "forward":
            m.fwd = True
        elif r.get("direction") == "backward":
            m.bwd = max(2, _int(r.get("times"), 2))
    en = e.find("ending")
    if en is not None and en.get("type") in ("start", "stop", "discontinue"):
        nums = frozenset(int(x) for x in re.findall(r"\d+", en.get("number") or "1")) or frozenset({1})
        m.endings.append((nums, en.get("type")))


# --------------------------------------------------------------------------- #
# What's played: the measures in order (repeats, voltas, jumps)
# --------------------------------------------------------------------------- #
def play_order(info):
    """
    The measures' indices as they're played. `info`: per measure, (fwd, bwd times or None, endings, jumps) -
    repeats taken (a backward repeat without a forward one goes back to the start, or to just after the last
    repeat), voltas by the pass (after a D.C. / D.S. the last one, and no repeats), D.C. / D.S. followed to Fine or
    to the coda.
    """
    n = len(info)
    bracket = [None] * n                       # (bracket id, its numbers) of the measures in a volta
    cur, bid = None, 0
    for i, (_, _, endings, _) in enumerate(info):
        for nums, typ in endings:
            if typ == "start":
                bid += 1
                cur = (bid, nums)
        bracket[i] = cur
        if any(typ in ("stop", "discontinue") for _, typ in endings):
            cur = None
    last_of_group = {}                         # bracket id -> whether no other bracket follows it directly
    i = 0
    while i < n:
        if bracket[i] is not None:
            j = i
            while j < n and bracket[j] is not None and bracket[j][0] == bracket[i][0]:
                j += 1
            last_of_group[bracket[i][0]] = j >= n or bracket[j] is None
            i = j
        else:
            i += 1
    segno = {jumps["segno"]: i for i, (_, _, _, jumps) in enumerate(info) if "segno" in jumps}
    coda = {jumps["coda"]: i for i, (_, _, _, jumps) in enumerate(info) if "coda" in jumps}
    order, done = [], {}
    i, section, passes, jumped, back, in_volta = 0, 0, 1, False, False, False
    while i < n and len(order) < MAX_PLAYED * n:
        fwd, bwd, _, jumps = info[i]
        b = bracket[i]
        if (fwd or (in_volta and b is None)) and not back:
            section, passes = i, 1                 # (a repeat starts here - or after the voltas)
        back = False
        in_volta = b is not None
        if b is not None and (b[1] and passes not in b[1] if not jumped else not last_of_group.get(b[0], True)):
            j = i
            while j < n and bracket[j] is not None and bracket[j][0] == b[0]:
                j += 1
            i = j
            continue
        order.append(i)
        if jumped and jumps.get("fine"):
            break
        if jumped and jumps.get("tocoda") in coda and coda[jumps["tocoda"]] > i:
            i = coda[jumps["tocoda"]]
            continue
        if bwd and not jumped:
            done[i] = done.get(i, 0) + 1
            if done[i] < bwd:
                passes += 1
                i, back = section, True
                continue
            done[i] = 0
            if b is None:
                section, passes = i + 1, 1
        if not jumped and (jumps.get("dacapo") or jumps.get("dalsegno")):
            jumped = True
            i = 0 if jumps.get("dacapo") else segno.get(jumps["dalsegno"], 0)
            continue
        i += 1
    return order


# --------------------------------------------------------------------------- #
# The notes as they're played
# --------------------------------------------------------------------------- #
class Played:
    __slots__ = ("start", "end", "pitch", "vel", "hand", "finger", "voice", "part", "tie")

    def __init__(self, start, end, pitch, vel, hand, finger, voice, part, tie=None):
        self.start, self.end, self.pitch, self.vel = start, end, pitch, vel
        self.hand, self.finger, self.voice, self.part, self.tie = hand, finger, voice, part, tie


class TempoMap:
    """How many ticks `secs` seconds take at a place (quarters): for grace notes, rolls, a pedal change."""

    def __init__(self, tempos):
        self.at = [q for q, _ in tempos]
        self.bpm = [b for _, b in tempos]

    def bpm_at(self, q):
        k = bisect.bisect_right(self.at, q) - 1
        return self.bpm[k] if k >= 0 else DEFAULT_BPM

    def ticks_for(self, q, secs):
        return max(1, int(round(secs * self.bpm_at(q) / 60.0 * PPQ)))


MAIN_STAFF = 0.03                # a staff with this share of its part's notes is one the part is written on


def _hands(parts):
    """
    {(part, voice): "R" / "L"}: each voice's hand from the staff most of its notes are on - of the staves its part
    is written on (MAIN_STAFF: not one used now and then), the first the right hand's, the last the left's; a
    voice on one in between or on an occasional one, or in a part on one staff, by its register.
    """
    staves = defaultdict(Counter)
    pitches = defaultdict(list)
    per_part = defaultdict(Counter)
    for pi, measures in enumerate(parts):
        for m in measures:
            for n in m.notes:
                staves[(pi, n.voice)][n.staff] += 1
                pitches[(pi, n.voice)].append(n.pitch)
                per_part[pi][n.staff] += 1
    main = {}
    for pi, c in per_part.items():
        total = sum(c.values())
        used = sorted(st for st, k in c.items() if k >= MAIN_STAFF * total)
        main[pi] = (used[0], used[-1]) if len(used) >= 2 else None
    out = {}
    for key, c in staves.items():
        home = c.most_common(1)[0][0]
        first_last = main.get(key[0])
        if first_last and home == first_last[0]:
            out[key] = "R"
        elif first_last and home == first_last[1]:
            out[key] = "L"
        else:
            ps = pitches[key]
            out[key] = "R" if sum(ps) / len(ps) >= 60 else "L"
    return out


def _velocity(dyns, q):
    """The velocity at quarter q: the level then - or a sudden dynamic's, for a note right on it."""
    if dyns is None:
        return DEFAULT_VELOCITY
    k = bisect.bisect_right(dyns[0], q) - 1
    if k < 0:
        return DEFAULT_VELOCITY
    at, level, point = dyns[1][k]
    return point if point is not None and at == q else level


def _measure_length(content, nominal):
    """
    A measure's length (quarters): its longest voice's, its time signature's when it's empty. A tuplet's notes are
    written in whole divisions, so a voice of them can come out a hair long or short (MuseScore: a few 480ths of a
    beat): a length that near its time signature's, or a whole number of 32nd notes, is that - what follows stays
    on the beat.
    """
    if content <= 0:
        return nominal or Fraction(4)
    for target in (nominal, Fraction(round(content * 8), 8)):
        if target and abs(content - target) <= SNAP:
            return target
    return content


def play(score):
    """
    The score as played: {"notes": [Played] (ticks), "tempos": [(tick, bpm)], "meters": [(tick, beats, beat type)],
    "keys": [(tick, fifths, mode)], "pedals": [(tick, value)], "end": tick, "title"}.
    """
    parts = score["parts"]
    n = max(len(p) for p in parts)
    for p in parts:                                    # (every part as many measures as the longest)
        while len(p) < n:
            p.append(Measure(None))
    lengths, info, times, keys_at = [], [], [], []
    for i in range(n):
        ms = [p[i] for p in parts]
        lengths.append(_measure_length(max(m.length for m in ms), next((m.nominal for m in ms if m.nominal), None)))
        jumps = {}
        for m in ms:
            jumps.update(m.jumps)
        info.append((any(m.fwd for m in ms), max((m.bwd or 0 for m in ms), default=0) or None,
                     [en for m in ms for en in m.endings], jumps))
        times.append(next((m.time for m in ms if m.time), None))
        keys_at.append(next((m.key for m in ms if m.key), None))
    order = play_order(info)
    hands = _hands(parts)
    # the played measures laid end to end (quarters)
    tempos, meters, keys, pedals, raw = [], [], [], set(), []
    dyn_events = defaultdict(list)
    meter = key = None
    at = Fraction(0)
    for k, i in enumerate(order):
        if times[i] and times[i] != meter:
            meter = times[i]
            meters.append((at, meter))
        if keys_at[i] and keys_at[i] != key:
            key = keys_at[i]
            keys.append((at, key))
        for pi, p in enumerate(parts):
            m = p[i]
            tempos += [(at + q, b) for q, b in m.tempos]
            dyn_events[pi] += [(at + q, lvl, pt) for q, lvl, pt in m.dyns]
            pedals.update((at + q, v) for q, v in m.pedals)          # (the same mark in two parts: once)
            raw += [(at + nt.start, k, nt) for nt in m.notes]
        at += lengths[i]
    total = at
    # the tempo: the last mark at a moment wins; 120 until the first
    tempo_at = {}
    for q, bpm in sorted(tempos, key=lambda x: x[0]):
        tempo_at[q] = bpm
    tlist = sorted(tempo_at.items())
    if not tlist or tlist[0][0] > 0:
        tlist.insert(0, (Fraction(0), DEFAULT_BPM))
    tm = TempoMap(tlist)
    # dynamics a part: the level carried on (a sudden one keeps the level before it, unless it sets one)
    dyns = {}
    for pi, evs in dyn_events.items():
        evs.sort(key=lambda x: x[0])
        level = DEFAULT_VELOCITY
        rows = []
        for q, lvl, pt in evs:
            if lvl is not None:
                level = lvl
            rows.append((q, level, pt))
        dyns[pi] = ([r[0] for r in rows], rows)

    def tick(q):
        return int(round(q * PPQ))

    chords = defaultdict(list)                         # (pass, chord id) -> [(quarter, note)]
    for q, k, nt in raw:
        chords[(k, nt.chord)].append((q, nt))
    partnered = {(k, nt.trem[2]) for q, k, nt in raw if nt.trem and nt.trem[0] == "stop"}
    notes, played_out = [], set()
    for q, k, nt in sorted(raw, key=lambda r: (r[0], r[2].pitch)):
        hand = hands.get((nt.part, nt.voice), "R")
        vel = nt.vel if nt.vel is not None else _velocity(dyns.get(nt.part), q)
        vel = int(max(1, min(127, round(vel))))
        trem = nt.trem
        if nt.grace:
            g = tm.ticks_for(q, GRACE_S)
            s0 = max(0, tick(q) - nt.rank * g)
            notes.append(Played(s0, s0 + g, nt.pitch, vel, hand, nt.finger, nt.voice, nt.part))
        elif trem and trem[0] == "single":            # a measured tremolo: the note again and again
            unit, step = Fraction(1, 2 ** trem[1]), Fraction(0)
            while step < nt.dur:
                notes.append(Played(tick(q + step), tick(q + min(nt.dur, step + unit)), nt.pitch, vel, hand,
                                    nt.finger if step == 0 else None, nt.voice, nt.part))
                step += unit
        elif trem and trem[0] == "start" and (k, nt.chord) in partnered:
            continue                                   # (played out with the chord it alternates with)
        elif trem and trem[0] == "stop" and (k, trem[2]) in chords:
            if (k, nt.chord) in played_out:            # (this chord: already played out)
                continue
            played_out.add((k, nt.chord))
            first = chords[(k, trem[2])]
            second = chords[(k, nt.chord)]
            q0 = min(x for x, _ in first)
            end = max(x + y.dur for x, y in second)
            unit, step, flip = Fraction(1, 2 ** trem[1]), Fraction(0), 0
            while q0 + step < end:
                for _, x in (first if flip == 0 else second):
                    notes.append(Played(tick(q0 + step), tick(min(end, q0 + step + unit)), x.pitch, vel,
                                        hands.get((x.part, x.voice), "R"), x.finger if step < 2 * unit else None,
                                        x.voice, x.part))
                step += unit
                flip ^= 1
        else:
            tie = (nt.tie_start, nt.tie_stop) if (nt.tie_start or nt.tie_stop) else None
            notes.append(Played(tick(q), tick(q + nt.dur), nt.pitch, vel, hand, nt.finger, nt.voice, nt.part, tie))
    notes = _join_ties(notes)
    _roll(notes, raw, tm, tick)
    notes = _tidy(notes)
    # the pedal: down / up as marked (pressed while down: a change - up, then down again)
    pedal_rows = []
    down = False
    for q, v in sorted(pedals, key=lambda x: (x[0], isinstance(x[1], int), str(x[1]))):
        t0 = tick(q)
        if v in ("start", "change"):
            if down:
                pedal_rows.append((t0, 0))
                pedal_rows.append((t0 + tm.ticks_for(q, PEDAL_LIFT_S), 127))
            else:
                pedal_rows.append((t0, 127))
            down = True
        elif v == "stop":
            if down:
                pedal_rows.append((t0, 0))
            down = False
        elif isinstance(v, int):
            pedal_rows.append((t0, v))
            down = v >= 64
    end = max([tick(total)] + [x.end for x in notes] + [t for t, _ in pedal_rows])
    if down:
        pedal_rows.append((end, 0))
    return {"notes": notes, "tempos": [(tick(q), bpm) for q, bpm in tlist],
            "meters": [(tick(q), b, bt) for q, (b, bt) in meters],
            "keys": [(tick(q), f, mo) for q, (f, mo) in keys], "pedals": pedal_rows, "end": end,
            "title": score.get("title") or ""}


def _join_ties(notes):
    """Tied notes as one: a note whose tie stops goes on from the open one of its pitch (and voice) ending there."""
    out = []
    open_ = {}                                   # (part, pitch, voice) -> the note its tie goes on from
    for x in sorted(notes, key=lambda x: (x.start, x.pitch)):
        if x.tie and x.tie[1]:
            k = (x.part, x.pitch, x.voice)
            prev = open_.get(k)
            if prev is None or abs(prev.end - x.start) > 2:          # (another voice: any open note of the pitch)
                k, prev = next(((kk, v) for kk, v in open_.items()
                                if kk[:2] == (x.part, x.pitch) and abs(v.end - x.start) <= 2), (k, None))
            if prev is not None:
                prev.end = max(prev.end, x.end)
                if prev.finger is None:
                    prev.finger = x.finger
                if not x.tie[0]:
                    open_.pop(k, None)
                continue
        out.append(x)
        if x.tie and x.tie[0]:
            open_[(x.part, x.pitch, x.voice)] = x
    return out


def _roll(notes, raw, tm, tick):
    """Arpeggiated chords rolled: each staff's chord ROLL_S a note, from the bottom (or the top, rolled down)."""
    groups = defaultdict(list)
    for q, _, nt in raw:
        if nt.arp and not nt.grace:
            groups[(nt.part, nt.staff, q, nt.arp[1])].append((nt.pitch, nt.arp[0]))
    if not groups:
        return
    by_start = defaultdict(list)
    for x in notes:
        by_start[(x.part, x.start)].append(x)
    for (part, _, q, _), members in groups.items():
        down = members[0][1] == "down"
        pitches = sorted({p for p, _ in members}, reverse=down)
        step = tm.ticks_for(q, ROLL_S)
        t0 = tick(q)
        for k, p in enumerate(pitches[1:], 1):
            for x in by_start.get((part, t0), ()):
                if x.pitch == p:
                    x.start = min(x.start + k * step, x.end - 1)


def _tidy(notes):
    """A note written twice at one moment played once (the longer), and a key struck again ending the note on it."""
    best = {}
    for x in notes:
        k = (x.pitch, x.start)
        if k not in best or x.end > best[k].end:
            if k in best and best[k].finger and not x.finger:
                x.finger = best[k].finger
            best[k] = x
    out = sorted(best.values(), key=lambda x: (x.start, x.pitch))
    last = {}
    for x in out:
        p = last.get(x.pitch)
        if p is not None and p.end > x.start:
            p.end = max(p.start + 1, x.start)
        last[x.pitch] = x
    return [x for x in out if x.end > x.start]


# --------------------------------------------------------------------------- #
# The MIDI file
# --------------------------------------------------------------------------- #
def _vlq(n):
    out = [n & 0x7F]
    n >>= 7
    while n:
        out.append(0x80 | (n & 0x7F))
        n >>= 7
    return bytes(reversed(out))


def _track(events):
    """An MTrk chunk from [(tick, order, bytes)] (sorted here; the end of the track added)."""
    events = sorted(events, key=lambda e: (e[0], e[1]))
    body = bytearray()
    last = 0
    for t, _, data in events:
        body += _vlq(max(0, t - last)) + data
        last = max(last, t)
    body += b"\x00\xff\x2f\x00"
    return b"MTrk" + len(body).to_bytes(4, "big") + bytes(body)


def _meta(kind, data):
    return bytes([0xFF, kind]) + _vlq(len(data)) + data


def to_midi(score):
    """The score (read's) as played (play), as a format 1 Standard MIDI File: a conductor track (the title, the
    tempo, the time and key signatures), then the right hand's (channel 1, with the sustain pedal) and the left
    hand's (channel 2) - each note's fingering a marker text right before it."""
    p = play(score)
    conductor = [(0, 0, _meta(0x03, (p["title"] or "Score").encode("latin-1", "replace")))]
    for t, bpm in p["tempos"]:
        us = max(1, min(0xFFFFFF, int(round(60e6 / max(1e-3, bpm)))))
        conductor.append((t, 1, _meta(0x51, us.to_bytes(3, "big"))))
    for t, b, bt in p["meters"]:
        if bt > 0 and bt & (bt - 1) == 0 and 0 < b < 256:
            conductor.append((t, 2, _meta(0x58, bytes([b, bt.bit_length() - 1, 24, 8]))))
    for t, f, mo in p["keys"]:
        if -7 <= f <= 7:
            conductor.append((t, 3, _meta(0x59, bytes([f & 0xFF, mo]))))
    tracks = [_track(conductor)]
    for ch, (hand, name) in enumerate(HANDS):
        ev = [(0, 0, _meta(0x03, name.encode())), (0, 1, bytes([0xC0 | ch, 0]))]
        seq = 0
        for x in p["notes"]:
            if x.hand != hand:
                continue
            seq += 1
            ev.append((x.end, 2, bytes([0x80 | ch, x.pitch, 64])))
            if x.finger:
                ev.append((x.start, 4 + seq * 2, _meta(0x01, f"F{x.finger}".encode())))
            ev.append((x.start, 5 + seq * 2, bytes([0x90 | ch, x.pitch, x.vel])))
        if ch == 0:
            ev += [(t, 3, bytes([0xB0, 64, v])) for t, v in p["pedals"]]
        tracks.append(_track(ev))
    header = b"MThd" + (6).to_bytes(4, "big") + (1).to_bytes(2, "big") + len(tracks).to_bytes(2, "big") \
        + PPQ.to_bytes(2, "big")
    return header + b"".join(tracks)

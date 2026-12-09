"""MusicXML scores (musicxml.py): what's read, what's played, and opening one in the player and the MIDI Editor -
on small scores written here."""
import zipfile

import pytest

import musicxml
from miditool_support import app  # noqa: F401  (the editor, opened like a user would)
from musicxml import PPQ, ScoreError

DIV = 4                                   # divisions a quarter in these scores


# --------------------------------------------------------------------------- #
# Writing a score
# --------------------------------------------------------------------------- #
def note(step, octave, dur=DIV, voice=1, staff=1, alter=0, chord=False, grace=False, cue=False, tie=None,
         notations="", attrs=""):
    """A <note>: `tie` "start" / "stop" / "both"; `notations` the inside of its <notations>."""
    ties = {"start": ("start",), "stop": ("stop",), "both": ("stop", "start")}.get(tie, ())
    return (f"<note{attrs}>" + ("<grace/>" if grace else "") + ("<cue/>" if cue else "")
            + ("<chord/>" if chord else "")
            + f"<pitch><step>{step}</step>" + (f"<alter>{alter}</alter>" if alter else "")
            + f"<octave>{octave}</octave></pitch>"
            + ("" if grace else f"<duration>{dur}</duration>")
            + "".join(f'<tie type="{t}"/>' for t in ties)
            + f"<voice>{voice}</voice><staff>{staff}</staff>"
            + (f"<notations>{notations}</notations>" if notations else "") + "</note>")


def rest(dur=DIV, voice=1, staff=1):
    return f"<note><rest/><duration>{dur}</duration><voice>{voice}</voice><staff>{staff}</staff></note>"


def backup(dur):
    return f"<backup><duration>{dur}</duration></backup>"


def forward(dur):
    return f"<forward><duration>{dur}</duration></forward>"


def direction(inside="", sound=""):
    return ("<direction>" + (f"<direction-type>{inside}</direction-type>" if inside else "")
            + (f"<sound {sound}/>" if sound else "") + "</direction>")


def finger(k):
    return f"<technical><fingering>{k}</fingering></technical>"


ATTRIBUTES = (f"<attributes><divisions>{DIV}</divisions><key><fifths>0</fifths></key>"
              "<time><beats>4</beats><beat-type>4</beat-type></time><staves>2</staves></attributes>")


def partwise(*measures, attributes=ATTRIBUTES, title="Test piece"):
    """A one-part score (bytes): `measures` the insides of its measures, the first after the attributes."""
    body = "".join(f'<measure number="{i + 1}">' + (attributes if i == 0 else "") + m + "</measure>"
                   for i, m in enumerate(measures))
    return ('<?xml version="1.0" encoding="UTF-8"?>'
            f'<score-partwise version="4.0"><work><work-title>{title}</work-title></work>'
            '<part-list><score-part id="P1"><part-name>Piano</part-name></score-part></part-list>'
            f'<part id="P1">{body}</part></score-partwise>').encode()


def played(data):
    return musicxml.play(musicxml.read(data))


def notes_of(data):
    """[(start, end, pitch)] in ticks, in order."""
    return [(x.start, x.end, x.pitch) for x in played(data)["notes"]]


def write_mxl(path, xml, inner="score.xml"):
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("mimetype", "application/vnd.recordare.musicxml")
        z.writestr("META-INF/container.xml",
                   '<?xml version="1.0" encoding="UTF-8"?><container><rootfiles>'
                   f'<rootfile full-path="{inner}" media-type="application/vnd.recordare.musicxml+xml"/>'
                   "</rootfiles></container>")
        z.writestr(inner, xml)
    return str(path)


Q = PPQ                                   # a quarter, in ticks
BAR = 4 * PPQ


# --------------------------------------------------------------------------- #
# Reading
# --------------------------------------------------------------------------- #
def test_positions_chords_backup_and_forward():
    data = partwise(
        note("C", 5) + note("E", 5, chord=True) + note("D", 5, 2 * DIV) + rest()
        + backup(4 * DIV) + forward(DIV) + note("C", 3, 3 * DIV, voice=5, staff=2))
    assert notes_of(data) == [(0, Q, 72), (0, Q, 76), (Q, 4 * Q, 48), (Q, 3 * Q, 74)]


def test_pitches_accidentals_and_a_transposing_part():
    data = partwise(note("F", 4, alter=1) + note("B", 3, alter=-1) + rest(2 * DIV))
    assert [p for _, _, p in notes_of(data)] == [66, 58]
    transposed = ATTRIBUTES.replace("</attributes>",
                                    "<transpose><diatonic>-1</diatonic><chromatic>-2</chromatic></transpose>"
                                    "</attributes>")
    data = partwise(note("D", 5) + rest(3 * DIV), attributes=transposed)
    assert [p for _, _, p in notes_of(data)] == [72]                  # (a B-flat instrument's written D sounds C)


def test_ties_are_one_note():
    data = partwise(note("C", 5, 4 * DIV, tie="start"), note("C", 5, 2 * DIV, tie="stop") + rest(2 * DIV))
    assert notes_of(data) == [(0, BAR + 2 * Q, 72)]
    chain = partwise(note("G", 4, 2 * DIV, tie="start") + note("G", 4, DIV, tie="both")
                     + note("G", 4, DIV, tie="stop"))
    assert notes_of(chain) == [(0, BAR, 67)]


def test_grace_notes_come_just_before_their_note():
    data = partwise(rest() + note("D", 5, grace=True) + note("E", 5, grace=True) + note("C", 5) + rest(2 * DIV))
    (d0, d1, d), (e0, e1, e), (c0, c1, c) = notes_of(data)
    step = round(musicxml.GRACE_S * musicxml.DEFAULT_BPM / 60 * PPQ)
    assert (d, e, c) == (74, 76, 72)
    assert (c0, c1) == (Q, 2 * Q)                                        # (the note keeps its beat)
    assert (e0, e1) == (Q - step, Q) and (d0, d1) == (Q - 2 * step, Q - step)


def test_cue_notes_are_played():
    data = partwise(note("C", 5, cue=True) + note("D", 5) + rest(2 * DIV))
    assert notes_of(data) == [(0, Q, 72), (Q, 2 * Q, 74)]


def test_a_note_written_twice_at_once_is_played_once():
    """MuseScore's hidden voice playing what a visible one shows: the same key at the same moment, once."""
    data = partwise(note("C", 5) + rest(3 * DIV)
                    + backup(4 * DIV) + note("C", 5, 2 * DIV, voice=2, attrs=' print-object="no"') + rest(2 * DIV, 2))
    assert notes_of(data) == [(0, 2 * Q, 72)]


def test_tempo_from_sound_else_the_metronome_mark():
    metronome = ("<metronome><beat-unit>quarter</beat-unit><beat-unit-dot/><per-minute>60</per-minute>"
                 "</metronome>")
    half = "<metronome><beat-unit>half</beat-unit><per-minute>40</per-minute></metronome>"
    data = partwise(direction(metronome) + note("C", 5, 4 * DIV),
                    direction(half, 'tempo="150"') + note("D", 5, 4 * DIV),
                    direction(half) + note("E", 5, 4 * DIV))
    assert played(data)["tempos"] == [(0, 90.0), (BAR, 150.0), (2 * BAR, 80.0)]
    assert played(partwise(note("C", 5, 4 * DIV)))["tempos"] == [(0, musicxml.DEFAULT_BPM)]


def test_dynamics_and_a_sudden_accent_for_one_note():
    p = direction("<dynamics><p/></dynamics>", 'dynamics="54.44"')             # (MuseScore: velocity / 0.9)
    sf = direction("<dynamics><sf/></dynamics>", 'dynamics="124.44"')
    data = partwise(note("C", 5) + sf + note("D", 5) + note("E", 5) + rest(),
                    p + note("F", 5) + direction("<dynamics><ff/></dynamics>") + note("G", 5) + rest(2 * DIV))
    vel = [x.vel for x in played(data)["notes"]]
    assert vel == [musicxml.DEFAULT_VELOCITY, 112, musicxml.DEFAULT_VELOCITY, 49, 112]


def test_the_pedal_down_changed_and_up():
    start = direction('<pedal type="start" line="yes"/>')
    change = direction('<pedal type="change" line="yes"/>')
    stop = direction('<pedal type="stop" line="yes"/>')
    data = partwise(start + note("C", 4, 2 * DIV) + change + note("E", 4, 2 * DIV) + stop, note("G", 4, 4 * DIV))
    lift = round(musicxml.PEDAL_LIFT_S * musicxml.DEFAULT_BPM / 60 * PPQ)
    assert played(data)["pedals"] == [(0, 127), (2 * Q, 0), (2 * Q + lift, 127), (BAR, 0)]
    # <sound damper-pedal>: down and up by itself; a pedal left down is let up at the end
    data = partwise(direction(sound='damper-pedal="yes"') + note("C", 4, 4 * DIV),
                    direction(sound='damper-pedal="no"') + note("D", 4, 2 * DIV) + direction('<pedal type="start"/>')
                    + note("E", 4, 2 * DIV))
    assert played(data)["pedals"] == [(0, 127), (BAR, 0), (BAR + 2 * Q, 127), (2 * BAR, 0)]


def test_fingering_read_from_the_score():
    data = partwise(note("C", 5, notations=finger(1)) + note("D", 5, notations=finger("2")) + note("E", 5)
                    + note("F", 5, notations="<technical><fingering substitution=\"yes\">4</fingering>"
                                             "<fingering>3</fingering></technical>"))
    assert [x.finger for x in played(data)["notes"]] == [1, 2, None, 3]


def test_hands_from_the_staff_each_voice_is_written_on():
    """Voice 1 lives on the upper staff - the right hand's -, a note of it drawn on the lower one included; voice
    5 on the lower: the left hand's."""
    data = partwise(note("C", 5) + note("G", 3, staff=2) + note("D", 5) + note("E", 5)
                    + backup(4 * DIV) + note("C", 3, 2 * DIV, voice=5, staff=2) + note("E", 3, 2 * DIV, 5, 2))
    hands = {x.pitch: x.hand for x in played(data)["notes"]}
    assert hands == {72: "R", 55: "R", 74: "R", 76: "R", 48: "L", 52: "L"}


def test_a_part_on_one_staff_goes_by_register():
    one = ATTRIBUTES.replace("<staves>2</staves>", "")
    data = partwise(note("C", 5) + note("D", 5) + rest(2 * DIV)
                    + backup(4 * DIV) + note("C", 3, 2 * DIV, voice=2) + note("D", 3, 2 * DIV, voice=2),
                    attributes=one)
    hands = {x.pitch: x.hand for x in played(data)["notes"]}
    assert hands == {72: "R", 74: "R", 48: "L", 50: "L"}


def test_tremolos_played_out():
    single = note("C", 5, 2 * DIV, notations='<ornaments><tremolo type="single">2</tremolo></ornaments>')
    two = (note("E", 4, DIV, notations='<ornaments><tremolo type="start">3</tremolo></ornaments>')
           + note("G", 4, DIV, chord=True)
           + note("C", 5, DIV, notations='<ornaments><tremolo type="stop">3</tremolo></ornaments>'))
    got = notes_of(partwise(single + two))
    sixteenth, thirty_second = Q // 4, Q // 8
    assert [(s, e, p) for s, e, p in got if s < 2 * Q] == [(k * sixteenth, (k + 1) * sixteenth, 72) for k in range(8)]
    alternating = [(s, e, p) for s, e, p in got if s >= 2 * Q]
    expect = []
    for k in range(16):
        t = 2 * Q + k * thirty_second
        expect += [(t, t + thirty_second, p) for p in ((64, 67) if k % 2 == 0 else (72,))]
    assert alternating == expect


def test_an_arpeggiated_chord_is_rolled():
    up = "".join(note(s, 4, chord=k > 0, notations="<arpeggiate/>") for k, s in enumerate("CEG"))
    down = "".join(note(s, 4, chord=k > 0, notations='<arpeggiate direction="down"/>') for k, s in enumerate("CEG"))
    got = notes_of(partwise(up + down + rest(2 * DIV)))
    step = round(musicxml.ROLL_S * musicxml.DEFAULT_BPM / 60 * PPQ)
    assert {p: s for s, _, p in got if s < Q} == {60: 0, 64: step, 67: 2 * step}
    assert {p: s for s, _, p in got if s >= Q} == {67: Q, 64: Q + step, 60: Q + 2 * step}


def test_repeats_and_voltas_are_taken():
    data = partwise(
        '<barline location="left"><repeat direction="forward"/></barline>' + note("C", 5, 4 * DIV),
        '<barline location="left"><ending number="1" type="start"/></barline>' + note("D", 5, 4 * DIV)
        + '<barline location="right"><ending number="1" type="stop"/><repeat direction="backward"/></barline>',
        '<barline location="left"><ending number="2" type="start"/></barline>' + note("E", 5, 4 * DIV)
        + '<barline location="right"><ending number="2" type="discontinue"/></barline>',
        note("F", 5, 4 * DIV))
    assert [(s, p) for s, _, p in notes_of(data)] == [(0, 72), (BAR, 74), (2 * BAR, 72), (3 * BAR, 76),
                                                      (4 * BAR, 77)]


def test_a_repeat_with_no_start_goes_back_to_the_beginning_three_times():
    data = partwise(note("C", 5, 4 * DIV),
                    note("D", 5, 4 * DIV) + '<barline location="right"><repeat direction="backward" times="3"/>'
                                            "</barline>",
                    note("E", 5, 4 * DIV))
    assert [p for _, _, p in notes_of(data)] == [72, 74, 72, 74, 72, 74, 76]


def test_da_capo_al_fine():
    data = partwise(note("C", 5, 4 * DIV),
                    note("D", 5, 4 * DIV) + direction("<words>Fine</words>", 'fine="yes"'),
                    note("E", 5, 4 * DIV) + direction("<words>D.C. al Fine</words>", 'dacapo="yes"'))
    assert [(s, p) for s, _, p in notes_of(data)] == [(0, 72), (BAR, 74), (2 * BAR, 76), (3 * BAR, 72),
                                                      (4 * BAR, 74)]


def test_dal_segno_al_coda():
    data = partwise(note("C", 5, 4 * DIV),
                    direction("<segno/>", 'segno="s1"') + note("D", 5, 4 * DIV),
                    note("E", 5, 4 * DIV) + direction("<words>To Coda</words>", 'tocoda="c1"'),
                    note("F", 5, 4 * DIV) + direction("<words>D.S. al Coda</words>", 'dalsegno="s1"'),
                    direction("<coda/>", 'coda="c1"') + note("G", 5, 4 * DIV))
    assert [p for _, _, p in notes_of(data)] == [72, 74, 76, 77, 74, 76, 79]


def test_a_pickup_bar_and_tuplets_rounded_to_divisions():
    """A short first bar stays short; a bar MuseScore's whole divisions left a hair long is put back on the beat."""
    attributes = ATTRIBUTES.replace(f"<divisions>{DIV}</divisions>", "<divisions>480</divisions>")
    sevenths = "".join(note("C", 5, 275 if k < 6 else 271) for k in range(7))       # (1921: 7 notes in 4 beats)
    data = partwise(note("G", 4, 480), sevenths, note("D", 5, 1920), attributes=attributes)
    got = notes_of(data)
    assert got[0] == (0, Q, 67)
    assert got[1][0] == Q                                               # (the bar after the pickup)
    assert got[-1] == (Q + BAR, Q + 2 * BAR, 74)                        # (on the beat after the long bar)


def test_time_and_key_signatures():
    three = ("<attributes><time><beats>3</beats><beat-type>8</beat-type></time>"
             "<key><fifths>-3</fifths><mode>minor</mode></key></attributes>")
    p = played(partwise(note("C", 5, 4 * DIV), three + note("D", 5, 3 * DIV // 2)))
    assert p["meters"] == [(0, 4, 4), (BAR, 3, 8)]
    assert p["keys"] == [(0, 0, 0), (BAR, -3, 1)]


def test_a_timewise_score_reads_as_partwise():
    timewise = ('<?xml version="1.0"?><score-timewise><part-list><score-part id="P1"><part-name>P</part-name>'
                '</score-part></part-list>'
                f'<measure number="1"><part id="P1">{ATTRIBUTES}{note("C", 5, 4 * DIV)}</part></measure>'
                f'<measure number="2"><part id="P1">{note("D", 5, 4 * DIV)}</part></measure>'
                "</score-timewise>").encode()
    assert notes_of(timewise) == notes_of(partwise(note("C", 5, 4 * DIV), note("D", 5, 4 * DIV)))


def test_namespaced_elements_read_too():
    data = partwise(note("C", 5, 4 * DIV)).replace(b"<score-partwise version=\"4.0\">",
                                                    b"<score-partwise xmlns=\"http://example.com/mxl\" version=\"4.0\">")
    assert notes_of(data) == [(0, BAR, 72)]


def test_what_isnt_a_score_is_refused():
    with pytest.raises(ScoreError):
        musicxml.read(b"not xml at all")
    with pytest.raises(ScoreError):
        musicxml.read(b"<html><body>hello</body></html>")
    with pytest.raises(ScoreError):                                     # (a score with nothing to play)
        musicxml.read(partwise(rest(4 * DIV)))


# --------------------------------------------------------------------------- #
# Ornaments (at the default 120 BPM: 960 ticks a second)
# --------------------------------------------------------------------------- #
def orn(tag, attrs=""):
    return f"<ornaments><{tag}{attrs}/></ornaments>"


EIGHTHS = ATTRIBUTES.replace(f"<divisions>{DIV}</divisions>", "<divisions>8</divisions>")    # (a 32nd: 1)


def test_a_trill_from_the_main_note_about_twelve_a_second():
    got = notes_of(partwise(note("C", 5, 4 * DIV, notations=orn("trill-mark"))))
    assert [p for _, _, p in got] == [72, 74] * 11 + [72]             # (2 s: 23 notes, so it ends on C)
    assert [(s, e) for s, e, _ in got] == [(BAR * i // 23, BAR * (i + 1) // 23) for i in range(23)]


def test_where_a_trill_starts_and_how_it_ends():
    def trill(attrs):
        return [p for _, _, p in notes_of(partwise(note("C", 5, 2 * DIV, notations=orn("trill-mark", attrs))
                                                   + rest(2 * DIV)))]
    assert trill(' start-note="upper"') == [74, 72] * 6                    # (1 s: 12 notes)
    assert trill(' start-note="below"') == [71] + [72, 74] * 5 + [72]
    assert trill(' two-note-turn="whole"') == [72, 74] * 5 + [70, 72]


def test_a_trills_neighbour_by_the_key_and_the_accidentals():
    f_major = ATTRIBUTES.replace("<fifths>0</fifths>", "<fifths>-1</fifths>")
    e_major = ATTRIBUTES.replace("<fifths>0</fifths>", "<fifths>4</fifths>")

    def trilled(*measures, attributes=ATTRIBUTES, after=0):
        return {p for s, _, p in notes_of(partwise(*measures, attributes=attributes)) if s >= after}

    tr = orn("trill-mark")
    assert trilled(note("A", 4, 4 * DIV, notations=tr), attributes=f_major) == {69, 70}          # (B flat)
    natural = note("B", 4) + note("A", 4, 3 * DIV, notations=tr)                                  # (a B natural)
    assert trilled(natural, attributes=f_major, after=Q) == {69, 71}
    assert trilled(natural, note("A", 4, 4 * DIV, notations=tr), attributes=f_major, after=BAR) == {69, 70}
    flat_mark = "<ornaments><trill-mark/><accidental-mark>flat</accidental-mark></ornaments>"
    assert trilled(note("A", 4, 4 * DIV, notations=flat_mark)) == {69, 70}
    assert trilled(note("C", 5, 4 * DIV, notations=orn("trill-mark", ' trill-step="half"'))) == {72, 73}
    # C natural in E major: D sharp by the key, an augmented second - a whole step, as it's played
    assert trilled(note("C", 5, 4 * DIV, notations=tr), attributes=e_major) == {72, 74}


def test_a_trill_on_tied_notes_lasts_through_the_tie():
    got = notes_of(partwise(note("C", 5, 4 * DIV, tie="start", notations=orn("trill-mark")),
                            note("C", 5, 2 * DIV, tie="stop") + rest(2 * DIV)))
    assert [p for _, _, p in got] == [72, 74] * 17 + [72]             # (3 s)
    assert got[0][0] == 0 and got[-1][1] == BAR + 2 * Q


def test_mordents():
    def mordent(attrs="", tag="mordent"):
        return notes_of(partwise(note("C", 5, notations=orn(tag, attrs)) + rest(3 * DIV)))
    # its quick notes a 16th of a second each (60 ticks), the main note held after them
    assert mordent() == [(0, 60, 72), (60, 120, 71), (120, Q, 72)]
    assert mordent(tag="inverted-mordent") == [(0, 60, 72), (60, 120, 74), (120, Q, 72)]
    assert mordent(' long="yes"') == [(0, 60, 72), (60, 120, 71), (120, 180, 72), (180, 240, 71), (240, Q, 72)]


def test_turns():
    def turn(tag, attrs="", dur=DIV):
        return notes_of(partwise(note("C", 5, dur, notations=orn(tag, attrs)) + rest(4 * DIV - dur)))
    assert turn("turn") == [(0, 60, 74), (60, 120, 72), (120, 180, 71), (180, Q, 72)]
    assert turn("inverted-turn") == [(0, 60, 71), (60, 120, 72), (120, 180, 74), (180, Q, 72)]
    assert turn("turn", ' slash="yes"') == turn("inverted-turn")
    assert turn("delayed-turn") == [(0, 240, 72), (240, 300, 74), (300, 360, 72), (360, 420, 71), (420, Q, 72)]
    # a 16th (an eighth of a second): its four notes share it
    assert turn("turn", dur=1) == [(0, 30, 74), (30, 60, 72), (60, 90, 71), (90, 120, 72)]


def test_a_note_too_short_for_its_ornament_is_played_plain():
    sixty_fourths = ATTRIBUTES.replace(f"<divisions>{DIV}</divisions>", "<divisions>16</divisions>")
    data = partwise(note("C", 5, 1, notations=orn("trill-mark")) + rest(63), attributes=sixty_fourths)
    assert notes_of(data) == [(0, 30, 72)]


def test_an_ornament_on_a_chord_is_its_top_notes():
    """MuseScore writes a chord's ornament on its first (lowest) note: the trill is the top note's, the others held -
    the bottom note's when it's below; two of them on the chord, its two top notes' (a trill in thirds)."""
    def chord(mark):
        return notes_of(partwise(note("C", 4, 4 * DIV, notations=mark) + note("E", 4, 4 * DIV, chord=True)
                                 + note("G", 4, 4 * DIV, chord=True)))
    got = chord(orn("trill-mark"))
    assert [n for n in got if n[2] in (60, 64)] == [(0, BAR, 60), (0, BAR, 64)]
    assert {p for _, _, p in got} - {60, 64} == {67, 69}
    assert {p for _, _, p in chord(orn("trill-mark", ' placement="below"'))} - {64, 67} == {60, 62}
    assert {p for s, _, p in chord(orn("trill-mark") + orn("trill-mark")) if s > 0} == {64, 65, 67, 69}


def test_an_ornament_the_score_plays_out_already_is_played_once():
    """A hidden voice playing the trill out under the note (MuseScore scores, from before it played ornaments) -
    the note silenced (velocity 0) or not -, or the trill written out in the marked note's own voice."""
    hidden = "".join(note(s, 5, 1, voice=2, attrs=' print-object="no"') for s in "DCDCDCDC") + rest(24, 2)
    data = partwise(note("C", 5, 8, notations=orn("trill-mark")) + rest(24) + backup(32) + hidden,
                    attributes=EIGHTHS)
    assert len(notes_of(data)) == 9                                    # (the note and the hidden voice's eight)
    silent = partwise(note("C", 5, 8, notations=orn("trill-mark"), attrs=' dynamics="0.00"') + rest(24)
                      + backup(32) + hidden, attributes=EIGHTHS)
    assert [p for _, _, p in notes_of(silent)] == [74, 72] * 4
    own = partwise(note("C", 5, 1, notations=orn("trill-mark")) + "".join(note(s, 5, 1) for s in "DCDC") + rest(27),
                   attributes=EIGHTHS)
    assert [p for _, _, p in notes_of(own)] == [72, 74, 72, 74, 72]


def test_a_trills_written_ending_and_an_inner_voice_dont_stop_it():
    ending = partwise(note("C", 5, 8, notations=orn("trill-mark")) + note("B", 4, 2) + note("C", 5, 2) + rest(20),
                      attributes=EIGHTHS)
    assert [p for _, _, p in notes_of(ending)] == [72, 74, 72, 74, 72, 71, 72]
    inner = partwise(note("G", 4, 16, notations=orn("trill-mark")) + rest(16) + backup(32)
                     + note("F", 4, 4, voice=2) + note("F", 4, 4, voice=2, alter=1) + note("G", 4, 4, voice=2)
                     + rest(20, 2), attributes=EIGHTHS)
    assert sum(1 for _, _, p in notes_of(inner) if p == 69) == 5       # (1 s: G A G ... G, eleven notes)


def test_a_trills_fingering_goes_to_its_notes():
    two = "<technical><fingering>1</fingering><fingering>3</fingering></technical>"
    got = played(partwise(note("C", 5, 2 * DIV, notations=orn("trill-mark") + two) + rest(2 * DIV)))["notes"]
    assert {(x.pitch, x.finger) for x in got} == {(72, 1), (74, 3)}
    got = played(partwise(note("C", 5, 2 * DIV, notations=orn("trill-mark") + finger(2)) + rest(2 * DIV)))["notes"]
    assert {(x.pitch, x.finger) for x in got} == {(72, 2), (74, None)}


def test_a_note_at_velocity_zero_isnt_played():
    assert notes_of(partwise(note("C", 5, attrs=' dynamics="0"') + note("D", 5) + rest(2 * DIV))) == [(Q, 2 * Q, 74)]


def test_a_two_note_tremolo_shorter_than_its_strokes_still_alternates():
    data = partwise(note("C", 5, 1, notations='<ornaments><tremolo type="start">2</tremolo></ornaments>')
                    + note("E", 5, 1, notations='<ornaments><tremolo type="stop">2</tremolo></ornaments>') + rest(30),
                    attributes=EIGHTHS)
    assert notes_of(data) == [(0, 60, 72), (60, 120, 76)]


# --------------------------------------------------------------------------- #
# Files
# --------------------------------------------------------------------------- #
def test_files_recognised_and_read(tmp_path):
    xml = partwise(note("C", 5, 4 * DIV))
    mxl = write_mxl(tmp_path / "piece.mxl", xml, inner="scores/piece.xml")
    plain = tmp_path / "piece.musicxml"
    plain.write_bytes(xml)
    sniffed = tmp_path / "piece.xml"
    sniffed.write_bytes(xml)
    other = tmp_path / "settings.xml"
    other.write_bytes(b"<settings/>")
    assert musicxml.is_musicxml(mxl) and musicxml.is_musicxml(str(plain)) and musicxml.is_musicxml(str(sniffed))
    assert not musicxml.is_musicxml(str(other)) and not musicxml.is_musicxml(str(tmp_path / "song.mid"))
    assert musicxml.score_bytes(mxl) == xml == musicxml.score_bytes(str(plain))
    # an archive with no container names its score anyway
    bare = tmp_path / "bare.mxl"
    with zipfile.ZipFile(bare, "w") as z:
        z.writestr("piece.xml", xml)
    assert musicxml.score_bytes(str(bare)) == xml
    broken = tmp_path / "broken.mxl"
    broken.write_bytes(b"PK\x03\x04 and then nothing")
    with pytest.raises(ScoreError):
        musicxml.score_bytes(str(broken))
    with zipfile.ZipFile(tmp_path / "empty.mxl", "w") as z:
        z.writestr("readme.txt", "no score here")
    with pytest.raises(ScoreError):
        musicxml.score_bytes(str(tmp_path / "empty.mxl"))


def two_hands_score():
    """Two bars: the right hand's scale with fingering, the left hand's half notes, a tempo of 90, the pedal."""
    rh = "".join(note(s, 5, notations=finger(k + 1)) for k, s in enumerate("CDEF"))
    lh = note("C", 3, 2 * DIV, voice=5, staff=2) + note("G", 2, 2 * DIV, voice=5, staff=2)
    return partwise(direction(sound='tempo="90"') + direction('<pedal type="start"/>') + rh + backup(4 * DIV) + lh,
                    note("G", 5, 4 * DIV, notations=finger(5)) + backup(4 * DIV)
                    + note("C", 3, 4 * DIV, voice=5, staff=2, notations=finger(5))
                    + direction('<pedal type="stop"/>'))


def test_a_score_plays_in_the_player(tmp_path):
    import midi_loader
    path = write_mxl(tmp_path / "Two hands.mxl", two_hands_score())
    song = midi_loader.load_song(path)
    assert song.path == path and song.title == "Two hands"
    beat = 60 / 90
    got = [(round(n.start / beat, 3), n.pitch, n.hand, n.finger) for n in song.notes]
    assert got == [(0, 48, "L", None), (0, 72, "R", 1), (1, 74, "R", 2), (2, 43, "L", None), (2, 76, "R", 3),
                   (3, 77, "R", 4), (4, 48, "L", 5), (4, 79, "R", 5)]
    assert song.duration == pytest.approx(8 * beat, abs=0.01)
    assert [round(t / beat, 3) for t in song.bar_times[:2]] == [0, 4]
    assert [(round(t / beat, 3), v) for t, c, v in song.controls if c == 64] == [(0, 127), (8, 0)]
    # a file that only says it's a score
    fake = tmp_path / "fake.mxl"
    fake.write_bytes(b"this is no archive")
    with pytest.raises(ValueError):
        midi_loader.load_song(str(fake))


def test_a_score_opens_in_the_midi_editor(tmp_path):
    from miditool.document import Document
    path = write_mxl(tmp_path / "Two hands.mxl", two_hands_score())
    doc = Document.from_file(path)
    assert doc.path == path and doc.title == "Two hands"
    notes = sorted(doc.notes.values(), key=lambda n: (n.start, n.pitch))
    assert [(n.start // Q, n.pitch, n.channel, n.finger) for n in notes] == [
        (0, 48, 1, None), (0, 72, 0, 1), (1, 74, 0, 2), (2, 43, 1, None), (2, 76, 0, 3), (3, 77, 0, 4),
        (4, 48, 1, 5), (4, 79, 0, 5)]
    assert doc.tempo_map().sec(4 * Q) == pytest.approx(4 * 60 / 90)
    out = tmp_path / "exported.mid"
    doc.export(str(out))                                  # (a score's document exports like a MIDI file's)
    assert sorted((n.start, n.pitch, n.finger) for n in Document.from_file(str(out)).notes.values()) == \
        sorted((n.start, n.pitch, n.finger) for n in notes)


def test_the_editor_opens_a_score(app, tmp_path):
    path = write_mxl(tmp_path / "Two hands.mxl", two_hands_score())
    app.open_path(path)
    assert len(app.editor.doc.notes) == 8
    assert app.message.startswith("Opened Two hands.mxl: 8 notes on channels 1, 2, 6 with fingering")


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


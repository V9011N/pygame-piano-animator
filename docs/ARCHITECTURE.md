# Hand-thesia - architecture notes

Detailed design notes, kept up to date as features were added. Start with `CLAUDE.md` / `README.md` for the overview.

## Files
- `midi_loader.py` – wraps **pretty_midi**.
  - `load_midi(path)` returns a `MidiSong` with:
    - `notes`: each Note has pitch, start and end (seconds), velocity, track, hand and **finger**.
    - `notes_between(t0, t1)` and `active_notes(t)`.
    - `bar_times` and `duration`.
  - `read_fingering(path)` reads the fingering embedded in the file.
  - Hands, in order of precedence:
    1. Track names.
    2. Two tracks with mean pitches ≥ 7 semitones apart: the higher one is the RH.
    3. Otherwise `hand_split.split_hands()`.
- `musicxml.py` – a MusicXML score (MuseScore's `.mxl`, `.musicxml`, `.xml`) as the MIDI file it plays as
  (`midi_bytes`); `midi_loader.load_song` and the MIDI Editor's `Document.from_file` open scores through it
  (see "MusicXML scores").
- `hand_split.py` – works out which hand plays each note in unlabeled MIDI.
- `figures.py` – recognises standard figures and gives them their standard fingering (see below).
- `fingering.py` – fingering planner.
  - `plan_fingering(groups, vpitch, hand=, context=)`.
  - `finger_hand(notes, left, context)` is the convenience entry point.
- `main.py` – the app.
  - `App` owns the window, the synth and the current mode.
  - `MainMenu`: Play (browse → falling notes), MIDI Editor (browse → editor; "General MIDI Editor including
    fingering editing, MIDI imposing, and more" - the fingering editor until v26.1.22.SNAPSHOT-03), Recent,
    Pianists & hands. The MIDI Editor's browser offers MIDI files and the editor's projects (`.miditool`, the
    editor's own filter `miditool.filedialogs.OPEN_TYPES`); a project can't be played, so wherever a file comes to
    the player - dropped on the menu or the player, chosen to play, named on the command line - `App.open_file`
    (`is_project_file`) opens a project in the editor instead (v26.1.22).
    Its layout fits the buttons, Quit and the active pianist between the title and the tip above the keyboard
    (`MENU_*`); in a small window (under `MENU_BUTTON_MIN_H` 54 px a button) the buttons lose their second
    lines and the title moves up, and the tip is left out if it still doesn't fit.
  - Recent (v26.1.19.SNAPSHOT-10, `recent.py`): `App.play` / `App.edit` record each launch of a file in
    settings.json ("recent", newest first, `RECENT_MAX` 5): playing, the MIDI file with the soundfont
    (`MidiOut.path`; None = the system's synth) or the synced recording and its speed; editing, the MIDI
    file. The same files again move to the top (another soundfont or speed for the same files counts as the
    same setup, the newest kept). `RecentView` lists them over the menu (keys 1-5); `App.open_recent` opens
    one as it was - the editor; or the player with that soundfont (`set_soundfont` if it differs; it's kept
    as the setting); or `PlaybackSetup` on its speed page with the speed set, then `open_audio`, which plays
    or says why not (too short). If any of its files is missing: `recent.remove`, and a `Dialog` ("File not
    found", naming which file - MIDI, audio or soundfont) over the menu. `Dialog` now wraps its message.
  - `Visualizer` is the falling-notes player. Esc returns to the menu. Its "Export video" button renders the
    performance to an .mp4 (`video_export.py`, below).
  - Command line: `main.py file.mid` plays the file, `--edit` opens it in the editor, `--screenshot` saves one frame.
- `common.py` – shared pieces:
  - colours, `Keyboard`, `MidiOut`;
  - `Transport` (clock, seek, speed, synth on/off);
  - tkinter `pick_file` / `save_file_dialog`;
  - `Button`, `Dialog`, `bottom_layout`.
- `app_settings.py` – `SettingsScreen` (main menu > Settings, v26.1.19.SNAPSHOT-02), kept in settings.json:
  - Keyboard position ("keyboard_place"): a live preview; drag the keyboard (or its felt) up or down. Stored as
    0 (highest: the keys' top at the window's centre) .. 1 (lowest: the keys' bottom half a keyboard height above
    the window's bottom), `common.keyboard_y_range`; `bottom_layout` places the keys there and gives the hand
    area what's left below (none = the old default). Reset to default clears it. The pedal clipart shrinks to
    fit a short hand area (`draw_pianist_badge`).
  - Keyboard type ("keys", v26.1.19.SNAPSHOT-03): realistic or equal keys - moved here from the main menu's
    Keys button (`common.set_key_style`).
  - Frame rate cap ("fps_cap", v26.1.19.SNAPSHOT-03): a slider from `FPS_CAP_MIN` 24 to `FPS_CAP_MAX` 240 fps,
    its one step further right "uncapped" (kept as null); default 60 (`common.FPS`, as before). `App.run` ticks
    the clock at the cap (0: no limit); the hands' work ahead in a frame's spare time (`idle`) is budgeted to the
    cap, or to `UNCAPPED_IDLE_HZ` 240 uncapped. `main.fps_cap_value` clamps what's read.
  - Soundfont ("soundfont", v26.1.19.SNAPSHOT-04): Browse… for a .sf2 / .sf3, or Use default (the system's MIDI
    synth, `common.MidiOut`). `sf_synth.make_synth(sound, path)` gives `SoundfontOut` - MidiOut's interface
    (note_on / note_off by hand: RH channel 0, LH 1; control_change; set_volume as CC 7; pedals_up; silence;
    close; `name`) over the built-in player `sf2.Synth` (bank 0 preset 0 on both channels, at the mixer's rate)
    - or the system synth with the reason ("not found", "couldn't be played (...)"), which the row shows ("Now: default - X not found."). `App.set_soundfont` closes the old player and
    loads the new one behind a progress bar (`run_busy`; at startup too), keeping the volume. The pedals are
    played in `SoundfontOut`, not left to the soundfont: sustain keeps let-go keys sounding until it lifts,
    sostenuto keeps the keys down when it went down, soft plays new notes at `SOFT_VELOCITY` 0.7; a key struck
    again while it rings stops first.
    `PlaybackSetup`'s first choice names it ("Soundfont: X" / "Play the notes with the X soundfont"), else
    "Default sound" (the system's MIDI synth). Its name is in the tooltip of the player's "sound on / off".
    Output (v26.1.19.SNAPSHOT-05): `sf_synth.MixerStream`, a daemon thread that keeps one `CHUNK_FRAMES` 768
    chunk (17 ms) queued behind the playing one on mixer channel 0 (`set_reserved(1)`),
    from `Synth.generate` converted to the mixer's format (size 8/-8/16/-16/32, mono/stereo/more) and
    resampled if the mixer was reopened at another rate (a synced recording's). An `RLock` keeps note and
    pedal calls off the synth while a chunk is generated. `close()` stops the thread and the channel.
    `audio_sync.MIXER_LOCK` is held by each of the thread's steps and by `ensure_mixer` while it reopens the
    mixer (a synced recording at its own rate, e.g. a 48 kHz MP3): touching a channel while the mixer closes
    under it was a segfault - the program vanished with nothing logged. `audio_sync.mixer_opened` counts the
    reopenings, so the thread re-takes its channel even when the mixer comes back in the same format.
    768 frames: playing the densest 15 s of a ballade with the sustain pedal held throughout (up to 128 voices)
    while the main thread ran Python 10 ms in every 16, 512-frame chunks ran dry 7-9 times; 768 none.
  - The built-in player (`sf2.py`, v26.1.19.SNAPSHOT-07): TinySoundFont (the package) has Windows wheels only up
    to Python 3.12 - on 3.13+ pip needs a C++ compiler - and its own output needs PyAudio, so the app plays
    soundfonts itself, in numpy. `Synth.sfload` reads the RIFF chunks (pdta: phdr/pbag/pgen, inst/ibag/igen,
    shdr) and keeps the samples on disk (`np.memmap`, viewed as a plain array - memmap indexing is slow);
    a preset's regions are put together when it is first chosen (`regions`): instrument global zone, then the
    zone, then the preset's generators added (key/velocity ranges intersected), as SoundFont 2.04 says. .sf3
    samples (Ogg Vorbis) are decoded then, only the chosen preset's, through pygame's mixer; the decoded length
    over the stream's own (the last Ogg page's granule position) gives the true rate (SDL's conversion is a
    little off) and scales the loop points (sf3 counts them from the sample's start). FluidR3Mono's piano
    (164 zones, 144 samples): 1.8 s. A `Voice` resamples by linear interpolation (step from root key, scale
    tuning, coarse/fine tune and the sample's pitch correction), loops (modes 1 and 3), and follows the volume
    envelope: delay, attack (linear amplitude), hold and decay key-scaled (`keynumTo...`), decay and release a
    steady fall of `ENV_RANGE_DB` 96 dB per decay/release time (as FluidSynth), release at least
    `MIN_RELEASE_S` 8 ms; over at 96 dB down or the sample's end. Gain: initialAttenuation (cB), velocity
    linear, CC 7 squared (General MIDI; default 100), constant-power pan. Past `MAX_VOICES` 128 the quietest
    (released first) go. Not played: modulation envelope, LFOs, filter, modulators, reverb/chorus.
    Against TinySoundFont on TimGM6mb.sf2 (keys 36-84, velocities 30-120): the same pitch to 0.1 Hz, level
    within 0.7 dB, release a little faster.
    Speed (v26.1.19.SNAPSHOT-08): the voices are rendered together, as (voices x frames) arrays (`Synth._render`, one per sample
    array) - one at a time, Python's overhead per voice was most of the cost (about 45 us each, so 128 voices of
    a big stereo piano - two voices a note - took 4-12 ms a 768-frame chunk, 44 ms at worst, and held the
    interpreter from the drawing). The envelope is worked out every `ENV_STEP` 32 frames and drawn straight
    between (against frame by frame: 123 dB down); voices still in their attack get it frame by frame. 128
    voices: 2.1 ms a chunk. A preset's .sf3 samples are packed into one array when decoded (`_pack`), and its
    .sf2 samples read through once when it's chosen (`_warm`, a value from every 4 KB page, behind the
    progress bar) so a note's first chunk doesn't wait on the disk. Measured on a generated 409 MB stereo
    piano (29 sample points x 8 velocity layers x 10 s, unlooped), the densest 15 s of a ballade with the pedal
    held throughout, the main thread busy: chunks median 2.1 ms (was 6.5), 95th percentile 3.7 (11.7), no
    underruns; frames median 2.1 ms, worst 15 (27); loading 2.6 s (reading the samples).
  - The player's own process (v26.1.19.SNAPSHOT-09): in the app's process the synth's thread and the drawing
    shared Python's interpreter lock, each slowing the other. In the real player (hands and drawing) on the
    Ocean étude from 0:55 for 20 s, a frame's work was median 9.1 ms / 95th percentile 12.1 with no
    soundfont, 10.8 / 15.1 with the 409 MB piano (chunks 4.2 / 9.9 ms with waits for the lock, 2 underruns).
    Now `SoundfontOut` starts `_player_process` (multiprocessing "spawn": the same on Windows and elsewhere;
    `main.py` calls `freeze_support` for the compiled .exe) with its own mixer and `MixerStream`, and sends it
    sf2.Synth's calls down a pipe (`RemoteSynth`: noteon, noteoff, control_change, notes_off, sounds_off); the
    pedals stay in `SoundfontOut`. While loading it sends "progress" (its `progress.value()`, every 50 ms) for
    the loading bar, then "ready" or "error" (`SoundfontError`: the Settings show why). It plays until "quit"
    or the pipe breaks (the app gone); `close()` waits 1 s, then ends it. `stats()` asks it for chunks and
    underruns. Same test: frames 9.2-9.7 / 12.3-14.5 ms (as with no soundfont), 0-1 underruns. If the
    process can't start, the player runs in the app's process as before. The synced recording's mixer is the
    app's, so reopening it no longer touches the player at all.
  - Performance profiling ("perf_overlay"): `App.draw_perf` after every frame - FPS (last 30 frames), mean and
    worst frame time, and a translucent graph of the last `PERF_FRAMES` 120 frame times (`clock.tick`), up to
    `PERF_MAX_MS` 50 ms, with 60 and 30 fps lines and slow frames dotted red; in the top-left corner below the
    mode's top bar (`overlay_top`: the player's falling-notes top, the editor's roll top, 0 in the menu).
- Volume (v26.1.19.SNAPSHOT-02): `MidiOut.volume` / `set_volume` sends channel volume (CC 7) on both hands'
  channels (`DEFAULT_VOLUME` 0.8, about GM's default 100); a synced recording plays at the same volume
  (`Visualizer._apply_audio_volume`, 0 while muted). `common.VolumeSlider` (click, drag, scroll) in the player's
  and the editor's top bars; kept in settings.json ("volume").
- The player's progress bar holds only the song's name and time (v26.1.19.SNAPSHOT-13): the controls on it
  were in the way of scrubbing, so a click or drag anywhere along it seeks. The controls sit under it (under the
  waveform with a synced recording), at the right, on translucent panels (`PANEL_ALPHA` 170 over the notes;
  `Visualizer._draw_controls`): speed, view, "sound on / off" (a click mutes and unmutes, as M) and the volume
  (`controls_rect`, `CONTROLS_H` 30). Under them an arrow-keys button (`common.draw_arrow_keys`,
  `keys_button`) shows or hides the key controls with what each does (`_key_controls`, `keys_rect`; shown or
  not kept in settings.json, "player_keys", hidden at first). Clicks on the panels never seek. Each control
  has a tooltip on hover (`_top_items`, `common.draw_tooltip`).
- Finger numbers on the falling notes: bold, `FINGER_PX_MAX` 17 px (13 before) or as big as fits the narrowest
  notes (`_finger_size`: a black key's lane), smaller on a note too short for it (down to `FINGER_PX_MIN` 11),
  with a drop shadow - dark under a light number (plus its thin outline), light under a dark one.
- `miditool/` – the fingering editor (`EditorMode`), a piano-roll MIDI editor with the keyboard and animated hands below. See the Fingering editor section.
- (old) main.py visualizer notes:
  - `Visualizer.hands` is {RIGHT/LEFT: HandAnimator}, drawn with `draw_hands`.
  - Keys: H toggles hands, F toggles finger numbers.
- `hands.py` – hand skeletons for both hands. Fingering comes from fingering.py; HandAnimator passes hand + song notes as context.
- Test MIDIs:
  - `demo_song.mid`, `right_hand_test.mid`, `right_hand_octaves_test.mid`.
  - `ChopinEtudes_op10_chetn04.mid` (single-track performance).
  - Added by the user: `Etude op25 n06.mid` (thirds; 4 non-hand tracks), `chopin-etude-no-2…op-10.mid`, `Chopin Ballade 1 Full.mid`, `Chopin Prelude 24…`, `chpn-p16.mid`, `Liszt Mazeppa Intro.mid`, `Ravel Ondine Sample…`, `ORIG-MIDI_02_7_10_13…midi` (a performance).
- `Hanon MIDI/` – the 60 exercises with the book's fingering embedded (tracks "Piano, upper/lower", each played twice). Also `hanon_midi_links.csv` and `fingering_report.csv`.
- Score PDFs: Hanon 1–20 / 21–38 as MuseScore vector engravings; the IMSLP scan for 39–60.

## Strict key contact and the MAESTRO check (anim_check.py, tools/maestro_check.py, v26.1.21.MAESTRO-TESTING)
- What the hands are drawn doing must match what's played (the hands' performance, which the sound and the lit
  keys follow). Two layers make sure of it, and log, with times in the MIDI file, wherever they can't:
  - **No note without a finger.** `HandAnimator.unplaced` lists the notes the planner left without a finger (they
    aren't played); `hands.log_unplaced` prints them once, as "note m:ss.sss", when the animator is built.
  - **Every held fingertip on its key.** In `_finger_pose`, after the gestures, a finger holding a key
    (`_held_note`; a thumb bridging under is left alone, `_is_bridge`) has its tip clamped into its key
    (`_key_box`: `STRICT_KEY_MARGIN` of the key's width in from its sides, at most `STRICT_KEY_MARGIN_PX`,
    and within its length); how far off the key itself it was aimed - from the key's own edges, as a share of
    its width - is the pose's `key_pulled` {finger: share}. Then, once the bones
    are solved, `_settle_on_keys` checks the drawn tips (the bones can fall short): if any is off, the whole
    hand is shifted across (`_shift_pose`) to the x that puts as many held tips on their keys as can be - the
    intersection of their allowed intervals, or nearest to it. A tip still off by more than `STRICT_LOG_KEY`
    of its key's width is logged once per note ("finger f can't reach N at m:ss.sss (MIDI s): 40% of the key's
    width off it"). The pose's `key_check` is [(finger, note, off before the shift, off after)], shares of the
    key's width from its own edges; `key_shift` the shift (px).
- `anim_check.check_song(song, hands, kb)` samples every played note `SAMPLE_AFTER_T` after it's struck (half
  its length if shorter) and reports problems, how far off always a share of the key's width (resolution
  independent; it was pixels at the checker's 1920x1080 at first, which read as misses where the drawn tip was
  fine): *off* (drawn off its key by more than `OFF_KEY`), *shifted* (the hand moved across to put a tip more
  than `SHIFT_KEY` off its key on it) - both seen ("visible") - and *aimed off* (the solver's tip more than
  `AIM_KEY` off its key, pulled on before drawing: corrected, not seen; the report counts these as
  "corrected" and lists them only with --show-corrected); each sorted into **anatomy** (the keys
  held then don't fit the hand from any position, `_chord_fits`), **speed** (the top speed holds the hand back:
  where the keys want it and where it's drawn differ by more than `SPEED_LAG_WK` white keys) or **solver**
  (neither: the solver's mistake). Also **fingering** (unplaced notes) and **timing** (struck more than
  `LATE_T` late). Problems of one category, seen or not, in one hand within `INCIDENT_GAP_T` are one incident. It reports its
  progress through `progress.py`.
- `tools/maestro_check.py PATH` runs that over every MIDI file in a folder (the MAESTRO dataset), in worker
  processes (spawn, one per CPU less one), resumable (results.jsonl keyed by the path in the folder), with a
  live progress block (each worker's file, planning/checking and %, the run's share of the work by file size,
  time left); Ctrl+C stops it, a rerun carries on. `--pianist` takes one of the app's pianists by name, checked
  before the workers start; if the pool breaks (a worker killed, e.g. out of memory) the run stops and the
  files in progress aren't recorded, so a rerun checks them. Files renamed to their piece ("YYYY/MAESTRO - YYYY -
  Composer Piece.midi") are named from that; a rename map (original,renamed) adds MAESTRO's own names (a file
  is found in it by its path, or loosely by its name alone: case, accents, spacing, punctuation), and
  MAESTRO's .csv the canonical composer/title/split. Output: report.md (totals, worst files by seen solver
  incidents, then each file's incidents), incidents.csv (with a "seen" column and the offset in % of the key).
  results.jsonl lines carry `RESULTS_FORMAT`; an older check's are done again.
- First sample run (the user's, pixels): a corrected thumb aim on a black key - 18 px at 1920x1080, the tip
  15 px past the key's edge, about 70% of its width, over the next white key - read as a solver miss though
  the drawn thumb was on its key.
- Smoke runs (realistic keys, 1920x1080): two short Bach preludes and fugues, 0 incidents; Chopin's Polonaise
  Op. 53 with a large-handed pianist, 20 solver, 3 speed, 1 anatomy incidents in 108 s. The whole dataset (1276
  files) is an estimated 20 hours on 4 workers.

## Rounds against MAESTRO (tools/maestro_diff.py, tools/regress.py)
- The loop: the author runs `tools/maestro_check.py` over the whole dataset (Ninthie, 1920x1080, realistic keys,
  `--timeout 0` so every file is checked in full); the solver incidents are grouped by pattern, the largest
  patterns' worst cases reproduced and fixed by a general rule; the next full run is compared with the last.
  Progress is the patterns shrinking. The checker's thresholds stay fixed between rounds.
- `maestro_diff.py OLD NEW`: files checked in both (none failed or timed out); an incident is the same when it's
  in the same file, hand and category, spans within `MATCH_T` 0.3 s. Patterns: coarse - hand, category, what
  happened; fine - + keys (black / white / both), register (bass below C3, treble from C5), one note or several,
  the fingers (incidents carry `fingers` from this version; the counts are as before). Seen incidents only
  unless `--all`. The plan is of a whole piece, so a fix moves incidents within a file: read new and fixed.
- `regress.py`: before each push - pytest, PIG (`pig_eval.summary` on `pig_eval.TEST`, pieces 001-030, and all),
  Hanon (notes fingered unlike the book, the files' fingering ignored; Hanon 60 alone: 2.37% with Ninthie), and a
  MAESTRO bench sample checked and compared with the last round's (`--baseline`); each round appended to
  runs/history.jsonl and the history printed.

### Round 1 (from the full run of 97ed615, Ninthie: 1279 files, 7.05M notes, 3021 seen solver incidents)
- Patterns: an outer finger (5, sometimes 4) on one black key at the hand's far end, the hand shifted (LH bass /
  RH treble; ~60% of the seen solver incidents); octave-type chords (1-5, 1-4) on black keys drawn off, LH bass (~15%).
- **Tremolos the still hand can't quite span.** Schubert D. 960 (2004, F# minor, 1:04 and 10:00): LH F#2-C#3-A#3
  fingered 5-3-1-3-5, a tenth, taken for a tremolo (`_find_tremolos` accepts a cycle the drawn hand reaches within
  `TREM_SLACK_WK` more than `_chord_fits` allows - the forearm rocks). But `_key_fix` held every tremolo finger on its
  key at full weight, in the air or not: the still hand between F#2 and A#3, the little finger 27 px short of F#2 (85 px
  from its knuckle, reach 58), `_settle_on_keys` jolting the hand 0.23-0.27 white keys at each strike. Now a tremolo
  that fits only with the slack (`trem_rock`) has its fingers in the air keep the hand by their keys at
  `TREM_OFF_KEY_W` 0.3 of a pressing finger's weight: it rocks toward each finger as it strikes; one that fits is held
  still as before (Dante's opening tremolo, in the tests). That file: 20 seen incidents -> 0.
- **Keys down come first.** Mephisto Waltz No. 1 (2008, 8:07.6): LH octave C#2-C#3 (1-5), finger 2's next key G4 two
  octaves up 5 ms after it's let go; its anticipation weight in `_key_fix` turned the hand (psi 0.52) and dragged the
  little finger 2.2 keys off C#2. Now held keys - and the keys of the chord being struck (its group: a rolled chord's
  later notes are part of the shape) - weigh `KEY_FIX_HELD_K` 20 times as much in `_key_fix` (fading out in a
  tremolo, which has its own rule): a finger getting ready for a later chord moves the hand toward it only as far as
  the held keys let it, but that far in good time. (A first version weakened the getting-ready fingers to 0.05
  instead: the canary's solver incidents fell as far, but the hand then waited for the keys to come up and arrived
  late - speed incidents 3 -> 14, e.g. a rolled D#5-A5-F6 whose thumb came 26 ms after the 5.) That octave: on both
  keys.
- Also gone with these: Chopin Op. 25 (2004, 4:37.5) RH G#5 on 5 in a repeated figure (59% off).
- Canary (30 MAESTRO files, 3 a year; Ninthie; tools/regress.py): seen incidents 72 -> 38 (-47%: solver 64 -> 28,
  speed 3 -> 4, anatomy 5 -> 6; 49 fixed, 15 new). The weaker-getting-ready version: 72 -> 41 (solver 18, but speed 14).
  PIG test split 65.51% / all 69.31% (Ninthie, unchanged: the fingering isn't touched), Hanon 60 2.37%.

### Round 2 (from the full run of round 1: seen 3680 -> 1930, -47.6%; solver 3021 -> 1153; speed 148 -> 264)
- **Keys held over a chord struck a little apart.** Chopin Polonaise Op. 26 (2008, 2:39 / 3:01 / 3:23): RH C#5 (5) and
  E4 (2), then the thumb's A#3 42 ms later - a tenth, past the drawn hand with E4 between, but not one group (beyond
  `CHORD_TOL`), so not rolled; and the early release across groups asked only for the planner's span. "Anatomy",
  drawn off 14-21%. `_release_unheld`: where a new chord comes while keys of earlier chords are down, some pair of
  them near the drawn hand's reach (`ROLL_SUSPECT_WK`), and `_chord_fits` says the hand can't hold them all, the held
  keys are let go just before it (`early_lift`), as a rolled chord's are.
- **The key fit stalled with held keys weighing 20 times.** Chopin Nocturne Op. 9 No. 2 (2011, 0:18.8): LH A#3-D#4-G#4
  (4-2-1), three fingers out of range, and `_key_fit` didn't move the hand at all - with the held keys at
  `KEY_FIX_HELD_K` the place term hardly counted, the Gauss-Newton step was huge and nearly singular and no halving
  went downhill (round 1's regression: none of these in round 0). Now steps keep to a trust region
  (`KEY_FIX_STEP_PX` 40, `KEY_FIX_STEP_RAD` 0.25, ten halvings), and the fit is solved twice: with every key as it
  weighs (settles in a few steps), then from there with the held keys boosted - the hand's turn stiffened as much
  (else chromatic octaves in a run turned for each octave again: 116 deg against 102).
- **What counts as held.** A chord rolled down across groups (2009, 11:32.4: C5, E4, then A#3 57 ms later), or
  arpeggiated (2014, 18:20.7): the boost demoted the later notes, so the hand reached them late ("speed"). Now a
  note also counts with the held keys if it's struck before they come up, crosses no held finger and is within each
  pair's span (`_in_shape`, `fingering.MAX_SPAN`); Mephisto's G4, struck after the octave is let go, still doesn't -
  nor C#5 on 3 struck 6 ms before an octave A#4-A#5 on 1-4 comes up (2008, 2:59.5: counted in, it pulled 4 off A#5).
- Left as it is: 2014, 18:20.7 - a descending arpeggio crossing over the thumb 3 ms after the keys come up; the drawn
  hand runs a little ahead into the next notes (speed).
- Canary: seen 38 -> 25 against round 1 (-34%; 16 fixed, 3 new), 72 -> 25 against round 0 (-65%; 50 fixed, 3 new).
  Solver 28 -> 17, speed 4 -> 5, anatomy 6 -> 3, corrected 29 -> 25. (Before the span check in `_in_shape`: 38 -> 38,
  17 new - mostly 4 and 5 shifted onto black keys by notes wrongly counted with an octave.) Hanon 60 2.37%.

### Round 3 (from the full run of round 2: seen 1930 -> 1293, -33%; solver 1153 -> 880, anatomy 513 -> 242, speed 264 -> 171)
- Still mostly the outer little finger (LH bass, RH treble) shifted. Six samples, all inside tremolos (repeated
  broken-chord accompaniments, held still) - two causes:
- **A tremolo's keys that don't make one shape.** `_trem_note` gives each finger its last (or next) key in the
  tremolo, and `_key_fix` held them all: over a span of seconds that may be a stray note (Schubert, 2018, 6:10.5: the
  thumb's D4 a twelfth above the little finger's G2) or the figure's fingering changing (a 2018 recital, 20:15.7: 2
  and 4 each last on one G#3). `_trem_keys`: a finger's tremolo key counts only if it makes one hand shape with the
  keys the fingers are on and the tremolo keys already taken, nearest in time first (`_in_shape`: no crossing, no two
  fingers on one key, each pair within `MAX_SPAN`). Five of the six samples: on their keys.
- **A tremolo held still that only fits allowing a chord's misses.** 2017, 2:52.2: LH G#2-C3-F3-G#3 (5-4-2-1),
  `_chord_fits` true - each fingertip may land `ROLL_MISS_WK` off - but those misses add up over four fingers to more
  than `_key_fix` can find (38 px all told, from any start). And only the widest cycle was tested, while the figure
  follows the harmony. Now a tremolo rocks (`trem_rock`) if any of its distinct cycles fails `_chord_fits` with
  `TREM_ROCK_STRICT_WK` 0.22 less allowed. Also: `_key_fix` tries other starts (a white key or two across, a turn of
  0.3) when its fit stays more than `KEY_FIX_RETRY_PX` 3 off its keys - not what fixed this one (none was better), kept
  for shapes a local fit can't reach from where the hand is. (SNAPSHOT-02: dropped - it stalled frames and the canary
  found nothing it fixed; the retry from the last fit stays, see the performance check below.)
- Canary: seen 25 -> 18 against round 2 (-28%; 7 fixed, none new), 72 -> 18 against round 0 (-75%). Solver 17 -> 10,
  speed 5, anatomy 3, corrected 25 -> 19. Checking time about as before. Hanon 60 2.37%.

### Round 4 (from the full run of round 3: seen 1293 -> 686, -47%; solver 880 -> 280, anatomy 242 -> 230, speed 171 -> 176;
  -81% since round 0; checking time 64 -> 72.5 CPU-hours)
- Anatomy, four samples, mostly rolled chords:
  - **A roll running on through the next chords.** 2009, 8:15.3-8:15.5: a five-note LH chord rolled `roll_dt` a note,
    its top waiting for the stretch on top of that, 0.25 s - through the next chord, the two chords' fingers tangled,
    425% off. Now a roll of many keys is quicker, the whole of it (the top's wait too) within `ROLL_MAX_T` 0.12 s; the
    timeline puts the next chords after it as before. (A first version ended every roll before the next chord: where
    that came soon, the roll collapsed to all-at-once and the top couldn't wait for the stretch - 2006 recital, 0:01.6,
    F4 and C#3 on 2-5 held together; the canary went 18 -> 24.)
  - **Only the top's reach was weighed.** 2018, 3:34.99: F#2 on 5 still down under F#3 on 2 - an octave on 2-5 the drawn
    hand can't hold. Now each rolled key is let go `ROLL_LET_GO_T` before one it can't be held with (past the planner's
    span, or near the drawn reach and `_chord_fits` says no), and before each key the held ones are let go, farthest
    first, until they fit with it.
  - Not fixed: 2011, 0:04.6 - G#2-F#3-C4 on 5-2-1, every pair fits but not the three, and the next chord 36 ms later.
    (Checking such chords whole - three or more keys over a sixth - changed nothing measured and cost 75% more
    `_chord_fits` calls; dropped.)
  - Left: a thumb holding C#2 while 3 crosses over to D2, 15 ms of overlap (short thumb crossings are let stay legato).
- Speed, three samples: leaps faster than Ninthie's top speed (4 m/s) - F6 to F#5 in 19 ms, D2-F#3 alternating every
  30 ms, an octave and a half in 60 ms. The limit working as set, not the solver.
- Canary: seen 18 -> 17 against round 3 (1 fixed, none new), 72 -> 17 against round 0 (-76%); solver 9, speed 5,
  anatomy 3, corrected 20. At 17 the canary says little more: the full run decides. Building the hands on the
  2006 recital: 12.5 s (round 3: 13.5).

### The curve (full runs, Ninthie, 1279 files, 7.05M notes)
| round | seen | change | solver | anatomy | speed | corrected | files with any seen |
|---|---:|---:|---:|---:|---:|---:|---:|
| 0 | 3680 | | 3021 | 511 | 148 | 1471 | 744 |
| 1 | 1930 | -48% | 1153 | 513 | 264 | 1232 | 642 |
| 2 | 1293 | -33% | 880 | 242 | 171 | 1051 | 536 |
| 3 | 686 | -47% | 280 | 230 | 176 | 785 | 350 |
| 4 | 612 | -11% | 253 | 176 | 183 | 793 | 339 |

Round 4: 101 fixed, 27 new. About one seen incident per 11,500 notes; 940 files clean.

The top speed as a lever: the 12 files with the most speed incidents after round 4, Ninthie at 4 m/s against 6 m/s:
speed incidents 37 -> 23 (-38%), all seen 73 -> 60 (-18%; 27 fixed, 14 new), late strikes 23 -> 15. Half again as
fast removes about a third of them: most are leaps of a few tens of milliseconds that no plausible top speed covers.

## Performance check over MAESTRO (tools/perf_check.py, v26.1.21.SNAPSHOT-02)
- Each file loaded as the app does (timed), then played start to end through `main.Visualizer` offscreen at
  `--fps`: per frame `update()` plus the hands' poses (default) or the whole `render()` (`--draw`, ~30x the work);
  the rest of the frame's time goes to `Visualizer.idle` (the hands' work ahead, as `App.run`), and what that runs
  over its budget counts to the frame. Without that step every frame did the work-ahead late: the first runs
  reported ~100 stalls a file that the app doesn't have. A hitch: a frame over max(`--hitch-ms` 25, `--hitch-x` 3 x
  the file's median); hitches within `STALL_GAP_T` 0.1 s of song are one stall, with its functions' own time
  (`CULPRITS`, wrapped by `Timer`; work-ahead's as "ahead: ..."). `--seeks` random seeks (the same places every
  run, `zlib.crc32` of the file) come first, the first frame after each timed - before the playthrough, so into
  parts not worked out yet, as in the app (after it every cache was warm: ~1 ms).
- Cold seeks: 200-470 ms on the Bach test files (97ed615: about the same, 300-360 at worst). The speed limit's
  chain restarts `LIMIT_RESTART_T` 0.5 s back - ~37 steps a hand, each a `_placed_at` (hand solves, the partner's
  path) and `_key_fix`, then the fingertips' chain the same; 0.25 s would make it ~185 ms. The first frame of
  play (~180 ms) is the same cold start. Scrubbing (the player's bar dragged; the editor's ruler, or the roll
  across time) draws `HandAnimator.pose(t, kb, quick=True)` instead: the hand's grid solve nearest t (`_grid_pose`,
  cached as the exact pose's) fitted to its keys (`_key_fix`, its `_kf_last` restored), fingertips straight from
  `_tips_at` - no speed limit, smoothing, idle placement or glissando ways in and out; `_settle_on_keys` without
  logging. Both hands 3-4 ms a frame (worst 15) against 200-470; let go, the exact pose once (~200-250 ms). The
  work ahead (`idle`) pauses while scrubbed: each jump would restart its chain. Nothing the quick pose works out
  changes the exact one (test: scrubbed, then exact, equals a fresh animator's).
- Workers (and the status manager) exit when the main process is gone (`multiprocessing.parent_process()`), in
  maestro_check too: a killed run used to leave them playing on.
- Fixed from it (the 114 s Bach test file, Ninthie): load 3.1 -> 1.3 s (97ed615: 1.6 s), all results identical:
  - `_chord_fits` (61 searches a load, 52 from `_release_unheld`, ~30 ms each, all of them fitting) tries every
    4th, then every 2nd point of its coarse grid first - points of the grid, so the same answer, sooner;
    kept by shape too (`_fits_memo`: fingers and keys);
  - `drawn_reach` (354k Python steps per finger pair, 1 s a load) is kept by the fingers' bones (`_DRAWN_REACH`)
    and its pair search done in numpy - bit-identical.
  - Frames: `_key_fix`'s retry (round 3: eight other starts - a white key or two across, a turn of 0.3 - in
    every frame a fit stayed `KEY_FIX_RETRY_PX` off its keys) now starts only from where the last fit put the
    hand (`_kf_last`, within 0.1 s), for at most `KEY_FIX_RETRY_ITERS` steps a pass; every fit stops once a step
    betters its cost by less than `KEY_FIX_SETTLED`. Canary (30 files) without the eight starts: seen 17, none
    fixed or new against round 4b, corrected 20 -> 19. Hands-only p99 47 -> 14-16 ms (97ed615: 13-14), without
    work-ahead.

### The first full run (1279 files) and the garbage collector
- 108,614 stalls in 43.1M frames, single 25-70 ms frames, almost all "ahead: _placed_at"; the worst files the long
  2004 recitals. Locally (one worker a core) the same files had a few dozen times fewer (Op. 54: 14 against 709),
  and loads ran 3x slower in the full run: most were the processes taking turns (more workers than cores - the time
  slice lands on whatever runs most, the work ahead). Now --workers defaults to half the logical CPUs less one, and a
  stall whose thread got under `WAITED_CPU` 50% of the time that passed (`time.thread_time`) is counted as waiting.
- What's real: Python's full garbage-collector passes. They walk every tracked object - the song's notes and plans
  (~95,000 for a long piece: 30-40 ms a pass) and the hands' caches built during play (dicts of fingertips, up to
  20,000 entries, re-tracked as they fill: the pass grows with the song, 2 ms at 5 s to 16 ms at 5 min) - 36-76 ms
  each, every half minute or so. `hands.settle_heap` (`App._switch`, the editor's rebuild and its opening a song):
  `gc.unfreeze`, `collect` (the last song's cycles - two paired animators refer to each other), `gc.freeze`; and
  `prepare_hands` freezes again every `FREEZE_EVERY_T` 2 s. Full passes during play now 0.1-0.6 ms. Playback makes no
  reference cycles (none found after 10 min of play, unfrozen), and memory is the same with or without (173 MB).
- The five worst files of the full run, locally (2 workers, 4 CPUs), before / after the gc change: stalls 97 -> 37,
  worst frame 139 -> 53 ms. What was left, two kinds:
  - Bursts every 5.5 min (5:21, 10:54, 16:26, 21:56): the hands' caches were cleared whole at 20,000 entries
    (20,000 limit-grid steps), so the speed limit's chains restarted - a burst of work, and a motion restarted
    where uninterrupted play would have gone on. Now `_trim` drops part of a full cache instead
    (what it keeps: the second full run, below), every cache that had a cap.
  - Single 40 ms work-ahead steps: a resting hand's place looks to its next notes (`_placed_at`,
    `_idle_shift_parts`: `_hand_at(next strike)`, averaged over ~20 grid poses, all new at once). `prepare` now
    solves those poses first, one per budget check, for the next strike after `WARM_NEXT_STEPS` 8 steps past the
    one it works on (a grid pose depends only on its step: identical results). Work-ahead steps over 20 ms in the
    first 10 min of a long recital: 6 -> 0.
  - The five files again (2 workers, 4 CPUs): stalls 97 (before the gc change) -> 37 -> 3 (26-32 ms, in 65 min of
    music; 3 more counted waiting), worst frames 14-21 ms in three of them. Canary: seen 17, none fixed or new.
- The report: the culprit tables count only stalls while the code ran; the first frame of each file (the player
  opening, ~160-200 ms, in the lead-in) is counted apart; each file's listing is its 30 worst stalls, for the
  `--top` files only (the first report was 19 MB) - stalls.csv has them all, with cpu_ms and waited.

### The second full run (perf_check_round1: 7 workers on 16 logical CPUs)
- 108,614 -> 104 stalls while the code ran (0.01 a minute of music), 471 more waiting. Of the 104, 38 at 5:20-5:40
  (and some at twice that): two frames ~0.5 s apart in the frame itself (`_placed_at` / `_key_fix`, then
  `_tips_at`) - the caches trimmed at 20,000 by insertion order, and perf_check's seeks (as a user's jump ahead)
  had stored steps far ahead first: the "oldest" half held the steps playback was about to reach. `_trim` now
  keeps the steps within cap/4 of the key being worked out (since: a few at a time, the third run). Reproduced (40-54 ms at 5:28) and gone.
- The rest: single 30-60 ms work-ahead steps, at most a few a file, not reproducible here (the slowest step in
  the same files, with the same seeks first, 18 ms): on Windows `time.thread_time` counts in 15.6 ms ticks, so a
  frame waiting part of its time can pass as running. First frames: median 142 ms; the slowest (900 ms) were
  the same few files, 166-199 ms here.

### The third full run (4 workers on 16 logical CPUs)
- 275 stalls while the code ran (93 waiting): 243 of them work-ahead steps in `_smooth_tip_grid` /
  `_limited_tip_grid` themselves, at ~5:25 and every ~250 s after - the trims: dropping ~15,000 entries from each
  of four caches in consecutive steps (2.7 ms a cache here, 26-54 ms a step there). `_trim` now lets go of
  `TRIM_BATCH` 8 far entries (further than cap/4 from the key being worked out) for each one added past the cap,
  oldest stored first, one near moved to the back of the line: the worst call 0.03 ms. (Fewer workers took the
  waiting stalls 471 -> 93; the stalls that ran rose with the trims and with the run seeing more of them.)
- The other 32: single work-ahead steps of 27-96 ms in `_placed_at`, real (CPU time = time passed). Reproduced on a
  Schubert finale (22 slow steps or frames in 9.5 min): `_idle_shift_parts` asks for the resting hand's own place
  IDLE_SMOOTH_T (+ the smoothing steps) ahead of the work-ahead's step - as a rest begins, ~25 solves at once - and
  `_hand_at` at the next notes also averages a run's glide window (RUN_GLIDE_T, ~60 solves) or a tremolo's hold
  (TREM_HOLD_T, ~120). `prepare` now solves `_hand_at_steps` (every grid step `_hand_at` will average: smoothing,
  glide, hold - `_avg_weights`, shared with `_hand_avg`) at the probe (`WARM_NEXT_STEPS` past the step +
  IDLE_SMOOTH_T) and at the next strike after it, one per budget check. `_hand_at` calls with 15+ new solves 178 ->
  10 (all in the first seconds); slow steps or frames in that file 22 -> 1 (22 ms). Identical poses.

### The fourth full run (perf_check_round3: 4 workers on 16 logical CPUs, after e6b3012)
- 4 stalls while the code ran in 43.1M frames (26-31 ms, one each in four files); 119 counted waiting (CPU time
  0 or one 15.6 ms tick: the machine busy - clustered in the files of two years, run together). From the first
  run's 108,614. Seeks (cold, the bar clicked): median 212 ms, 90% under 294, worst 767; scrubbing draws quick
  poses. First frames: median 148 ms, worst 346 (in the lead-in).

### Drawn frames (perf_check --draw, 30 files, 4 workers)
- Median drawn frame 7.5-9 ms there (10.5 here); 703 stalls (2.8 a minute), led by `draw_poses` (401) and the frame's
  own `_placed_at` (265) - in dense passages, every part of the frame two to three times its usual cost at once
  (drawing, the keyboard, the scene): frames past 16.7 ms leave the work ahead no spare time, so the frames work
  the motion out themselves. Four workers drawing 1080p frames at once share memory bandwidth, which the CPU-time
  test can't see; one worker here: see below.
- The shadow layer (skins: shadows, the skeleton's thumb webs) was a 1920x1080 SRCALPHA surface filled and blended
  whole every frame (~2 ms). `_TrackPen` keeps the box it drew in; `_shadow_blit` blends only that and
  `_shadow_surface` clears only what was drawn last (`_shadow_dirty`). Frames pixel-identical (8 frames, cartoon
  and skeleton; test: one pose then another = the other alone). Render in a dense passage: median 10.5 -> 9.1 ms.
- Left in a frame (profiled): the skin's polygons and circles (gfxdraw, anti-aliased: ~3 ms), the falling notes and
  keyboard rects (~1.7 ms), blits (~1.4 ms), the screen fill (~0.7 ms).
- One worker here, the drawn Dante: 22 stalls (87 with 4 workers there), the frame's own `_placed_at` leading 14 - the
  work ahead's lead run out (here: other jobs on the machine during the run; the same stretch alone, after a seek:
  none). Frames past their time left it no time at all: `prepare_hands` now gives it at least `WARM_MIN_BUDGET` 2
  ms while either hand is under `WARM_LOW_T` 1 s ahead, and `App.run` (and perf_check) calls `idle` even with no
  spare time. Overloaded (+9 ms of busy work a drawn frame, the Dante's first 2 min): frames median 21.9 -> 18.9
  ms, p99 32.6 -> 26.4, over 30 ms 152 -> 41; the lead stays near 0 instead of falling ever further behind.
- Drawn again (30 files, 2 workers, after 4df0438): 703 -> 8 stalls while the code ran (0.03 a minute; 21 more
  waiting); median drawn frame 6.4-7.3 ms there. The 8: single 25-40 ms frames, mostly `draw_poses` at 22-34 ms
  against its usual ~4, scattered (about one an hour of music) - nothing that repeats.

### Jumps without the pause (hands.live_poses)
- A click to jump (and the player opening) drew the exact pose at once: the speed-limited chains from
  LIMIT_RESTART_T back, ~37 hand steps and as many fingertip steps, 200-500 ms in one frame. Now the player and the
  editor draw `hands.live_poses`: the quick pose (`pose(quick=True)`) while scrubbed or until `exact_ready(t)` (the
  chains around t, `k-6..k+8` and `k-3..k+5`, and the glissando ways near, `_gliss_needed`), then blended into the
  exact one over `QUICK_BLEND_T` 0.12 s (`_blend_pose`). `prepare` first runs `_seed_steps` (a job, a unit of work
  between budget checks): the hand's chain from where a cold call would start it, each step's hand solves first,
  the fingertips' chain alongside, both on to where the song is now (`_seed_t`: it may be playing), then the
  glissando ways. The chains are one step at a time (`_limit_step`, `_tip_step`; `_limited_grid` and
  `_limited_tip_grid` use them, results unchanged). The seeded chain doesn't restart where a cold call's second
  walk would, so its exact pose can differ a little from a cold one (test: scrubbed then settled = fresh hands
  settled). Videos and `--screenshot` (which idles first) are exact.
- perf_check draws hands-only frames through `live_poses` too, and after each seek plays on until the exact pose is
  worked out (`SEEK_SETTLE_MAX`): seeks' worst frame median 5 ms, 90% under 7 (was 220 / 290); the quick pose
  for median 25 frames, at most 38; first frames ~2 ms (was ~150).

### The song waits for the hands after a jump
- Reported: after scrubbing the hands jittered and jumped straight to their notes, more in some pieces than others.
  Reproduced (a dense sonata, released while playing): the exact pose never got worked out - 240 frames of 240 drawn
  quick (no smoothing, no speed limit). The groundwork is ~150 ms a hand, the song adds 1.5-2 ms a hand each frame
  it plays on, and a busy frame left 2-4 ms: it never caught up, and `SEED_RESTART_STEPS` started it over every 2 s
  as the song drifted from where it began. And once exact, the strict `exact_ready` (8 steps ahead) failed whenever
  the work ahead fell a step behind: the drawing flickered between the two.
- Now (`hands._exact_due`, one state the view keeps for `hands_waiting` and `live_poses`): after a jump (t moving
  more than `JUMP_T` 0.5 s between frames, or the view's first frame) the song waits - the player's clock (and a
  synced recording, stopped and started again from the song's place) and the editor's - while `prepare` builds
  the groundwork with at least `HOLD_BUDGET` 12 ms of each frame, the quick pose standing still; ready (or
  `HOLD_MAX_T` 1 s on), it goes on, blending into the exact pose, and stays exact as it plays (the frames work out
  what the work ahead hasn't, a step at a time). The groundwork starts over only on a jump between two prepare
  calls (`SEED_JUMP_STEPS`), not as the song plays. The wait is timed from the last jump (a second click before
  the first settled inherited the old start: given up at once, the pose worked out in one frame, 288-750 ms).
- Measured (the dense sonata, released while playing): the song waits 21-29 frames (~0.4 s), one switch to exact,
  then the same motion as played straight through (frame-to-frame wrist steps over 25 px: 13 / 27 against 18 / 28
  without scrubbing). perf_check: seeks' worst frame median 5 ms, all under 17.

## Video export (video_export.py, v26.1.20.SNAPSHOT-07)
- The player's "Export video" button (top-left under the progress bar / waveform, `Visualizer._draw_export_button`)
  opens a menu: checkboxes for what to record (`EXPORT_PARTS`: the progress bar, the pedals, the active pianist's
  badge; kept in settings.json "export_parts"), a note that the controls on the right never are, and Confirm
  Export: pause, `common.save_video_dialog` (the folder kept as "video_dir"), `Visualizer.start_export`.
- What's recorded: the whole song from its lead-in (`start_time`, -LEAD_IN) to the end of playback
  (`end_time`, a synced recording's end included) plus `VIDEO_TAIL_S` 1.5 s, at the playback speed, the window's
  size (sides made even for x264's 4:2:0), `VIDEO_FPS` 60, with the player's view (seconds shown, hands and finger
  numbers on or off). Never: the controls panel, the key list, tooltips, the waveform, "Paused", the version and
  the performance overlay (those two are App's, drawn on the window only).
  - `Visualizer.layout(size, video=parts)`: no waveform, and with the bar left out the notes fall from the top
    (`bar_rect` 0 high). The keyboard and hand area don't change, so the hands keep their caches.
  - `render_video_frame(t)`: `_draw_scene(parts)` (render's scene: notes, keys, hands, pedals / badge per
    `draw_pianist_badge(..., badge=)`, the bar) onto a surface of its own at song time t.
- `VideoExport` (one export) runs in steps from the player's frames (`update` -> `step(EXPORT_STEP_T` 0.04 s)),
  the window kept alive: the frames' RGB bytes (`frame_bytes`) go through a queue (`QUEUE_FRAMES` 4) to a writer
  thread piping them into ffmpeg (imageio-ffmpeg's own binary, `ffmpeg_exe`; no console window on Windows): x264
  `fast`, CRF 18, yuv420p, to `<name>.video-tmp.mp4` beside the chosen file.
  - The sound, in a thread of its own meanwhile, to `<name>.audio-tmp.wav`: a synced recording cut from its
    decoded samples (`recording_audio`: song time t heard at offset + t / speed, silence before / after it);
    else the hands' notes and the pedals rendered offline (`render_notes_audio`: a `Transport` of its own
    driving `sf_synth.SoundfontOut` in-process - the same pedal and soft handling as playback - `AUDIO_BLOCK`
    256 frames at a time, 5.8 ms timing) with the chosen soundfont, else pretty_midi's General MIDI
    `TimGM6mb.sf2` (now in the .exe), else none; brought up to peak at -1 dBFS (`NORMALIZE_PEAK`, at most 16x:
    a soundfont plays well below full scale).
  - Then (`_finish`, a thread) ffmpeg puts them together: the video copied, the sound to AAC 192k; the
    temporary files removed. A sound that fails to render: the video without it.
  - The sound is made exactly as long as the frames (`sound_seconds` = frames / fps) and put together without
    "-shortest" (v26.1.23.SNAPSHOT-02). With it, ffmpeg's threads (7.0 on; imageio-ffmpeg's is 9.0) ended the
    file where the first stream happened to finish: with the sound and the video the same length, the AAC
    sound's last frame sometimes won and the video lost its last two frames (3 exports in 25 on a busy machine,
    the test's 316 frames of 318; the video before the mux always had all of them). Now 25 in 25 keep them.
- While it runs the window shows the frame being rendered, dimmed, and a panel: progress (frames 0.86, sound
  0.10, putting together 0.04), what it's doing, the time left, Cancel (or Esc; quitting cancels too). Cancel
  kills ffmpeg, abandons the sound and removes the temporary files. Done or failed: a `Dialog` (the player now
  has one), and the player back where it was (paused).
- Pace (this container, 1920 x 1080, the Polonaise, Ninthie): 22 frames/s - the skins' drawing as in playback,
  `tobytes` 7 ms a frame, x264 in its own process alongside; 6:24 of video in about 17 minutes.

## Fonts and frame pacing (v26.1.19.SNAPSHOT-14, -15)
- Every font comes from the bundled typeface: Source Sans Pro, regular and bold (`assets/fonts`, SIL Open Font
  License, `OFL.txt` beside them; build.py includes them), through `common.ui_font(size, bold)` at `FONT_SCALE`
  1.05 of the old Segoe UI sizes (Source Sans runs a little small). Before, `pygame.font.SysFont("segoeui,arial,
  helvetica")` asked each system by name: Segoe UI on the author's Windows, FreeSans in the Linux container, and
  on a forum user's machine an italic face for the bold finger numbers. Falls back to SysFont only if the files
  are missing. Fonts are cached and the cache cleared on `pygame.quit()` (a font used after it segfaults;
  pygame calls a quit function once, so it's registered again whenever the cache starts over).
- The frame clock: `App.run` measures each frame with `time.perf_counter` and uses `clock.tick` only for the cap
  (tick counts whole milliseconds: at 144 fps a 6.94 ms frame moved the song 6 or 7 ms; the song drifted ±1 ms
  against the wall clock, now ±0.04).
- Tried in SNAPSHOT-14 and undone in SNAPSHOT-15 (the jitter and flicker got much worse on the author's screen):
  the cap defaulting to the monitor's refresh rate - a frame's work is 9-12 ms, so at 144 Hz the frames came
  unevenly, worse than a steady 60 (the default again, `FPS`); and rounding a falling note's top and bottom each
  on its own, which made its length flick between two values (73 times in 300 frames) and, on a short note, its
  finger number's size with it. `note_rect` now gives a note one length (its duration, rounded once) and puts
  its bottom at the nearest pixel: a solid block (the test checks one length over 500 frames).
- Settings > Font (v26.1.19.SNAPSHOT-16): the bundled typeface by default, or Choose... one installed on the
  computer (`app_settings.FontPicker`: `pygame.font.get_fonts()`, each name drawn in its own face - pygame-ce's
  `Font.name` for the label when it has one; type to filter, Enter takes the first shown) or Browse for a file
  (.ttf / .otf / .ttc). Kept as "font": {"system": name} / {"file": path} / none. `common.set_font_choice`
  checks it can be used - found, a real font (pygame opens any file: one with no glyph for "Aa1" isn't) and
  with letters (`has_letters`: a glyph with ink for each of "Aaegmors1", nearly all different shapes - an
  emoji font's are empty, OpenSymbol's lowercase letters all one box) - else the bundled one and why
  ("not found", "couldn't be loaded", "has no letters"), shown in the row. A system font's bold is its own bold
  file if `match_font` finds one that isn't italic, else pygame's synthetic bold (`set_bold`); a font file is
  made bold that way. Chosen fonts aren't scaled (`FONT_SCALE` is for Source Sans). `App.set_font` refreshes the
  `fonts` dict in place (every screen holds it) and re-lays out the mode. With another font's widths, buttons
  shorten text that doesn't fit with an ellipsis (`common.fit_text`), and the Settings rows shrink (to
  `ROW_H_MIN` 46) to keep the six-row panel above the window's centre.
- NUL characters (v26.1.23.SNAPSHOT-02): pygame measures text with a NUL in it but won't draw it ("A null
  character was found in the text", ValueError) - and many sequencers end a track's name with one ("Piano\0").
  The MIDI Editor showed the name of a hovered note's track in its status line, so hovering a note of such a file
  stopped the app. The editor's track names are now read for showing (`miditool.document.display_text`: each
  control character a space, the spaces evened out), and the interface's fonts leave NULs out themselves
  (`common.UIFont`, which `ui_font` makes - `FallbackFont` too - through `drawable`), so text from a file can't
  stop a frame (only the SysFont fallback, used when the bundled files are missing, isn't one).
- Characters a chosen font lacks (v26.1.19.SNAPSHOT-17): the interface's arrows (← → ↑ ↓ ↵), minus sign,
  ellipsis and the like drew as the font's "missing" box. A chosen font is a `common.FallbackFont` (a
  `pygame.font.Font` subclass) holding the bundled typeface at the same size: `render` and `size` split the text
  into runs it has and runs it hasn't, the latter drawn by the bundled one, all on one baseline (the line as tall
  as the lower reach of the two). Text it fully covers takes `Font.render` directly. A missing character still
  measures - as the box - so `has(ch)` compares its drawn shape with a private-use character's (U+E000, which no
  ordinary font has); cached per character. The bundled typeface itself has every character the source uses
  (checked: °·×“”•…←↑→↓↵−✓) and isn't wrapped. Tried on a copy of DejaVu Sans with the arrows, minus and
  ellipsis stripped out (fontTools): boxes before, Source Sans's arrows after.
- The main menu's layout measures the small font's height (the tip and the active pianist line) instead of
  assuming 20 px.

## Performance (v26.1.1)
Measured headless (SDL dummy video, 1600x900) on the development container; a desktop is faster, but the
proportions hold. Frame = `update` + `render`, playing (not seeking), 600 frames per section.
- Load (read + hand split + fingering + animators + first frame), unfingered files: Concerto No. 1 (MAESTRO,
  12 min, 6316 notes) 7.5 -> 5.1 s; HR10 5.3 -> 3.4 s; Op. 25 No. 6 3.7 -> 2.5 s. Files that carry their
  fingering load in < 0.6 s (no planning). What changed, all with identical results (hands and fingers of
  all 19 local files, 128,444 notes; 324 poses and frames):
  - `fingering.key_pos` is a table (it was called 6.3 M times per Concerto load);
  - `fingering.hand_range` is cached per (keys, fingers), cleared by `apply_pianist`;
  - `plan_fingering` caches `_transition` per (last fingers, fingers) within a step;
  - `hand_split`: what a candidate split's notes cost regardless of the hand (`_Part`: pitches, span,
    chord and range terms) is worked out once per split, not once per beam entry.
- Frames: the busy parts are the hand solve (`_solve_hand`'s Gauss-Newton, 8 iterations, finite
  differences - it doesn't converge before 8, so it isn't cut short) and the fingertips (`_key_spot`), then
  skin drawing. Exact speed-ups: `_clamp_tip` split into `_clamp_prep` (once per finger and hand) and
  `_clamp_apply` (per point: `_key_spot` tries 22 depths); the Gram matrix summed once per symmetric
  entry; the nail outline's ring precomputed; the keyboard's overlap map precomputed.
- Spikes: a glissando's way back to the finger pose (`_gliss_follow`) simulates up to 3 s of future poses,
  and a far-future pose restarts the speed limit's chain (`LIMIT_RESTART_T`) - 150-500 ms in one frame.
  Now `HandAnimator.prepare` (from `App.run`, in each frame's spare time: what `clock.tick` would have
  slept, less `IDLE_MARGIN_T`; `hands.prepare_hands` shares it between the hands; player and editor
  `idle()`) carries the speed-limited grid on to `WARM_AHEAD_T` 3.5 s ahead, one step at a time (each
  needs the one before - the same order playback would compute it in, so identical poses), and works
  the glissando ways (`_gliss_follow_steps`, resumable) once the warm grid reaches them. `_gliss_neighbours`
  only asks for a way within `GLISS_TRAVEL_MAX_T` of where it applies. Frames over 16.7 ms, per 600:
  HR10 28 -> 1, Concerto 62 -> 0, Op. 25 No. 6 46 -> 4, Winter Wind 37 -> 0, Dante 119 -> 17; mean
  13-15 -> 8-9 ms; worst 300 -> 36 ms.
- Loading in the background (v26.1.2): `common.run_busy(surf, fonts, text, job)` runs the job in a worker
  thread while the main thread draws a progress bar every `BUSY_FRAME_T` (pygame stays on the main thread;
  QUIT and VIDEORESIZE are kept and posted again afterwards, other input dropped; the job's exception is
  raised in the caller). Progress comes from `progress.py`: deep loops call `progress.report(frac)` (the hand
  split's and the planner's per-group loops), and `progress.stage(lo, hi)` maps a part of the job onto its
  share (`hands.load_with_hands`: read 0-0.5 - of which `read_midi` 0-0.15 -, then `hands.build_hands`
  split between the hands by note count). Outside a tracked job `report` does nothing. The app loads the song
  and plans its hands in one job (`App._load`), so the playback setup and the editor get them ready-made
  (`Visualizer(hands=)`, `FingeringEditor(app, song, hands)`); the synced recording decodes in one too.
  Costs 3-5% of the load time (Concerto 5.1 -> 5.25 s), for a window that keeps responding.
- pygame-ce (v26.1.3, `requirements.txt`; plain pygame still works and the tests pass on both): frames
  ~5% faster (mean HR10 8.2 -> 7.7 ms, Concerto 7.9 -> 7.6, Op. 25 No. 6 8.7 -> 8.0); a frame differs only
  in text anti-aliasing and rounded-corner edge pixels (newer SDL_ttf), the hands and notes identical.
  `pygame.midi` is there too. Cython/Numba were not used: the hot spot (`_solve_hand`) is many small
  Python-level steps over dicts of poses, so it would need rewriting, not compiling.

## Equal keys (common.Keyboard, 2026-10-02)
A second key style after PASHKULI's suggestion on PianoClack, toggled by "Keys: ..." on the main
menu (kept as `"keys"` in `pianists/settings.json`, read with `pianist.app_setting`):
- 88 lanes, every one exactly the same in whole pixels (v26.1.19.SNAPSHOT-11, after PASHKULI measured a 2560 px
  screenshot: with a fractional lane width L = width / 89.17 and each edge rounded, lanes, blacks and backs came
  out 26 or 27 px and fronts 46, 48 or 49, so the notes' lanes and gaps wandered by a pixel). Now the lane
  pitch P = width // 88 (an integer), the gap g = max(1, round(P / 15)), each lane P - g: every black key and
  every white key's back (`Keyboard.tails`) fills its lane, so every falling note and every gap is identical.
  The white fronts share their group's lanes: C-E's three in 5 lanes, F-B's four in 7 (as in DAW piano rolls
  and the Osmose), all exactly the same width within a group, with every gap exactly g. In whole pixels that
  needs 5P/3 and 7P/4 both whole, i.e. P a multiple of 12 (2560 px: 24 instead of 29, the keyboard 17% narrower;
  1920: 12) - so SNAPSHOT-11 gave the leftover pixel or two to the gaps between fronts (1 px wider: distracting).
  Since v26.1.19.SNAPSHOT-12 the fronts keep their exact fractional edges (`Keyboard.fronts`, left/right):
  `_white` fills the whole pixels and draws a front's partly covered edge column between the key's and the
  gap's colours by coverage, so every gap between fronts holds exactly g pixels' worth of gap colour (measured
  along a drawn row at 1280-3840 wide) and every front's coverage is its exact width (2560: C-E 46.33, F-B
  48.75). Only the edges inside a group are fractional: the group's outer edges are the lanes' own, so the
  backs, the blacks, the lanes and the falling notes stay crisp whole pixels. A gap that falls half-way
  shows as two half-grey columns (softer, the same weight). `key_rects` of a white key is its front rounded
  (for the hands). C8's front is its back (one lane). A0's back (and front) take what's left of the width: width - 87P,
  between 1 and `EQUAL_A0_MAX` 2 lanes; beyond that the keys are centred and the rest is an even margin each
  side (up to ~(87 - P) / 2 px: 25 px at 1920, 0 at 2560). `Keyboard.pitch`, `keys_x` (the keys' left and
  right edges). At 2560x1440, measured from the drawn pixels: lanes, blacks and backs all 27 px (before 26/27),
  C-E fronts all 46, F-B all 48 (before 46/48/49).
- The average white key keeps the realistic width (`white_w`), so the hands keep their scale;
  `key_rects` of a white key is its front, and a finger playing up among the black keys
  (`white_up`) moves over to the key's back (`HandAnimator.key_target`).
- The lanes above white keys are a shade lighter (`LANE_WHITE`); a white-key note's finger
  number is white with a dark outline, a black-key note's stays dark.
- Not done: the "fancy" version's shadows and reflections on the keys.
- Drawing cost (2026-10-02): equal keys cost ~2-5 ms more a frame than realistic (1600x900, headless; more on a
  bigger window): 52 full-height lane rects (1.7 ms), the keyboard's extra shapes (+0.7 ms), and every white-key
  finger number rendered 5 times for its outline. Now, for both styles: the falling-notes background (fill, lane
  lines, lighter lanes) is drawn once into `Visualizer._lanes` and blitted; finger numbers are rendered once per
  (text, colour) (`_finger_img`); the keyboard at rest is cached (`Keyboard._base`, keyed by rect, style and the
  background under it, which shows through the rounded corners) and each frame only the pressed keys are drawn
  again - over the background colour (gap colour for equal keys), with a realistic white key's black neighbours
  and the white keys under those (`draw`'s closure, within one C-E / F-B group) so overlaps come out the same,
  and the felt's shadow re-applied once per redrawn column. Pixel-identical to before (26 player and editor
  frames, both styles); a drawing surface with a clip set falls back to drawing every key. Without hands:
  equal 5.0-5.5 → 2.0 ms, realistic 2.8-3.5 → 2.8-3.2 ms; keyboard alone 0.9 / 1.6 → 0.1 ms.

## Synced recordings (audio_sync.py, 2026-10-02)
- Choosing a MIDI file to play (menu, drop, O in the player) opens `PlaybackSetup`: "Default sound" (the
  MIDI synth, as before) or "Sync an audio file": a speed slider (25-200%, fixed once playing), then the
  audio file (tkinter dialog). The file must last at least `duration / speed`; a shorter one is refused
  with its length and the length needed. The command line skips the screen (`--audio`, `--audio-speed`,
  `--audio-offset`).
- `SyncAudio` decodes the whole file with `pygame.mixer.Sound` (WAV / OGG / MP3 / FLAC, to the mixer's
  format) and keeps `peaks`: the loudest sample in each `PEAK_T` 5 ms slice (numpy, which pretty_midi
  already needs). `play_from(pos)` plays a `Sound` made over a memoryview of the raw samples from that
  point (no seeking API needed, any format). That copied the rest of the samples: 3.5 ms near the end of a
  9-minute 48 kHz recording, 70 ms from its start (380 ms the first time), 200 ms from the start of a
  37-minute one. Since v26.1.23.SNAPSHOT-01 it streams instead: a thread keeps a `STREAM_PIECE` 0.25 s piece
  queued behind the one playing (gapless, as the soundfont's `MixerStream` is), under `MIXER_LOCK`; pygame
  quitting stops the streams first (`_stop_streams`, a `pygame.register_quit` hook - registered again after
  each quit: pygame forgets them), a reopened mixer ends them (`mixer_opened`). Only the Sound's samples are
  kept (`raw`), not the Sound as well.
- The MIDI Editor's recordings (below) are decoded by ffmpeg instead (`decode_for_mixer`: any format it reads,
  resampled exactly to the mixer's rate - no reopening at the recording's own) and handed over decoded,
  `SyncAudio(path, (samples, format))`.
- Decoded at its own rate (v26.1.9). `pygame.mixer.Sound` converts to the mixer's rate, and SDL's conversion
  loses time: a 48 kHz MP3 (Chopin's Ballade No. 1, 522.46 s per its LAME header) decoded at the default
  44.1 kHz came out 521.79 s, 0.13% short, so the recording ran steadily ahead of the notes - its final chord
  0.58 s early (pygame 2.6.1 / SDL 2.28 and pygame-ce 2.5.8 / SDL 2.32 alike). `native_rate(path)` reads the
  rate from the header (WAV fmt chunk, MP3 frame headers past any ID3 tag, FLAC STREAMINFO, Ogg Vorbis; Opus
  48 kHz) and `ensure_mixer(rate)` reopens the mixer at it (`allowedchanges=0`: the device converts as it
  plays, in step), on the main thread before the decoding job. Nothing else uses the mixer. `_peaks` takes
  each slice's max and min straight from the samples (identical result; the Ballade loads in 1.3 s, was 3.6).
- Timing: song time t runs at `speed`; the audio heard at t is at `offset + t / speed`. While playing,
  `Visualizer.update` sets t from the wall clock since the last (re)start (`_anchor`, taken once
  `play_from` has returned - before v26.1.9 it was taken first, so the notes ran ahead of the recording by
  the copy's time at every start), not from the capped frame clock, so the two never drift; the audio
  restarts on play, seek, a nudge and the end of a drag. Scrubbing the top bar while playing holds the song
  and restarts the recording once, on release (not a copy per mouse move).
- Left in the files themselves: rendered from the same MIDI, the Ballade's recording (native rate) is 0 ms off
  at the start, ~30 ms at 3 min, ~145 ms at 5:30, ~255 ms at 6:40-8:00 and ~90 ms at the final chord
  (onsets of loud isolated chords). Not a steady rate, so not a clock: the renderer's playback of the tempo
  changes differs from the exported tempo map (which the loader reads exactly - checked against mido). A lead-in before the recording starts (`offset + t / speed < 0`) waits (`_audio_pending`). The
  synth is muted while a recording plays (restored on leaving); M mutes the recording instead; the speed
  keys do nothing.
- The end (v26.1.17): playback stops at `Transport.end_time()` - the last note plus `END_PAD_T` 0.5 s, or with a
  recording `Visualizer.end_time()`, no earlier than where the recording ends, `(length - offset) * speed`
  (+ `END_PAD_T`): a recording that rings on past the MIDI (a final chord's decay, applause) is heard to its end
  instead of being cut off with the last note. The top bar counts to that end; play from there starts over.
- The waveform strip (`WAVE_H` 56 px, under the top bar, the falling notes below it) is on the same
  timeline as the top bar (song times 0..duration across the width): bright where the MIDI is, dimmed
  outside; a translucent progress fill from the left and the playhead. Dragging it moves the recording
  against the notes (`_drag_wave`, incremental; Shift `WAVE_FINE` 10x finer), `,` / `.` nudge 10 ms (Shift
  100 ms); the offset is kept so the recording still overlaps the MIDI. The strip is cached per offset.
- The player starts paused with a recording, so it can be lined up first.

## Sanitizing MIDI files (midi_loader.py, 2026-09-29)
- `load_midi` runs every file through three steps; what they changed is in `song.cleanup` (and printed).
- `read_midi`: the strict pretty_midi parse; if it fails, `repair_smf` rewrites the file's bytes and it is parsed
  again. The repair walks each track event by event (running status included): data bytes over 127 are clipped,
  a truncated or garbled track keeps what came before, meta events are kept only when valid (tempo, time and key
  signatures, text, end of track), system-exclusive messages go, and dropped events' delta times are carried into
  the next one. Repairing an undamaged file changes nothing. pretty_midi's "tempo on non-zero tracks" warnings are
  silenced (harmless).
- `sanitize_instruments`: tracks without notes and percussion go; when a file has piano parts (GM programs 0-7 with
  no other instrument's name, or a piano-ish name: piano, solo, klavier, RH/LH...) AND other instruments, only the
  piano parts stay. Instruments are recognised by program or name, Italian / German score names included
  (Violini, Fagotti, Corni, Timpani...). A file with nothing recognisably piano keeps everything.
- `sanitize_notes`: notes with non-finite or reversed times go; times start at 0; velocities 1-127; pitches
  folded onto the keyboard; the same key struck twice within 5 ms (doubled on two tracks) is one note; a key
  struck again while still down ends the earlier note there.
- Chopin Concerto No. 1 (full score, 19 tracks): the 18 orchestra tracks are dropped, 6316 piano notes kept.
  Ocean (Op. 25 No. 12) failed to load because of a hand_split bug, not the file: the repeated-chord rule and
  the voice-track memory shared a variable (`prev`), so files with several unlabelled tracks crashed with
  "unsupported operand type(s) for -: 'float' and 'str'".
- Export and the fingering markers read the file the way the loader did (`_smf_tracks`): a file that needed
  `repair_smf` is exported from its repaired bytes, so a damaged, cut-off or RIFF-wrapped source exports to a
  clean file with every note marked. `save_fingered_midi` counts marked notes, not marker events, so a note
  doubled on two tracks counts once and the editor's "couldn't be matched" number stays right.

## Fingering stored in MIDI files
- A text meta event just before each note-on, on the note's own track:
  - `F1`..`F5`: finger only (Hanon);
  - `R1`..`R5` / `L1`..`L5`: hand + finger (the editor writes these; a hand marker overrides track names and the split);
  - `R` / `L`: hand only.
- `midi_loader.read_markers` returns (hand, finger).
- `save_fingered_midi(src, dst, notes, fingers)`:
  - rewrites the source file byte for byte, only removing old markers and inserting new ones - and moving
    each hand's notes to its own channel (v26.1.19.SNAPSHOT-02): the RH's on the piano's first channel, the LH's
    on the first channel no other instrument's notes use (never 10, the drums'); a note-off follows its note's
    channel (a per-track stack per file channel and pitch); the piano channels' controllers, programs, channel
    pressure and pitch bends are written to both hand channels (the pedal holds for both);
  - matches notes by (pitch, start ±3 ms) using pretty_midi's tempo rules (tempos from track 0 only; a tick-0 tempo replaces 120 bpm).
  - Round trip: all 9 corpus files reload with identical hands and fingers.
- Old format note (Hanon): `F1`..`F5` markers. The loader keys it by (start time, pitch) onto `Note.finger`, and the planner keeps it.
- All 60 Hanon exercises are annotated: 94.5% of notes, both hands.
  - 1–38 were extracted from the vector PDFs.
  - 39–60 were read from the scan and encoded as rules (scratchpad `hanon/rules.py`, `hanon/scales.py`). figures.py reuses these rules.

## Hand separation (hand_split.py)
- Hands interleaved within a chord (v26.1.19.SNAPSHOT-21): `_inside` charges `INSIDE` 40 per note one hand strikes
  strictly between keys of the other hand's chord - keys it struck within `INSIDE_T` 0.04 s (each note's own
  start, so a rolled chord counts) and still holds, or strikes in the same group - and per such key the other
  hand's new chord closes round. Above every preference (TRACK_SWITCH 12, REPEAT_SPLIT 4), below the file's
  labelled tracks (TRACK_PRIOR 200): a last resort. In Rachmaninoff's Prelude Op. 3 No. 2 (MAESTRO) the rolled
  six-note chords at 0:52.7 and 0:54.0 went D#4 to the RH and F#4 to the LH, interleaved (4 notes; 8 with the
  author's 13th-span pianist, whose wider reach lets each hand take wider chords): now 0. Tried and dropped:
  any key the other hand holds (in a played recording a hand keeps notes down long after - legato, arpeggios -
  so Ocean's LH arpeggio, passing up through a dyad the RH held, went to the RH, which then followed it down to
  G#1: 218 notes changed hand), and a 0.25 / 0.08 s window (still Ocean: the LH's G#3 + A#4 66 ms after the RH's
  D#4-D#5 octave sent the LH's descent to the RH, 101 notes). Measured against the previous split, five pieces:
  notes changed hand, default pianist 4 / 0 / 0 / 0 / 0 (prelude, ballade, Brahms, Ocean, Scarbo), 13th-span
  pianist 9 / 0 / 1 / 1 / 0. Scarbo's tracks are labelled by hand, so its 23 interleavings are the file's.
  Not covered: a note struck while the other hand holds a chord struck earlier (the 13th-span pianist, 1:45-1:46
  of the prelude: 4 notes) - that is also an arpeggio passing through, which a rule can't tell apart.
- A beam search (32 candidates; 24 lost the good split in the Dante Sonata's chord alternations) over onset groups (35 ms tolerance). The lowest k notes go to the LH.
- Initial hand centres come from the upper/lower quartile of the opening notes.
- Costs:
  - **Span** of notes struck together: free to an octave, then 2.5 per semitone. Past 16 it costs `SPAN_OVER` 12 plus 3 per semitone. That is priced as a rolled chord: it is cheaper than a hand leaping two octaves and back in a sixteenth.
  - **Held keys**: a soft 0.8 per semitone beyond the chord's own span, plus 20 past 19.
  - **Load**: more than 5 notes per hand.
  - **Speed** (2026-09-28: the pianist's top speed, see "Top travel speed" below):
    - A hand covering its last notes reaches anything within `HAND_WK` 7 white keys. The least it must travel is the
      gap between where it can be for its last notes and for the new ones; `fingering.travel_time(gap)` must fit in
      `MOVE_SHARE` 0.75 of the time since it last played, else `TOO_FAST` 60·(r + r²), r = the share over.
      This replaced the strain beyond `5 + 55·dt` semitones, which let the LH take the bottom of the RH's chords and
      leap 2½ octaves in 0.12 s.
    - Distance is measured to the farthest new note, so a chord reaching back into the other hand's range counts in full.
    - `SPEED_COST` 0.25 per 40 semitones/s of travel. Relative speed: of two hands, the one that needn't hurry takes the note.
    - A small shift cost.
  - **Chords at speed**: `CHORD_COST·size·(n−1)^1.5·min(3, 0.4/dt)`, `CHORD_COST` 0.5 (was 1.5, which split fast
    repeated chords between the hands). `size` is 0 for shapes of ≤ 5 semitones, 0.5 for ≤ 9 and 1 above.
    Keys the hand's last group was on (`_Hand.last_ps`) count only `REPEAT_SHAPE` 0.3 (v26.1.15): accompaniment
    repeating its shape is little work. Before, Ballade No. 1's LH A#3-C#4 + F#4 at 7:59.7 went 2 + 1, the F#4 to
    the RH thumb in the middle of its chromatic scale. Chords struck late to keep to the top speed: Ballade
    95 → 89, Dante Sonata 50 → 32; the files with hand tracks split as before.
  - **Repeats**: a chord struck again within 0.5 s and split differently from the time before costs 4.
  - **Crowding**: a two-note group split one per hand with fewer than 5 semitones between them costs 1.5 per semitone short. A split third is really one hand's double note.
  - **Trills stay in one hand** (v26.1.18.SNAPSHOT-02): `figures.find_trills` finds them in all the notes before
    the split (each pair of neighbouring keys on its own, so the other hand's notes in between don't break one).
    Every beam path remembers the hand each trill in progress went to (`th`, part of the merge key), and splits
    giving any of its notes to the other hand are dropped - the costs decide which hand, then the other may not
    pitch in. Trills shared between the hands before: Ballade 2 of 5 (306.2 s: one A#3 of ten to the LH), Dante
    1 of 7, Winter Wind 1 of 7; now 0. Late chords unchanged (Ballade, Winter Wind) or moved between hands
    (Dante 32 -> 32); split time unchanged.
    Chord tones aren't trill notes (v26.1.18.SNAPSHOT-03): a note struck with two others within `TRILL_NEAR` 7
    semitones belongs to a chord (one: a double note - trills in thirds stay trills). Chords alternating quickly
    share neighbouring keys (Scarbo 0:35: D#6/E6, G6/G#6) and were pinned to one hand as "trills". Where a
    longer trill takes notes, what's left of a shorter one must still alternate (it left "E6/E6" runs).
  - **Tracks a hand can't follow, alternating**: `_track_weights` also softens the track prior where a track's
    groups come less than `WIDE_T` 0.15 s apart spanning more than `SPAN_MAX` together, `WIDE_STREAK` 4 times
    in a row - both hands in turn, though the file gives them to one (Scarbo 35.4-40.9 s, all in the right
    track: G#5-D#6-G6 / D6-E6-G#6-D7-E7 every 70 ms). The split now gives 127 of its 336 notes to the left hand
    (each hand a small rotation tremolo: LH G#5 / D6-E6, RH D#6-G6 / G#6-D7-E7 - cheaper than a 5-note chord
    in one hand every 140 ms). A single wide leap is left to the speed check. Other two-track files unchanged.
  - **Order** (RH above the LH's centre) and a weak **range** preference.
  - **Voices**: applies to multi-track files without hand names. Moving a track to the other hand within 1.5 s of its last note costs `TRACK_SWITCH` 12. Beam entries carry each track's last hand, and that is part of the merge key.
  - **Track hands** (2026-10-02): every note goes through the split now, not only notes whose track doesn't say.
    A hand the track gives (by name, or two tracks in different registers) is a preference (`prefer`): leaving it
    costs `TRACK_PRIOR` 200 per note - in effect fixed - except within `TRACK_FREE_T` 0.5 s of a move that hand
    would need to make more than `TOO_FAST_TRACK` 50% over the top speed (`_too_fast`, `_track_weights`); there it
    costs only `TRACK_PRIOR_SOFT` 1, so the free hand takes the notes. Each group also tries the tracks' split
    exactly (k = -1), so crossings written into the tracks survive. Only hands from fingering markers are fixed.
    - Why: the ossia cadenza of Rachmaninoff 3 puts both hands' notes of the alternating passage at 57.5-62.6 s in
      the LH track (chord low, octave two octaves up, every 0.08 s). Moves > 25% over the top speed: 47 -> 8 (the
      rest are 30-50% over and were there before); notes struck > 40 ms late in the passage 98 -> 5, in the piece
      146 -> 53. Nothing else in it changes. Op. 25 No. 10 changes one note (44.67 s, where both hands leap at once);
      Winter Wind, Dante, Ocean, Concerto No. 1: unchanged.
    - A lower prior (6, 15, 40 per note) also moved notes where long held basses (pedal notes baked into the MIDI)
      trip the span/load costs - not the free hand's business; a 25% threshold opened windows around mild excesses
      where the soft split made things worse (109.5 s: 0.2 s late).
- Merged-Hanon accuracy: 99.8% (the main error is Exercise 40).
- Op. 10 No. 4: excursions toward the other hand dropped from 13 to 4. The remaining 4 follow the score (broken-octave drops).
- Diagnostics:
  - `v5/excursion.py file 8`;
  - `v5/jumps.py <dir> [semitones]` (fast leaps);
  - `v5/dump.py file t0 t1` (groups with track/hand).
- Op. 25 No. 6 has three layers around 54–56 s and 88–96 s. The tracks are voices: upper thirds, middle dyads and bass. The middle layer goes to whichever hand is less impossible; as written, the passage isn't fully playable by two hands.

## Figure recognition (figures.py)
- `detect(groups, hand, context, vpitch)` returns {id(note): (finger | frozenset of acceptable fingers, weight)}.
- The planner pays `W["figure"]·weight` for leaving a suggestion, so physical limits and context still win when necessary.
- Figures:
  - **Scales** (single-note stepwise runs whose longest one-way stretch is ≥ 6 notes, so 5-finger patterns are left alone;
    a harmonic minor's augmented second counts as a step between steps going the same way, `_is_step` - not a run
    of minor thirds):
    - The key comes from `find_key`: keys whose scale contains the run, scored by Krumhansl-Kessler correlation with the notes ±2 s around, plus a tonic bonus at the start/end. Melodic minor is an option.
    - Standard thumb notes per key and hand (`THUMBS`, `MEL_UP/DOWN`), fingered with `scale_fingering`: count scale steps to the thumb; the RH opening counts 2-3-4.
    - A run that stops at its top (RH) or bottom (LH) and leaps ends on the next finger, not the thumb.
    - A run that carries on a step from a chord just before it in the same hand isn't an opening (no 2-3-4 / LH
      5 start): the thumb on an octave's top note leads straight into it.
    - Weight `W_SCALE` 0.75 for short runs (the PIG pianists finger them freely), `W_SCALE_LONG` 3.0 for a run of
      `SCALE_LONG` 9+ notes one way: a real scale. The learned weights price 4 over the thumb at 9.6 (3 over: 6.4),
      so at 0.75 a fast two-octave scale drifted into 3-2-1 crossings (Concerto No. 1's closing E major, LH).
    - `THUMBS` corrected (2026-10-02): B major and B minor LH 4-3-2-1 with the thumb on E and B (was B and F#, a
      black key); G# melodic minor descending LH thumbs B and E (was F#).
  - **Chromatic**: ≥ 4 semitone steps in one direction. RH 1/3 with 2 on C,F; LH 2 on E,B; RH top C gets 5.
  - **Arpeggios**: close-position runs (thirds/fourths, plus the step 7th→root) over more than 13 semitones, whose pitch classes form a triad or seventh.
    - Root-position triads use Hanon's ARP table (24 keys).
    - Sevenths starting on the root: 1-2-3-4 (LH 1-4-3-2). Dim7/aug take the starting note as root.
    - Otherwise the best cyclic map (`arpeggio_map`: thumb on a white key, widest gap across the crossing).
    - RH top / LH bottom gets 5.
    - Weight `W_ARP` 5.0 (was 2.5: the planner took 3 over the thumb instead of the book's 4, or turned the pattern
      round on the way down).
    - Not detected: open-position arpeggios (fifths, sixths, an octave+ per hand position - Op. 10 No. 1, Op. 25
      No. 12); they're left to the planner.
  - **Repeated notes**: 3-2-1 (4-3-2-1 for groups of 4).
  - **Trills** (`TRILL_MIN_NOTES` 6+ strikes alternating between neighbouring keys, 1-2 semitones, each within
    `TRILL_GAP_T` 0.2 s and after more than `TRILL_CHORD_T` 0.035 s - not seconds struck together; the same
    definition `find_trills` gives the hand split): any strong finger (sets {1,2,3} / {2,3,4}), never 4-5.
  - **Octaves**: in octave passages, 1-5 with 4 on black keys (LH mirrored). A lone octave allows 4 or 5. Broken octaves are handled too.
  - **Chromatic thirds** (monotonic semitone steps): Hanon 50's 12-step table by lower-note pitch class.
  - **Scales in thirds** (monotonic stepwise): Hanon 52's four-third + three-third groups per key (`THIRDS_4GROUP`); weight 5.1, because the crossings they need look awkward note by note.
  - **Trills in thirds**: RH lower 1-3, upper 2-4; LH lower 4-2, upper 3-1.
  - **Thirds inside a hand position**: by rank 1-3, 2-4, 3-5 (LH 5-3, 4-2, 3-1).
  - **Trills in sixths/fourths**: (1,4)/(2,5).
  - **Other sixths**: 1-5 (4 on black).

- **Textbook benchmark** (2026-10-02; tests/test_figures.py, and a fuller script in the session scratchpad): scales
  in all 24 keys, both hands, 2-4 octaves, up and down, from the 2nd degree, with timing jitter, against fingerings
  written out independently (ABRSM / Hanon); root-position arpeggios against the book's table.
  - Scales: suggestions 88.4% -> 100%, planned 86.5% -> 99.4% (the rest: a run's opening 2-3-4, its turns and ends,
    where books differ).
  - Fast (24 notes/s) uneven, after a chord or over a held bass: suggestions 59.7% -> 93.5%, planned 89.3% -> 99.6%.
  - Arpeggios: planned 85.7% -> 93.6% (the rest: LH 3 or 4 over the thumb; the RH ending on its starting finger).
  - Melodic minors and dominant / diminished sevenths: covered by suggestions, no same finger on neighbours.
  - Real pieces: Winter Wind and the demo unchanged; Dante 24 notes, Ocean 36, Concerto No. 1 208 (its scales).

## Fingering planner (fingering.py)
- Right-hand frame (LH mirrored about D4). A beam search (32 candidates) over chords, keeping full history.
- `group_notes`: onsets within `CHORD_TOL` 30 ms form a chord - except a note a step (1-2 semitones) from a lone
  note struck `RUN_SPLIT_T` 8+ ms before it, which is the next note of a fast run (24 notes/s played unevenly put
  neighbours closer than 30 ms, and the "chord" broke the scale). The animator's groups come from here too.
- Not re-measured on PIG / Hanon for the 2026-10-02 figure changes (the data isn't in the cloud sessions): run
  `pig_eval.py` locally. The textbook benchmark above covers Hanon 39 and 41's figures.
- Costs (`W`):
  - Stretch/cramp.
  - `chord_stretch_adj` 1.2: neighbouring long fingers held more than 1.2 keys apart (thirds want 1-3/2-4/3-5).
  - Crossings (`cross_max` 4 keys) and awkward crossings.
  - Same finger on a new key.
  - `same_shape` 1.5: the same fingers on a small shape (under 7 semitones) moving by step, e.g. 4-2, 4-2. Parallel shapes otherwise cost only travel + 0.3 per changed finger.
  - Weak fingers: `finger_4` 0.12, `finger_5` 0.05. Kept light because stronger biases broke natural 5-finger positions; 4-5 trills are handled by figures.
  - Thumb/pinky on black keys, octave 4 on a white key.
  - Leaps beyond `MAX_SPAN` cost a flat `leap` + `leap_dist`.
- `MAX_SPAN` (white keys): 1-2 5.5, 1-3 6.5, 1-4 7.2, 1-5 8.3, 2-3 2.7, 2-4 4.6, 2-5 6.0, 3-4 2.4, 3-5 4.3, 4-5 2.6. Widened so that e.g. A#-C#-G#-A# with 1-2-4-5 fits.
- Physical limits:
  - Chord + held keys must fit; a held key's shape cost is counted separately from the chord's own.
  - `steal`, same finger too fast, and the anchor shift limit through crossings.
- **Hanon book agreement** (file fingering ignored):
  - RH 21.5%, LH 22.8% disagreement (previous version ~30%).
  - 39 scales 1–2%, 40 chromatic 1–3%, 41 arpeggios <1%, 51/53/57 octaves 0%, 52 thirds scales 1%, 56 8%.
  - What remains is mostly deliberate weak-finger training (27, 32, 36, 45–47 trills with 4-5), which is avoided by design.
- **Synthetic check** (`v5/synth.py`): D and Bb major RH, F major LH, E harmonic minor, chromatic RH/LH, E minor / C first-inversion / Ab arpeggios, chromatic thirds, D major thirds, E major octaves, trills, repeated notes, Alberti bass. All come out with textbook fingering.
- **Corpus check** (`v5/corpus_check.py`): all 9 user MIDIs run in 0.1–3 s each. The remaining "impossible" counts are mostly metric artefacts (octave passages, double-third crossings, leaps).

### Fine-tuning the weights (2026-10-02)
- Studio, behaviour page, bottom left: "Fine Tune Fingering Behavior (ADVANCED)" opens a page with every weight
  of the model as a slider (`fingering.FINE_TUNE`: 63 - all of `W`, the figure weights `figures.W_*` as
  `fig:NAME`, and the per-finger `FINGER_STRENGTH` / `BLACK_EASE` as `strength:f` / `black_ease:f`), each
  with its description, its default and its own Reset; "Reset all" at the top of the side panel. `IMPOSSIBLE`
  is left out: it is a threshold the code tests against, not a preference.
- Per pianist: `Pianist.weights` holds only the changed values (saved as `"weights"`, unknown ids dropped,
  negatives clamped to 0). `apply_pianist` applies them last, over the fingering model and the behaviour
  settings, and includes them in its cache key; before that it records each weight's value as the pianist's
  default (`TUNE_DEFAULTS`, `tuned_defaults(p)`), so a reset returns exactly to what the other settings give.
  `apply_pianist` now also restores the figure weights and finger tables to their base values each time.
- Slider ranges (`tune_range`): 0 to about three times the larger of the two models' defaults (at least 1),
  200 steps. `test_finetune` checks every weight is listed - a new weight must be added to `FINE_TUNE`.
- With no fine-tuning the fingering is unchanged (Op. 25 No. 6, HR10, Dante, Winter Wind: 0 of 13,218 notes).

## Fingering editor (miditool/, v26.1.22.SNAPSHOT-01)
The editor is MIDI Tool, a piano-roll MIDI editor built in a separate project from Hand-thesia's fingering
editor (which it replaces: the old `editor.py` is gone), brought in as the `miditool` package and run as one of
`main.App`'s modes (`miditool.app.EditorMode`, from `App.edit`, the menu, Recent and `--edit`).
- What it edits: a `Document` - the file's tracks with every note pulled out (`Note`: ticks, channel, velocity,
  `hand` / `finger` / `gliss`, where its note-on / note-off sat in its track) and every other event kept as it
  was. Export writes the events back in their places and each note's fingering marker right before its note-on
  ("R3", "Lg"...: the same markers `midi_loader` reads), then reads the file back and refuses to keep it if anything
  differs. Undo works by transaction (`begin` / `commit`). A loaded song without a MIDI file of its own (a PIG
  file, notes made in memory) becomes a new document at 120 BPM (`Document.from_song`: a hand per track, the
  pedals with the right hand). Projects (`.miditool`): the exported MIDI plus the editor's state - opened from the
  editor's Open, the main menu's MIDI Editor, a drop on the window or Recent ("MIDI Editor · project").
- Layout, top to bottom: top bar (Open MIDI… - new, on top, append -, Save Project…, Export MIDI, undo / redo,
  select left / right of the cursor, Draw, Snap, Fingering…, Impose…, Sync…, Menu; the volume -
  `common.VolumeSlider`, Hand-thesia's synth -, play and the time); status line (messages, the hovered note,
  channel chips); with a synced recording its bar; ruler; with a synced recording its waveform strip (below);
  roll (a key gutter on the left, scroll bars) with the velocity / pedal / tempo lanes under it (a dragged
  divider); then the felt, keyboard and hands (`HandsPanel`).
- Fingering: a note's own fingering is a solid tag; the planner's suggestion for the rest a hollow one
  (`Editor.sugg`, from `fingerjob.suggest`: midi_loader's hand rules - markers, track names or registers, else
  `hand_split` - then each hand's glissandos, slips and `plan_fingering`, honouring every finger given). Right-click
  one note: hand, then finger; several: one hand, the planner re-fingers them with everything around fixed
  (`fingerjob.resolve`, here and now, then `profiles.restore_host`). Sequential mode as before. "Apply suggested
  fingering" makes suggestions real; nothing else changes a note's fingering.
- Fingering profiles (the Fingering… window): choices for chromatic scales, octaves (4 on black keys / 5 / 4
  always), scales in thirds (legato / 1-3 2-4 3-5), chromatic thirds (Hanon 50 / 1-3 2-4), sixths, repeated notes,
  trills, the hand's habits, and how firmly each figure keeps its fingering. A profile goes on top of the active
  pianist (`planner_pianist`: its behaviour choices, its firmness as fine-tuned figure weights); "Default" is the
  pianist as it is (`follow_pianist` keeps it up to date). Stored in `pianists/fingering profiles/`; the active one
  is the app setting "fingering_profile". The new figure choices are pianist behaviours too (`pianist.BEHAVIORS`
  thirds, chrom_thirds, sixths, octaves "4all", trill "24"; `figures.PREFS`), defaults unchanged - the
  planner's results with the defaults are the same as before.
- Long work runs in worker processes (`jobs.py`: a `ProcessPoolExecutor`, "spawn", two workers; one job per
  kind, the newest inputs taken when one finishes, a stale result dropped by its token): the suggestions and
  impose's comparison. One pool for the app (`shared_jobs`, `App.editor_jobs`), started on the first visit and
  stopped by `App.close`; leaving the editor drops its jobs. Inputs are plain data - the active pianist goes as
  `profiles.pianist_data` - so a worker never reads the user's files. Tests run jobs inline (`jobs.INLINE`).
- The hands (`hands_panel.py`): built from the document's piano parts (not drums) with each note's own hand /
  finger, else the suggestion's, in seconds (`doc.note_seconds`), the pedals from its controllers - a `MidiSong`
  and `HandAnimator(..., fingering=..., repair=False)` per hand, paired; in a worker process (`handsjob.build`, a
  job like the suggestions; a long piece takes seconds - see "Editor lag" below for why not a thread), sent back
  as a stream of small pickles taken in a little each frame (`handsjob.Loader`, `HandsPanel.background` - see
  "The new hands' frame" below); `REBUILD_DEBOUNCE` after the last change of notes, timing, events, suggestions or
  the active pianist; the last ones stay on screen meanwhile, and go a little at a time (`hands.retire_hands`)
  when the new ones come. The suggestions are worked out whenever the panel shows, the
  fingering tags shown or not (`EditorMode.wants_fingering`). They play at the cursor, or the playhead while it
  plays; `live_poses` (quick while the cursor is dragged on the ruler, or after a jump until `exact_ready` -
  paused, `patient`: however long that takes), playback waits for the exact pose after a jump (`hands_waiting`: the
  player's `update` gets dt 0), `prepare_hands` in the frame's spare time (`EditorMode.idle`). The keys lit are the
  hands' performance.
- Hiding the hands: a small translucent tab with a chevron - hanging from the felt over the keys (down: hide)
  or, hidden, in a 20 px strip at the bottom (up: show); H too. The roll and lanes take the room. Kept in the
  app setting "editor_hands".
- Sound: `playback.Player` (the document's timeline in seconds, programs and controllers chased when starting
  midway) through `HostOut`: Hand-thesia's synth (system or soundfont), the file's odd channels on the left
  hand's channel and the rest on the right's, the pedals sent as switches, nothing else; without a synth it
  plays silently (the playhead and hands still move).
- Esc lets go of a drag, the selection or Draw, then goes back to the menu; leaving (Esc, Menu, closing the
  window, dropping another file) asks about unsaved changes (Save Project… / Export MIDI / Discard / Cancel).

## Editor lag (tools/editor_check.py, v26.1.22.SNAPSHOT-02)
Reported: Chopin's Fantaisie-Impromptu op. 66 (piano-midi.de, Bernd Krueger's sequence: 3,046 notes, **2,142 tempo
changes** - one every beat or so) lagged badly in the editor, all the time.
- The cause: the tempo lane. Each point of the tempo line and each keyframe dot asked `_tempo_range` for the lane's
  BPM range, which went through every keyframe (`tempo.keyframes`) to find it: about 780 calls a frame at the
  opening view, each over 2,142 keyframes - 64 ms a frame (1600x900, this container), and with the whole piece in
  view every keyframe and three line points each: ~2 s a frame. Now the range is worked out once per tempo change
  (`Document._cached("tempo_range", timing_rev)`), the lane maps ticks and BPM to pixels directly, `governing`
  bisects the keyframes' cached ticks (`tempo.Keys`) instead of making a list of them each call, and keyframe dots
  closer than 3 px are drawn once (the line shows the rest; the dot under the mouse or dragged always). The file's
  frames: 13.6 ms (opening view), 14 ms (whole piece), like any other file's.
- To find the like of it - a frame doing work for the whole document rather than for what's on the screen - over
  a dataset: `tools/editor_check.py`. It opens each file in the editor offscreen (`main.App.edit`, the hands shown,
  the planner's suggestions and the hands built inline with their time counted apart - in the app they're worker
  processes' - and their results pickled and unpickled, the unpickling counted) and works it like a user through
  `SITUATIONS`, timing every frame as `App.run` does (input, update, render, then `idle` - what it runs over its
  budget counts) and each function's own time in it (perf_check's `Timer` over the editor's classes, and every
  document cache made again: "cache: name"). The report sets each situation's typical frame against the files'
  notes, events and tempo changes (rank correlation, the biggest quarter over the smallest) and flags what grows
  with the document. `--quick` skips the planner (hands by register): the frames are the same work.
- MAESTRO (no file has more than one tempo, but up to 25,000 notes and 73,000 pedal events) showed more of the same
  kind, all made worse by size:
  - dragging a note, a velocity line, drawing a note: every move changes notes, and the note index (`NoteIndex`:
    the notes sorted, as arrays) was made anew for the next frame - O(n log n) in Python, 15-40 ms for a long
    performance; so was the end of the piece (`end_tick`, a loop over every event) and the channel counts. Now
    the index is patched (`NoteIndex.patched`: the changed notes' ids kept by `_touched_notes`; up to
    `INDEX_INSERT_MAX` = 32 each into its place, ~1 ms for 25,000 notes; more, the kept and the changed sorted
    together by numpy, ~7 ms; more than an eighth of the notes - moving them all - made anew), and made anew
    it's sorted by `np.lexsort` (12 ms for 25,000 notes, not a key sort of the notes); the events' part of the
    end is kept per `events_rev`, the channel counts come from the index (`np.bincount`);
  - dragging the tempo: every move changed a tempo event, and the tempo events, the time signatures (meter map)
    and the ramp markers were each looked for among all the events - three passes over 70,000 events a frame. Now
    the document keeps its timing events' ids (`timing_events`, `_timing_moved` on every edit, undo and redo);
  - any event edit made the pedals' series (sorted, as arrays) anew; now only a pedal's own change does
    (`pedals_rev`; the lane's curves too);
  - after every edit (once the mouse is let go) the fingering job's inputs sorted every event to find each track's
    program (`_track_info`: now one pass, kept per `events_rev`), and the hands' inputs went through every event
    for the pedals, a tempo lookup each (now `pedal_series` and `TempoMap.to_seconds` on its arrays);
  - the hands were built again in a thread after every edit: 3-10 s of Python for a long performance, sharing the
    interpreter lock with the frames - every frame meanwhile slower, many 100-550 ms (the drawing calls that let
    go of the lock waited for it again), and the build itself took 2-3 times as long. Now it's a worker process's
    job (`miditool/handsjob.py`), sent back pickled: `HandAnimator` pickles (`__getstate__` / `__setstate__`
    re-key its `id(note)` tables - `fingering`, `start_of`, `end_of`, `lead`, `white_up`, the glissando, slip and
    cluster ones - by the unpickled notes' ids, `_remap_ids`), the song's crossings worked out there first
    (`crossing_episodes`, cached on the song: 40-80 ms in the first frame that drew them), unpickled with the
    garbage collector held off (60 ms for 20,000 notes; with it running, twice that). The old hands go with
    `retire_hands` (their attributes cleared, cycles broken, then `gc.freeze`) instead of `settle_heap`'s full
    collection (80-100 ms for a long piece) after every edit;
  - new hands (after every edit) start their exact pose over: `live_poses` drew the quick pose until it was worked
    out, or HOLD_MAX_T (1 s) had passed - then worked it out in the frame, 300-600 ms for a long performance,
    whose groundwork the frames' spare time hadn't finished in that second. Paused (the editor, mostly) the
    hands are `patient` now: the quick pose stays until the work ahead has it; playing, the player's rule holds.
- Measured (this container: 4 cores, 3 workers, `--quick`, 1920x1080; a sample of 63 MAESTRO files spread over
  their sizes, 566-25,076 notes; times include the check's own timing of every call, ~20-30%): slow frames
  (over 50 ms) 3,068 -> 761 (the situations after opening), frames over 200 ms 163 -> 10, the worst 912 -> 280 ms;
  slow frames while the hands were built again 2,172 -> 305 (run 2: before the timing events and the numpy
  index). On the 20 biggest of them (4,517-25,076 notes), the editing situations with everything above:

  | situation | typical frame before (ms) | now | slow frames before | now |
  |---|---:|---:|---:|---:|
  | drag a note | 36.5 | 10.5 | 145 | 16 |
  | velocity line | 31.4 | 10.3 | 166 | 21 |
  | pedal drawn | 34.6 | 10.4 | 139 | 23 |
  | tempo dragged | 41.0 | 11.3 | 359 | 17 |
  | a note drawn | 35.8 | 10.2 | 300 | 16 |
  | sequential fingering | 39.6 | 14.9 | 331 | 38 |
  | select all, Up, undo | 41.8 | 10.4 | 308 | 35 |

  (worst frame 912 -> 222 ms, frames over 200 ms 72 -> 1). What was left: one frame when new hands come after an
  edit (`HandsPanel.on_built`, mostly unpickling them: ~60 ms for 20,000 notes on an idle core, more on a busy
  one - taken in a little each frame since SNAPSHOT-03, below), and moving every note at once (`Editor.nudge`,
  `_drag_move`: each note's change, O(n) - for all of them).
- Run it over the whole dataset: `python tools/editor_check.py PATH/TO/MAESTRO` (the planner's suggestions as the
  app works them out; `--quick` without them - the frames are the same work, the hands by register), then read
  report.md's situations table: a situation whose typical frame grows with the notes, events or tempo changes is
  what to look into, and its slow frames' culprits say where.

### The new hands' frame (v26.1.22.SNAPSHOT-03)
After every edit the hands come back from the worker; unpickled in one go (`pickle.loads`, a single C call that
holds the interpreter) a long performance's took one frame 60-200 ms - most of the slow frames left above.
- `handsjob.pack` sends them as a stream of small pickles through one `Pickler` (its memo kept from one `dump` to
  the next - and the `Unpickler`'s from one `load` to the next - so an object met again later is the same object):
  a start (the hands' names, the packed notes' ids), the song's notes `PIECE` (400) at a time, then every attribute
  of the song and of each hand, the elements of a big collection (and of theirs, two levels down) sent ahead
  `PIECE` at a time; the song and the hands themselves go as persistent ids, filled in at the end. 9.5 MB for a
  25,000-note performance's hands (6.6 MB as one pickle).
- `Loader.step(budget)` takes in pieces - or a part of the work on one: the notes' id map, an id(note) table keyed
  again (`REKEY` = 3,000 entries at a time) - until `budget` is spent, at least one part a call, the garbage
  collector held off meanwhile. `HandsPanel.background` gives it the frame's spare time (`idle`, at least
  `LOAD_MIN_BUDGET` = 2 ms; with the panel hidden too, `EditorMode.idle`), then swaps the new hands in when they're
  all there (the performance worked out, the pose state started over: quick, then exact - patient while paused);
  the last hands stay on screen meanwhile. `finish` does it all at once (`settle`). Newer hands coming before
  they're all in, or another document, give the load up (`Loader.close`).
- A Loader, done or given up, leaves nothing in a reference cycle, so it's freed - and all it made with it - as
  soon as it's dropped: its unpickler's `persistent_load` isn't one of its methods (`_owners`), its last steps let
  go of the id map and then the unpickler (its memo holds every object it made: 160,000 for a 25,000-note
  performance, ~5 ms to let go of), and `close` drops the steps still to do (each holds the loader). The editor
  keeps what's alive out of the collector's passes after every edit (`retire_hands`' `gc.freeze`): a loader in a
  cycle with its unpickler (as first written) was frozen with it, and kept a whole copy of the hands for every edit
  until the editor was left (`settle_heap` collects at every mode switch).
- The old hands (their song, their performance) are let go of the same way: `retire_hands` empties their
  attributes and any big list, dict or set among them `RETIRE_PIECE` items at a time, then `gc.freeze`. Another
  document opened: the last one's hands go at once (`HandsPanel.update`, by `Document.serial`) - not shown playing
  the new one's notes - and a load still running for it is dropped.
- What the hands work out over the whole song the first time they're drawn is worked out in the worker:
  `crossing_episodes` (on the song) and `HandAnimator.song_tables` (each note's chord, when its finger lets go -
  `_key_fix` made them in the first pose, 15 ms - and the strikes in order). The first pose after the swap: 3-7 ms.
- The 25,076-note performance (73,384 pedal events): 124 ms of work in all, in 92 steps at a 1 ms budget (median
  1.3 ms, the longest 3.4 ms - its memo not yet let go of); the Fantaisie-Impromptu's: 14 ms in 13 steps. With
  the memo let go of, its step is the longest: the demo song tiled to 25,090 notes, 111 ms in 81 steps (median
  1.25 ms, the longest 4.7 ms; in one go, 116 ms). In the app (worker processes, the tiled demo song's 19,300
  notes): the new hands taken in over 8-12 frames, none over 35 ms - the longest part `_inputs` (10-16 ms).
- Measured as above (the 20 biggest files, `--quick`, the editing situations and opening): slow frames 185 -> 53,
  over 100 ms 45 -> 12. `HandsPanel.on_built` had led 133 of them (8.2 s); the loader (`HandsPanel.background`)
  leads none - 10 s over all the frames, in their spare time. Opening a file: typical frame 35.6 -> 8.4 ms (the
  worst file's 96.9 -> 14.0). Slow frames by situation: opening 19 -> 7, drag a note 16 -> 0, velocity line
  21 -> 0, pedal drawn 23 -> 11, tempo dragged 17 -> 1, a note drawn 16 -> 0, sequential fingering 38 -> 13,
  select all, Up, undo 35 -> 21. Sequential fingering's typical frame 14.9 -> 17.4 ms: its frames have under 2 ms
  to spare, and the loader takes its `LOAD_MIN_BUDGET` all the same.
- What was left: moving every note at once (`Editor.nudge`: 20 slow frames, the worst 243 ms), the hands' inputs
  gathered after an edit (`HandsPanel._inputs`, a row for every note: 25-50 ms for a long performance - 11), and
  the pedal lane's cache made again after a pedal is drawn (`cache: pedals`, ~30 ms for 73,000 pedal events - 12):
  SNAPSHOT-04, below.

### Many notes at once, what the planner and the hands are sent, the pedal lane (v26.1.22.SNAPSHOT-04)
What SNAPSHOT-03 left, and what a check of the 20 largest MAESTRO files (16,662-25,076 notes, 31,003-73,388
events) found besides: a drag of every note that grabs one by its edge resized them all, one by one, on every
mouse event (`Editor._drag_resize`: 17 s in 153 slow frames).
- Many notes at once: `notes_with(notes, **columns)`, `notes_moved(notes, dt, dp)` and `notes_retimed(notes,
  starts, ends)` make what `note_with` makes (a note moved in time or to another track placed anew in its track)
  directly through the slots' setters - `dataclasses.replace` took 4-6 us a note, these ~1 and 0.75. `Document.put_notes` / `move_notes` /
  `remove_notes` do the transaction's bookkeeping once, and `commit` tells the changed notes apart by their start,
  pitch and end before comparing every field (25,000 compared field by field: 20-90 ms). Used by the arrows
  (`nudge`), the move and resize drags (a resize only when its length changes), Ctrl+drag copies, paste, delete,
  channel, velocity, the fingering commands (hand, clear, apply the suggestions, glissando) and the tempo's
  retiming.
- `move_notes(moved, dt, dp)` shifts the note index by numpy (`NoteIndex.shifted`: the moved notes found by
  `np.isin`, their start, end and pitch shifted, the new notes swapped in; sorted again only when some of them
  moved) - patched note by note or made anew, 20-40 ms. A drag makes each step from where the notes were (back
  there, they're as they were) and shifts the index from where they are. A step that's only moves records
  `Edit.moved` (dt, dp): undo and redo shift the index back the same way. A resize (`put_notes(notes, ("end",))`,
  or "start") sets just those arrays (`NoteIndex.updated`) - sorted again only when the starts moved.
- The garbage collector: while thousands of notes are made it's held off, and what was made is kept out of its
  passes after (`_bulk`: `gc.freeze`, as `retire_hands` does after every edit) - its passes over them, and every
  so often over everything alive (130,000-230,000 objects), cost more than the change: moving 25,000 notes took
  120 ms with it, 45 without. Notes and undo steps make no reference cycles. The new hands' loader (`Loader.step`)
  and the suggestions made into arrays (`HandsPanel._suggested`) do the same: re-enabled with thousands of new
  objects waiting, the collector's next pass over everything alive held up a frame 30-60 ms (the editor_check's
  "ahead: HandsPanel.idle" frames while a file opened).
- Select all and Up on the 25,076-note performance: ~250 ms -> 45-55 ms; the frame after, 50+ -> 12-22 ms.
- What the planner and the hands are sent after every edit: the index holds each note's track, hand (`HAND_CODE`),
  finger and glissando too (`INDEX_FIELDS`), so `Document.planner_columns` (per `notes_rev` and `timing_rev`) gives
  the notes but drums as columns; `FingeringMixin._job_inputs` and `HandsPanel._inputs` send numpy arrays (the
  suggestions merged by numpy: `_suggested`, the suggestions made into arrays once per result), made into rows in
  the worker (`fingerjob.as_rows`, `handsjob.build_song`) - in time order (start, pitch, id), which the planner and
  the hands sort into anyway. On the 25,076-note performance: the hands' 28.7 ms to make and 29.3 ms to pickle
  (in the job pool's feeder thread, holding the interpreter: a stall `editor_check` doesn't see) -> 3.9 and 0.5;
  the planner's 14.9 + 5.2 -> 2.9 + 0.3. The planner's track info: note counts from the index; programs
  (`track_programs`) and names per `names_rev` (track names and program changes only - every event edit, a pedal
  drawn, sorted all 73,000 events again for the names).
- The pedal lane: `pedal_series` is patched with the pedal events changed since it was made (`_pedal_changes`, up
  to `PEDAL_PATCH_MAX` = 4,096: `_patched_pedals` drops their rows by id, adds them as they are now and sorts the
  series again by numpy, in the document's order of events - tick, track, place in its track) rather than made anew
  from every event; made anew, it's one plain pass (73,000 events ~30 ms, was ~45). Drawing a pedal finds the
  events it replaces by `searchsorted`. The last event's tick (`end_tick`) is kept up to date (`_event_moved`)
  rather than looked for among every event after each event edit (3 ms a frame while the tempo was dragged). A
  pedal drawn on the 25,076-note performance: the edit 5-7 -> 1.8 ms, the frame after 57-59 -> 14-16 ms (drawing
  included); undo and its frame 62 -> 16 ms.
- Opening a file: `Document.warm` (from `Editor.set_document`) makes the index, the pedals, the planner's columns
  and the tracks' names and programs while it opens - the first frame made them, 100-150 ms.
- Measured (`tools/editor_check.py --quick`, 3 workers, the 20 largest MAESTRO files; SNAPSHOT-03 against this -
  the last four situations' "now" a run before the resize, loader and suggestions changes, which only take work
  away):

  | situation | typical frame before (ms) | now | slow frames before | now |
  |---|---:|---:|---:|---:|
  | opening | 8.0 | 6.0 | 27 | 0 |
  | select all, Up, undo | 14.4 | 13.2 | 31 | 16 |
  | select all, a note dragged | 14.1 | 13.7 | 197 | 31 |
  | a note drawn | 13.8 | 13.3 | 4 | 0 |
  | sequential fingering | 21.0 | 20.7 | 43 | 0 |
  | drag a note | 13.8 | 13.9 | 12 | 0 |
  | velocity line | 13.9 | 13.6 | 10 | 0 |
  | pedal drawn | 13.6 | 13.5 | 40 | 0 |
  | tempo dragged | 15.5 | 13.5 | 15 | 0 |

  (slow frames 379 -> 47, over 100 ms 210 -> 2, over 200 ms 26 -> 0; the worst 273 -> 105 ms). What was left is
  every one of the largest files' notes changed at once: Up with all 25,000 selected 70-95 ms, a step of a resize
  of them all 80-105 ms - making 25,000 notes (immutable: a new one for each change) is most of it. SNAPSHOT-05,
  below.

### A lighter note (v26.1.22.SNAPSHOT-05)
- `miditool.document.Note` is a tuple of its fields: a `namedtuple` (`_NoteFields`, `NOTE_FIELDS` with the same
  defaults) subclassed for `length`, `has_fingering` and `marker`. Read as fast as the frozen dataclass's slots, it's
  made in one C call: 25,000 notes moved (`notes_moved`, their fields unpacked and put together again) 19 -> 12 ms,
  resized (`notes_retimed`) or changed (`notes_with`) 25-31 -> 13-14 ms, made one by one by `note_with` (now
  `_replace`) 90-140 -> 60 ms, and by `Note(...)` 53 -> 14 ms. Equality and hashing are by value as before (now
  a tuple's); it's never changed in place (no `__dict__`, `__slots__ = ()`); it pickles whole.
- What the tuple changes: `isinstance(n, tuple)` is true of a note (no check in the editor took a note for another
  tuple), `len(n)` is 14, and numpy makes a list of notes into a table - take their fields (`INDEX_FIELDS`'
  getters are `itemgetter`s by place in `NOTE_FIELDS`).
- A step that's only moves pairs its notes for undo without comparing them (every one changed: `Document._commit`),
  and `nudge` makes one pass over the selection.
- Select all and Up on the 25,076-note performance: 45-55 -> 26-31 ms (the frame after 6-13 ms) - under the slow
  frames' 50 ms with the drawing.
- Measured as SNAPSHOT-04 (the 20 largest MAESTRO files, `editor_check --quick`, 3 workers):

  | situation | slow frames SNAPSHOT-03 | SNAPSHOT-04 | now | typical frame now (ms) |
  |---|---:|---:|---:|---:|
  | opening | 27 | 0 | 0 | 5.8 |
  | select all, Up, undo | 31 | 16 | 7 | 13.2 |
  | select all, a note dragged | 197 | 31 | 6 | 13.4 |
  | a note drawn | 4 | 0 | 0 | 12.9 |
  | sequential fingering | 43 | 0 | 1 | 19.6 |
  | drag a note | 12 | 0 | 0 | 13.4 |
  | velocity line | 10 | 0 | 0 | 13.2 |
  | pedal drawn | 40 | 0 | 0 | 12.9 |
  | tempo dragged | 15 | 0 | 0 | 12.8 |

  (379 -> 47 -> 14.) Left: Up, undo or a resize step with every note of the largest files selected, 51-77 ms with
  the check's own timing (~20-30% of it) - and one frame of 148 ms (the pedal lane drawn, nothing changed in it:
  not there again in three runs of that file; a busy machine's pause).

## Syncing to a recording (miditool/aligner.py, recording.py, syncview.py, v26.1.23.SNAPSHOT-01)
The Sheet Music Animator's way of fitting a score's timing to a real recording, ported to the editor: Sync… (top
bar) chooses an audio file of the same music, works out the sync in a worker, and reviews it before anything
changes.
- The aligner (`aligner.py`, the reference's `analysis.py`; the job `sync_job`): ffmpeg (imageio-ffmpeg's)
  decodes the file to mono 22,050 Hz; the music's stretch of it is found (`_active_range`: runs of tonal or loud
  frames - applause, a hall's noise and silence before and after left out). Every pitched note (not channel 10)
  over the whole piece: their features (each semitone's partials and ring, and what just started) against the
  recording's (each semitone's loudness and how much of it is new), DTW coarse at 10 frames a second over the
  whole, fine at 50 within 1.5 s of it (open end; the final chord free to ring on, or to come after a pause:
  aligned again up to it if that fits better). Each onset is then snapped to an attack of its own pitches
  (`_refine`: per-pitch flux peaks around the estimate, a Viterbi keeping their order and spacing, scale runs
  re-timed as one curve). A recording made from the MIDI (rendered, or recorded with it) keeps the MIDI's own
  timing, and its onsets show it: few stray from a line through their neighbours (`steady_line`); there an onset
  snapped off its line goes back on it (below). The reference's rolled chords are one event; a performance's MIDI has chords played a
  few hundredths apart everywhere, so those are one too (`chord_rolls`: onsets 35 ms or less apart, the whole
  no wider than 100 ms). Confidence per onset from four kinds of evidence (attack 0.40, match 0.35, steady
  0.15, snap 0.10); overall `1 - 0.4 * mean doubt - 1.2 * share lost (< 0.4)`, times `clip((mean - 0.3) / 0.45)`.
  Also the recording's attacks (broadband onset peaks), for snapping.
- Changed from the reference:
  - Onsets made strictly increasing by lifting only one that isn't after the one before - the reference added
    10 us times the onset's index to all of them: a ramp of 0.2 s by a 35-minute performance's 22,500th onset,
    the whole fit drifting 100 ppm late (seen as a steadily growing error, not a rate in the audio).
  - `ATTACK_LAG` added to the onsets and attacks, 15 ms until the tuning on rendered pairs below (now 0): the
    10 ms frames of a centred 93 ms window see an instant attack's rise before it's heard - on synthetic
    recordings the raw onsets were 12-20 ms early (soft and hammer-like attacks alike, the same through a whole
    piece; less in dense music). On piano renders they come out at the note-on (measured below): a real attack
    rises over 20-50 ms and differs from the synth's in more than that (the synth given such a rise was still
    13-15 ms early).
  - Long recordings: the coarse DTW's whole matrix grows with the product of the lengths (3.3 GB and 70 s for 35
    minutes); past `COARSE_CELLS` (40M cells: two 10-minute pieces) frames pooled k at a time are matched first
    (`_coarse_path`), then the coarse stage searches 8 s either side of that path. The refinement's spectra are
    made a block of frames at a time, once (the reference made them for each of its three passes), only up to the
    bins the piece's pitches need (third harmonics), kept as float16, with the two broadband sums it needs kept
    apart (`bf`, `broad`); the spectrum's level (a percentile) from a subsample of frames.
  - A 35-minute MAESTRO performance (23,835 notes; a synthetic recording of it): 70 s -> 45 s, peak memory
    +2.1 GB -> +0.43 GB, median onset error 114 ms (the ramp) -> 0 ms (p95 33 ms), 98.9% confidence. A 9-minute
    piece: 6 s, about +570 MB.
- Measured on synthetic recordings (an additive synth: `tests/sync_support.py`): the same music 100% (onsets a
  few ms off; 21 ms early, all alike, since `ATTACK_LAG` is 0 - the synth's attacks are instant); other music
  22% (20% before the tuning below); noise 0%; a recording that skipped 4 s of a 20 s piece 64% (rejected), 2 s of
  32 s 88% - the skipped stretch's onsets 0.25 sure, the rest 1.0.
- Tuned on rendered pairs (2026-12-06): 12 pieces of 2-24 minutes (6 MAESTRO performances, a Moonlight Sonata from
  Kunst der Fuge, 5 self-made), each a TARGET MIDI rendered through Pianoteq (five pianos) and VI Labs Modern D, some
  through heavy compression too (51 renders), and a RAW MIDI of the same piece in its own timing. Each MIDI synced
  to every render of it as Sync… does, and scored onset by onset against where the render plays it:
  - TARGET: its own onsets on the render's clock. VI Labs' renders of the MAESTRO pieces start at the first note (the
    second of silence before it trimmed), and the VI Labs host moves every tempo change to the nearest beat: the
    self-made pieces' VI Labs renders seemed to drift 50-300 ms from their TARGETs until scored with the tempo map so
    moved; then they score as Pianoteq's do.
  - RAW: where the render plays the TARGET notes Impose (`miditool.impose`) pairs each onset's notes with, only where
    that pairing can be trusted (80% of the onsets: half or more of the notes paired, within 60 ms of each other in
    the TARGET, in order with mostly paired neighbours and within 0.3 s of the line through them, and not in a
    passage one file plays twice and the other once).
  - Imposed: the RAW with the TARGET imposed (Impose's Apply: the TARGET's notes in the RAW's timing), scored as the
    RAW (84% of its onsets). Hardly easier than the RAW (5.5 against 5.9% over 100 ms below): the other timing is
    what's hard, not the other notes.

  Every scored onset of the 51 renders (bias: the median signed error, + late):

  | MIDI | onsets | bias ms | median | p90 | p95 | p99 | > 50 ms | > 100 ms | > 250 ms |
  |---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
  | TARGET before | 249,396 | +14.2 | 15.7 | 50 | 75 | 216 | 9.97% | 3.41% | 0.77% |
  | TARGET tuned | | -0.2 | 10.1 | 30 | 44 | 86 | 3.79% | 0.71% | 0.12% |
  | TARGET now (made from the MIDI, below) | | -0.2 | 9.5 | 25 | 35 | 51 | 1.10% | 0.04% | 0.02% |
  | RAW before | 120,329 | +11.1 | 14.9 | 73 | 144 | 448 | 13.98% | 7.33% | 2.57% |
  | RAW now | | -3.5 | 11.3 | 55 | 123 | 441 | 10.83% | 5.89% | 2.29% |
  | imposed before | 126,145 | +11.7 | 15.6 | 102 | 310 | 211,986 | 16.65% | 10.12% | 5.65% |
  | imposed now | | -3.4 | 11.4 | 53 | 113 | 527 | 10.60% | 5.54% | 2.28% |

  TARGET > 100 ms by render (Pianoteq, compressed, VI Labs, compressed) 3.41, 3.02, 3.41, 3.63% -> 0.78, 0.65,
  0.74, 0.61% tuned -> 0.01, 0.01, 0.09, 0.06% now; RAW 6.82, 7.28, 7.06, 8.51% -> 5.95, 6.62, 5.22, 6.23%. The worst
  imposed onset 280 s -> 12.5 s. Overall confidence as it was (TARGET lowest 86.0 -> 86.7%, median 92.7 -> 92.9%; RAW
  lowest 76.6 -> 77.1%, median 90.6 -> 90.9%: none rejected). Onsets under 50% sure are 5% of them and hold 18-19% of the errors over 100 ms. The
  changes, each measured on a screening set (one Pianoteq and one VI Labs render a piece, neither compressed;
  > 100 ms):
  - `ATTACK_LAG` 15 -> 0 ms (above): TARGET median 15.0 -> 10.7 ms, bias +13.5 -> -1.5 ms, the tails as they were.
    Debussy alone comes out early without it (bias -6 ms, median 10.7 -> 12.2 ms).
  - Snapping's distance cost (`SNAP_DIST_FREE` 30 ms, `SNAP_DIST_COST` 1.0 of strength per 0.1 s beyond; the
    Viterbi went by strength and spacing alone): 87% of the TARGETs' errors over 100 ms were notes snapped 80 ms or
    more from the DTW's estimate to another attack - a repeated chord's previous one, a neighbour's, a low note's slow
    rise. TARGET 3.29 -> 0.93%, RAW 6.71 -> 5.56%. Not the final chord's: it may come after a pause, and charged
    in one refinement but not the one that reaches for it, the two disagreed and `align` aligned again for nothing
    (a 24-minute piece 20 -> 26 s).
  - A second pass (`SNAP_CONSENSUS` 2, `SNAP_CONSENSUS_COST` 2.0) with that cost centred on the median move of the 2
    events either side: a note or two snapped away from where their neighbours went come back, three or more that
    moved together (the DTW off for a moment) keep their move. TARGET 0.93 -> 0.78%, RAW 5.56 -> 5.49%; on all 51
    renders TARGET 0.88 -> 0.71% (better in every piece), RAW 5.96 -> 5.89%, imposed 5.60 -> 5.54%. Wider, the
    TARGETs gain and the RAWs lose (3, 4, 6 either side: TARGET 0.72, 0.69, 0.68%, RAW 5.57, 5.60, 5.61%; 6 on all 51:
    0.64%, 6.03%, 5.67%): a run of a few onsets the DTW had off was held where the DTW put it.
  - The final chord's re-alignment (`ANCHOR_LATE`): its corridor could leave a row whose window ended before the
    next one's began - no path through, the NaNs papered over by `_fill`: every onset of the imposed Un Sospiro on VI
    Labs went a median 169 s late (up to 280 s) at 91-92% confidence. Each row's window now reaches the next one's
    first column, and a path that still breaks off isn't taken (`test_a_long_final_chord_after_a_pause_is_found`).
  - A recording made from the MIDI (`steady_line`, `STEADY_*`, 2026-12-07): rendered from it or recorded with it, it
    keeps the MIDI's own timing - every onset on a line through its neighbours (6 s either side; least squares, then
    again without the points over 30 ms off). Of the TARGETs' onsets 1.5-14% (median 3.6%) stray more than 50 ms
    from their lines, of the RAWs' and imposed ones' 62-85%: under 25% the recording counts as made from the MIDI,
    and there an onset that strays goes back on its line if the attack search moved it more than 30 ms (81% of the
    TARGETs' errors over 100 ms were such snaps; moving the DTW's own strays too fixed little and made more onsets
    worse). All 51 TARGET syncs were taken for made from their MIDI, no RAW or imposed one: TARGET > 100 ms 0.71 ->
    0.04%, > 50 ms 3.79 -> 1.10%, median 10.1 -> 9.5 ms (7,257 onsets moved: 7,151 better by 20 ms or more, 59 worse),
    the RAWs and imposed ones unchanged; a 24-minute piece 20 -> 21 s (its confidence judged again). The check is what
    makes it safe: put on their lines whatever the recording, the RAWs' onsets would go from 5.9% over 100 ms to 25%
    (lines 2 s either side) or 41% (4 s) - a performance's own timing isn't a line (a quarter of the RAWs' true
    onsets lie 50 ms or more off the line through the second either side), nor are the tests' synthetic
    performances (81-89% of their onsets stray) or made-up ones with their own tempo and timing (49-77%). Snapping
    settings chosen by case instead gain nothing: the RAWs' best on the screening set (the distance cost at 0.5:
    5.55%, 1.0: 5.56%; the consensus 2 wide: 5.49%) are the ones in use.
  - Tried and left: the distance cost at 0.5, 2 or 4 (the TARGETs gain, the RAWs lose: their notes lie where the DTW
    can't quite say) or free to 80-100 ms; the consensus dearer (6 at 4.0: TARGET 0.59%, RAW 6.02%; 12 at 3.0) or
    cheaper (6 at 1.0, all 51 renders: TARGET 0.87%, no better than none); `PENALTY` 0.2 or 0.45 (0.45: TARGET 0.59%,
    RAW 6.76%); `LEVEL_W` 0.5 or 1.0; `CORRIDOR` 2.5 s; `HOLD_AFTER` 0.6 s; `ANCHOR_LATE` 0.15 s; `ATTACK_LAG` 3 ms;
    `PULL` 0, 0.01, 0.02, 0.03 (0.02 best on the screening set, RAW 5.61 -> 5.43%; on all 51 renders, the consensus 6
    wide, TARGET 0.64 -> 0.60%, RAW 6.03 -> 5.93%, imposed 5.67 -> 5.72%, a point either way by piece: noise); no
    scale-run re-timing; the coarse DTW run again up to a late final chord. The screening set flatters: a setting
    is kept once all 51 renders agree.
  - What's left - the RAWs' big errors are now the DTW's (80% of those over 100 ms snapped less than 80 ms): uniform
    figures at another tempo or slowing, where any placement costs the DTW the same (the Appassionata's closing
    tremolo ~200 ms late); a slow sparse passage between dense ones the RAW plays in other proportions (Chopin's 2nd
    sonata at RAW 114-122 s: the dense bars stretched into it, 4-9 s off); a repeat one file plays and the other
    skips (the Moonlight's 3rd movement, up to 12.5 s); the Presto of Chopin's 2nd sonata, where Impose's pairing
    slips a bar (the truth is doubtful). Where the DTW is off for a moment the right snap is a long one, so the
    distance cost costs a little there: Un Sospiro's RAW 6.7 -> 7.2% and Scriabin's 5th sonata's 9.9 -> 10.2% over
    100 ms before the consensus. In the TARGETs 108 onsets over 100 ms (80 of them the Appassionata's), where the
    DTW put them itself: on VI Labs it squeezed the Appassionata's last bars, their onsets 0.8-2.1 s early on a line
    of their own (nothing strays), the last pp chord after the fermata the furthest (1.7 s before the tuning).

  | piece (renders) | TARGET median ms | TARGET > 100 ms | RAW median ms | RAW > 100 ms |
  |---|---:|---:|---:|---:|
  | Beethoven Appassionata, MAESTRO (4) | 14.7 -> 9.2 | 4.27 -> 0.32% | 14.0 -> 11.4 | 9.89 -> 8.98% |
  | Beethoven Moonlight Sonata, Kunst der Fuge (3) | 15.1 -> 9.5 | 2.50 -> 0.01% | 13.9 -> 10.5 | 8.59 -> 6.73% |
  | Chopin Ballade 1, self-made (3) | 12.4 -> 9.0 | 1.04 -> 0.00% | 10.4 -> 9.9 | 2.88 -> 2.31% |
  | Chopin Ocean, self-made (5) | 23.9 -> 9.3 | 7.74 -> 0.02% | 20.5 -> 9.6 | 11.39 -> 6.12% |
  | Chopin Prelude 24, self-made (7) | 19.5 -> 9.7 | 4.56 -> 0.15% | 20.9 -> 12.0 | 10.52 -> 5.65% |
  | Chopin Revolutionary, self-made (5) | 20.9 -> 9.4 | 5.49 -> 0.01% | 21.2 -> 11.3 | 7.58 -> 4.75% |
  | Chopin Sonata 2, MAESTRO (4) | 17.0 -> 9.3 | 3.72 -> 0.01% | 13.1 -> 10.2 | 6.84 -> 5.20% |
  | Debussy Images Book 1, MAESTRO (3) | 10.7 -> 11.5 | 2.22 -> 0.00% | 14.1 -> 15.1 | 5.03 -> 3.08% |
  | Liszt Un Sospiro, self-made (7) | 16.3 -> 8.6 | 1.88 -> 0.01% | 16.9 -> 10.2 | 6.68 -> 7.32% |
  | Scriabin Fantasy Op 28, MAESTRO (3) | 16.6 -> 9.6 | 3.57 -> 0.03% | 15.3 -> 11.7 | 8.21 -> 7.23% |
  | Scriabin Sonata 2, MAESTRO (3) | 15.2 -> 10.6 | 1.38 -> 0.00% | 13.7 -> 11.1 | 3.09 -> 2.18% |
  | Scriabin Sonata 5, MAESTRO (4) | 13.8 -> 8.9 | 3.97 -> 0.00% | 12.8 -> 11.3 | 9.90 -> 10.44% |
- Transcribed first (`miditool/transcriber.py`, `align(..., heard=)`, 2026-12-07): Sync… asks how to listen -
  Transcribe or Quick (the way chosen last is the default: app setting `sync_heard`). Quick is all of the above.
  Transcribe has a neural network hear which notes the piano plays first - the MIDI predicted from the sound - and
  syncs the MIDI to that: on the rendered pairs the RAWs' onsets over 100 ms 5.89 -> 1.85% (over 250 ms 2.29 ->
  0.56%, median 11.3 -> 3.7 ms), the TARGETs' over 50 ms 1.10 -> 0.11% - for about a minute per 10 minutes of
  recording the first time (kept: seconds after that).
  - The model: Kong et al.'s high-resolution piano transcription (IEEE/ACM TASLP 29, 2021), its note model
    (`Regress_onset_offset_frame_velocity_CRNN`) as Kong's `piano_transcription_inference` (MIT) defines it: a
    log-mel spectrogram (16 kHz, 2048-sample Hann window, 160 hop: 100 frames a second, 229 bins), four acoustic
    models (frames, onset regression, offset regression, velocity: four conv blocks of two 3x3 convolutions,
    48-128 channels, each block halving the bins; fc5 to 768; two bidirectional GRU layers of 256; 88 outputs),
    then the onsets conditioned on the velocities and the frames on the onsets and offsets (a GRU each). Its
    checkpoint (Zenodo record 4034264, CC BY 4.0, 172 MB, trained on MAESTRO) isn't bundled: the editor asks
    before downloading it (`ask_model`: its size, source and folder; "Quick sync instead"), into
    `paths.cache_dir()`'s `models` - beside the data from source or portable, `%LOCALAPPDATA%\Hand-thesia`
    compiled (not roaming with the settings; where the .exe unpacks itself too) -, streamed to a .part file, its
    MD5 checked before it's moved into place; one that won't read is deleted (downloaded again next time).
  - No PyTorch: the checkpoint is a legacy `torch.save` pickle, read by `read_checkpoint` with an unpickler that
    knows only `OrderedDict`, `torch._utils._rebuild_tensor_v2` and the torch storage types (stand-ins made from
    the bytes after the pickle; persistent ids must be storages) - anything else is refused, nothing in it runs -,
    and only the note model's tensors read (the pedal model's skipped). The network in numpy (`NoteModel`): batch
    norms folded into the weights - the package passes `BatchNorm2d` its momentum, 0.01, where eps goes, so bn0's
    and the conv blocks' eps is 0.01 (bn5's 1e-5; the first port missed it: outputs up to 0.99 off) -; each 3x3
    convolution one matmul (the input's three frequency-shifted copies side by side against all nine taps, the
    time taps' shares added a row apart); the four blocks streamed through 256 frames at a time (8 either side
    for context), scratch arrays kept from chunk to chunk; the pooling's halving folded into the next weights; the
    acoustic models' convolutions in four threads; the GRUs of all models and directions stepped side by side.
    The same outputs as PyTorch's to 7e-5. The recording goes through in 20 s pieces that overlap 2.5 s either
    side (the middle 15 s of each kept), four at a time (a GRU step costs the same for one or four).
  - Speed (8-core desktop): median 8.9x real time (8.6x over the 51 renders: 7 hours in 49 minutes) - a 10-minute
    recording in about 70 s -, at below-normal priority
    (the window keeps its frame rate). PyTorch with the same pieces and batches 6.7-8.8x, the package as it comes
    (10 s pieces, one at a time) 2.5x. A first try in numpy took 11.7 s where PyTorch took 6.8; the single matmul,
    the streaming and the threads brought it to 6.3 s.
  - The onsets heard (`onsets_from`): the onset regression's peaks over 0.3 that it rises to and falls from for two
    frames either side, placed between frames by their neighbours, as the package picks them - every one a note
    (no offsets needed). Against the package's own transcriptions of the 51 renders (soxr-resampled from the
    22,050 Hz decode, 10 s pieces): F1 99.1-99.2%, the matched onsets 0.22-0.25 ms apart (median); synced to
    either, the screening set's results are the same onset for onset.
  - Kept (`cache_path`: by the recording's path, size and modification time and the model's MD5): the outputs to
    1/255, a byte each - nearly all of them next to nothing, and below `TX_FLOOR` they count for nothing anyway -,
    a 10-minute recording's in about 1 MB (float16: 14 MB); 100 recordings or 256 MB, the least recently used
    going first. A transcription comes back as kept even the first time (`kept`), so syncing to it again gives the
    same result - and takes seconds.
  - The job (`sync_job(..., heard=True)`) reports its stages - download, transcribe, sync - to a file the editor
    made (`jobs.Progress`): the busy box shows a bar, the share done and an estimate of the time left (as long
    again as the stage took so far, for what's left). Esc (or leaving, or closing the window) deletes the file;
    the job, finding it gone before its next four pieces, stops (`transcriber.Cancelled`).
  - Synced to the transcription: the DTW (coarse and fine as above) matches which keys sound - the frame output,
    averaged over each DTW frame - and which just started - the onset output, its peak -, both less `TX_FLOOR`
    0.05 (`heard_features`), against the MIDI's piano roll, ringing on at `TX_TAIL` 0.6 after a note-off and
    dying away, and its onsets, blurred by a frame or two at 50 fps (`roll_features`); "sounds" weighs
    `TX_LEVEL_W` 0.35 against "started"'s 1.0, a frame scaled to full size from `TX_AUDIO_NORM` 0.5 on. Then each
    onset (`_refine_heard`): its candidates are the moments its own pitches' heard onsets gather (within
    `TX_TOGETHER` 50 ms), as strong as the share of its pitches heard there (each in full from `TX_SURE` 0.6
    sure); `_refine`'s Viterbi passes keep them in order (`TX_MIN_GAP` 12 ms apart unless written within
    `TX_CLOSE` 0.1 s of each other), and its distance cost and consensus as for Quick; then each onset takes the
    median of its own pitches' heard onsets within `TX_OWN` 50 ms of there. `TX_LAG` 2.5 ms: the model hears
    onsets 2-3 ms late on the rendered pairs. The recording's attacks (for dragged notes to snap to) are the
    heard onsets, those within 15 ms one. A recording made from the MIDI (`steady_line`) and the confidence go as
    for Quick.
  - On the rendered pairs (as above; the transcriptions the app's own, at the precision it keeps them), every
    scored onset of the 51 renders, Quick -> Transcribe:

    | MIDI | onsets | bias ms | median | p90 | p95 | p99 | > 50 ms | > 100 ms | > 250 ms |
    |---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
    | TARGET Quick | 249,396 | -0.2 | 9.5 | 25 | 35 | 51 | 1.10% | 0.04% | 0.02% |
    | TARGET Transcribe | | -1.9 | 3.6 | 11 | 14 | 24 | 0.11% | 0.02% | 0.00% |
    | RAW Quick | 120,329 | -3.5 | 11.3 | 55 | 123 | 441 | 10.83% | 5.89% | 2.29% |
    | RAW Transcribe | | -1.9 | 3.7 | 14 | 29 | 154 | 3.40% | 1.85% | 0.56% |
    | imposed Quick | 126,145 | -3.4 | 11.4 | 53 | 113 | 527 | 10.60% | 5.54% | 2.28% |
    | imposed Transcribe | | -1.9 | 3.8 | 15 | 33 | 178 | 3.74% | 2.00% | 0.75% |

    Better in every piece (the medians, RAW > 100 ms, TARGET > 50 ms). The TARGETs' onsets over 100 ms, 0.04 ->
    0.02% in all, are a few more in two places: 33 in the first 6 s of Scriabin's 5th sonata (0.00 -> 0.11%; on the
    two Pianoteq renders, low in the bass, most of them flagged unsure) and 3 of one passage of the Moonlight
    (0.01 -> 0.02%).

    | piece (renders) | TARGET median ms | TARGET > 50 ms | RAW median ms | RAW > 100 ms |
    |---|---:|---:|---:|---:|
    | Beethoven Appassionata, MAESTRO (4) | 9.2 -> 4.6 | 1.40 -> 0.09% | 11.4 -> 4.7 | 8.98 -> 3.33% |
    | Beethoven Moonlight Sonata, Kunst der Fuge (3) | 9.5 -> 2.7 | 1.11 -> 0.06% | 10.5 -> 2.3 | 6.73 -> 1.27% |
    | Chopin Ballade 1, self-made (3) | 9.0 -> 2.6 | 0.32 -> 0.00% | 9.9 -> 2.3 | 2.31 -> 0.61% |
    | Chopin Ocean, self-made (5) | 9.3 -> 3.6 | 2.22 -> 0.50% | 9.6 -> 3.1 | 6.12 -> 0.46% |
    | Chopin Prelude 24, self-made (7) | 9.7 -> 2.7 | 2.13 -> 0.05% | 12.0 -> 2.7 | 5.65 -> 2.17% |
    | Chopin Revolutionary, self-made (5) | 9.4 -> 2.9 | 2.47 -> 0.18% | 11.3 -> 3.0 | 4.75 -> 0.42% |
    | Chopin Sonata 2, MAESTRO (4) | 9.3 -> 3.3 | 1.15 -> 0.06% | 10.2 -> 3.1 | 5.20 -> 2.60% |
    | Debussy Images Book 1, MAESTRO (3) | 11.5 -> 4.8 | 0.31 -> 0.08% | 15.1 -> 5.8 | 3.08 -> 1.33% |
    | Liszt Un Sospiro, self-made (7) | 8.6 -> 2.5 | 0.72 -> 0.06% | 10.2 -> 2.5 | 7.32 -> 1.85% |
    | Scriabin Fantasy Op 28, MAESTRO (3) | 9.6 -> 3.6 | 1.11 -> 0.08% | 11.7 -> 3.8 | 7.23 -> 2.82% |
    | Scriabin Sonata 2, MAESTRO (3) | 10.6 -> 4.9 | 0.84 -> 0.04% | 11.1 -> 4.8 | 2.18 -> 0.97% |
    | Scriabin Sonata 5, MAESTRO (4) | 8.9 -> 4.6 | 0.86 -> 0.22% | 11.3 -> 5.1 | 10.44 -> 2.92% |

    By render (RAW > 100 ms; Pianoteq, compressed, VI Labs, compressed): 5.95, 6.62, 5.22, 6.23% -> 1.62, 2.52,
    1.74, 2.08%. The heavily compressed renders are the hardest for the model (note F1 against the TARGET 85%, 93%
    on the others). Six of the pieces are MAESTRO performances, which the model was trained on (their piano's
    recordings, not these renders); the other pieces gain more (RAW > 100 ms: the MAESTRO ones 5.96 -> 2.27%, the
    self-made 5.58 -> 1.23%, the Moonlight 6.73 -> 1.27%).
  - What's left is mostly what a time map can't say or the truth can't tell: hands played in another order than
    written, trills and repeated figures with another number of notes, and the Presto of Chopin's 2nd sonata
    (both syncs agree with each other there, not with Impose's pairing).
  - The confidence needed no new calibration: the overall per file TARGET lowest 0.867 -> 0.795, median 0.929 ->
    0.954, RAW lowest 0.771 -> 0.821, median 0.909 -> 0.936 (none of the 51 under `REJECT_BELOW` either way);
    fewer onsets flagged unsure (under 0.6: TARGET 8.5 -> 5.1%, RAW 10.6 -> 8.1%); of the RAWs' onsets off by more
    than 100 ms it flags 25% (Quick 28%), and of the onsets it flags 10% are that far off (Quick 19%: there are
    fewer).
  - Other music (each piece's TARGET synced to a render of the next piece, 12 pairs): overall 0-2.4%, half to
    three quarters of the onsets lost - the spectrum gives 20-71% there, and once more than `REJECT_BELOW`
    (Chopin's Revolutionary Étude against a render of his 2nd sonata, 71%: Quick would take it).
  - Tuning (screening set, RAW > 100 ms, from 2.13% with the first settings): "sounds" weighed less (`TX_LEVEL_W`
    0.5: 1.87%; 1.5: 2.77%), the candidates gathered and each onset taking its own pitches' heard onsets
    (`TX_TOGETHER`, `TX_OWN` 0.05, `TX_CLOSE` 0.1: p95 36.7 -> 28.5 ms), together 1.73%. Tried and left: the DTW's
    `PENALTY` 0.2 / 0.45 (2.29 / 1.90%, nothing on top of the rest), `PULL` 0.02 / 0.1, `CORRIDOR` 1.0 / 2.5 s (no
    change), `SNAP_DIST_COST` 0.5 / 2.0, `SNAP_WINDOW` 0.35 / 0.8 s, no consensus, `TX_FLOOR` 0.1, `TX_TAIL` 0 /
    1.0, `TX_AUDIO_NORM` 0.25 / 1.0, `TX_TOGETHER` 25 ms, `TX_CLOSE` 0.05 / 0.15 s, onsets missing from the
    transcription filled in between heard neighbours, and an onset heard the other way round from its neighbour
    put next to it (both a little worse).
  - Tests (`tests/test_miditool_transcriber.py`, no model, no data): a tiny network of the same shape (random
    weights) written out plainly - PyTorch's definitions, convolutions by their nine taps, GRUs step by step - and
    saved as a legacy checkpoint, against `NoteModel` read from it (also in chunks of 16 frames, and threaded);
    the checkpoint reader refusing code, other storages and damage; onsets against the package's loops; a long
    recording's pieces; the cache; the download (MD5, cancelling, offline). The sync on a transcription of the
    tests' synthetic recordings (`sync_support.heard_of`: triangle onset peaks where the notes start): every onset
    2.5 ms early (`TX_LAG`), overall 100%; other music 0% (Quick: 21% there), and so is a recording in which no
    piano is heard at all.
- Below `REJECT_BELOW` 65%: "Not similar enough", with its percentage; nothing is changed or kept. Otherwise
  "Sync complete" in the reference's words - "Audio synced with xx% confidence!", then few (over 95%), some
  (85-95%) or many (under 85%) adjustments to make - and the review opens.
- The review (`recording.SyncSession`, `syncview.SyncMixin`): the sync bar above the ruler (the recording, its
  percentage and verdict, how Apply will re-time it - Tempo map / Move notes -, ◀ ▶, Heat map, Recording, Apply,
  Close), and the waveform strip (`WAVE_H` 56 px) between the ruler and the notes; click or drag it to move the
  cursor. Each column's tick is mapped to the recording's seconds (`rec_at`: through the alignment while
  reviewed - the onsets by their first tick, interpolated in the document's seconds, shifted before the first
  and after the last; `offset + seconds` once applied). Behind the waveform the heat map: the reference's
  `heat_color` (hue (c - 0.45) / 0.5 of the way to 118 degrees) at 55% over the strip, from 0.5 s before the first
  onset to 2 s after the last; the waveform is each column's loudest 5 ms slice (`SyncAudio.peaks`,
  `np.maximum.reduceat`), one polygon per stretch inside the recording. Made again when the view, the timing or
  the state changes (`_wave_key`): about 1 ms a frame while playing (35-minute performance, hands shown: median
  frame 17.6 ms with the strip, 16.5 without).
- Apply, one undo step ("Sync to <name>"): `rewrite_tempo` - a tempo event at every onset, and one for the
  lead-in bringing the first onset to where the recording has it (tempos kept within 960 .. 3.6 BPM, a file's
  slowest; the rest of the lead-in goes into `offset`), what rounding leaves carried into the next (every onset
  within 0.001 ms); every tempo event and ramp up to the last onset replaced, those after it kept. Or
  `move_to_recording` - every note, pedal and other event (not the tempo map or time signatures, not tick 0) to
  the tick heard where the recording has it, in proportion between onsets, shifted before the first and after the
  last, as `tempo.bake(keep_timing)` moves them; its retime maps go into the step for the cursor and view. On the
  35-minute performance: the tempo map 75 ms (20,439 tempo events), moving 0.4 s; undo 21 / 98 ms.
- The record (`Document.recording` = (session, way, offset), set by `Document.set_recording` inside the step,
  `Edit.recording` (before, after)): undo takes the sync back to the review, redo applies it again; Remove (once
  applied) is a step too. After an undo or redo the editor shows the session the document's record names
  (`Editor._sync_follow`); a new Sync… over an applied one lets it go first (a step), so there is one at most.
- Playback (`Player.start(..., sync=)`): the recording is heard, the synth silent, and the song is where the
  recording is - `tick_at` the recording's time since it started, on the wall clock, as the player's synced
  recordings - through the alignment in review (to judge the sync before applying it), by the document's seconds
  once applied. While the hands' exact pose is waited for (`update(..., held=True)`) the recording stops and starts
  again from there. The Recording button switches to the synth. The sound is decoded for the mixer by ffmpeg in a
  thread (`audio_sync.decode_for_mixer` - the aligner's decoder, so the two agree; the strip says "Loading the
  recording…" meanwhile).
- Snapping (the reference's roll): a dragged note's start (or left edge) goes to an attack of the recording within
  `SNAP_PX` 8 px, else to the grid (Alt: neither); the attack is marked while dragging. The hovered note's status
  line says where the recording has it and how sure the sync is there.
- ◀ ▶: the runs of onsets under `UNSURE` 60%, the cursor and view brought to each.
- Player (once applied): the synced MIDI written to a temporary file and loaded as the player loads any
  (`App._load`), the recording's offset set, `App.play(..., speed=1.0)`. The player's `back_to` is the editor:
  Esc comes back to it as it was (its worker jobs carried on: `EditorMode._to_player`, `resume`); closing the
  window or dropping a file in the player goes to the editor first, which asks about unsaved changes.
- Projects: "recording" = `SyncSession.to_json` (the path, the onsets' ticks, seconds and confidence, the attacks,
  the way chosen, the heat map and recording-or-synth choices, applied (way, offset) or not). Reopened applied or
  in review; a missing file: "Recording not found" (the sync and heat map kept; Locate… in the bar finds it).

## MusicXML scores (musicxml.py, v26.1.23.SNAPSHOT-03)
- A score becomes the Standard MIDI File it plays as (`midi_bytes(path)`: `to_midi(read(score_bytes(path)))`), and
  the app reads that as it reads any MIDI file: the player through `midi_loader.load_song` → `load_score` (a
  temporary .mid, `load_midi`, the song named after the score, `song.path` the score's - Recent opens it again as a
  score), the MIDI Editor through `Document.from_file` → `document.file_midi` (Impose takes a score as its perfect
  source the same way). Nothing ever writes the score: a project keeps the MIDI bytes, Export writes a new .mid.
- Files (`is_musicxml`, `score_bytes`): `.mxl` - a zip whose `META-INF/container.xml` names the score (without one,
  the first .xml / .musicxml outside META-INF) -, `.musicxml`, and `.xml` when it is a zip or has
  `<score-partwise` / `<score-timewise` in its first 16 KB. Namespaces are stripped, a timewise score is turned
  partwise. A damaged archive, no score in it, more than 256 MB unpacked (`MAX_XML_BYTES`), not MusicXML, no notes:
  `ScoreError` (a ValueError: the app's "Couldn't open…" / "Could not open…" message says which).
- Reading (`read`: per part, `[Measure]`): positions are exact (`Fraction`s of a quarter) - `<backup>`, `<forward>`,
  `<chord/>` at the note before's start, durations in the part's `<divisions>` -, `<transpose>` taken off (sounding
  pitch); an octave line needs nothing (the pitch written is the one played). A measure is as long as its longest
  voice (empty: its time signature); tuplets written in whole divisions can leave that a few 480ths of a beat over
  or under, so a length within `SNAP` (1/32 of a quarter) of the time signature's - or of a whole number of 32nd
  notes - is that (`_measure_length`), and what follows stays on the beat (over the 22 scores below: 0-5 bars a
  score, 1-11 480ths off).
- What's played (`play`):
  - Tempo: `<sound tempo>`, else the metronome mark (its beat unit and dots); 120 until the first.
  - Dynamics: `<sound dynamics>` (a percentage of 90, the standard's forte - MuseScore writes velocity / 0.9), else
    the mark's MuseScore velocity (`DYNAMICS`); a note's own `dynamics` attribute wins; mf (80) before any. A
    sudden mark (`SUDDEN`: sf, sfz, fz, rf, fp, sfp…) is its note's velocity and then the level before (or the
    one it sets: sfp, fp) - its `<sound dynamics>` would set the level for good, so it's left out. Hairpins
    aren't played.
  - Pedal: `<pedal>` start / stop / change (resume and discontinue as start and stop; a change lifts it for
    `PEDAL_LIFT_S` 60 ms), `<sound damper-pedal>` (yes, no, a percentage); one mark in two parts counts once; still
    down at the end, up there. CC64 on the right hand's channel.
  - Ties joined (by part, pitch and voice - or another voice's note of the pitch ending there); a tied note's
    finger is its first note's, else a later one's. Grace notes come before their note's beat, `GRACE_S` 70 ms
    each (a chord of them together); graces with no note after them in their measure (after-graces), before its
    end. Arpeggiated chords are rolled from the bottom (`direction="down"`: the top), `ROLL_S` 30 ms a note, each
    staff's chord on its own. Measured tremolos are played out: single (1-3 strokes: eighths, 16ths, 32nds) and
    two-note (the two chords alternating over both notes' time - each at least once, however short (SNAPSHOT-04);
    the finger on the first strokes). Fermatas add no time.
  - Ornaments (`_ornaments`, v26.1.23.SNAPSHOT-04) are played out on their notes (tied: the whole chain): trills
    (`trill-mark`, `shake`), mordents (`mordent`: the note below; `inverted-mordent`: above; `long="yes"`: twice),
    turns (`turn`, `vertical-turn`: above first; `inverted-turn`, a turn struck through - `slash` -: below first;
    `delayed-turn` / `delayed-inverted-turn`: at the note's end).
    - The neighbours (`_neighbours`, at the measure's end): the next steps of the scale - the key signature's, or
      the alteration of the last note on that line of the staff before it in the measure (an accidental carries to
      the barline), or the ornament's own `<accidental-mark>` (above: the upper one; below: the lower; without a
      placement, a mordent's is below) -, or `trill-step` / `two-note-turn`; always a half or a whole step away (C
      natural under a key with D sharp trills to D: the score's own written-out trill in Mephisto does).
    - A trill starts on the main note (the author's choice; `start-note` upper / below as the score says) and
      alternates `TRILL_RATE` (12) notes a second, as many as make it end on the main note - or on a two-note turn
      (below, then the main note) -, evenly over the note. A mordent's and a turn's quick notes take `ORN_NOTE_S`
      (1/16 s) each from the beat, the main note held after them (on a short note they share it: a turn on a 16th
      at 120 BPM, four of 30 ticks); a delayed turn's four come at the note's end, after at least half of it. A
      note too short for its ornament's notes to last `MIN_ORN_NOTE_S` (30 ms) each is played plain.
    - On a chord the ornament is the top note's (the bottom one's when it's placed below; two marks, the two top
      notes': a trill in thirds), the others held - MuseScore writes a chord's ornament on its first, lowest note
      and plays it on every note, which a pianist doesn't. Two fingers on a trilled note ("1 3"): the main note's
      and the neighbour's.
    - What the score plays out already isn't played again (`_written_out`). MuseScore played no ornaments before
      version 3, so transcriptions write them out in a hidden voice (often a two-note tremolo), the visible note
      sometimes silenced at velocity 0 - or in the marked note's own voice, the mark on its first note. So: no
      ornament on a hidden note, a grace or a tremolo; none where, while the note lasts, another voice has a hidden
      note a step or so from it, quick (`FAST_S` 0.3 s or less), or four quick notes or more alternating between
      it and one other; none where the note's own voice goes on, as quickly, to the note it alternates with and
      back (a trill's lower note and then the main one after it are its written ending: the trill is played).
    - On the 22 scores below: of the 48 ornaments that reach `_ornaments` (the rest are on silent, hidden or grace
      notes), 44 are written out already - in hidden voices (the Barcarolle, the Heroic Polonaise, the
      Polonaise-Fantaisie, Mephisto) or in their own voice (Ballade No. 4's five, the marks on 32nds and triplet
      16ths) - and 4 are played: Le festin d'Ésope's three left-hand trills (15-21 notes each; an inner voice moving
      F-F#-G past the one in bar 52 doesn't stop it) and a short one in the Barcarolle (bar 20). No score has a
      turn or a mordent with a line through it; the Heroic Polonaise's 14 inverted mordents are on silenced notes.
  - Cue notes are played (MuseScore 2 and 3 write small notes as cue notes, and play them); a note at velocity 0
    (`dynamics="0"`: MuseScore's way of silencing one another voice plays instead) isn't (SNAPSHOT-04: 101 notes
    in three of the 22 scores, sounding faintly and drawn as extra notes before). A note written twice at one
    moment - a hidden voice MuseScore plays instead of a visible one - is played once, the longer; a key struck
    again ends the note before (`_tidy`).
  - The measures' order (`play_order`): repeats (a backward barline with no forward one goes back to the start,
    or to just after the last repeat or volta; `times`), voltas by pass, D.C. / D.S. (to the segno) al Fine / al
    Coda ("To Coda" jumps to the coda); after the jump repeats aren't taken and only a volta group's last
    bracket is played. At most `MAX_PLAYED` (40) times the score's measures (a broken score's loop ends).
- Hands (`_hands`): MuseScore numbers a part's voices 1-4 on its first staff and 5-8 on its second, and a note
  moved to the other staff (cross-staff) keeps its voice - so a voice's hand is its home staff's: the one most of
  its notes are on. A part's main staves are those with at least `MAIN_STAFF` (3%) of its notes: the first is the
  right hand's, the last the left's; a voice at home on one in between, on an occasional staff, or in a one-staff
  part goes by its mean pitch (middle C and up: right). The tracks are named "Right hand" / "Left hand", so
  midi_loader's track-name rule takes them, and its speed rule still gives a note a hand can't reach in time to
  the other one ("gave N note(s) to the other hand…": 2-345 a score below, the most in Mazeppa and Scriabin's
  Sonata No. 5, where the score's staves aren't the hands).
  - Jeux d'eau (two staves, a third for some passages): with the first and last of all the part's staves, the
    passing third made the real left-hand staff a middle one and nearly everything went to the right hand; with
    main staves, 2,976 / 1,375.
- Fingering: each note's first `<technical><fingering>` 1-5 that isn't a substitution, written as the marker
  `F<n>` right before its note-on - the hand from its track.
- The file: format 1, PPQ 480 - a conductor track (the title: the work's or movement's, else the file's name; the
  tempos; time signatures with a power-of-two beat type; key signatures), then "Right hand" (channel 1, program 0,
  the pedal) and "Left hand" (channel 2). At one tick: note-offs, then the pedal, then each note's marker and
  note-on.
- Measured on 22 piano scores exported by MuseScore 1.2 to 4.5 (1:23-18:14 long, 1,337-13,019 notes): every one
  converts (0.05-1.1 s; the Dante Sonata the slowest) and opens in the player and the MIDI Editor. With fingering:
  the MuseScore 4.5 Winter Wind (684 notes), Le festin d'Ésope (439), Transcendental Étude No. 10 (187). Each
  staff's first voice fills its measure but in cadenza bars and the rounding above. Grace notes: 1,310 over the 22
  (the tests caught them being dropped).
- Tests: `tests/test_musicxml.py` - small scores written in the test (no score files): positions, ties, graces,
  cue notes, doubled notes, tempo, dynamics, pedal, fingering, hands, tremolos, rolls, repeats and jumps, a pickup
  and rounded tuplets, signatures, timewise and namespaced scores, files and archives, refusals; the player's
  song, the editor's document (and its export) and the editor opening one; ornaments - trills (start, ending,
  neighbours by key, accidentals and marks, ties, fingers), mordents, turns, chords, too short, written out
  (hidden voice, silenced note, own voice) or not (a written ending, an inner voice) -, silent notes.

## Pianists (pianist.py, hand_editor.py) - added 2026-09-26
- `Pianist` fields: name, color, anatomy (19 bone ids: mc1-5, pp1-5, mp2-5, dp1-5; in model units, about 1.088 cm each) and behavior.
- Pianists are saved as JSON in `pianists/` next to the code. The active one is recorded in `pianists/settings.json`, and `pianist.active()` returns it.
- The built-in "Default" pianist can't be edited; duplicate it to change it.
- Bone limits were 70-135% of the default length; metacarpals up to 205% (`pianist.METACARPAL_MAX`, `bone_max`;
  v26.1.19.SNAPSHOT-18) - for a span of a 13th, as Rachmaninoff's: with every metacarpal at 205% and phalanx at
  135%, 12.07 white keys, 28.5 cm (200%: 11.94, short of the 12 a 13th needs; 135%: 10.28, an 11th). The
  planner's thumb-to-little reach (`MAX_SPAN[(1, 5)]`, from `hands.reach_scale`) is then 12.5 white keys (the
  default hand 8.3): C3-A4 is played 1-5 in either hand; drawn, both hands reach it with the palm wide.
  Then (the author's call, to shape such hands themselves) every bone up to 250% (`BONE_MAX` and
  `METACARPAL_MAX` 2.5): all at 250% spans 17.8 white keys (an 18th, 42 cm), planner reach 1-5 18.4.
- Wrist width (v26.1.19.SNAPSHOT-19): `anatomy["wrist"]`, a share of the default hand's, 75-200%
  (`pianist.WRIST_MIN` / `WRIST_MAX`, `clamp_wrist`; absent = 100%, so older pianist files are unchanged). Not a
  bone - it isn't in `DEFAULT_ANATOMY`, which the bone limits and sliders walk. `HandGeometry` scales the two
  wrist sides (`WRIST_SIDES`, ±2.2 units) apart by it (`wrist_scale`, `wrist_sides`); the skins' cuff, sleeve
  and forearm are sized from those sides, the studio's skeleton draws from them, and nothing about reach or the
  span depends on them. The studio's anatomy page has a "Wrist width" slider under the bone groups; Reset all
  resets it too.
- Hand span is measured in white keys, key centre to key centre: 8 = a 9th, which is the default. Size classes are Small below 7.6, Medium from 7.6 to 8.6, Large above that.
- `hands.HandGeometry(anatomy)` builds the model:
  - each knuckle moves along its metacarpal to match its length; phalanges come straight from `bones`;
  - `rest_reach` scales with the middle finger's length;
  - `reach_scale()` gives each finger pair's reach relative to the default hand, which scales `fingering.MAX_SPAN`;
  - `hand_split` scales its span limits by the hand-span ratio.
- Behaviours and what they control:

| Behaviour | Controls |
|---|---|
| retraction | idle fingers pull back/up; lowers the minimum curl reach |
| antic_hand | `HandAnimator.antic_t` (0.15–0.65 s, 0.4 at the default) / `need_t` (0.06–0.24 s) |
| antic_fingers | `pianist.finger_lead`: -1..1 (2026-09-28: extended below 0). 0..1: head start `prep_max_t` 0.4–1.4 s, travel share 0.9–0.3 (unchanged). Below 0: 0.4 → 0.05 s and 0.9 → 1.0 (just in time); never less than the trip needs at the top speed. C major scale at 8 notes/s: the thumb is tucked under 0.2–0.3 s before its note at 0, 0.055 s at −1. Shown in the studio as the head start in ms |
| tendon_link | linked tendons of 3, 4, 5: how far a follower goes down with its leader (`_tendon_pull`), default 0.6 |
| cross_height | arc when a finger crosses over the thumb |
| lift_height | `PREP` heights |
| cross_turn | `CROSS_TURN_DEG` |
| smoothness | `HandAnimator.smooth_t` (the hand's motion averaged over ± this) |
| early_release | `HandAnimator.early_lift` |
| key_area_near, key_area_far | where on a key fingertips may play; loudness sets the aim within it |
| max_speed | top travel speed of any part of the hand (m/s): hand split, fingering, schedule and animation limit |
| roll_speed | time between rolled-chord notes |
| weak_bias | `finger_4` / `finger_5` weights |
| stretch_bias | stretch vs cross/leap/shift weights; share of the anatomical reach used |
| black_avoid | thumb / little finger on black keys |
| chromatic, repeated, trill, octaves | `figures.PREFS` |

- `fingering.apply_pianist(p)` is called at the start of `plan_fingering` (the default is the active pianist). With the default pianist, results are identical to before: Hanon RH 21.5% / LH 22.8%.
- Chromatic fingerings are pitch-class maps in the RH frame (the LH is mirrored), except "1234", which greedily forms groups of up to four with thumbs on white keys.
- Performance: `HandAnimator.performance` is `[(press, release, note)]`.
  - Chords wider than the physical reach are rolled bottom-up, and their lower notes are released early: in time
    for the hand to stretch on to the top note at the top speed (`travel_time` of how far it is beyond the pair's
    reach), the top note waiting for that, never past the hand's next chord (v26.1.6; they used to be let go 20 ms
    after the top was struck, so for that moment the hand had to span the impossible).
  - Finger early lifts shorten notes.
  - Keys are let go early, or struck late, to keep to the pianist's top travel speed (see below).
  - Notes a hand drops (a 6th note) aren't played.
  - `common.Performance` feeds `Transport`, which sends note on/off events in time order along with the pedal CCs (64/66/67 from `MidiSong.controls`).
  - The keyboard shows the performed keys.
- The Studio has four pages: browser (search, size chips, sort), overview (RGB sliders, stretched/natural view, Save that stays disabled for a new pianist until Anatomy and Behavior have both been visited), anatomy (clickable bones and table, group sliders, span-over-keys view with the thumb on C4) and behavior.
- Overview finger curling (v26.1.20): pointing at a finger or the thumb highlights it (`_finger_at`, distance to its
  drawn chain within about half a finger's width; kept while the pointer stays put, so a finger curling out from under
  it keeps the wheel), and the wheel bends it, `BEND_STEP` 0.1 a notch, down = in. `PianistStudio.bends` {finger: b}
  goes to `static_skeleton(..., bends)` → `hands.bend_chain`: a finger (b -0.5..1) turns down at MCP/PIP/DIP by
  b x `FINGER_BEND_RAD` (0.6, 0.8, 0.5 rad), negative b lifting mostly at the MCP; the thumb (b -0.6..1) swings about
  the vertical through its CMC - in, toward pointing `THUMB_TUCK_SHY` short of the index knuckle (at least
  `THUMB_TUCK_MIN`; any further and the palm hides it from above) - and (v26.1.20.SNAPSHOT-02) curls at every joint:
  `THUMB_CURL_RAD` (the CMC's share of that swing, then 0.55 / 0.6 rad about the vertical at the MCP and IP joints),
  plus a little flexion down; out, by `THUMB_SWING_RAD`, its MCP and IP joints straightening `THUMB_SPREAD_RAD`. The view is fitted to the unbent hand so curling doesn't rescale it. A preview only (never saved);
  the Natural curve / Stretched out button clears it, as does opening another pianist.
- Badges: the active pianist appears in the bottom-right of the hand area (player and editor), in the menu line and in the Studio's top bar. The pedals sit bottom-left
  (v26.1.16, `common.draw_pedals`): a pedal box with soft, sostenuto and sustain pedals (CC 67, 66, 64, from
  `MidiSong.control_state`), each lit red while down (64+) and dipped a little - drawn 3x and smoothscaled (hard
  edges onto a see-through surface, so no see-through rings), cached per state and size, scaled with the window
  (0.9-1.5 at 800 px high), its bottom above the version text in the window's corner.

## pianoplayer-inspired additions (2026-09-26)
- **Economy of motion** (`fingering.W["velocity"]` = 0.05):
  - Added to `_transition`, on the non-parallel-shape path.
  - After each chord, the fingers are assumed to sit in a relaxed spread around the first note's finger. `RELAXED` holds the offsets in white keys (−2.97, −1.19, 0, 1.19, 2.38), scaled by the pianist's hand span.
  - Each finger's cost is |key − predicted| / (dt + 0.1), divided by `FINGER_STRENGTH` and, on black keys, by `BLACK_EASE`.
  - The pianist behaviour "economy" (default 0.5) scales the weight.
  - Hanon went from 21.5 / 22.8 % to 19.5 / 20.6 %. On a single real PIG piece it went from 63.1 % to 61.6 %, which is inconclusive.
- **Per-note costs**:
  - `plan_fingering(..., fixed=, costs=)`: `fixed` pins fingers by `id(note)`; `costs` returns each chord's cost increment along the chosen path.
  - `score_fingering()` runs the planner with every finger fixed, figures off and beam 4.
- **PIG format**:
  - `midi_loader.read_pig` / `save_pig` / `load_song` (dispatch by .txt).
  - Channel 0 is the RH, 1 the LH; fingers are negative for the LH; substitutions like "3_1" take the first finger.
  - The app opens .txt files. The editor exports PIG when the source is PIG, or when the chosen name ends in .txt.
  - The ruler shows seconds when the file has no bar lines.
- **pig_eval.py**:
  - Reports general / high / soft match rates against every annotator, averaged over pieces.
  - The dataset host (beam.kisarazu.ac.jp) is blocked from the sandbox. The user has to download the dataset and run the script locally.
  - Test files for the sandbox: scratchpad `pigtest/`, which holds `pig_example` from PianoFingering.jl and synthetic fixtures.
- **Editor difficulty mode**:
  - Toggled with the Difficulty button or the D key.
  - Notes are heat-coloured by the fingering's per-note cost, with the hand shown as a stripe. The scale is set so the 90th-percentile cost reads as red (1.0).
  - A band on the ruler marks hard spots, and the hover text shows the difficulty.
  - Recomputed lazily after each edit.

## Skins and loading fix (2026-09-27)
- **Loading fix**:
  - `App.run` limits each frame's clock step to `MAX_FRAME_DT` (1/15 s), and the first frame after a mode switch advances by 0.
  - Before this, a slow load became one huge first frame that started the song ahead of time and sent a burst of late note-ons.
  - `common.show_loading()` shows a "Loading…" notice for file opens in the app, the player's O key and the editor.
- **Hand structure in poses**: `HandAnimator.pose()` and `static_skeleton()` now also return `struct`:
  - `chains` — per finger, from base to tip; fingers 2–5 start at the metacarpal base, the thumb at the CMC;
  - `wrist` (radial and ulnar sides);
  - `arm_end`;
  - the struct is mirrored for the left hand.
- **skins.py** draws flesh around the skeleton, seen from above, in screen space:
  - Fingers are capsules sized by width in inches per finger (`FINGER_W_IN`), taper per segment and a depth scale.
  - The palm is the convex hull of wrist, CMC, knuckles and metacarpal bases, pushed outward and Chaikin-smoothed.
  - Cartoon and gloves draw all outlines first, then all fills, so each hand has a single silhouette.
  - Anti-aliasing uses `pygame.gfxdraw` when it is available.
  - A shadow pass is drawn on a cached SRCALPHA surface, offset by each part's height.
- **The four styles**:
  - `cartoon`: skin with a warm outline, nails, creases, and a white cuff with a button above a coloured sleeve.
    The MCP knuckles (metacarpal to first phalanx) get a short line across the finger, bowed toward the tip
    (`_knuckle`, `KNUCKLE_ARC`; not when the palm is up, nor when the phalanx is seen end-on).
    Nails (`_nail`) follow the distal phalanx's true pitch (its screen length against the height drop): flat, the nail
    sits short of the tip; as the tip curls down it is foreshortened along the finger (to no less than 0.7 r) and its
    free edge slides out to the end of the finger's outline, so the skin in front of it disappears and the squashed
    nail fills the rounded end, clipped to that circle. Curled tips often tuck back under the last knuckle, so the
    direction comes from the middle phalanx once the distal one is seen nearly end-on, and the outline's end is the
    knuckle's circle when that reaches further than the tip's.
    The forward direction is the sum of the finger's other segments, not the middle phalanx alone: strongly curved,
    that one points straight down and its screen direction is sub-pixel noise (it flipped the nail onto the knuckle).
    When it goes out of sight was measured on the author's hand (v26.1.10, a 4K video curling the fingers in and
    out over the keys, frames every 0.1 s): fingers 2-5 show the whole nail while the finger looks ~0.89 of its
    flat length (last phalanx ~45° down), a short dim cap at the very end at ~0.81 (~60°), and none from ~0.69
    (~75°, in a uniform curl). So `NAIL_SHOW_DEG` (45°, 75°): over it the nail shortens toward the end (smoothstep)
    and narrows to 0.55 of its width, and it isn't drawn beyond. The thumb, played on its side, keeps its nail in
    view to 95°-115° (`NAIL_HIDE_DEG`), as in the video.
  - `gloves`: white glove with a black outline and a light halo so it reads on the dark floor, rim shading, three stitches on the back, a puffy cuff and a thin arm.
  - `robot`: white shell plates with gaps, metal joint cylinders with a chrome highlight, dark fingertip caps, a dark thumb housing, a palm plate with a seam and screws, and a white wrist shell above a black cylinder.
  - `skeleton`: the original bone drawing, through `hands.draw_skeletons`.
- **Pianist skin data**: `Pianist.skin` = `{style, colors{style: {slot: rgb}}, finger_width 0.5–1.2 (default 0.75; was 0.7–1.35, 1.0), outline 0–2.5, details, sleeve, shadow}`.
  - The Default pianist uses the cartoon skin.
  - Pianists saved before skins existed load as skeleton, keeping their bone colour.
  - `badge_color` is the primary colour of the current skin.
- **Studio Overview → Appearance**:
  - 2×2 chips to choose the skin;
  - colour-slot chips with RGB sliders;
  - finger thickness and outline sliders;
  - Details / Cuff-sleeve / Shadow toggles.
  - The browser preview, the overview and the span view draw with the skin. The anatomy page stays skeleton so bones remain clickable.

- **Palm width** (2026-09-27): the palm hull includes each knuckle widened by ±(its finger's proximal radius) across its metacarpal. For the index and little fingers it uses ×1.12, and those two edges also carry down the metacarpal toward the wrist. The final inflate is 0.08 in.
- **Finger curvature** behaviour `finger_curve` (Motion; default 40%):
  - Re-based on the author's hand (v26.1.10, video of scales from above, measured against the keys: ~128 px per
    inch at the key surface, the black keys' fronts 2.05 in from the white front edge). Playing, the fingers are
    long and gently arched - first phalanx ~25° down, middle ~45°, last ~55° (the nails show as caps) - the
    fingertips 2.5-3.4 in into the keys for 2-4, the thumb and little finger ~1-1.6 in nearer the front, the
    knuckles over the keys' front edge. The old model hooked them: first phalanx level or rising, middle 60-70°,
    last 65-86°, tips curled back under the last knuckle, the hand hanging in front of the keys.
  - `hands.curl_factor(p) = 1 + 1.16·(1 − c)` scales `rest_reach`, i.e. how far in front of the knuckles the
    fingertips sit: 1.7 at 40% (2.4 in for the middle finger), 2.16 at 0%, 1.0 (the original curved model) at 100%.
  - The hand's height offset is `z_off = 0.6·(c − 0.4) − 0.11` in (knuckles ~1.8 in above a pressed key at 40%).
    It is applied in `world()` and in `base_local`.
  - `REACH_COMFORT` 0.98 for fingers 2-5 (was 0.9: it forbade the nearly straight, tilted playing finger); flatter
    settings may extend up to 0.09 more. `FINGER_COUPLING` 0.6 (was 0.75; ~0.5 measured).
  - `WHITE_DEPTH_IN` {1: 0.35, 2: 1.70, 3: 1.95, 4: 1.80, 5: 0.90} (was 0.40 / 1.20 / 1.45 / 1.30 / 0.90): the
    middle fingers deeper; the thumb and little finger where their resting spots stay within their comfortable
    reach (0.96 / 0.98 of their length) - further in, they pulled the whole hand forward and hooked the others.
  - Result, pressed middle finger at 40%: alone 22° / 48° / 63°, tip 2.3 in ahead and 1.8 in below the knuckle;
    with the thumb down 23° / 46° / 59°. The demo song's pressed fingers: last phalanx 62-70° (was 80-86°), looking
    0.73-0.76 of their length (0.64-0.69). Octave-wide figures (Hanon 60) still curl more: the thumb and little
    finger spend their reach sideways, so the hand comes forward - as a real one does.
  - `static_skeleton(..., curl)` is passed the same factor for the studio's natural view. Its resting targets
    are pulled in to `REACH_COMFORT` (fingers) and `NATURAL_THUMB_REACH` 0.93 (thumb, the default thumb's own
    curve) of each chain's length: a short thumb couldn't reach its resting spot and was drawn straight.
  - Measured mean PIP+DIP bend on Prelude 24: 81° at 0 %, 107° at 50 %, 114° at 100 % (the bend limit).
  - Fingertip accuracy on keys is unchanged or better.
- **Thumb web** (2026-09-27): `skins._Hand._make_web()` builds the first web space (thenar web) as a polygon from the thumb CMC and MCP to the index metacarpal.
  - Its free edge is a quadratic curve from 35% up the thumb's proximal phalanx to the thumb side of the index knuckle.
  - The curve sags toward the wrist by `span·(0.32 − 0.2·spread)`: deep when the thumb is tucked in, nearly straight when it is spread.
  - `fill_palm(..., web_color=)` draws it together with the palm, so it joins the outline and the shadow.
  - Per style: cartoon adds a crease line; gloves add white shading on the inner web; robot uses a dark membrane with a sheen line, and the palm plate is redrawn over its root.
  - Skeleton: `skins.draw_webs()` draws a faint translucent membrane with a stronger free edge before the bones, in the player (`draw_skeletons`) and in the studio (`draw_skeleton`). Dark bone colours get a pale membrane.
- `fingering.chord_pair_cost` handles out-of-order given chord fingers (one finger on two keys, or a crossing inside a chord), which used to raise a KeyError when a group was re-planned in the editor.
- **Hands crossing each other** (2026-09-27): the hand that crosses always goes OVER. That means the LH crossing the RH going up, or the RH crossing the LH going down.
  - `hands.crossing_episodes(song)` (cached as `song._crossings`) is event-driven over onset moments (35 ms groups). Each hand's position is its latest chord, or its next one after 1.5 s of silence.
    - An episode starts when the hands become crossed (LH high > RH low). The crosser is the hand whose NEW notes caused it: the LH playing above the RH, or the RH playing below the LH.
    - When both hands move at the same moment, the crosser is the one further from its ±4 s mean.
    - The episode lasts until the hands are back on their own sides. The other hand playing underneath doesn't switch who is on top.
    - This replaced a sampled-window version that merged the Toccatina's final LH-up and RH-down crossings into one LH-over episode.
    - Episodes are `(t0, t1, top, strength, lead)`. The hand rises from its previous onset (`lead` 0.25–0.6 s) and settles over 0.4 s.
    - `_crossing_lifts` gives each hand its own smoothed lift, so a handover between two crossings is smooth, and the larger lift is on top.
  - Interlocked hands (v26.1.20.SNAPSHOT-08; Liszt HR 10, MAESTRO 2015, 3:18-4:08: the hands trilling on top of each
    other): the crossing runs come in clusters (gaps under `INTERLOCK_NEAR` 1 s). A cluster where both hands strike
    at least twice, each within `INTERLOCK_SPAN` 14 semitones (over it and 0.3 s either side), their ranges
    overlapping, is interlocked: the hand with `INTERLOCK_BLACK` 0.3 more of its notes on black keys - further in,
    its palm and fingers over the other's fingertips at the keys' front - is on top, whoever moved in. At 3:25 and
    3:52 the LH on D5 / F5 crossed in while the RH held D#5 / F#5: the LH was on top and its thumb, striking F5's
    front edge, was drawn over the RH's fingers reaching past it - through them. Hands sweeping past each other
    (wider) or one wholly past the other stay crosser-on-top (its forearm goes over).
    - Blips: a run under `INTERLOCK_BLIP` 0.3 s goes with the hand on top for most of its cluster, so the layers
      no longer flip for one note of the other hand's (3:33.25, 3:35.07, 4:04.12, 4:04.73 were 0.04-0.11 s
      RH-on-top flips inside LH-on-top stretches).
    - Top-layer pressing fingertips over the lower hand's fingers or palm, HR 10 3:15-4:12 (Ninthie, 1/30 s): 32 ->
      1 frame (default pianist: 0). Quick top flips (a change of top hand under 1 s apart): HR 10 8 -> 0, Op. 25
      No. 12 3 -> 0, Scarbo 46 -> 9, Dante 1 -> 0; Ballade 1, Polonaise, Scriabin Op. 28, the Bach and
      Rachmaninoff files unchanged.
  - Layers settled ahead while the hands are in contact (v26.1.20.SNAPSHOT-09; HR 10 3:24-3:25: the LH leapt in, the
    hands overlapped from 3:24.2, but the RH's episode only began lifting it - and putting it on top - at 3:25.27:
    it rose through the LH in one frame). `arrange_crossing` asks `_layer_top` first:
    - Contact: the hands' footprints overlap (`contact_overlap`, `CONTACT_GRID` 0.05 s, cached on the RH's
      animator). `HandAnimator.footprint(t)` is from the notes, free to look far ahead (a placement solved
      seconds ahead stalled a frame for up to 1.4 s): the keys of its latest chord (and the next within
      `CONTACT_NEXT_T` 0.3 s; the next only when it has been silent `CROSS_STALE`), or - holding no key, its next
      notes within `CONTACT_AHEAD_T` 1.2 s (an idle hand sets off up to 1.1 s ahead) - those; widened by
      `CONTACT_PAD_WK` 2.5 white keys on the thumb side and 1 on the little finger's, at least the hand's own width;
      None while idle with nothing near. Gaps under `CONTACT_BRIDGE` 0.3 s are bridged (contact seen a little
      early, the swap done with the hands apart).
    - The stretch of contact (scanned `CONTACT_SCAN` 6 s either way, cached per step) takes its first crossing
      episode's top hand from its very start - before that episode begins. With later episodes of the other hand
      on top, the swap comes at the step where the hands overlap least between them. Not in contact: as before
      (the most-lifted hand). Only the hand on top is lifted.
    - Layer swaps while the drawn hands overlapped (1/30 s, Ninthie): HR 10 3:15-4:12 2 -> 0, Op. 25 No. 12 0-160 s
      12 -> 1, Dante 0-200 s 9 -> 0, Scarbo 0-260 s 18 -> 6. `arrange_crossing` 0.05-0.2 ms a frame.
  - `draw_hands` calls `arrange_crossing`: the crossing hand is drawn on layer 1, and its wrist, palm and forearm are raised by up to 0.8 in (`_lift_pose`). The lift fades to 0 at the fingertips and ramps in and out over 0.4 s.
  - `skins.draw_skinned` and `draw_skeletons` draw layer by layer, and the top hand's shadow falls on the lower hand.
- **Idle hand keeps out of the way** (2026-09-28): hands cross only when the notes make them.
  - `idle_weight` (from each hand's merged busy spans): 0 while a key is held; ramps to 1 from 0.35 to 0.85 s after the
    last release; back to 0 between 1.1 and 0.35 s before the next note.
  - `pair_hands(animators)` links the two `HandAnimator`s (called by the player and the editor whenever they are built).
    `pose()` uses `_placed_at`: `_hand_at` shifted sideways by `_idle_shift_parts`, weighted by `idle(self)·(1 − idle(other))`.
  - The shift keeps the idle wrist at least 0.8 hand spans outside the other hand's furthest reach over the next 0.5 s
    (`_clear_line`, which then relaxes at 6 in/s so the idle hand drifts back rather than springs), and no more than
    1.5 spans from the other hand's average place over the last 1.2 s, so it loosely follows. It isn't pushed past
    1.5 in inside the keyboard's end. The other hand is sampled every 0.1 s; shifts are solved at 30 Hz and averaged
    over ±0.25 s. The hand's turn follows the forearm's natural yaw at the new place.
  - Before a hand's first note, when the other hand plays first, the other hand counts as playing from t = 0
    (`_first_t`): the waiting hand is kept on its own side from the start (Dante Sonata's RH used to sit at its first
    notes, below the LH's, crossed until the LH began and then jump aside).
  - Never across the notes it plays next (`_idle_shift_parts`, `_short_of_next`): the pull toward the other hand (the
    1.5-span follow) may only bring the hand toward where it plays next - a hand resting where it plays next stays
    put (Op. 25 No. 6 at 0:25 the RH, resting high up, was drawn ~8 in down and back) - and never past it (16.0-16.8 s
    it overshot its next chord by ~1.5 in and jerked back). Moved as far as its next notes, either way, the hand
    stays there until it plays them: that part is a share of the way there (smoothed as a share in `_placed_at`, so
    the average of shifts taken from different places can't wobble it), weighted by how far into its rest the hand
    is (`_idle_rise`) - not by the other hand's rests, nor faded ahead of the notes. Beyond its next notes it may
    only be pushed out of the other hand's way (that part fades as usual). Before, when both hands rested at once,
    the push faded and the hand fell back past its next chord - crossing the other hand at Op. 25 No. 6 164.9 s.
    Idle-hand reversals (> 3 in/s, idle > 0.1) Op. 25 No. 6 R 15 → 3, L 2 → 2; Dante R 4 → 3, L 2 → 0; crossed
    samples Op. 25 No. 6 1 → 0, Dante 5 → 0.
  - `crossing_episodes` treats a hand with idle weight above 0.5 as out of the way, so a leap by the playing hand past
    the idle one is no longer an episode; a hand playing on the other side still is.
  - Cost: a cold seek into a long idle stretch ~60 ms (memory capped at 8 s, the time to drift across the keyboard);
    playback unchanged (~1–2 ms per frame for both hands).
  - Poses now also carry `t` and `song`.
- **Repeated notes** (2026-09-27; La Campanella 1:36):
  - Fast re-strikes in the planner: below `repeat_t` 0.2 s, the same finger costs up to `repeat_very_fast` 8.0 extra, and a finger change has its `same_key_new_finger` cost waived pro rata. These are physical constants and aren't learned.
  - Figures: a quick repeated pair (under 0.2 s) followed within 0.3 s by an outward leap of 5 or more semitones (RH up, LH down) is played 2-1 and then 5 (`W_REP_LEAP` 25). At 12 it failed for the user's big-handed pianist (stretch_bias 0.8, economy 0.8 raise the leap and velocity costs). A sweep of 32 pianist settings (model × stretch × economy × hand size × weak bias) now gives 22/22 in all of them. Other pairs under 0.15 s are 2-1 at `W_REP`.
  - Runs of 3 or more repeats use `W_REP_RUN` 6, so the learned dislike of changing finger on one key no longer overrides them. Hanon 44 went from 69% to 16% disagreement, 47 from 70% to 10%, and overall RH 23.5 → 21.7, LH 24.7 → 23.1.
  - Broken octaves now skip notes that are part of a quick repeat. The outer note next to a repeated partner takes 5.
  - PIG test is unchanged (both-hands general 66.1%).
  - La Campanella 95–125 s: 25/25 pairs before an octave leap come out 2-1-5; the three followed by a fifth come out 2-1-4.
- **One finger on two keys** (2026-09-27; any finger since v26.1.21.MAESTRO-TESTING, below): `fingering.thumb_pair` covers two neighbouring white keys or two neighbouring black keys, including D#-F# and A#-C#. `pinky_pair` covers two neighbouring white keys. `double_ok(p1, p2, f)` checks either.
  - Both are symmetric about D, so they hold in the LH's mirrored frame.
  - `_states(given, ps)` adds (1,1,…) when the two lowest keys in the hand's frame are a thumb pair, (…,5,5) when the two highest are a pinky pair, and both for chords of 5 or more.
  - `group_notes` keeps up to 5 + thumb pair + pinky pair notes, so 6- and 7-note chords are played rather than dropped.
  - Hand size in the comfort costs (v26.1.19.SNAPSHOT-20): the pianist's anatomy scaled only the limits
    (`MAX_SPAN` × `hands.reach_scale`); the comfort costs measured spreads against the default hand's natural
    spacing, so a 13th hand (the author's "Rach-y": span 28.7 cm, reach 1-5 12.6 white keys) priced an octave
    chord as the default hand does - at 3:39 of Rachmaninoff's Prelude Op. 3 No. 2 the RH C#4 D#4 F#4 A4 C#5
    came out 1-1-2-3-5 for both (23.7 against 27.5 for 1-2-3-4-5). Now `REACH_SCALE` (set by `apply_pianist`,
    empty = the default hand) and `comfy(dist, fa, fb)` = dist / that pair's reach scale: `pair_cost`'s and
    `chord_pair_cost`'s stretch terms (and the neighbouring-fingers term) measure the spread in the hand's own
    units; cramp terms don't. And `inner_room_cost`'s `inner_finger` (the key inside an octave wants the finger
    over it) applies only when there's a choice - fewer inner keys than fingers between the thumb and the top
    finger: with D#, F#, A inside, 2-3-4 are forced, yet each was charged for its "ideal" finger (8 of the 27.5).
    Both hands now play that chord 1-2-3-4-5. Five pieces (33265 notes): default hand 26 notes changed (0.1%,
    the inner rule), thumb on two keys 60 → 55; Rach-y 7.2% changed (its spreads are cheaper), 48 → 21.
  - Costs: `chord_pair_cost` charges `thumb_double` 15 / `pinky_double` 16 for the pair (7 / 8 until
    v26.1.19.SNAPSHOT-14: below the comfort costs of an ordinary in-reach shape - LH F-A-D-E's 5-4-2-1 is 12.1,
    its fourth 4-5 a third (`chord_stretch_adj`) and `inner_room_cost` 4 - so 4-note chords with a free finger got
    the thumb on two keys, 288 of 364 isolated test chords; 15: 224, the rest being shapes with no finger-a-key
    fingering in reach (MAX_SPAN), e.g. C-D-G-C's fourths on 2-3 / 4-5. In five pieces, 8699 chords: thumb on
    two 87 → 57, little finger 8 → 4). `shape_cost` and the held-key steal (`held_map` is now finger → set of pitches) accept pairs.
  - The costs are tuned so plain chords stay normal (C-D-F-A: 1-2-3-5; C-E-G-B-C: 1-2-3-4-5). Doubles appear when a normal fingering would overstretch neighbouring fingers or exceed MAX_SPAN, e.g. C#-D#-G#-C#: 1-1-3-5.
  - `HandAnimator.pair_key` holds {id(note): (lo, hi)}. `_pk(note)` returns the pair, and `key_target` of a pair aims between the two keys. `_roll_wide_chords` measures reach from the pair's centre; between two notes on one finger (the pair's own two keys) there is no reach to keep to (v26.1.16: it asked for `(1, 1)` and loading failed - Scriabin's Fantasy Op. 28, MAESTRO, LH thumb on two keys in chords wider than the hand).
  - Corpus: rolled chords went from 60 to 44, with 64 doubles.
  - PIG test 66.23% (up from 66.17%), Hanon unchanged.
  - **Any finger on neighbouring keys; smudges** (v26.1.21.MAESTRO-TESTING). Performances (MAESTRO) are full of
    smudges - a neighbouring key caught with a note, usually much quieter or shorter - and the planner gave each its
    own finger, which bent the hand into odd shapes for a note nobody meant. Now `cluster_shape(ps)` (RH frame,
    rising): "pair" - a white key and the black beside it, or two neighbouring whites (E-F, C-D) - and "triple" -
    white-black-white (C-C#-D) - for any finger; "blacks" (two neighbouring black keys) still for the thumb only.
    `cluster_ok(ps, f)`; `double_ok` is its two-key form.
    - `_states` enumerates `_partitions` of the chord into runs one finger can cover, and rising fingers for the
      runs (a "blacks" run only first, on the thumb). `min_fingers` (fewest fingers for a chord) decides which
      notes `group_notes` drops (was 5 + thumb pair + pinky pair).
    - `smudge_like(ns)`: every note but the loudest at most `SMUDGE_VEL` 0.7 of its velocity, or at most
      `SMUDGE_LEN` 0.5 of its length and `SMUDGE_LEN_T` 0.15 s. `cluster_cost`: a smudge on one finger costs
      `smudge_one` 0.3; anything else as before - `thumb_double` 15, `pinky_double` 16, the new `finger_double` 16
      for 2-4 - plus `finger_triple` 4 for three keys, so a deliberate second still gets two fingers. A smudge-like
      pair given two fingers costs `smudge_split` 3. In `plan_fingering`'s chord costs, runs are priced by
      `cluster_cost` and `chord_pair_cost` only between different fingers; `shape_cost` checks each run with
      `cluster_ok` (`finger_runs`).
    - `group_notes`: a smudge struck up to `SMUDGE_TOL` 0.05 s from a neighbour in the chord joins it, though apart
      from it (beyond `CHORD_TOL`, or split off as the next note of a run) - if `smudge_like(..., late=True)`:
      quieter than `SMUDGE_LATE_VEL` 0.6 and no longer, or shorter than `SMUDGE_LATE_T` 0.08 s, so the uneven notes
      of a fast run aren't merged.
    - Hands: `pair_key` holds the run's keys (2 or 3, one tuple object per run: `_mates`). `key_target`: with a
      black key, the tip `CLUSTER_DEPTH_IN` in from its front - over its edge toward the white key (pair) or its
      middle (triple) - touching them all; two whites, between them (C-D in front of the black key between,
      `CLUSTER_FRONT_GAP_IN`, in `_key_depths` and `_key_box`). On the finger's timeline a run is one held key
      (`_unify_clusters`: every note until the last is let go; the end cuts at the finger's next note skip mates),
      while each note sounds its own length (`_fingered_performance`).
    - Ten MAESTRO files (Ninthie, 39,000 notes, 4 workers): seen incidents solver 11 -> 9, speed 1 -> 1, anatomy
      2 -> 2, timing 3 -> 2, corrected 2 -> 2; none new. Clusters used per file 0-52 (from 0-8), planning time about
      the same (+8% at most); Hanon 60's fingering unchanged.
    - **Slips** (v26.1.21.MAESTRO-TESTING, after the author still saw clear smudges given fingers of their own): a
      finger firmly on its key slipping onto the one beside it. `fingering.find_slips(notes, vpitch, given)`
      {id(slip): note}: a neighbouring key ("pair") struck while the note is held, more than `SMUDGE_TOL` and up to
      `SLIP_T` 0.4 s after it, let go with it (`SLIP_HOLD_T` 0.03 s), quiet and short - at most `SLIP_VEL` 0.75 of
      its velocity and `SLIP_LEN_T` 0.15 s / `SMUDGE_LEN` of its length. (A first version also took smudges struck
      with the note, or up to `SMUDGE_TOL` before it: in ten files that forced one finger onto the soft first
      instance of a deliberate repeated second, LH B0+C1, and onto a note struck before the one it "slipped" from -
      2 more solver incidents. Those stay the planner's, `cluster_cost` / `smudge_split`.) The note it slips from is the loudest such; the keys stay coverable (pair or triple); a
      given finger other than the note's (file, editor) means it isn't a slip; a note that is a slip slips
      nothing. Slips are left out of the plan (`plan_with_slips`: `finger_hand`, the editor's `_resolve`;
      `HandAnimator` does the same) and take their note's finger. In `HandAnimator` a slip joins its note's
      chord; `cluster_key` holds the keys the finger holds as one (`_mates`), while `pair_key` (where it aims)
      is the note's own key until the slip (unless caught within `SMUDGE_TOL`: the keys from the start), then the
      keys slipped across by then - the finger slides over to touch both. A held voice as loud as the melody, or
      a trill (nothing held across another), isn't a slip. Ten MAESTRO files (Ninthie): 39 slips in 34,087 notes;
      the check's incidents as without slips (solver 9, speed 1, anatomy 2, timing 2, corrected 2); Hanon 60
      unchanged.
    - PIG (the author's run, all 150 pieces): with Ninthie, the planner before and after give the same fingering
      on every piece - no smudge or cluster is taken there. Test split 001-030, both hands: default pianist
      general 65.97% / high 72.00% / soft 87.56% (the reference now; 66.23% was measured in September, before
      later fingering changes); Ninthie 65.54 / 71.78 / 86.99 (its larger hand prices stretches differently).
      All 150 pieces: 69.3% general for both.
  - **The thumb bridging two black keys** (v26.1.19.SNAPSHOT-01; Brahms Sonata Op. 5, MAESTRO 2006, 3:20, RH
    D#4-F#4 by the thumb): aimed between the keys, the thumb pointed up the white keys between them (E-F). A real
    thumb lies straight across: its tip on the far key (away from the other fingers), its side on the near one.
    - `fingering.thumb_bridge` (a thumb pair of black keys); `bridge_from` makes the stretch from the bridge to the
      next finger count from its far key, in `chord_pair_cost` (the planner's chords) and `shape_cost` (held
      shapes) - the planner's every-pair reach check already did. `HandAnimator._bridge_pair`: `key_target` aims
      a bridge at its far key, `THUMB_BRIDGE_DEPTH_IN` 1.4 in up it (the playing area runs to 1.6), and
      `_roll_wide_chords` measures reach from there.
    - `_key_fix` adds a constraint for a bridge: the straight thumb's MCP joint - on the line from the tip over
      the near key (`THUMB_BRIDGE_NEAR_IN` 0.3 in from its front), the thumb's two outer bones from the tip - must
      be within the metacarpal's reach (across, for the base's height) of the thumb's base: the hand comes in
      over the keys, as a real one does to lay its thumb along them.
    - `_thumb_bridge` poses it (blended in by `_key_weight`): the tip on the far key, straight to the MCP joint (no
      bend at the IP joint - bent there it looked painful), the MCP where that line meets the metacarpal's reach,
      the place of the two nearer along the keyboard.
    - Results: the near key under the thumb's line 0.34 / 0.38 in in from its front (A#-C#, C#-D#), or under its
      MCP joint (D#-F#, LH; 0.19 in short of its centre, the joint 0.8 in wide). Measured from the far key, some
      chords drop the bridge for a plain fingering: the 3:20 chord D#4-F#4-A#4-D#5 is now 1-2-3-5 (29 bridges in
      the sonata, now 19). Top speed kept; the only new off-key notes are the bridges' near keys (the tip is on the
      far one by design).
    - v26.1.20.SNAPSHOT-02: the bridge's MCP constraint is weighted `THUMB_BRIDGE_FIX_K` 0.15 of a key's - a nicety
      that gives way to the keys (at full weight it pulled the hand in and kept the other fingers off theirs).
- **Fingers that reared up or folded in** (v26.1.20.SNAPSHOT-02; Chopin Polonaise Op. 53, MAESTRO 2011, 0:30 LH,
  default pianist): idle fingers in a wide stretch drew their tips above their knuckles - travelling to a key, the arc
  over (`_tip_target`, up to 1.5 units) lifted the tip past the knuckle and the finger pointed up into the air (index
  60 deg up) - or, the tip close in, `solve_chain`'s coupled curl folded the finger back under a knuckle reared 77 deg.
  - `_finger_pose` keeps every tip `TIP_BELOW_KNUCKLE` 0.12 of the finger's length below its knuckle.
  - `solve_chain(..., lift_max)` (`FINGER_LIFT_MAX` 40 deg, fingers in performance only): a first bone steeper than
    that is tipped down in the chain's plane, as little as it takes, and the other two solved as a plain two-bone
    chain to the same tip, curling the same way (PIP within the bend limit + 0.35, DIP within it); otherwise the
    chain is left as it was (`_lower_knuckle`).
  - The first minute, both hands, every 1/30 s: first bone over 45 deg 819 -> 0 samples (of 14408), tip above the
    knuckle 1171 -> 0; 95th percentile rise 47 -> 37 deg.
  - Follow-up (author's "Ninthie" pianist: long metacarpals, cross_height 0.7; Polonaise 0:09.1 / 0:16.3 LH index
    leaving Eb-Ab-Eb): lifted in an arc over the thumb its target rose ~3 in above the key surface; at that height
    `_clamp_tip`'s reach had no room across and pulled the tip in under the knuckle, and the below-knuckle cap then
    dropped it straight down - a target right under the knuckle, where `solve_chain`'s plane (from the bulge and
    the direction to the target, nearly parallel) swung with the target's slightest offset: the finger folded out
    sideways for a frame or two.
    - `_limit_tip` clamps with the height `_finger_pose` will draw (capped `TIP_BELOW_KNUCKLE` below the knuckle).
    - `solve_chain(..., forward)` (the hand's forward, fingers in performance): for a target steeply below the base
      the bulge leans forward (`STEEP_FORWARD`: from sine 0.5, eased in by 0.85, up to 2x), so the finger curls
      forward and down.
    - Ninthie, first minute, shape spikes (a joint jumping > 0.25 finger lengths for a frame and back): 29 -> 25;
      the four ~0.8 ones (0:09.08, 0:09.1, 0:16.33, 0:30.12, all LH index) gone (SNAPSHOT-01 had 47).
    - SNAPSHOT-05: leaning the bulge forward tilted the chain's plane off the vertical, so seen from above the PIP
      and DIP joints bowed sideways (Ninthie, first 40 s: 1056 samples with a joint > 0.08 finger lengths off the
      knuckle-tip line, up to 0.18; SNAPSHOT-03 had none). Now with `forward` the plane is always vertical: through
      the target's horizontal direction, turned toward the hand's forward only for a target nearly straight under
      the knuckle (`STEEP_FORWARD`[3]: forward weighs up to 0.12 of the finger's length, fading out by 0.24 of it
      across), the joints bowing forward in it; what the target is then off the plane is made up along the finger
      (each joint shifted by its share of the length). Ninthie: 0 such samples, mean 0.0; shape spikes 24.
- **Chords past the drawn hand** (v26.1.20.SNAPSHOT-02; same piece, 0:22.65 RH, default pianist): C#4+D#4 (thumb
  bridge, tip on C#4), G4, A#4, D#5 - within the planner's 1-5 span (`BASE_MAX_SPAN` 8.3 + 0.25 white keys; C#4-D#5
  is 8.14) but past the drawn hand's: no hand position reached them all (brute force: the little finger 18 px off
  at best), and held together it landed between D#5 and E5, twitching as the fit traded fingers.
  - `hands.drawn_reach(geo, lift_in, fa, fb)`: how far apart two fingertips of the drawn hand can hold keys (white
    keys) - each tip anywhere in its pressing splay (+ `PRESS_SLACK_DEG`) and reach (0.99 of its length at the key's
    depth below its base), the hand turned through `ROLL_TURN_DEG` (-40..20), the tips at most `ROLL_DEPTH_IN` 1.6 in
    apart along the keys. Default pianist: 1-2 6.2, 1-3 7.5, 1-4 7.8, 1-5 7.8, 2-3 3.7, 2-4 4.3, 2-5 5.3, 3-4 3.4,
    3-5 4.7, 4-5 3.7 (a brute-force fit of the real IK reaches about 0.1-0.2 further).
  - SNAPSHOT-02 rolled when a pair passed drawn_reach plus a per-end slack; pairwise, that both missed chords that
    only fail with several fingers at once and rolled ones the hand holds fine (1:31.58 RH C#5-D#5-F#5-C#6, 1-2-3-5:
    index to little finger 5.86 white keys against drawn_reach's 5.3).
  - v26.1.20.SNAPSHOT-03: drawn_reach is only a filter (a pair within `ROLL_SUSPECT_WK` 0.4 of it). Such a chord is
    rolled unless `HandAnimator._chord_fits`: numpy search over the hand's place and turn (25 x 17 x 17 grid, then
    twice 9^3 finer about the best) on a reference keyboard (`ROLL_FIT_WW` 30 px per white key, the user's key style),
    each tip clamped into its pressing splay and reach as `_clamp_tip` does, the hand as low as `_low` puts it for
    the chord's span (a flattened hand reaches further - leaving that out rejected the 1:31 chord), anywhere along
    the key's playing area +- `ROLL_DEPTH_SLACK_WK` 0.15; it fits if some hand has every tip within `ROLL_MISS_WK`
    of its key's aim (0.45 white key on a white key, 0.22 on a black one).
  - Calibration (default pianist, Polonaise): with rolling switched off for the flagged chords, the two the fit
    rejects are the two that really land a tip off its key (0:22.65 5 px, 1:03.71 4 px); a black-key allowance of
    0.3, or a depth slack of 0.1 with 0.3, rejects none, 0.22 without depth slack also rejects 0:19.31 (1 px).
    Rolled chords: Polonaise RH 4 -> 6, LH 0; Scarbo and Liszt HR 10 as before SNAPSHOT-02 (RH 12 / 2, LH 0 / 3).
    Load time unchanged within noise (the fit runs only for suspects).
  - v26.1.20.SNAPSHOT-06: the planner's pairwise spans no longer roll a chord outright unless a pair is past them by
    more than `ROLL_PLAN_SLACK_WK` 0.75 white keys; nearer, `_chord_fits` decides either way. (Polonaise 1:02.85 RH
    F4-G#4-C#5-F5, 1-2-3-5, author's Ninthie pianist: G#4-C#5 is 2.93 white keys against 2-3's 2.70 x 0.99 + 0.25
    = 2.92, so it was rolled; the drawn hand holds it.) Polonaise, chords no longer rolled: Ninthie 2, default 1, all
    landing on their keys (worst 2 px past an edge); none newly rolled.
- **Aspect ratio** (2026-09-27): `common.bottom_layout` draws everything at the bottom to one scale, pixels per white key.
  - The keys are `KEY_LEN_WW` 5.6 widths long and the hand area `HAND_LEN_WW` 7.0 widths tall. Before this, the key height was capped at 20% of the window height, which squashed the keys in wide windows and left the hands mismatched.
  - If keys + hands would take more than `BOTTOM_MAX_SHARE` 0.5 of the height (windows wider than about 16:9), the keyboard gets narrower and is centred.
  - The menu's decorative keyboard and the studio's span view (`_draw_span`: narrower, centred keys when the view is short) follow the same rule.
  - Checked the player, editor, menu and studio at 2560×1080, 1600×900, 1024×768 and 800×1000.
- **Wrist gestures** (2026-09-27): `HandAnimator._find_gestures` finds two kinds of passage.
  - **Bounce runs:** chord groups (2+ keys) identical to their neighbour within `GESTURE_REPEAT_T` 0.45 s, at least 3 in a run. Runs that follow on closely are joined.
  - **Roll runs:** tremolos, i.e. two disjoint key sets alternating A B A B, 4+ strikes, IOI under 0.3 s, centres 3+ semitones apart, also joined across harmony changes. The side is +1 when the little-finger side (in the vp frame) strikes.
  - `_gesture_at(t)` returns (lift px, roll rad, weight), adding up neighbouring runs so there are no jumps.
  - **Bounce:** lift = `bounce_in`·ppi·min(1, dt/0.3)·sin(π·u^0.75), a quick rebound and a slower drop, 0 at each strike.
  - **Roll:** cosine-interpolated between ±R at the strikes; R = `roll_max`·(0.55 + 0.45·min(1, sep/12)).
  - **Rigid hand (revised 2026-09-27):** in a gesture, the hand takes the keys down itself.
    - Hand offset `hb` = (1 − Pw)·lift + Pw·avg_f(−travel − droll(lx_f)), weighted by each finger's `_press_amount` (PRESS_T in, `GESTURE_KEY_UP_T` 0.04 s out). The hand therefore drops by the key depth while a chord is held, and in a roll pivots on whichever side is holding.
    - `world()` adds gw·(hb + droll(lx)). Free tips = gw·(hb + droll + act·own + spare) with a floor at the key surface. `spare` = travel for fingers with no note within 0.45 s.
    - Result: fingertip-to-knuckle height stays constant (probed on Waldstein: 1.71 in pressed and lifted).
    - Bounce chords are released at `bounce_release` = 0.85 − 0.4·wrist_bounce of the way to the next chord (performance rebuilt). The lift happens only in that gap: sin(π·v^0.7), amplitude `bounce_in`·min(1, 0.25 + gap/0.12).
    - Roll profile c = ½(1 + cos(π·u^1.8)): the hand stays rolled onto the side that just struck, then swings over.
  - New behaviours (Motion): `wrist_bounce` (default 0.5 × `BOUNCE_MAX_IN` 1.2 in), `tremolo_rotation` (default 0.5 × `ROLL_MAX_DEG` 40°) and `gesture_finger_action` (default 0.25).
  - Waldstein: 11 bounce runs per hand (the LH opening has 79 chords); Hanon 60 is one long roll run per section.
- **Pedals as switches** (2026-09-27): MAESTRO/Disklavier files send continuous CC64 values, and a resting foot sits around 44–62. Half-pedalling synths then kept the dampers partly lifted while the indicator (threshold 64) read "up".
  - `MidiSong.controls` is now `pedal_switches(raw)`: 0/127, emitted only on change at the 64 threshold. The file's values are kept in `raw_controls`, which the editor passes on when it rebuilds.
  - Waldstein MAESTRO take 1 goes from 9318 events to 814; the sustain pedal first goes down at 21.2 s.
  - Leaving a performance (player or editor: back to the menu, another file, sequential mode, mute, quitting) calls
    `MidiOut.silence()`: pedals up, all notes off (CC123), all sound off (CC120). "All notes off" alone left the
    synth's sustained notes ringing when the sustain pedal was down (2026-10-02).
- **Sequential fingering mode** (editor, 2026-09-27): right-click a single note → "Sequential fingering from here".
  - Steps through only that note's hand: onset groups within `CHORD_TOL`, each chord from its highest note to its lowest.
  - Keys:
    - 1-5 (top row or numpad): finger, keeping the note's hand.
    - M K O ; ' → R1–R5; V D W A LShift → L1–L5.
    - Tab / Shift+Tab skip; Backspace goes back; Ctrl+Z / Y undo or redo and jump to that note.
    - Clicking a note in the sequence continues from it. Esc or Enter exits.
  - Edits use `set_note(..., rebuild=False)`. The hands are rebuilt `SEQ_REBUILD_T` 0.35 s after typing stops (`_rebuild_due` in `update`), and export and leaving flush first.
  - The new note object is added to `self.index`, because `self.notes` is the song's own list.
  - Drawing: an arrow and double outline on the current note, a thin outline on the rest of its chord, and a SEQUENTIAL status line.
  - Test: scratchpad `e2e_seq.py`. The pgpil shim gained K_QUOTE, K_SEMICOLON and K_KP0–9.

## hands.py design (animation)
- The LH is a mirrored RH (axis_x/_mx). Shoulders at E3 (LH) and C5 (RH).
- Joint limits (hand frame, + toward the pinky; see "A real hand's spread" below): full stretch for keys held or struck thumb −85/+34, index −36/+14, middle ±26, ring −22/+24, pinky −12/+55; in the air thumb −64, index −24/+10, middle ±18, ring −15/+16, pinky +24. Press slack 6° (pinky 3°). Wrist deviation 26° CW / 8° CCW.
- Crossing turn: 14° toward the pinky for thumb-under, the other way for finger-over, decided by which note starts later.
- Pose per moment:
  - `_items_at` → (pitch, finger, pull, need, note_start, released).
  - `_solve_hand`: a Procrustes fit + 8 Gauss-Newton steps with saturating penalties.
  - `_hand_at`: a ±0.07 s triangular window on a 1/120 s grid.
- Early lifts for jumps, crossed held keys and wide thumb crossings.
- Fingertips: a free finger leaves at once and arrives early; idle fingers fan out; tips are clamped before IK.
- **Fingers square on their keys** (2026-09-28): the hand solver's limits are soft and its smoothing blends poses
  from moments when other keys were down, so a held key could end up outside its finger's splay/reach and the clamp
  pulled the tip off it (LH 5–2–1 on Bb–F–Ab with 2 repeating: up to 0.6 key off, 0.2 key of twitch per strike).
  - Keys have a playable depth range, not one spot (`_key_depths`): white 0.3 in from the front to 0.45 in past the
    black keys' front; black 0.25–1.6 in from their front. `_key_spot` keeps the tip centred across the key and at
    its usual depth, sliding along the key only as far as the joint limits (with a 1° / 2 % margin) need. The same
    spot is used for the approach, strike, press and release, so a repeated key doesn't wobble.
  - `_key_fix` then nudges the smoothed hand (damped Gauss-Newton, downhill steps only) as little as it takes for
    every held key, any depth along it, to be reachable. Keys count from 0.12 s before the strike to 0.05 s after
    release (eased in), so a finger that has just let go doesn't drag the hand off the keys still held.
  - Demo song: pressed-tip frames more than 0.1 key off went from 228 to 34 (the rest are one-frame handovers into
    leaps). A pinky–index 6th (G#2–F3 in the LH) is just past the default hand's reach and still compromises.
- **Impossible given fingerings and leaps with keys still down** (2026-09-28; Liszt, Dante Sonata fragment, 0:52):
  - The file fingered RH octaves 4–5. Given fingers were always kept, so no hand pose could reach both keys and both
    fingers ended up between them. `plan_fingering(repair=True)` (the player's `HandAnimator` default) keeps a
    chord's given fingers unless together they are impossible (a pair beyond `MAX_SPAN`, i.e. an `IMPOSSIBLE` chord
    cost); then it keeps as many of them as still leave a playable chord and plans the rest. The changed notes are
    in `HandAnimator.repaired` (3 of 3022 in that file). The editor loads with `repair=False` and shows the file's
    fingering as it is; `score_fingering` and the editor's re-planning never repair.
  - A key still held when a new chord starts out of its finger's reach (distance > `MAX_SPAN` + 0.5 white keys, in
    either order) is let go `early_lift` before it, like a crossed held key. Performance MIDI often overlaps leaps
    by a few tens of ms. Dante fragment: pressed-tip frames > 0.3 key off 82 → 29, worst 5.6 → 1.8 keys (the rest
    are the last frames of leaps). Demo song: > 0.1 key 34 → 8, worst 1.86 → 0.28.
- **White keys among black ones** (2026-09-28; Chopin Op. 25 No. 10, chromatic octaves): white keys were always
  aimed at their finger's usual depth near the front, so the hand moved in for every black-key octave and back out
  for every white one (wrist 7.9 in/s in and out). `HandAnimator.white_up` ({id(note): 0..1}) raises a white-key
  note's target (`key_target(pitch, f, note)`) to `WHITE_UP_IN` 0.2 in past the black keys' front: fully within
  `WHITE_UP_T` 0.3 s of a chord of this hand with a black key, fading out by 0.6 s. It is a preference - `_key_spot`
  still slides a finger along the key if its joints need it. The hand-solver items carry their note so the hand is
  placed for the same spot. Op. 25 No. 10, first 10 s: wrist in/out 7.9 → 2.5 in/s (RH), 8.0 → 2.4 (LH); pressed
  tips > 0.1 key off (first 30 s) 61 → 54. 0.3 / 0.4 in further up didn't help.
- **Playing area and loudness** (2026-09-28): the white-up rule above was too much in forte octaves.
  - New behaviours `key_area_near` (0–50%, default 0) and `key_area_far` (30–100%, default 100%) bound where on a
    key a fingertip may play, as shares of its playable length (`WHITE_SPAN_IN` 0.3 in from the front to 0.45 in
    past the black keys' front; `BLACK_SPAN_IN` 0.25–1.6 in from a black key's front): `_key_depths(pk)`.
  - Within that area loudness decides where a finger aims (`_key_depths(pk, note, f)`, used by `key_target`):
    `loudness(v)` is 0 at velocity ≤ `VEL_SOFT` 50 and 1 at ≥ `VEL_LOUD` 110. Soft notes may aim anywhere in the
    area (white keys up among the black ones); loud ones no further up than their finger's usual spot plus
    `LOUD_MARGIN_IN` (0.25 in on white keys, 0.8 in on black ones - long fingers on black keys next to white ones
    need the room), nearer the front, where the key has leverage.
  - The loudness only sets the aim: `_key_spot` and `_key_fix` may still slide a finger anywhere in the pianist's
    area when it can't reach its aim. Capping the slide too put fingertips off their keys (Op. 25 No. 10, first
    30 s: pressed tips > 0.1 key off 54 → 217-285); as an aim it stays at 55.
  - Op. 25 No. 10 (RH, velocity 92-127 after the opening): wrist in/out 4.6 (0-10 s) and 6.0 in/s (20-30 s) - between
    all-front (7.9) and all-up (2.5).
- **Held notes through hand moves** (2026-09-28; Op. 25 No. 10, 0:06 - the held middle voice, RH D5 / LH D3 with 2
  under octaves moving by step): both were let go 0.11 s after the strike (0.83 s written).
  - `_speed_schedule`'s hand-trip rule released every key still held whenever the hand's range moved at all -
    here by 0.08 white keys (0.001 s of travel), because an octave pinned the range to a point. Now a shift under
    `HAND_MOVE_TOL_WK` 0.25 isn't a trip, and on a real trip a held key stays down unless its finger is needed or
    it doesn't fit with the new chord and the keys already kept (`fingering.shape_cost`).
  - `fingering.hand_range`: a stretch the hand can make (`shape_cost` below `IMPOSSIBLE`) spans the positions
    between its conflicting bounds instead of collapsing to the midpoint.
  - The early release for a finger moving to a new key (`_jump_lift`) scales with the move: `LEGATO_LIFT_T` 0.03 s
    up to `LEGATO_STEP_WK` 2.5 white keys, the pianist's full early release from `JUMP_WK` 6. The D5 -> B4 step at
    8.3 s was let go 0.22 s early.
  - Op. 25 No. 10: middle notes held 0.83 / 0.77 s (were 0.11 and 0.51 / 0.24); notes >= 0.4 s held < 80% of their
    length R 135 -> 8, L 159 -> 48. Fingering: bundled MIDIs unchanged, Dante 3 notes.
  - Limit: with a black-key octave on 1-4 (A#4-A#5) the held 2 on D5 is just beyond the animated hand (best pose
    0.2 in short; the index's splay toward the thumb, the 4's and the thumb's limits all bind), so there the index
    sits 0.2-0.3 key off D5. With 1-5 it's exact. Op. 25 No. 10 (0-30 s) pressed tips > 0.1 key off 69 -> 332
    (most of it the held 2s), > 0.3 key 14 -> 80.
  - Fingering for that (2026-09-28): `figures.detect` suggests 1-5 for an octave with an inner note down in the same
    hand (struck with it, or held - `_inner_note_down`, up to 4 s back) instead of the "4 on black keys" rule, and
    `fingering.inner_room_cost` prices it in the planner (the chord itself, and with the keys still held):
    `inner_room` 12 for 1-4 around an inner note, `inner_finger` 4 when the inner note isn't on the finger lying
    over it in the spread hand (2 up to half the octave's width from the thumb, 3 to `INNER_3_TOP` 0.72, 4 above).
    Chords also check every pair of fingers against its reach, not only neighbours (an octave was taken 3-1 with 2
    between them). Static reach with 2 on D5: 1-5 octaves 0.00-0.07 in short, 1-4 up to 0.20.
  - Op. 25 No. 10: all octaves around the held middle notes are now 1-5 (inner notes on 2, or 3 where 2 must step
    on); the middle notes are held 0.83 s. Pressed tips > 0.1 key off (0-30 s) 332 -> 430, > 0.3 key 80 -> 69:
    404 of the 430 frames are with a held inner note, where the static poses exist but the hand solver doesn't
    reach them while it moves between octaves (the little finger is now the one off). Fingering changes: bundled
    MIDIs and Winter Wind none, Dante 106 notes (mostly 4 -> 5 at the top of an octave-wide hand with a key held).
  - Hand solver for these (2026-09-28). Of the frames with a pressed key > 0.1 in out of reach (Op. 25 No. 10,
    0-30 s: R 224, L 228), about 2/3 were shapes no hand pose reached - the octave pins the thumb and the little
    finger at their limits, and the middle finger's ±12° splay couldn't take a D5 between A4 and A5 (1-3-5, 0.12 in
    short) - and 1/3 were reached by `_key_fix` but lost in the ±50 ms smoothing, which mixes in the next chord's
    pose when chords come every 0.14 s.
    - `SPLAY_LIMIT_DEG`: middle finger ±18° (was ±12), ring −15..+16 (was −12..+14).
    - `_smooth_hand_grid` blends ±`LIMIT_SMOOTH_HAND` 3 steps (±50 ms, the hand travelling) with
      ±`LIMIT_SMOOTH_HAND_ON` 1 step (±17 ms) by how much the keys count (`_key_weight`, max over fingers).
    - `_key_fix` gives a finger already down on its key its pressing slack (`PRESS_SLACK_DEG`, as `_limit_tip`
      does) and samples 13 depths along a key (was 7).
    - Tried and dropped (no measurable gain): a pattern search after Gauss-Newton, warm-starting from the last
      step, letting chord-to-chord keys go 35 ms early, a shorter release fade.
    - Frames > 0.1 in out of reach: R 224 -> 61, L 228 -> 84. Pressed tips > 0.1 key off: Op. 25 No. 10 (0-30 s)
      430 -> 182 (> 0.3 key 69 -> 86: LH black-key octaves on 1-5 with 2 held 3 semitones from the thumb, e.g.
      A#1-G2-A#2, still 0.34 in beyond any pose), Winter Wind (20-40 s) 29 -> 29 (> 0.3: 14 -> 1), Dante
      (140-160 s) 33 -> 1, demo 23 -> 25. Winter Wind fingertip jerks 134 -> 275 (the narrower smoothing while
      keys are down; 846 before any smoothing). ~2.4-2.6 ms per hand per frame.
- **Fingers aiming where they go** (2026-09-28; Winter Wind, Op. 25 No. 11, 0:26 - RH 1-5-2-4 with the thumb
  passing under): fingers 2 and 4 on their way to a key 7 keys over stretched out fully (reach 0.99) with their
  splay pinned at the limit and their tip far up the key (2.8 in), then snapped back (0.97 in in one frame).
  - `_clamp_tip`: a target past the splay limit is brought to the nearest point on the limit's line
    (distance × cos of the excess angle), not swung round at full length. The finger points toward its key and
    only stretches as far as that brings it closer.
  - `_key_spot`: the spot along a key is a soft minimum over 21 spots (distance from the aim + a weight × how far
    out of reach), continuous in the hand's pose - firm (`KEY_SPOT_FIRM` 20, 0.03 in) on the key, softer
    (`KEY_SPOT_SOFT` 4, 0.12 in) while travelling (blended by the trip still to go); a key far out of reach fades
    back to its usual spot. The old "nearest reachable spot" jumped up to 1.5 in for a small hand move.
  - The drawn hand is averaged over ±3 limit steps (±50 ms, triangular, no delay) after the speed limit, and
    fingertips in the air over ±3 (a finger on its key stays exactly on it): the limit's grid corners and the
    key fit's corrections made the whole hand lurch.
  - Winter Wind RH 20-40 s: fingertip jerks (second difference > 0.15 in/frame² at 120 fps) 846 → 134, worst
    1.15 → 0.67; frames with a finger > 95% stretched 450 → 166. Pressed tips > 0.1 key off: Op. 25 No. 10 (0-30 s)
    55 → 69, Winter Wind 27 → 29, demo 9 → 23 (worst 0.35). ~2.0-2.4 ms per hand per frame.
- **Top travel speed** (2026-09-28; pianist `max_speed`, default 3.0 m/s, 0.5–5): no part of a hand - wrist or
  fingertip - travels faster, and what is heard is what the hands then play.
  - Model (`fingering.travel_time`): moves ease in and out like the animation's smootherstep, whose peak is 1.875× the
    average speed, so d white keys take 1.875·d·0.0236 m / top speed. `hand_range(ps, fingers)` is where the hand (its
    thumb's natural spot) can be for a chord: each key minus its finger's natural offset, ±1.5 white keys;
    `range_gap` is how far it must move between two chords.
  - Hand split: see "Hand separation" (`TOO_FAST`). Fingering: `speed_cost` in `_transition` - the hand's range gap,
    and any finger moving to a new key, must fit in 0.75 of the time between the chords, else `too_fast` 40 per 100%
    over (a leap costs 4-8), so a fingering that makes the hand teleport loses to almost anything.
  - Schedule (`HandAnimator._speed_schedule`, after the early-lift rules): chord by chord, a finger moving to a new key
    lets go of its last one travel time + `STRIKE_MIN_T` 0.03 s before; when the hand's range has to move, every key
    it still holds does the same for the hand's trip. Keys are held at least `MIN_HOLD_T` 0.04 s (or half the time to
    the new chord); if that isn't enough the chord is struck late (by at most `MAX_DELAY_T` 0.25 s, never past the
    hand's next chord). `self.lead` holds each note's travel time: `_prep_window` starts long trips early and cuts the
    final drop, and `_travel` never spreads a trip over less than it.
  - Animation: `_limited_at` holds the drawn hand to the top speed (wrist movement plus its turn at 7 in out, per
    `LIMIT_GRID_T` 1/60 s step), and `_limited_tip_grid` does the same for each fingertip across the keys (height is
    left alone, so strikes are unchanged). The chains are cached step to step and restart 0.5 s back after a seek.
    This mostly trims `_key_fix`, which snapped a lagging hand into place just before a strike (8.8 m/s).
  - Audio and display: `HandAnimator.performance` (and so `common.Performance`, the synth, the lit keys, the glow and
    now the lit note bars in the player and the editor) carries the late strikes and early releases.
  - Dante fragment (single track, 3022 notes): hand moves over the limit (planned) R 6 → 0, L 33 → 2 (both at 1.0×);
    finger moves R 7 → 1, L 54 → 0. Animated over the whole piece: wrist frames over 3 m/s 0 (was up to 56 m/s in
    140-160 s), fingertips 28 of 48 000 frames (max 4.1, the joint clamp re-applied after the limit). 35 R / 49 L of
    1522 chords struck late (median 15 ms, max 84 ms). Pressed-tip frames > 0.3 key off 101 → 80, worst 1.80 → 0.78.
    156 notes changed hands and 337 fingers; the bundled MIDIs are unchanged. Loading: split 0.8 → 1.2 s (beam 32),
    plan unchanged; ~1.4 ms per hand per frame (demo), cold seek ~60-100 ms.
- **Scale runs: the wrist glides** (2026-10-02): at every thumb crossing the solved hand stepped to the next
  position and the crossing turn swung in and out, so in a scale the wrist went back and forth (C major RH, 3
  octaves up and down: 18-21 lateral reversals; chromatic: 25-26).
  - `_find_runs`: `RUN_MIN_NOTES` 7+ single notes in a row, each a step (1-2 semitones, or 3 right after a step - a
    harmonic minor's augmented second), at most `RUN_GAP_T` 0.3 s apart. Arpeggios (thirds and wider) never qualify,
    so their motion is untouched. `_run_w(t)` eases in and out over `RUN_RAMP_T` 0.15 s.
  - `_hand_at`: in a run the solved hand (position and turn) is averaged over +-`RUN_GLIDE_T` 0.25 s, from poses
    within the run only (`_hand_avg`), blended in by `_run_w`: a steady glide, the turn evened out.
  - Fingers compress to let it: the splay limits widen toward the hand's middle by `RUN_COMPRESS_DEG` (2: +10° toward
    3, 3: ±6°, 4 and 5: 8° / 10° toward the thumb) in the solver, the key fit and the tip clamps (`_splay_at`), and
    `_separate` keeps fingertips 2-5 at least `TIP_GAP_WK` 0.6 white keys apart across the hand (a finger on its key
    stays put; fully applied from a third of the ease-in): compressed, never overlapping.
  - Results (wrist reversals / RMS jerk / RMS turn rate / frames with fingertips 2-5 < 0.3 key apart):
    C major RH 0.065 s 21 → 4 / 126 → 53 / 109 → 51 deg/s / 139 → 0; E major LH 29 → 2 / 134 → 49 / 114 → 44 / 174 → 0;
    chromatic RH 26 → 2 / 96 → 9 / 81 → 23 / 228 → 0. Concerto No. 1, 690-713 s: reversals R 85 → 49, L 96 → 38;
    pressed tips > 0.1 key off R 86 → 69, L 55 → 52. Arpeggios, Winter Wind (20-30 s) and Ocean: identical.
    Frame cost unchanged (5.7 → 5.8 ms for both hands).
- **Tremolos: the hand holds still** (2026-10-02; Dante Sonata's opening LH tremolo Eb-A-Eb, 5-3-1, 11.4-16.9 s;
  Hanon 60): the solved hand followed each strike - the wrist swung ~1.4 in toward every note, 6 times a second, and
  the idle fingers, keeping their places, flicked ~1 in against it (LH wrist path 24.6 in in 5.3 s, each finger
  ~28 in more relative to the wrist).
  - `_find_tremolos` (tremolos and trills, by strike groups): `TREM_MIN_NOTES` 6+ strikes at most `TREM_GAP_T` 0.3 s
    apart, repeating with one period p of 2-`TREM_PERIOD` 4 strikes - every key or chord is struck again p strikes
    later or was p before (so a note that moves on, the middle note going up a semitone, keeps it going), at least
    two different ones. A plain repeated note (p = 1), a scale, an arpeggio, Winter Wind's alternating line and
    Ocean's figures don't qualify. Pieces split by a stray chord (two notes landing together) within a period are
    joined; a tremolo whose lowest or highest key jumps by more than `TREM_JUMP` 4 semitones (Hanon 60 moving to a new
    position) starts again there, so the hold never straddles a move. Each cycle (any `TREM_PERIOD` strikes in a row)
    must fit in the hand: no wider than the thumb-little finger stretch plus `TREM_REACH_EXTRA` 1.25 white keys
    (v26.1.6: Ocean's repeated broken chords, 11-12 keys a cycle, were held still halfway between their notes -
    pressed tips up to 2.4 keys off; Hanon 60's tenths, 9 keys, are still tremolos).
    And (v26.1.21.SNAPSHOT-01) the drawn hand, held still, must reach every key of the widest cycle:
    `_chord_fits(cycle, TREM_SLACK_WK` 0.35 white keys more per key than a chord gets - rocking the forearm). Chopin
    Sonata No. 2 (MAESTRO 2013) 0:15.8-18.3 LH A#2-F3-(A#3+C#4)-F3, 5-3-(2+1)-3, a tenth (8.8 keys): within the
    planner's stretch + 1.25, so held still, and the little finger missed A#2 by up to 34 px, the thumb C#4 by
    10; now swaying, none off (Ninthie and default). Elsewhere only two other tremolos go (the sonata's RH 17:51.1,
    Bach MAESTRO 2006 LH 10:31.8), both of which had keys missed too (8 px; 18 px); Hanon 60, Dante, Ocean,
    Scarbo, Ballade 1, Polonaise, HR 10, Rachmaninoff unchanged.
  - `_hand_at`: averaged over +-`TREM_HOLD_T` 0.5 s from poses within the tremolo (`_hand_avg`), eased in and out
    inside it (`_trem_w`, so the hand is free by the next figure).
  - `_key_fix`: inside a tremolo every finger playing in its current cycle (`_trem_note`: its key from the hand's
    last / next `TREM_PERIOD` strikes, the nearer when they differ) counts as on its key throughout, so the fit
    doesn't pull the hand toward whichever finger is down at the moment.
  - Results: Dante LH 11.5-16.8 s wrist path 24.6 → 7.5 in, fingers' lateral path relative to the wrist ~28 → ~11 in;
    pressed tips > 0.3 key off in the tremolos of Dante, Hanon 60 and Winter Wind: 0 → 0 (max 0.3). Scales,
    arpeggios, Concerto No. 1, Winter Wind 20-30 s and Ocean: identical.
- **Fingertips on their keys, whole pieces** (v26.1.6): pressed fingertips more than a quarter key off their key at
  each strike (+10 ms), old -> new. Op. 25 No. 6 RH 4 -> 0, Dante LH 10 -> 0, Winter Wind LH 1 -> 0, HR10 LH 4 -> 0,
  Op. 25 No. 10 RH 4 -> 4 (worst 2.35 -> 0.63 key), Ocean RH 177 -> 80, LH 14 -> 13; Hanon 60 0 / 1, Ossia 4 / 0 unchanged. Left: Ocean's
  fastest arpeggios (fingerings that don't fit at the file's pace), HR10 RH's 14 fingered notes struck between
  back-to-back glissandos (the hand is in the glissando pose), and a thumb on two keys at once (0.63 off by this
  measure, which takes one of the two keys). A rule in `_solve_hand` letting the less important of two targets
  further apart than those fingers can span give way was tried and dropped: one note better.
- **A real hand's spread** (2026-10-02; from a photo of the author's hand stretched over the keys):
  - The span (`HandGeometry.span_units`, which sets `INCHES_PER_UNIT`) was measured with the thumb 50° and the
    little finger 22° out, so the hand was 27% bigger than its span says and never looked stretched. Now thumb 72°,
    little finger 45° (`_THUMB_MAX_ABD`, `_PINKY_MAX_ABD`), and the span view's index −22°, ring +8° - the middle
    three close together, as in the photo. The default hand's middle finger is 3.1 in (was 3.9).
  - Playing: `SPLAY_LIMIT_DEG` is the full stretch, for keys a finger holds or is about to strike; a finger in the air
    keeps `SPLAY_COMFORT_DEG` (the old limits), blended by `_key_weight` (`_splay_at(f, comp, stretch)`) - otherwise
    a little finger heading for a far key stuck straight out sideways.
  - Flattening (`_low(t)`): the smaller hand couldn't reach octaves from its usual height (knuckles above the keys,
    so a finger reaches ~3/4 of its length across). Held / struck keys spread `FLAT_SPAN_WK` 4.5-6.5 white keys
    (outermost) or more lower the knuckles by up to `FLAT_DROP` 0.6, as a pianist flattens the hand for an octave:
    in the reach ranges (solver, key fit, tip clamps) and in the drawn pose.
  - Pressed tips > 0.1 key off (old -> new): Op. 25 No. 10 0-20 s R 131 -> 127, L 160 -> 170; Dante 140-155 s
    R 28 -> 24, L 58 -> 53; Winter Wind 20-35 s 25 -> 23; demo R 1 -> 1, L 47 -> 37. Without flattening and the
    wider stretch: Op. 25 No. 10 R 942, Dante R 819. Arpeggios: the smaller hand turns a little more (C major RH
    turn rate 101 -> 121 deg/s); scale runs keep their glide (C major RH 3 octaves: 2 reversals, no crowded tips).
  - The thumb plays on its side: its nail is drawn narrow and along its outer edge, its knuckle creases on that side
    only (`skins.THUMB_SIDE`, `_thumb_out`).
- **Glissandos** (2026-10-02; glissando.py; Liszt, Hungarian Rhapsody No. 10, 259-289 s):
  - Behaviours (group "Glissandos"): `glissando` on/off (default on), `gliss_gap` 25-100 ms (50), `gliss_min` 3-16
    notes (6), `gliss_merge` 0.25-3 s (1.0).
  - Detection (`glissando.detect`): one hand's notes in playing order, all one colour, each the next key of that
    colour (`colour_index`), one direction, each at most `gliss_gap` after the one before, `gliss_min` or more.
    Performance MIDI is untidy in a real glissando, so a run may skip one key of its colour per step
    (`MAX_SKIP`), notes struck within `SAME_T` 12 ms are ordered the way the run goes, and loose ends (a slower
    note leading in, the last keys flicked past up to `TAIL_SKIP` 3 skipped ones, within `TAIL_GAP` 2x the gap)
    join the run. HR10: 27 glissandos, 479 notes; no other test MIDI has any.
  - Marked glissandos: `Note.gliss`, written as "Rg" / "Lg" markers by the editor's export; always slid, even with
    detection off (`glissando.find`).
  - Episodes (`glissando.episodes`): glissandos less than `gliss_merge` apart with no other note of the hand
    starting in between - the hand stays in the glissando pose through the break - unless the next one starts more
    than `MERGE_MAX_KEYS` 5 keys of its colour from where the last ended (`keys_between`), when the hand may go
    back to its rest position on the way (HR10: 17 episodes).
  - Travel to and from an episode keeps to the top speed. The finger pose takes no notice of glissandos, so it
    may be far from where one ends or begins; blending straight into it moved the hand up to 7.7 m/s (HR10 at
    263.8 s). Now `_gliss_travel` shifts the finger pose onto a follower path (`_gliss_follow`, cached per
    episode end): leaving, from where the glissando pose left the hand once its blend is done, chasing the finger
    pose at no more than `max_speed` with `GLISS_TRAVEL_ACC` 40 m/s² acceleration until back on it; arriving,
    the same worked backwards from where the next episode's blend begins. When the way back from one episode
    ends after the way into the next begins, `_gliss_across` moves the whole (blended) pose straight from one to
    the other over the gap (smootherstep, or a speed-capped trapezoid when that would be too fast).
    The chase has deadlines: back on the finger pose `KEY_FIX_T` before the hand's next fingered strike, and
    leaving it only once its last key before the glissando is let go (`_next_strike`, `_last_release`). When
    the chase can't make it (the follower lagged 2.5-6.7 in off the chords at HR10 267.25-271.5 s, "the hand
    misses its chords"), `_gliss_rush` moves the whole blended pose instead over all the time there is
    (`_gliss_rush_window`: from the glissando's end to `GLISS_ARRIVE_T` 0.03 s before the strike, or from the
    last release to the glissando's start), speed-capped where possible (`_travel_u`); when even that window is
    shorter than the blend, the plain blend is left alone. Straight across (`_gliss_across`) is only for gaps
    with nothing to play.
    `_gliss_w` also takes the stronger of two overlapping blends (a glissando starting while the last one is
    still fading out used to drop the last one: 20 m/s at 270.9 s). HR10 RH, 257-290 s: frames over 3 m/s 102 →
    13 (two at 3.1 / 3.8 m/s between glissandos with a chord in a tight gap; the rest inside glissandos where the recorded notes jump several keys in ~20 ms (the run's end flicks), which
    the contact follows exactly); pressed frames off the finger pose: 0.
  - Top speed inside and around glissandos (v26.1.5; found by scanning every joint at 60 fps through whole pieces,
    which the earlier checks skipped while fully in the glissando pose). `_gliss_schedule` times the glissando notes
    (`gliss_start`): as written, but a step further than the slide can go in its time - at `GLISS_SPEED_SHARE` 0.9
    of the top speed, `GLISS_EASE_PEAK` 1.5x for the eased steps where `_gliss_contact` turns round or pauses - is
    struck late, the run's later keys with it (HR10 261.32 s: a loose end 4 keys on in 18 ms, 1.7x -> 0.9x).
    `_gliss_paths`, `_gliss_end`, `_gliss_starts` and `performance` (`_gliss_performance`) use those times.
    `_speed_schedule` now reaches the first chord after a glissando from where it ended (`_gliss_exits`: the last
    key with finger 2 palm up, else the thumb), striking it late by up to `MAX_DELAY_T` (a chord 0.25-0.4 s after
    a glissando, far away: joints 1.3-3.15x -> 1.03x, the chord 0.08-0.23 s late), but never so late the hand
    can't let go `GLISS_RAMP_T` before the next glissando. `_gliss_rush` keeps off the neighbouring episode's way
    in or out (an arriving rush starting during the last one's blend-out snapped the wrist 34 px in a frame).
    HR10 changed in 58 notes, by at most 21 ms; no other test file changed. All joints over 105% of the top speed,
    whole pieces: none in Op. 25 No. 6, Dante, Winter Wind, Ocean, Ossia, Concerto, the Hanon; HR10 RH 4 frames
    at 270.0 s (knuckles 1.16x, the wrist at 0.99x: the hand turns back from the palm-up pose as it travels, and
    the palm-up wrist sits ~5 keys beyond where the key-range estimate puts it - a known limit).
  - `HandAnimator`: glissando notes are kept out of the fingering and the fingers' timeline (`gliss_ids`; no
    finger, `finger_for` None, `is_gliss`) and added to `performance` at their scheduled times (`gliss_start`).
  - Pose (`_gliss_pose`, blended with the finger pose by `_blend_pose` over `GLISS_RAMP_T` 0.15 s), after a photo
    of the author's hand: the hand flat and turned over, palm up (`GLISS_ROLL_DEG` 180°, turning over as it blends
    in so the point-by-point blend never folds the hand flat), the fingers straight and side by side (knuckles
    drawn in by `GLISS_SQUEEZE`, `GLISS_FINGER_DIR`), the thumb tucked in along the index (`GLISS_THUMB_TIP`);
    tipped down `GLISS_PITCH_DEG` 8° and turned `GLISS_YAW_DEG` 70° so the fingers trail the way it slides (the
    forearm turns `GLISS_ARM_SHARE` 0.6 of that). The backs of the index and middle fingertips - the nails - rest
    on the keys at the contact point (no part of a finger below them) - `GLISS_WHITE_IN` 0.8 in up a white key,
    `GLISS_BLACK_IN` 0.5 in into a black one - which follows the notes (`_gliss_contact`; through a break it travels
    and turns round, eased). Only the thumb's nail is drawn (`struct["nail_hide"]` = fingers 2-5, kept once a blend
    is a third of the way in; `skins._draw_cartoon`). The bones are in the same order as `_finger_pose`'s, so the
    two blend point by point. That is for sliding toward the little finger (RH up, LH down). Toward the thumb
    (RH down, LH up) it is the thumb method, after a photo: palm down, fingers 2-5 curled into a fist with the
    middle joints down on the keys (`GLISS_CURL`), the thumb straight along the fist (`GLISS_THUMB_DIR`), the
    hand turned so the thumb lies along the keys, tipped down `GLISS_THUMB_PITCH_DEG` 4°, the thumb's nail on
    the contact point - up to `GLISS_THUMB_IN` 2.0 in up a white key (no further than the black keys' front), so
    the fist's knuckles are over the keys, but pulled back so the fist's furthest knuckle stays `GLISS_FIST_CLEAR`
    0.45 in short of the black keys' front (it collided with them otherwise). The thumb's nail is drawn flush with the thumb's
    outer edge (`struct["thumb_edge"]`, `skins.THUMB_EDGE`) to show it on the keys. The forearm
    leans `GLISS_THUMB_ARM_DEG` 18° from straight up the keys toward the way the hand slides (the elbow trailing,
    as if pushing the thumb along; replacing the shoulder's natural lean, which put the right arm the other way
    at the low end).
    Palm up, the skin packs fingers 2-5 flush side by side, joint by joint, one outline width apart
    (`struct["flush"]`, `skins._flush`, using the skin's finger widths), and the thumb is tucked across the palm
    below the knuckles (`GLISS_THUMB_TIP`, bending on the palm's side), drawn with its own outline over the palm;
    its nail, underneath, shows as a sliver along its edge toward the fingers (`skins._thumb_sliver`,
    `THUMB_SLIVER`). Both are one family
    (u = smoothed (d+1)/2 of `_gliss_contact`'s direction d), so turning round inside an episode morphs from one
    to the other. Palm up, `struct["palm_up"]` is set and the cartoon skin draws the heart, head and life lines
    (`skins._palm_lines`, quadratic curves in palm coordinates between the index/little knuckles and the wrist
    sides - the wrist sides swapped when the hand is turned over, as the forearm isn't) instead of the back's web
    crease. (Tried first: the hand rolled 78° onto its side with straight fingers; then the fingertips and thumb
    pinched to one point - the thumb's occlusion couldn't be drawn well.)
  - Player and editor show "g" for a glissando note; the editor marks / unmarks a selection that passes
    `glissando.is_string` (right-click "Glissando" / "Not a glissando", or G).
- **Chromatic runs without twitching** (v26.1.14; Chopin Ballade No. 1, RH upward chromatic scale at 7:58,
  1-3 with 1-2-3 at E-F-F# and B-C-C#): the index (and middle) finger stopped and hopped on, or stepped back,
  several times. Its smoothed path (`_smooth_tip_grid` looks ahead) ran into the middle finger, still holding the
  key before, and `_separate` held it back until that key let go - then let it jump in one frame.
  - `_blocked_until(f, i)` (cached in `_prep_cache`): when a finger 2-5 leaves note i, the latest end of the keys
    held, in that time, by the fingers on the side it is heading for, short of its next key. `_prep_window` starts
    the trip no earlier (and still at least `STRIKE_MIN_T` before the note): the finger waits beside its neighbour,
    then goes.
  - `_separate` pushes by mobility: a pressing finger or one fixed on its key (`_key_weight`) doesn't give way, a
    free one does, in proportion, instead of half each.
  - `_shaped_rests` blends its exceptions (the thumb past the index, a finger the thumb is passing) in over half a
    white key instead of switching them on and off.
  - Results (direction reversals > 3 px per frame, at 60 fps): the 7:58 scale index/middle 4/4 → 0/0; a synthetic
    1-3 chromatic scale at 60 ms a note 5/6 → 0/0 (test); the whole Ballade RH 2: 58 → 49, 3: 30 → 25, LH unchanged.
- **Chromatic scales, octaves and runs that join** (v26.1.15; Ballade No. 1: RH chromatic scales at 5:25, 5:29
  and 7:58, chromatic octaves in both hands at 8:30):
  - The index still stepped back each time it let go of a key next to the middle finger's (C next to C#): `_separate`
    wanted `TIP_GAP_WK` between them, more than the keys are apart, so it pushed the freed finger back, and let
    it spring forward when the middle finger lifted. Next to a finger on its key, a free one now keeps no further off
    than its own last or next key does (`_near_keys_x`; keys on the far side ignored - played before the hand moved
    on), never nearer than `TIP_GAP_MIN_WK` 0.4.
  - Fingers' first keys too: `_blocked_until` covers a finger's first note (neighbours' keys up to
    `PREP_LOOKBACK_T` 2 s back, any neighbour on the target's far side in the way).
  - A held key that a later chord's finger has to cross (`(g > f) != (vm > vn)`, or out of reach) is let go early
    for every chord struck while it is held, not only the next one: in a 1-3 scale the middle finger's legato G#
    overlapped the index's A# after the thumb's A (2 over 3); with no time left it hovered, then jumped 45 px.
  - `_find_runs` also takes octaves and double notes: groups of the same size (up to two notes) whose notes all
    move together by the same step. Chromatic octaves 1-4 / 1-5 turned the hand ~11° every octave (one fit per
    shape) and stepped the wrist back.
  - In a run `_key_fix` weighs a turn `RUN_TURN_STIFF` 3 times as much: it reaches the keys by moving the hand.
  - Results (fingertip direction changes over 2-3 px per frame, still frames between ignored; total turning; v26.1.14
    → now): 7:58-8:01 26 → 0, 108° → 49°; 5:25 4 → 3, 25° → 17°; 5:29 13 → 8, 49° → 38°; RH octaves 162° → 99°
    (wrist path / distance 1.32 → 1.15); LH octaves 116° → 64°. Op. 25 No. 6 RH turning -24%, Op. 25 No. 10 LH
    -9%. Synthetic 1-3 chromatic scale: index 6 → 0 (test). Top speed and fingertips on keys unchanged (Concerto,
    Dante, Ballade).
- **Linked tendons of fingers 3, 4 and 5** (v26.1.18.SNAPSHOT-01; the author's rules): 3 curving down takes 4
  with it, 4 takes 3, and 5 takes 3 and 4 - unless the follower is reaching for a key of its own. In
  `_tips_at`, after the targets and before `_limit_tip`, `_tendon_pull` lowers a follower's tip height by
  `tendon_link` (pianist behaviour, default 0.6) x how far down its leader is (0 at its hover height,
  `_hover`, 1 at the key tops; the deepest leader counts) x how free it is (1 - `_reaching`: 1 while pressing,
  rising with its trip to the next key, `_travel`, 1 from the strike on) - toward `TENDON_FLOOR_IN` 0.15 in
  above the key tops, never onto them. Only heights change. A finger repeating one key at the default: its
  follower's tip from 0.54 in down to 0.31 in (0.38 on average); 2, and 5 when 3 or 4 leads, untouched (tests).
- **The thumb under the hand stays hidden** (v26.1.14): drawn lower than the palm, the thumb passing under was
  still seen between the fingers (the palm covers up to the knuckles only). `skins._tuck_zone`: palm down, the
  thumb below the palm and some of it beyond the knuckle line between the index's outer edge and the little
  finger's (a quad reaching 6 in toward the tips). There `_draw_tucked` shows the hand drawn again without its
  thumb (`_Hand.hide_thumb`) over a copy of what was under the hand (`_Pen` takes an origin; soft edges drawn onto
  a see-through layer left see-through rings, so the copy is opaque), masked to the zone; outside it the whole
  hand. The thumb's shadow is left out too (it is in the hand's own). Cost: ~2.6 ms on such frames (1920x1080).
- Checks: Hanon off-key ≈ 0.1%. Presto Chopin RH ≈ 10% off-centre frames: an animation speed limit, not fingering.

## Tests
- `pytest` from the repository root (`pip install -r requirements-dev.txt` first).
- `tests/conftest.py` makes pygame headless (SDL dummy video/audio drivers) and points `pianist.FOLDER` at a temporary folder, so tests never touch your saved pianists.
- `tests/test_core.py` covers loading, pedal switches, scale fingering, thumb/pinky pairs, given fingers, hand poses, crossings, bounce and tremolo detection.
- `tests/test_ui.py` drives the menu, player, studio and the editor's sequential fingering mode with scripted key events.
- Only the three small MIDIs in `MIDIs/` are tracked; the rest of your MIDI collection, the PIG dataset, score PDFs and skin reference images stay local (see `.gitignore`).
- Benchmarks that need local data:
  - `python pig_eval.py <FingeringFiles folder>` - match rates against the PIG annotators.
  - `python learn_weights.py <FingeringFiles folder>` - re-tunes the planner weights on PIG pieces 031-150.
- Earlier development ran in a cloud sandbox with stub versions of pygame and pretty_midi; the scripts named in older notes below (`evalh.py`, `corpus_check.py`, `e2e_*.py`, ...) were not carried into the repository.

## Next
- Fingering:
  - Melody over accompaniment in one hand (outer fingers for the top voice, e.g. Op. 10 No. 2's chromatic line with 3-4-5) when the chord notes aren't held in the MIDI.
  - More figure types: broken-chord patterns, tremolos, double-sixth scales, octave scales with legato fingering.
  - Rolled chords wider than the hand (fingering/animation side).
- Animation: faster reshaping in presto passages.

## The single-file build (build.py, paths.py, v26.1.11)
- `python build.py` runs Nuitka `--onefile` on `main.py` -> `dist/Hand-thesia.exe` (`.bin` elsewhere). Options:
  the tk-inter plugin (file dialogs; skipped with a warning when the building Python has no tkinter),
  `CHANGELOG.md` and `assets/icon.png` as data files, `pig_eval` / `learn_weights` / tests not followed, pytest
  and setuptools left out, pretty_midi's unused soundfont (`*.sf2`, 6 MB) left out, Windows console disabled
  (`--console`: forced), the icon from `assets/icon.ico`, product and file versions from `VERSION`
  (`v26.1.11` -> `26.1.11.0`). `--onefile-tempdir-spec={CACHE_DIR}/Hand-thesia/{VERSION}`: unpacked once per
  version and reused (a ~1 s start), not to a fresh temp folder each launch.
- Tcl/Tk (v26.1.12): Nuitka's tk-inter plugin only looks for the script libraries in the usual folders
  (`<prefix>\tcl\tcl<version>\init.tcl` or a zip beside it). The python.org Python 3.14.8 for Windows failed
  with "Could not find Tcl": Tcl/Tk 9 keep the library inside the DLL (`info library` is `//zipfs:/...`).
  `build.tcl_tk_options()` runs `build.py --probe-tcl-tk` in a subprocess of the building Python: Tcl's
  `info library` and Tk's `tk_library` (Tk opens a hidden window; with no display, the folder beside Tcl's,
  `tcl8.6` -> `tk8.6`), a `//zipfs:` one copied out with Tcl's `file copy` to `build/tcl-library/{tcl,tk}`,
  each passed as `--tcl-library-dir` / `--tk-library-dir` once it holds `init.tcl` / `tk.tcl`. Checked on
  Linux with Tcl/Tk 8.6 (the plugin bundles 227 + 88 files; the compiled program opens its "Open MIDI file"
  dialog under Xvfb); the copy-out branch is tested with a stand-in interpreter (no Tcl 9 here).
- `paths.py`: `COMPILED` (Nuitka's `__compiled__`), `RESOURCE_DIR` (beside the modules: bundled, read-only),
  `DATA_DIR` (from source the same folder, so `pianists/` is where it always was; compiled, a `pianists` folder
  beside the .exe if one exists - portable - else `%APPDATA%\Hand-thesia`, `$XDG_DATA_HOME/hand-thesia`
  elsewhere). `pianist.FOLDER` and the changelog-seen marker live under `DATA_DIR`. A folder from before the
  rename to Hand-thesia (v26.1.16; `Piano Animator`, `piano-animator`) is moved to the new name the first time,
  unless the new one exists; if the move fails, the old folder is used.
- `main.py`: compiled and with no console (stdout missing or not a terminal), output goes to
  `DATA_DIR/hand-thesia.log` (started afresh past 1 MB, a header per launch); an uncaught error is logged with
  its traceback and shown in a tkinter message box naming the log, exit code 1. The window icon is
  `assets/icon.png`; `PYGAME_HIDE_SUPPORT_PROMPT` hides pygame's banner; `--version`.
- Checked by building on Linux (Nuitka 4.2.2, gcc; ~4 min, 27 MB): run from another folder it renders the player
  (`--screenshot`), unpacks to the cache folder, logs to the data folder, honours a portable `pianists` folder, and
  logs a forced crash. The Windows build uses the same options plus the icon and console flags.

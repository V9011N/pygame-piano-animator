# CLAUDE.md

Guide for working on this repository with Claude Code. Detailed design notes (algorithms,
constants, measured results) are in `docs/ARCHITECTURE.md` - read the relevant section before
changing a subsystem, and update it when you change behaviour.

## What this is

A pygame app that plays MIDI files (and MusicXML scores, read as MIDI) as falling notes above an 88-key keyboard, with
procedurally animated hands (seen from above) whose fingering is planned automatically, plus a
fingering editor (a piano-roll MIDI editor, the `miditool` package) and a pianist/hand editor. Flat
module layout at the repository root, modules importing each other by name - except the editor,
a package with relative imports that uses the root modules by name.

## Run

```bash
pip install -r requirements.txt
python main.py [song.mid | score.mxl] [--edit] [--no-sound] [--speed X] [--screenshot out.png --at SECONDS]
```

`--screenshot` renders one frame and exits - useful for checking visual changes without a
window (combine with `SDL_VIDEODRIVER=dummy`).

## Test

```bash
pip install -r requirements-dev.txt
pytest
```

Headless (SDL dummy drivers); `tests/conftest.py` redirects `pianist.FOLDER` and `paths.DATA_DIR` (so the
cache: the transcription model, transcriptions) to a temp dir.
Add a test for new behaviour where it can be checked numerically (fingering results, detected
gestures, editor state after scripted keys). Keep tests fast and free of local data.

## Modules

| File | Role |
|---|---|
| `main.py` | `App` (window, synth, mode switching, frame clock, performance overlay, `open_recent`, `open_file`: a MIDI Editor project to the editor, anything else to play), `MainMenu` (+ `RecentView`), `Visualizer` (falling notes) |
| `app_settings.py` | `SettingsScreen`: keyboard position (dragged; `common.set_keyboard_place`), keyboard type, frame rate cap (`App.set_fps_cap`), performance overlay, soundfont (`App.set_soundfont`), font (`App.set_font`, `FontPicker`) |
| `sf_synth.py` | A chosen soundfont: `SoundfontOut` (MidiOut's interface, the pedals played here) driving `sf2.Synth` in a process of its own (`_player_process`, `RemoteSynth` over a pipe), `MixerStream` (its sound through pygame's mixer), `make_synth` (falls back to the system synth) |
| `sf2.py` | The built-in SoundFont player (.sf2 / .sf3) in numpy: zones, loops, volume envelope; no compiled package |
| `audio_sync.py` | Synced recordings: `SyncAudio` (decode - or samples `decode_for_mixer` made with ffmpeg -, waveform peaks, play from any point streamed in pieces by a thread under `MIXER_LOCK`, `offset`), `PlaybackSetup` (default sound or sync; speed, then the audio file, length-checked) |
| `common.py` | Shared UI and playback: colours, `bottom_layout` (keyboard placement), `Keyboard` (realistic or equal keys, `key_style`), `MidiOut`, `Performance`, `Transport`, dialogs, buttons, sliders, `VolumeSlider`, `draw_tooltip`, `run_busy` (a job in a worker thread behind a progress bar) |
| `video_export.py` | The player's "Export video": `VideoExport` (frames via `Visualizer.render_video_frame` piped to ffmpeg from imageio-ffmpeg, the sound rendered offline or cut from a synced recording, muxed; run in steps with Cancel) |
| `recent.py` | The main menu's Recent list: the last five setups launched (play with soundfont / recording + speed, or edit), in settings.json |
| `progress.py` | How far a long job has got: `report(frac)` from deep loops, nested `stage(lo, hi)` |
| `midi_loader.py` | `MidiSong` / `Note`, MIDI + PIG loading (a MusicXML score through `musicxml`: `load_song` → `load_score`), hand assignment, fingering markers, `save_fingered_midi`, `pedal_switches` |
| `musicxml.py` | MusicXML scores (MuseScore's `.mxl`, `.musicxml`, `.xml`) as the MIDI file they play as (`midi_bytes`; no pygame): `read` (exact positions in quarters; velocity-0 notes silent), `play` (repeats and jumps - `play_order` -, ties, graces, rolls, tremolos, ornaments - `_ornaments`: trills, mordents, turns, not where the score plays them out already, `_written_out` -, tempo, dynamics, pedal), the hands by each voice's home staff (`_hands`), the score's fingering as `F<n>` markers, `to_midi` |
| `hand_split.py` | Beam search that splits single-track MIDI into hands |
| `fingering.py` | Fingering planner (beam search over chord states, cost weights, `LEARNED_W`, one finger on neighbouring keys - `cluster_shape`, smudges, `score_fingering`) |
| `glissando.py` | Glissando detection (strings of next-door white or black keys), marked glissandos (`Note.gliss`), episodes |
| `figures.py` | Figure recognition (scales, arpeggios, chromatic, octaves, repeated notes, trills, double notes) feeding the planner |
| `hands.py` | `HandGeometry`, `HandAnimator` (per-hand IK, crossings, rolled chords, wrist gestures), hand-crossing layering, skeleton drawing, `build_hands` / `load_with_hands` |
| `skins.py` | Skinned hand drawing (cartoon, gloves, robot) from the pose structure |
| `pianist.py` | `Pianist` model (anatomy, behaviour settings, skin), storage in `pianists/` |
| `hand_editor.py` | "Pianists & hands" studio (browser, overview - with fingers curled by the wheel, `hands.bend_chain` - anatomy, behaviour pages) |
| `miditool/` | The fingering editor (from MIDI Tool): a piano-roll MIDI editor - notes, velocity / pedal / tempo lanes, tempo ramps and bake, combining files, fingering profiles, imposing a perfect source, syncing to a recording, `.miditool` projects, lossless SMF round trip. Its modules below |
| `miditool/app.py` | `EditorMode` (a mode of `main.App`: `App.edit`): top bar (+ `common.VolumeSlider`, Menu), status line, files, dialogs, impose and sync jobs (`choose_sync`: Transcribe or Quick, the model's download asked first - `ask_model`; `start_sync`, how far it has got - `jobs.Progress` - and Esc; a recording's sound loaded in a thread, `play_with_recording`: the player with `back_to` the editor - `resume`); `settle` (tests, screenshots); `shared_jobs` (one set of worker processes for the app, stopped by `App.close`) |
| `miditool/hands_panel.py`, `handsjob.py` | `HandsPanel`: the keyboard and animated hands under the roll (built from the notes, their fingering and the suggestions by `handsjob.build` in a worker process, sent back as a stream of small pickles sharing one memo - `pack` - and taken in a little each frame in its spare time - `Loader`, `HandsPanel.background` - the old hands let go of the same way, `hands.retire_hands`; `live_poses` - `patient` while paused - / `hands_waiting` / `prepare_hands` like the player), hidden and shown by a translucent arrow or H (app setting `editor_hands`) |
| `miditool/editor.py`, `render.py`, `lanes.py`, `fingering_ui.py`, `compare.py`, `syncview.py`, `view.py` | The roll: `Editor` (layout, input, editing, selection, clipboard) with its mixins - drawing, the lanes, fingering (menus, sequential mode, `sugg` from `fingerjob`), the impose review, a synced recording (its bar, the waveform strip with the heat map, ◀ ▶, Apply, snapping to its attacks); `Axis` (eased scroll / zoom) |
| `miditool/document.py`, `smf.py`, `timing.py`, `tempo.py`, `combine.py`, `project.py` | `Document` (notes with their fingering marker, every other event kept; transactions + undo; `export` verified by reading back; `from_song`; `from_file` - a score through `file_midi`), lossless SMF, tempo / meter maps, tempo keyframes and ramps, overlay / append, project files |
| `miditool/fingerjob.py`, `profiles.py`, `jobs.py`, `impose.py`, `cleaner/`, `aligner.py`, `transcriber.py`, `recording.py` | Worker-process jobs (no pygame): the planner on plain data (`suggest`, `resolve`, `difficulty`), fingering profiles (`ProfileStore` in `pianists/fingering profiles`; a profile goes on top of the active pianist, `planner_input` / `prepare`), the pool (`INLINE` for tests; `Progress`: a file a long job reports to, deleted to stop it), impose (the Human MIDI Cleaner's alignment and plan), syncing to a recording (the Sheet Music Animator's aligner, `sync_job`: decoded by imageio-ffmpeg, DTW, onsets snapped to attacks - a recording made from the MIDI held to its timing -, confidence; refused below `REJECT_BELOW` 65%; or to its transcription, `heard=`: what Kong et al.'s piano transcription model hears - `transcriber`, the model in numpy, its checkpoint downloaded on the user's say-so and read without unpickling code, transcriptions kept in `paths.cache_dir()`) and its model (`SyncSession`: the review's map between ticks and the recording's seconds, applying it - `rewrite_tempo` / `move_to_recording` -, projects) |
| `miditool/playback.py`, `widgets.py`, `theme.py`, `helpview.py`, `filedialogs.py` | `Player` through `HostOut` (Hand-thesia's synth: hand channels, pedals) - or following a synced recording's clock (`start(..., sync=)`, the synth silent) -, the editor's widgets, colours and `px()` (fonts via `common.ui_font`), the F1 page, tkinter dialogs |
| `paths.py` | Where bundled files are (`resource()`) and where the user's data goes (`DATA_DIR`: beside the code from source; `%APPDATA%\Hand-thesia` or a portable `pianists` folder beside the .exe when compiled); what can be had again (`cache_dir()`: `cache/` beside the data, or `%LOCALAPPDATA%\Hand-thesia` compiled) |
| `build.py` | Nuitka single-file build (`dist/Hand-thesia.exe`); `requirements-build.txt`, `assets/` (icon, from `tools/make_icon.py`) |
| `version.py` | `VERSION` (`vYY.MAJOR.MINOR`, e.g. `v26.1.0`), shown in the window title and bottom-left corner |
| `anim_check.py` | Does the drawn hand match what's played: `check_song` (notes with no finger, tips pulled onto / off their keys, late strikes; anatomy / speed / solver) |
| `tools/maestro_check.py` | `anim_check` over every MIDI file in a folder (the MAESTRO dataset, renamed files + rename map), in parallel, resumable, live progress; report.md + incidents.csv |
| `tools/maestro_diff.py` | Two maestro_check runs compared: incidents fixed / new / still there, counted by pattern (coarse: hand, category, what; fine: + keys, register, size, fingers) |
| `tools/editor_check.py` | Every MIDI file in a folder opened in the fingering editor offscreen and worked through like a user (view, hover, zoom, whole piece, scroll, play, scrub, fingering, dragging notes and lane values, tempo, select all, draw, sequential fingering, hiding the hands), frame by frame: each situation's typical frame against the files' sizes (what grows with the document), slow frames with the functions and document caches they were spent on; report.md + slow_frames.csv |
| `tools/perf_check.py` | Every MIDI file in a folder played through the player offscreen, frame by frame (hands only, or `--draw` whole frames; spare time to `Visualizer.idle` as `App.run`), plus load and seek times: hitches grouped into stalls with their song times and the functions they were spent on; report.md + stalls.csv |
| `tools/regress.py` | A round's checks with history: tests, PIG test split (`pig_eval.TEST`, `summary`), Hanon vs the book, a MAESTRO bench sample vs a baseline run (runs/history.jsonl) |
| `pig_eval.py`, `learn_weights.py` | PIG benchmark and weight tuning (need the dataset locally) |

## Conventions and gotchas

- The left hand is solved as a mirrored right hand (`fingering.mirror_pitch`, about D4); the
  keyboard pattern is symmetric about D, so white/black properties survive mirroring.
- Behaviour settings live in `pianist.BEHAVIORS`; the studio's behaviour page lists them
  automatically. Read them with `Pianist.b(key)` (e.g. `p.b("wrist_bounce")`) so older pianist files get defaults.
- Load songs through `App._load` (or `run_busy` + `hands.load_with_hands`): it plans the hands in a worker
  thread behind a progress bar. Never touch the display from the job.
- Call `hands.pair_hands` on the animators whenever you build them: an idle hand moves out of the playing
  hand's way (`HandAnimator._placed_at`), and `crossing_episodes` assumes it does.
- The fingering editor works on a `miditool.document.Document` (ticks; seconds only through `doc.tempo_map()`),
  not a `MidiSong`: every edit inside `doc.begin(label)` / `doc.commit()` and through `note_with` / `put_note`, so a
  note's fingering (written as its marker right before its note-on) survives every export - `Document.export`
  refuses a file that doesn't read back the same. Never change a note's fingering automatically: the planner's
  suggestions stay in `Editor.sugg` until applied. A `miditool.document.Note` is a tuple of its fields
  (`NOTE_FIELDS`; a frozen dataclass until v26.1.22.SNAPSHOT-05): equal and hashed by value, never changed in place -
  but `isinstance(n, tuple)` is true of it, and numpy makes a list of them into a table (take their fields).
- The editor's hands (`miditool/hands_panel.py`) are rebuilt from the document whenever its notes, timing,
  fingering, suggestions or the active pianist change (`HandsPanel._key`), in a worker process (`handsjob.build`:
  a thread of the app's own would slow every frame while it ran); the suggestions come from `fingerjob.suggest` in
  one too (`jobs.py`, "spawn") - keep pygame drawing out of `fingerjob`, `handsjob`, `profiles`, `impose`, `cleaner`,
  `aligner`, `transcriber`, `recording`,
  and keep every script that opens the editor under `if __name__ == "__main__":`. Tests run the jobs inline
  (`conftest`: `jobs.INLINE`); `EditorMode.settle()` waits for the fingering and the hands. The editor freezes the
  garbage collector after every edit (`hands.retire_hands`' `gc.freeze`): leave nothing in a reference cycle
  (`handsjob.Loader`: no bound methods on its unpickler, `close` one given up) - it'd be kept until the editor is
  left.
- A recording synced in the editor (`recording.SyncSession`) is reviewed before anything changes; applying it is
  one step that also sets `Document.recording` (`set_recording`: (session, way, offset)), so undo takes the sync back
  to the review and redo applies it again - keep that record changing only inside a step. The session maps the
  document's ticks to the recording's seconds both ways (`rec_at` / `tick_at`: through the alignment in review,
  `offset + seconds` applied); the waveform strip, playback (`Player.start(..., sync=)`), ◀ ▶ and snapping all go
  through it. Anything that closes or reopens pygame's mixer holds `audio_sync.MIXER_LOCK` (`ensure_mixer` does):
  `SyncAudio` streams from a thread under it (pygame quitting stops the streams first, `_stop_streams`).
- `HandAnimator` pickles (the editor's hands come back from the worker): many of its tables are keyed by
  `id(note)`, and `__setstate__` (a plain pickle) or `handsjob.Loader._rekey` (the editor's stream) keys them again
  by the unpickled notes' ids (`_remap_ids`: top-level dicts and sets). Keep anything you add that holds ids at the
  top level of the animator, and no lambdas on it (`same_pitch`). A table over the whole song the hands make the
  first time they're drawn belongs in `song_tables` (made in the worker, not in the editor's frame).
- The editor's frames must cost what's on the screen, not the whole document - a performance has 25,000 notes and
  70,000 pedal events, a piano-midi.de file thousands of tempo changes. Every note change goes through `put_note` /
  `remove_note` / undo so the note index is patched (`NoteIndex.patched`, `_touched_notes(ids)`), not made anew;
  derive per-frame things from cached data keyed by the narrowest revision (`pedals_rev`, `timing_rev`,
  `names_rev`...), never loop over all notes or events in a frame. Change many notes at once with `notes_with` /
  `notes_moved` / `notes_retimed` and `put_notes` / `move_notes` / `remove_notes` (one by one through `note_with`,
  25,000 took 250 ms; a move shifts the index, `NoteIndex.shifted`; a resize sets its fields, `put_notes(...,
  fields)`), the garbage collector held off meanwhile (`document._bulk`); what goes to the planner and the hands
  comes as columns from the index (`planner_columns`: add a note field they need to `INDEX_FIELDS`). Check a change
  with `tools/editor_check.py`.
- A drawn finger never points up past its knuckle or rears its knuckle up (`TIP_BELOW_KNUCKLE`, `solve_chain`'s
  `lift_max`), and a chord is rolled when the drawn hand can't hold it (`HandAnimator._chord_fits` decides near the planner's spans,
  either side).
- One finger may hold neighbouring keys (`fingering.cluster_shape`: white + black, two whites, white-black-white;
  two blacks only for the thumb) - a smudge is played by its note's finger. `HandAnimator.pair_key` maps each note of
  such a run to the keys it aims at, `cluster_key` to the keys it holds as one (`_mates`, `_unify_clusters`). A finger
  slipping onto the key beside its note (`fingering.find_slips`) isn't planned: the slip takes its note's finger
  (`plan_with_slips`), which slides over when it sounds.
- Strict key contact: a finger holding a key has its tip on it (`_finger_pose` clamps it into `_key_box`, then
  `_settle_on_keys` shifts the whole hand if the bones fall short); what can't be is logged with its time in the file,
  as are notes with no finger (`HandAnimator.unplaced`). Check a change with `anim_check` / `tools/maestro_check.py`.
- Hands crossing: the crosser goes over (`crossing_episodes`); hands interlocked (trilling on top of each other) lie
  by depth instead - the one playing further in (black keys) on top - and the layers never flip for a blip, nor
  swap while the hands overlap (`_layer_top` settles each stretch of contact ahead, from the notes).
- Nothing in a hand moves faster than the pianist's top speed (`max_speed`): the hand split, the
  fingering, the timeline (`HandAnimator._speed_schedule`) and the drawn motion all keep to it.
- Audio (and every lit key or note) follows the hands' performance (`HandAnimator.performance`),
  not the raw MIDI note times - keys let go early or struck late to keep to the top speed; pedals are sent as switches (`MidiSong.controls`), raw values kept in `raw_controls`.
- On screen the hands are drawn through `hands.live_poses`: quick (`HandAnimator.pose(quick=True)`) while the song
  is scrubbed (the work ahead, `idle`, pauses) or after a jump until the exact pose is worked out (`exact_ready`;
  `prepare` builds it a step at a time), then blended in and exact from then on - an exact pose straight after a
  jump costs 200+ ms. Meanwhile the song waits (`hands_waiting`: the player's and editor's clocks, a synced
  recording): played on, the quick pose would stand in for the motion. Videos and `anim_check` call `pose`: exact.
- What a video records is `Visualizer._draw_scene` - draw anything new for the screen only (controls, hints)
  in `render`, not there.
- The frame clock is capped (`MAX_FRAME_DT`) so slow loads never jump the song ahead. With a synced
  recording the player's clock follows the wall clock instead (audio heard at song time t:
  `offset + t / speed`), and the synth is muted.
- A fingering profile (the editor's Fingering… window) is the active pianist with some behaviour choices and figure
  firmness on top (`miditool.profiles.planner_pianist`); "Default" is the active pianist as it is. Planner calls in the
  app's own process (`fingering_ui._resolve`) put the planner back on the active pianist after (`restore_host`).
- Every fingering weight is user-tunable per pianist (`fingering.FINE_TUNE`, `Pianist.weights`, applied last by
  `apply_pianist`): add any new weight to `FINE_TUNE` (a test checks).
- Keep the fingering planner deterministic; check changes against the PIG test split
  (`pig_eval.py`) and Hanon when you have the data - see `docs/ARCHITECTURE.md` for the
  current numbers.
- Versions and the changelog are the author's call (from `v26.1.18.SNAPSHOT-01`): don't change
  `version.py` or `CHANGELOG.md` unless the prompt says what to set. **Before committing, if the prompt
  didn't give the version (and whether to add a changelog entry), ask for it - don't guess.** Formats:
  `vYY.MAJOR.MINOR`, `vYY.MAJOR.MINOR.SNAPSHOT-NN` or a named build like `vYY.MAJOR.MINOR.MAESTRO-TESTING` (older: `vYYYY.MM.DD.HHMM` commit times); changelog
  entries `## <version> - title` with user-facing bullets, newest first (the main menu's "What's new";
  it glows when the top entry changes, not the version). Keep entries as general as possible: never name
  the pieces, files, recordings, datasets or other media used to find or develop a fix or feature (no
  titles, timestamps or per-piece numbers - those belong in `docs/ARCHITECTURE.md`).
- The app is also shipped as one compiled .exe (`build.py`): read bundled files through `paths.resource()` and
  add any new one to `build.py`'s `--include-data-files`; keep the user's files under `paths.DATA_DIR`
  (`pianist.FOLDER`), never beside the modules (compiled, that's a cache folder). No console then: `print`
  goes to `paths.log_path()`.
- A chosen soundfont plays in a process of its own (`sf_synth._player_process`, multiprocessing "spawn"),
  which imports `main.py` again: keep `main.py`'s top level free of side effects (everything under
  `if __name__ == "__main__":`).
- A MusicXML score is read as the MIDI file it plays as (`musicxml.midi_bytes`): the player through
  `midi_loader.load_song` (`load_score`), the editor and Impose through `miditool.document.file_midi` - so what a
  score should bring into the app goes into that MIDI file (the hands as the tracks "Right hand" / "Left hand",
  fingering as `F<n>` markers), not around it. Nothing writes back to a score: the editor's document keeps it as
  `path` for its name, saves projects and exports .mid. `ScoreError` (a ValueError) says why a file can't be read.
  Check a change on real scores (MuseScore 1-4 exports) and in `tests/test_musicxml.py` (scores written in the test).
- Fonts: always `common.ui_font(size, bold)` (or the `fonts` dict from `load_fonts`), never
  `pygame.font.SysFont` - the bundled typeface (assets/fonts, OFL) looks the same on every system, unless the
  user chose another (Settings > Font, `common.set_font_choice`; characters it lacks are borrowed from the bundled
  one, `FallbackFont`). Text must fit any font: shorten with `fit_text`. pygame won't draw a NUL character (MIDI
  track names often end in one): `ui_font`'s fonts (`UIFont`) leave it out, and text read from a file for showing
  goes through `miditool.document.display_text`.
- Don't commit third-party data (MIDI collections, PIG files, PDFs, reference images) or
  personal `pianists/` files; `.gitignore` covers them.
- The transcription model (`miditool/transcriber.py`, 172 MB, CC BY 4.0) is never bundled or committed: it's
  downloaded into `paths.cache_dir()` only when the user agrees (the editor asks, naming its size and source), its
  MD5 checked. It's a PyTorch checkpoint, a pickle: read it only through `read_checkpoint` (tensors only - never
  `pickle.load` or `torch.load`), and keep the app free of PyTorch (the network runs in numpy; check a change to
  it against `tests/test_miditool_transcriber.py`'s plain network and, with the model, against PyTorch).
- Windows is the main target (the author's machine); paths go through `os.path`, and file
  dialogs use tkinter.

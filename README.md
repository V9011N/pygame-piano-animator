# Hand-thesia - Animated Hands for Piano

[![Ask DeepWiki](https://deepwiki.com/badge.svg)](https://deepwiki.com/V9011N/pygame-piano-animator)

What if Synthesia had nice lively hands to go along with those falling notes? Well look no further!

Hand-thesia reads MIDI files (and MusicXML scores, such as MuseScore's .mxl) and animates, in real time and
seen from above, the piano keys and a pair of
procedurally animated hands playing them - with fingering worked out automatically and
editable by hand.

### Hand occlusion and glissandos showcase

[![Liszt Hungarian Rhapsody 10 Example](https://img.youtube.com/vi/DoPnGvCXLnE/0.jpg)](https://www.youtube.com/watch?v=DoPnGvCXLnE)

### Like what you see and want to help with further development? Join the Discord: https://discord.gg/HDRX89mQ9 

## Features

- **Falling-notes player** with a full 88-key keyboard, pedal support and sound through your
  system's MIDI synth. What you hear follows what the animated hands physically play (rolled
  chords, early releases), and the pedals are played as on/off switches.
- **Synced recordings**: play a rendered audio file (WAV, OGG, MP3, FLAC) instead of the
  synth, in time with the notes and hands. Pick the playback speed first (it stays fixed), then
  line the recording up by dragging its waveform across the top of the player.
- **Automatic hand split** for single-track MIDI, and **fingering** from a beam-search planner
  with figure recognition (scales, arpeggios, chromatic runs, octaves, double notes, trills,
  repeated notes), one finger covering neighbouring keys when a chord needs it or a key is
  smudged with its neighbour, and
  weights learned from the PIG fingering dataset.
- **Procedural hands**: inverse kinematics per finger, crossings, thumb-unders, hand
  crossings (the crossing hand always goes over), wrist bounce on repeated chords and forearm
  rotation in tremolos.
- **MIDI Editor** (with fingering): a piano-roll MIDI editor above the keyboard and animated hands (a small
  arrow, or H, hides them). Add, move, resize and delete notes; edit velocities, pedals and tempo
  (ramps, bake) in lanes under the roll; open another file on top or append it; impose a clean
  "perfect source" on a played file; **sync to a recording** of the same music - transcribed first by a
  piano transcription model for the closest timing (downloaded once, 172 MB, when you agree), or matched by
  its sound in seconds - its waveform above the notes, coloured by how sure the sync is, then the tempo map
  rewritten (or the notes moved) to follow it, the recording playing in time with the notes and hands; save projects (.miditool) and open them again from
  the main menu (or drop one on the window). Right-click to set hand and finger, finger note by note in
  **sequential mode** (number keys, or M K O ; ' / V D W A LShift), let the planner suggest the rest
  (F shows it; fingering profiles choose how scales, octaves, thirds... are fingered). Exports the
  MIDI file with the fingering embedded, everything else kept as it was.
- **MusicXML scores** (MuseScore's `.mxl`, or `.musicxml` / `.xml`): open a score in the player or the MIDI
  Editor just like a MIDI file. The upper staff goes to the right hand and the lower staff to the left; a note
  drawn on the other staff stays with its voice's hand. Finger numbers in the score become its fingering. The
  tempo, dynamics and pedal marks are played. Repeats, voltas and D.C. / D.S. jumps are followed, ties joined,
  grace notes played just before the beat, arpeggiated chords rolled, and tremolos, trills, mordents and turns
  played out (trills from the main note, about 12 notes a second) - unless the score already plays them out in
  notes, as MuseScore transcriptions often do in a hidden voice. A note doubled in a hidden voice plays once, and
  a note silenced at velocity 0 not at all. The score file itself is never changed: the editor saves projects and
  exports MIDI.
- **Recent**: the main menu lists the last five setups you opened - a MIDI file with its soundfont or
  synced recording, or a file or project in the MIDI Editor - to open again in one click.
- **Settings**: drag the keyboard higher or lower on the screen, choose realistic or equal keys,
  cap the frame rate (24-240 fps, or uncapped), choose a soundfont (.sf2 / .sf3) to play the notes
  with instead of the system's MIDI synth, choose the interface font (any installed font or a font
  file), and show a performance overlay (frame rate and frame
  times). A volume control sits in the player's and the editor's top bars;
  hover over the player's controls to see what each does; the arrow-keys button under them lists the keys.
- **Pianists & hands**: create pianists with their own hand anatomy (19 bones and the wrist width), technique and
  fingering preferences, and a skin (cartoon, white gloves, robot or skeleton).

## Credits

The interface typeface is Source Sans Pro by Adobe, under the SIL Open Font License
(`assets/fonts/OFL.txt`).

Syncing to a recording can transcribe it first with the high-resolution piano transcription model of
Qiuqiang Kong, Bochen Li, Xuchen Song, Yuan Wan and Yuxuan Wang ("High-resolution piano transcription with
pedals by regressing onset and offset times", IEEE/ACM Transactions on Audio, Speech, and Language Processing,
2021), as Kong's `piano_transcription_inference` defines it (MIT licence), run in numpy. Its trained weights
(Zenodo record 4034264, CC BY 4.0) are not included here: the editor downloads them the first time you choose
to transcribe, if you agree, into a cache folder (`cache/` beside the code when run from source,
`%LOCALAPPDATA%\Hand-thesia` for the .exe), where the transcriptions are kept too.

## Requirements

- Python 3.10+ (developed with 3.12)
- `pygame-ce` (or plain `pygame`) and `pretty_midi` (see `requirements.txt`)
- For sound: any MIDI output (Windows' built-in Microsoft GS Wavetable Synth works; a
  soundfont synth such as VirtualMIDISynth sounds much better)

## Getting started

```bash
python -m venv .venv
.venv\Scripts\activate          # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r requirements.txt
python main.py                   # main menu
python main.py song.mid          # play a file straight away
python main.py score.mxl         # ...or a MusicXML score
python main.py song.mid --edit   # open it in the MIDI Editor
```

Switching an existing install from `pygame` to `pygame-ce` (both install as `import pygame`, so
remove the old one first): `pip uninstall -y pygame` then `pip install -r requirements.txt`.

Other options: `--no-sound`, `--speed 0.5`, `--screenshot frame.png --at 12.5`, and
`--audio recording.wav --audio-speed 0.75 --audio-offset 1.5` to play a synced recording straight away.

Keyboard controls are listed at the top of `main.py` (player) and `miditool/editor.py` (editor; F1
shows them in the editor), and in the app's status lines.

## A single .exe (Windows)

Hand-thesia can be built into one self-contained `Hand-thesia.exe` with
[Nuitka](https://nuitka.net) - no Python needed on the computer that runs it:

```bash
pip install -r requirements.txt -r requirements-build.txt
python build.py                  # -> dist\Hand-thesia.exe (no console window)
python build.py --console        # the same with a console window, for testing
```

Nuitka needs a C compiler: it offers to download MinGW64 the first time (accepted automatically),
or uses Visual Studio's if installed. The first build takes several minutes; later ones reuse
the compiled parts in `build\`. Build with the Python you develop with (it has tkinter, needed for
the file dialogs). `build.py` asks that Python's Tcl and Tk where their libraries are and hands
them to Nuitka (it prints `Using --tcl-library-dir=...`); with Tcl/Tk 9, as in the python.org
Python 3.14, the libraries are built into the DLLs and are copied out to `build\tcl-library` first.

Using the .exe:

- Double-click it, drop MIDI files or scores on its window, or open a `.mid` or `.mxl` file with it
  ("Open with").
  The command-line options above work too.
- It unpacks itself once per version to `%LOCALAPPDATA%\Hand-thesia\<version>` and starts
  quickly from then on.
- Your pianists and settings are kept in `%APPDATA%\Hand-thesia\pianists` (that's
  `C:\Users\<you>\AppData\Roaming\...` - not `AppData\Local`, where the program unpacks itself) - or, to
  keep everything beside the .exe (a USB stick, say), make a folder called `pianists` next to it. The folder
  appears once a pianist is saved or a setting changed; "Open pianists folder" in Pianists & hands opens it.
- If something goes wrong it says so in a message box; the details go to `hand-thesia.log` in
  the same data folder.
- To move pianists from a source checkout, copy the checkout's `pianists` folder there.

To change the icon, edit `tools/make_icon.py` and run it (it writes `assets/icon.png` and
`assets/icon.ico`).

## Fingering in MIDI files

Exported files are copies of the original with a text event before each note:
`R1`-`R5` / `L1`-`L5` (hand and finger), `F1`-`F5` (finger only) or `R` / `L` (hand only), and
each hand's notes on its own MIDI channel (the pedals go to both).
Loading such a file restores the hands and fingers exactly. A MusicXML score's finger numbers are read
as `F1`-`F5`, with the hand taken from the staff. PIG fingering files (`.txt`) can be
opened and exported too.

## Development

```bash
pip install -r requirements-dev.txt
pytest
```

The tests run headless (SDL dummy drivers) and use a temporary pianists folder. Design notes
live in [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md); [`CLAUDE.md`](CLAUDE.md) is the short
guide for working on the code with Claude Code.

Benchmarks that need data you download yourself (not in the repository):

- `python pig_eval.py path/to/FingeringFiles [--pianist path/to/pianist.json]` - match rates against the
  [PIG dataset](https://beam.kisarazu.ac.jp/research/PianoFingeringDataset/) annotators.
- `python learn_weights.py path/to/FingeringFiles` - re-tune the planner weights on PIG pieces 031-150.
- `python tools/maestro_check.py path/to/MAESTRO` - check the hand animation against every MIDI file of the
  [MAESTRO dataset](https://magenta.tensorflow.org/datasets/maestro) (or any folder): where a fingertip
  misses its key or a note gets no finger, with times in the file, and whether the cause is the pianist's
  anatomy, their top speed or the hand solver. Runs in parallel with live progress and can be stopped and
  resumed; `--pianist` (a pianist's name, e.g. `--pianist Ninthie`), `--map` (a rename map, original,renamed),
  `--match`, `--workers` - see `--help`.
- `python tools/maestro_diff.py OLD NEW` - compare two of those runs: incidents fixed, new and still there,
  by pattern.
- `python tools/regress.py --pianist ... --pig ... --hanon ... --bench ... --baseline ...` - one round of checks
  (tests, PIG test split, Hanon, a MAESTRO sample against an earlier run), kept in a history.

## Data not included

The PIG dataset, score PDFs, skin reference images and third-party MIDI files (for example the
MAESTRO dataset, CC BY-NC-SA 4.0) are not redistributed here; see `.gitignore`. Only three
small test MIDI files made for this project are tracked. Nor is the piano transcription model (see Credits):
it's downloaded when you first need it.

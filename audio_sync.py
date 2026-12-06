"""
audio_sync.py - Play a recording in time with the MIDI and the hands.

After a MIDI file is chosen to play (PlaybackSetup), the player can use the
default sound (the MIDI synth) or a rendered audio file synced to it. For a
synced file the playback speed is chosen first and stays fixed; the audio
must be at least as long as the MIDI takes at that speed. In the player the
recording's waveform runs across the top on the MIDI's timeline, and
dragging it left or right lines the audio up with the notes
(SyncAudio.offset).

Timing: the MIDI's time t runs at `speed`; the recording at its own rate,
so the audio heard at song time t is at offset + t / speed seconds
(offset: where in the recording the MIDI's time 0 falls).
"""
from __future__ import annotations

import os
import threading

import numpy as np
import pygame

from common import (ACCENT, BAR_BG, BG, PANEL, PANEL_EDGE, SPEED_MAX, TEXT, TEXT_DIM,
                    Button, Slider, _after_dialog, _tk_root, fmt_time, run_busy, wrap_text)

AUDIO_TYPES = [("Audio files", "*.wav *.ogg *.mp3 *.flac"), ("All files", "*.*")]
PEAK_T = 0.005               # s, the waveform is kept as the loudest sample in each slice this long
STREAM_PIECE = 0.25          # s of the recording in each piece queued for the mixer while it plays
WAVE_H = 56                  # px, the waveform strip under the player's top bar
WAVE_COLOR = (96, 150, 210)  # the recording's waveform
WAVE_DIM = (62, 82, 108)     # ...where it lies outside the MIDI
# Held while the mixer is reopened, and by anything feeding it from another
# thread (sf_synth.MixerStream): a channel touched while the mixer closes
# under it crashes the whole program, with no Python error to show.
MIXER_LOCK = threading.RLock()
mixer_opened = 0             # how many times ensure_mixer has opened it
_streams = []                # the recordings streaming to the mixer now (SyncAudio.play_from): {"on", "opened"}
_quit_hooked = False


def _stop_streams():
    """pygame quitting (its registered quit functions run before the mixer closes): no stream touches it again."""
    global _quit_hooked
    with MIXER_LOCK:
        for st in _streams:
            st["on"] = False
        _streams.clear()
        _quit_hooked = False             # (pygame forgets its quit functions as it quits: registered again next time)


def pick_audio_file(title="Choose the audio file to sync", initialdir=None):
    """Native open dialog for an audio file; '' if cancelled or unavailable."""
    try:
        from tkinter import filedialog
        root = _tk_root()
        path = filedialog.askopenfilename(parent=root, title=title, filetypes=AUDIO_TYPES,
                                          initialdir=initialdir or None)
        root.destroy()
        return path or ""
    except Exception as exc:
        print(f"File dialog unavailable ({exc})")
        return ""
    finally:
        _after_dialog()


def native_rate(path):
    """
    The sample rate a recording was made at, from its header (WAV, MP3,
    FLAC, Ogg Vorbis / Opus); None if it can't be told.
    """
    try:
        with open(path, "rb") as fh:
            head = fh.read(1 << 16)
    except OSError:
        return None
    if head[:4] == b"RIFF" and head[8:12] == b"WAVE":
        i = 12
        while i + 8 <= len(head):
            cid, size = head[i:i + 4], int.from_bytes(head[i + 4:i + 8], "little")
            if cid == b"fmt ":
                return int.from_bytes(head[i + 12:i + 16], "little") or None
            i += 8 + size + (size & 1)
        return None
    if head[:4] == b"fLaC":
        b = head[18:21]                                   # STREAMINFO: 20 bits after the block sizes
        return ((b[0] << 12) | (b[1] << 4) | (b[2] >> 4)) or None
    if head[:4] == b"OggS":
        i = head.find(b"\x01vorbis")
        if i >= 0:
            return int.from_bytes(head[i + 12:i + 16], "little") or None
        return 48000 if head.find(b"OpusHead") >= 0 else None      # Opus always decodes at 48 kHz
    # MP3: past any ID3v2 tag, the first frame header (two in a row, so it isn't a stray sync word)
    i = 0
    if head[:3] == b"ID3":
        i = 10 + ((head[6] << 21) | (head[7] << 14) | (head[8] << 7) | head[9])
        with open(path, "rb") as fh:
            fh.seek(i)
            head, i = fh.read(1 << 16), 0
    rates = {3: (44100, 48000, 32000), 2: (22050, 24000, 16000), 0: (11025, 12000, 8000)}   # MPEG 1, 2, 2.5
    while i + 4 <= len(head):
        if head[i] == 0xFF and head[i + 1] & 0xE0 == 0xE0:
            ver, layer = (head[i + 1] >> 3) & 3, (head[i + 1] >> 1) & 3
            bri, sri = head[i + 2] >> 4, (head[i + 2] >> 2) & 3
            if ver != 1 and layer and bri not in (0, 15) and sri != 3:
                rate = rates[ver][sri]
                j = head.find(b"\xff", i + 4)
                if j > 0 and head[j + 1] & 0xE0 == 0xE0 and rates.get((head[j + 1] >> 3) & 3, (0,) * 3)[
                        (head[j + 2] >> 2) & 3 if (head[j + 2] >> 2) & 3 != 3 else 0] == rate:
                    return rate
        i += 1
    return None


def ensure_mixer(rate=None):
    """
    The mixer running, at `rate` if given. A recording is decoded to the
    mixer's rate, and SDL's conversion from another rate is off by about
    0.1% (a 48 kHz MP3 decoded at 44.1 kHz came out 0.68 s short in 522 s,
    so the recording ran steadily ahead of the notes): so the mixer runs at
    the recording's own rate, the device converting as it plays, which
    keeps time.
    """
    global mixer_opened
    with MIXER_LOCK:
        cur = pygame.mixer.get_init()
        if cur and (rate is None or cur[0] == rate):
            return
        if cur:
            pygame.mixer.quit()
        mixer_opened += 1
        if rate is None:
            pygame.mixer.init()
        else:
            pygame.mixer.init(frequency=rate, allowedchanges=0)


FFMPEG_FORMATS = {-16: "s16le", 16: "u16le", 32: "f32le", -8: "s8", 8: "u8"}     # the mixer's sample sizes


def decode_for_mixer(path, fmt):
    """
    The recording's samples as bytes in the mixer's format `fmt` (frequency, size, channels: pygame.mixer.get_init()),
    decoded by imageio-ffmpeg's ffmpeg - any format it reads (MP3, FLAC, Ogg, Opus, M4A / AAC, WAV...), resampled
    exactly to the mixer's rate, so the mixer needn't be reopened at the recording's own (the MIDI Editor's synced
    recordings: decoded the same way as the sync was worked out). Safe in a worker thread (no pygame). Raises
    ValueError when there's no sound to read.
    """
    import subprocess
    from miditool.aligner import _NO_WINDOW, ffmpeg_exe
    freq, size, channels = fmt
    if size not in FFMPEG_FORMATS:
        raise ValueError(f"the sound device's format ({size}-bit) can't be decoded to")
    try:
        proc = subprocess.run([ffmpeg_exe(), "-v", "error", "-i", str(path), "-vn", "-f", FFMPEG_FORMATS[size],
                               "-ac", str(channels), "-ar", str(freq), "-"],
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE, creationflags=_NO_WINDOW)
    except OSError as exc:
        raise ValueError(f"couldn't run ffmpeg ({exc})") from exc
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode(errors="replace").strip().splitlines()
        raise ValueError("it has no sound that can be read" + (f" ({err[-1][-200:]})" if err else ""))
    frame = abs(size) // 8 * channels
    return proc.stdout[:len(proc.stdout) // frame * frame]


class SyncAudio:
    """A decoded recording: its waveform, and playback from any point."""

    def __init__(self, path, decoded=None):
        """
        `decoded`: (samples, (frequency, size, channels)) - the recording already decoded in the mixer's format
        (decode_for_mixer: the MIDI Editor's); else pygame decodes it, the mixer opened at the recording's own rate.
        """
        self.path = path
        self.name = os.path.basename(path)
        if decoded is None:
            ensure_mixer(native_rate(path))
            sound = pygame.mixer.Sound(path)         # decoded to the mixer's format
            raw, fmt = sound.get_raw(), pygame.mixer.get_init()
            del sound                                # (its samples are kept as `raw`: not twice)
        else:
            raw, fmt = decoded
        freq, size, channels = fmt
        self.format = (freq, size, channels)
        self.freq, self.channels = freq, channels
        self.sample_bytes = abs(size) // 8
        self.frame_bytes = self.sample_bytes * channels
        self.raw = raw
        self.length = len(raw) / self.frame_bytes / freq
        self.offset = 0.0
        self.channel = None
        self.peaks = self._peaks()

    def _peaks(self):
        """The loudest sample (0..1) in each PEAK_T slice, all channels together."""
        dtype = {1: np.uint8, 2: np.int16, 4: np.float32 if self.sample_bytes == 4 else np.int32}[self.sample_bytes]
        a = np.frombuffer(self.raw, dtype=dtype)
        n = max(1, int(PEAK_T * self.freq)) * self.channels        # samples per slice, all channels
        k = len(a) // n
        if not k:
            return np.zeros(1, np.float32)
        # each slice's highest and lowest sample, straight from the raw samples (no float copy of them all)
        b = a[:k * n].reshape(k, n)
        hi, lo = b.max(axis=1).astype(np.float32), b.min(axis=1).astype(np.float32)
        if dtype == np.uint8:
            hi, lo = hi - 128, lo - 128
        p = np.maximum(hi, -lo)
        top = float(p.max()) or 1.0
        return p / top

    # ----- playback ------------------------------------------------------------
    def play_from(self, pos):
        """
        Play from `pos` seconds into the recording (nothing past its end) - streamed: a thread keeps a piece of
        STREAM_PIECE seconds queued behind the one playing (a copy of the whole rest of a long recording, to play
        in one go, held the frame up: 200 ms for half an hour).
        """
        self.stop()
        if pos >= self.length:
            return
        with MIXER_LOCK:
            if pygame.mixer.get_init() != self.format:      # (reopened at another rate since: back to this one's)
                ensure_mixer(self.freq)
                if pygame.mixer.get_init() != self.format:
                    return
            self._at = max(0, int(pos * self.freq)) * self.frame_bytes
            self.channel = self._piece().play()
            if self.channel is None:
                return
            self.channel.queue(self._piece())
            global _quit_hooked
            if not _quit_hooked:
                pygame.register_quit(_stop_streams)
                _quit_hooked = True
            stream = self._stream = {"on": True, "opened": mixer_opened}
            _streams.append(stream)
        threading.Thread(target=self._feed, args=(stream, self.channel), name="recording", daemon=True).start()

    def _piece(self):
        """The next STREAM_PIECE seconds as a Sound (the mixer's format); empty past the end."""
        n = max(1, int(STREAM_PIECE * self.freq)) * self.frame_bytes
        a = self._at
        self._at = min(len(self.raw), a + n)
        return pygame.mixer.Sound(buffer=memoryview(self.raw)[a:self._at] if self._at > a else bytes(self.frame_bytes))

    def _feed(self, stream, channel):
        import time
        try:
            while True:
                with MIXER_LOCK:                          # (the mixer can't close or reopen under it meanwhile)
                    if not stream["on"] or stream["opened"] != mixer_opened or not pygame.mixer.get_init():
                        break
                    if self._at >= len(self.raw):
                        break                             # (all queued: it plays out on its own)
                    if channel.get_queue() is None:
                        channel.queue(self._piece())
                time.sleep(0.02)
        finally:
            with MIXER_LOCK:
                if stream in _streams:
                    _streams.remove(stream)

    def stop(self):
        with MIXER_LOCK:
            stream = getattr(self, "_stream", None)
            if stream is not None:
                stream["on"] = False
                self._stream = None
            if self.channel is not None:
                if pygame.mixer.get_init():
                    self.channel.stop()
                self.channel = None

    # ----- the waveform strip -----------------------------------------------------
    def strip(self, w, h, t0, t1, speed, cover):
        """
        The waveform as a w x h surface for song times t0..t1 across it (the
        player's timeline), at this offset: a column per pixel, bright where
        the MIDI (song times 0..cover) is.
        """
        surf = pygame.Surface((w, h))
        surf.fill(BAR_BG)
        xs = np.arange(w + 1)
        ts = t0 + (t1 - t0) * xs / max(1, w)                     # song time at each column edge
        n = len(self.peaks)
        idx = np.clip(((self.offset + ts / speed) / PEAK_T).astype(np.int64), 0, n - 1)
        inside = (self.offset + ts[:-1] / speed >= 0) & (self.offset + ts[1:] / speed <= self.length)
        # the loudest slice under each column (a column narrower than a slice shows that slice)
        top = np.maximum.reduceat(self.peaks, idx[:-1])
        top[-1] = self.peaks[idx[-2]:max(idx[-2] + 1, idx[-1])].max()
        mid = h / 2
        half = np.maximum(1, (top * (mid - 3)).astype(np.int64))
        for x in np.nonzero(inside)[0]:
            color = WAVE_COLOR if 0 <= ts[x] <= cover else WAVE_DIM
            pygame.draw.line(surf, color, (int(x), int(mid - half[x])), (int(x), int(mid + half[x])))
        return surf


# --------------------------------------------------------------------------- #
# The screens between choosing a MIDI file and playing it
# --------------------------------------------------------------------------- #
class PlaybackSetup:
    """Default sound, or a synced audio file (its speed chosen first, fixed after)."""

    def __init__(self, app, song, hands=None):
        self.app, self.song = app, song
        self.hands = hands                  # hands.build_hands(song), already planned
        self.page = "sound"
        self.message = ""
        self.speed = 1.0
        self.default_button = Button("Default sound", "default", font="button", key_hint="1")
        self._label_sound()
        self.sync_button = Button("Sync an audio file", "sync", font="button", key_hint="2",
                                  sub="Play a recording in time with the notes and hands")
        self.back_button = Button("Back", "back", font="normal", key_hint="Esc")
        self.choose_button = Button("Choose audio file…", "choose", font="button", key_hint="Enter")
        self.slider = Slider("Playback speed (fixed once playing)", 0.25, SPEED_MAX, 1.0, self._set_speed,
                             fmt=lambda v: f"{int(round(v * 100))}%", step=0.05,
                             lo_label="25%", hi_label=f"{int(SPEED_MAX * 100)}%")
        self.layout(app.screen.get_size())

    def _label_sound(self):
        """The first choice names what plays the notes: the soundfont chosen in the Settings, or the default."""
        name = getattr(self.app.midi, "name", "")
        if name:
            self.default_button.label = f"Soundfont: {name}"
            self.default_button.sub = f"Play the notes with the {name} soundfont (speed changeable)"
        else:
            self.default_button.label = "Default sound"
            self.default_button.sub = "Play the notes through the system's MIDI synth (speed changeable)"

    def _set_speed(self, v):
        self.speed = round(v, 2)
        self.message = ""

    def needed(self):
        """How long the MIDI takes at the chosen speed: the shortest audio that will do."""
        return self.song.duration / self.speed

    def layout(self, size):
        w, h = size
        bw = min(560, w - 80)
        bh = max(64, min(88, int(h * 0.105)))
        y = int(h * 0.32)
        self.default_button.rect = pygame.Rect((w - bw) // 2, y, bw, bh)
        self.sync_button.rect = pygame.Rect((w - bw) // 2, y + bh + 16, bw, bh)
        self.slider.layout(pygame.Rect((w - bw) // 2, y, bw, 60))
        self.choose_button.rect = pygame.Rect((w - bw) // 2, y + 120, bw, bh)
        self.back_button.rect = pygame.Rect((w - 160) // 2, y + 2 * bh + 60, 160, 40)

    def handle_event(self, event):
        from main import TO_MENU
        if event.type == pygame.QUIT:
            return False
        if event.type == pygame.VIDEORESIZE:
            self.layout(self.app.screen.get_size())
            return True
        if self.page == "speed" and self.slider.handle_event(event):
            return True
        if event.type == pygame.KEYDOWN:
            if event.key == pygame.K_ESCAPE:
                if self.page == "speed":
                    self.page, self.message = "sound", ""
                    return True
                return TO_MENU
            if self.page == "sound" and event.key == pygame.K_1:
                return self._do("default")
            if self.page == "sound" and event.key == pygame.K_2:
                return self._do("sync")
            if self.page == "speed" and event.key in (pygame.K_RETURN, pygame.K_KP_ENTER):
                return self._do("choose")
            if self.page == "speed" and event.key in (pygame.K_LEFT, pygame.K_RIGHT):
                v = self.slider.value + (0.05 if event.key == pygame.K_RIGHT else -0.05)
                self.slider.value = min(SPEED_MAX, max(0.25, round(v, 2)))
                self._set_speed(self.slider.value)
        elif event.type == pygame.MOUSEBUTTONDOWN and event.button == 1:
            buttons = [self.default_button, self.sync_button] if self.page == "sound" else [self.choose_button]
            for b in buttons + [self.back_button]:
                if b.hit(event.pos):
                    return self._do(b.action)
        return True

    def _do(self, action):
        from main import TO_MENU
        if action == "default":
            self.app.play(self.song, hands=self.hands)
        elif action == "sync":
            self.page, self.message = "speed", ""
        elif action == "back":
            if self.page == "speed":
                self.page, self.message = "sound", ""
            else:
                return TO_MENU
        elif action == "choose":
            path = pick_audio_file(initialdir=self.app.last_dir)
            if path:
                self.open_audio(path)
        return True

    def open_audio(self, path):
        """Load and check a recording; play with it if it's long enough. True if it was."""
        ensure_mixer(native_rate(path))         # (here, not in the worker thread)
        try:
            audio = run_busy(self.app.screen, self.app.fonts, f"Loading {os.path.basename(path)}…",
                             lambda: SyncAudio(path))
        except Exception as exc:
            self.message = f"Could not open {os.path.basename(path)}: {exc}"
            return False
        if audio.length < self.needed():
            self.message = (f"{audio.name} is {fmt_time(audio.length)} long; at {int(round(self.speed * 100))}% "
                            f"the MIDI takes {fmt_time(self.needed())}. Choose a longer file or a faster speed.")
            return False
        self.app.play(self.song, audio=audio, speed=self.speed, hands=self.hands)
        return True

    def update(self, dt):
        pass

    def leave(self):
        pass

    def render(self):
        s, f = self.app.screen, self.app.fonts
        w, h = s.get_size()
        s.fill(BG)
        self._label_sound()
        title = f["title"].render(self.song.title, True, TEXT)
        top = self.default_button.rect.y
        s.blit(title, title.get_rect(midbottom=(w // 2, top - 56)))
        if self.page == "sound":
            sub = "How should it sound?"
        else:
            sub = (f"Choose the speed, then the audio file: at {int(round(self.speed * 100))}% the MIDI takes "
                   f"{fmt_time(self.needed())}, so the audio must be at least that long")
        img = f["normal"].render(sub, True, TEXT_DIM)
        s.blit(img, img.get_rect(midbottom=(w // 2, top - 22)))
        mouse = pygame.mouse.get_pos()
        if self.page == "sound":
            self.default_button.draw(s, f, mouse)
            self.sync_button.draw(s, f, mouse)
        else:
            box = self.slider.rect.inflate(24, 24)
            pygame.draw.rect(s, PANEL, box, border_radius=10)
            pygame.draw.rect(s, PANEL_EDGE, box, 1, border_radius=10)
            self.slider.draw(s, f)
            self.choose_button.draw(s, f, mouse)
        self.back_button.draw(s, f, mouse)
        if self.message:
            y = self.back_button.rect.bottom + 24
            for line in wrap_text(f["normal"], self.message, min(760, w - 60)):
                img = f["normal"].render(line, True, ACCENT)
                s.blit(img, img.get_rect(midtop=(w // 2, y)))
                y += f["normal"].get_linesize()

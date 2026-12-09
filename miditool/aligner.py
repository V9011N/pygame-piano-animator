"""
aligner.py - Fitting the MIDI's timing to a recording of the same music (the Sheet Music Animator's aligner).

`align` compares what the recording sounds like - the loudness of every semitone and how much of it just
started - with what the MIDI's notes should sound like (their partials and ring), by dynamic time warping:
coarse over the whole of both at 10 frames a second, then fine at 50 inside a corridor around the coarse path.
Every onset is then snapped to an attack of its own pitches nearby (a Viterbi pass keeps them in order and
their spacing believable; scale-like runs are re-timed as one smooth curve; the notes of a chord played a
little apart are one event). The result is a monotone map from the MIDI's seconds to the recording's, with a
confidence (0..1) for every onset from four kinds of evidence - an attack where the note was put, the sound
matching the notes there, a believable local tempo, little snapping needed - and one number for the whole fit
(`overall_confidence`): about 90 % for a good fit of a real performance with a few trouble spots, near zero
for a recording of something else.

The whole MIDI is matched against the whole recording: silence, applause or a hall's noise before and after
the music are left out (`_active_range`), and the final chord may ring on (or come after a long pause) at no
cost.

Or the recording is transcribed first (`heard`: transcriber.py - a neural network hears which keys sound and
which just started) and the MIDI matched to that: the DTW compares the transcription with the MIDI's piano roll
(`heard_features`, `roll_features`), and every onset snaps to heard onsets of its own pitches (`_refine_heard`).
Slower (the transcription), and far more exact.

`sync_job` is the editor's worker job (jobs.py): it decodes the recording (with imageio-ffmpeg's own ffmpeg),
transcribes it if asked, aligns the notes and finds the recording's attacks (for dragged notes to snap to). No
pygame here.
"""
from __future__ import annotations

import os
import subprocess
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

SR = 22050
_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
MIN_NOTES = 8
CHORD_GAP = 0.035        # onsets closer than this (s), one after another, are one chord played a little apart...
CHORD_SPAN = 0.1         # ...as long as the chord is no wider than this (a fast run stays notes)
ATTACK_LAG = 0.0         # s the onsets and attacks found are moved on by: the onset flux (10 ms frames of a centred
                         # 93 ms window) peaks at a piano render's note-on (Pianoteq +1 ms, VI Labs -3 ms over 51
                         # renders; 15 ms made every onset 14 ms late) - though 15-20 ms before an instant attack
                         # (the tests' additive synth)


class SyncError(ValueError):
    """The recording can't be fitted at all (unreadable, far too short, too few notes): the message says why."""


# ------------------------------------------------------------------------------------ loading
def ffmpeg_exe():
    import imageio_ffmpeg
    return imageio_ffmpeg.get_ffmpeg_exe()


def decode_audio(path, sr=SR):
    """Mono float32 samples of any audio (or video) file at `sr`, decoded by imageio-ffmpeg's ffmpeg."""
    try:
        proc = subprocess.run([ffmpeg_exe(), "-v", "error", "-i", str(path), "-vn", "-f", "f32le", "-ac", "1",
                               "-ar", str(sr), "-"], stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              creationflags=_NO_WINDOW)
    except OSError as exc:
        raise SyncError(f"couldn't run ffmpeg to read it ({exc})") from exc
    if proc.returncode != 0 or not proc.stdout:
        err = proc.stderr.decode(errors="replace").strip().splitlines()
        raise SyncError("it has no sound that can be read" + (f" ({err[-1][-200:]})" if err else ""))
    return np.frombuffer(proc.stdout, np.float32)


# ------------------------------------------------------------------------------------ features
PERCENTILE_CELLS = 1 << 25   # a spectrum bigger than this (a long recording's) has its level percentile taken from
                             # every k-th frame: the same level, without a copy of all of it


def _frames(y, n_fft, hop):
    """The STFT's frames (a view): frame i is centred on sample i*hop."""
    return sliding_window_view(np.pad(y, n_fft // 2), n_fft)[::hop]


def _mag(frames, win):
    return np.abs(np.fft.rfft(frames * win, axis=1)).astype(np.float32)


def stft_mag(y, n_fft, hop):
    """|STFT| (frames x bins); frame i is centred on sample i*hop."""
    frames = _frames(y, n_fft, hop)
    win = np.hanning(n_fft).astype(np.float32)
    out = np.empty((len(frames), n_fft // 2 + 1), np.float32)
    for s in range(0, len(frames), 512):
        out[s:s + 512] = _mag(frames[s:s + 512], win)
    return out


def _stft_level(frames, win, q, first_bin):
    """np.percentile of |STFT|[:, first_bin:] - from every k-th frame of a long recording's (the same level,
    without its whole spectrum at once)."""
    nb = frames.shape[1] // 2 + 1
    k = max(1, -(-len(frames) * nb // PERCENTILE_CELLS))
    sub = frames[::k]
    if not len(sub):
        return 0.0
    return float(np.percentile(np.concatenate([_mag(sub[s:s + 512], win)[:, first_bin:]
                                               for s in range(0, len(sub), 512)]), q))


LO_MIDI, HI_MIDI = 33, 105              # pitch range that is compared (A1 .. A7)
NP = HI_MIDI - LO_MIDI + 1
LEVEL_W, FLUX_W = 0.75, 1.0             # weights of "what sounds" and "what just started" in the match


def _band_matrix(n_fft, lo, hi):
    """Maps spectrum bins to semitone bins (columns of the full LO_MIDI..HI_MIDI range); only pitches lo..hi."""
    f = np.fft.rfftfreq(n_fft, 1 / SR)
    sel = np.nonzero((f >= 40.0) & (f <= 3800.0))[0]
    midi = np.round(69 + 12 * np.log2(f[sel] / 440.0)).astype(int)
    ok = (midi >= max(lo, LO_MIDI)) & (midi <= min(hi, HI_MIDI))
    M = np.zeros((len(f), NP), np.float32)
    M[sel[ok], midi[ok] - LO_MIDI] = 1.0
    return M


NORM_FLOOR = 0.25      # frames quieter than this fraction of the typical frame are not scaled up to full size
PENALTY = 0.32         # extra cost of advancing only one of the two sequences
DIAG_WEIGHT = 2.0      # a diagonal step counts its cell twice, so every path between two points weighs the same
START_SLACK = 0.0      # seconds the first note may come after the start of the (trimmed) recording
START_PENALTY = 0.3    # cost per second of that delay
OPEN_END = False       # (coarse stage) the whole recording is matched; the fine stage ends openly, inside a corridor
END_COST = 1.0         # (fine stage) cost of every frame of the recording left over after the last note: what
                       # matching it to nothing would cost, so ending early never pays for itself
END_SPAN = 4.0         # seconds at the end of the MIDI whose corridor is widened...
END_CORRIDOR = 4.0     # ...to this many seconds either side: a long held final chord rings on past its written length
CORRIDOR = 1.5         # seconds either side of the coarse path searched by the fine alignment
COARSE_CELLS = 40_000_000  # (MIDI x recording frames) the coarse stage matches in full - two 10-minute pieces; a
                           # longer one is matched in pooled frames first (_coarse_path: its memory and time grow
                           # with the product, 0.5 GB and a minute for 35 minutes)
POOLED_CORRIDOR = 8.0      # seconds either side of the pooled path the coarse stage then searches
PULL = 0.05            # (fine stage) cost per frame and second of lying away from the coarse path
HOLD_AFTER = 0.15      # seconds after the last onset from which the final chord may be held as long as it rings
ANCHOR_LATE = 0.3      # the final chord found this much (s) later than the alignment put it: align again up to it,
ANCHOR_TOLERANCE = 0.005   # and keep that unless it fits this much worse (a long final ring is judged harshly)
STEADY_WINDOW = 6.0    # s either side of an onset: the neighbours a line is drawn through (`steady_line`)...
STEADY_STRAY = 0.05    # ...that it lies on, within this (s), if the recording keeps the MIDI's own timing...
STEADY_SHARE = 0.25    # ...which it does when fewer of its onsets than this stray: a recording made from the MIDI
                       # (rendered, or recorded with it) - rendered pairs 1.5-14% of theirs, other performances of
                       # the same music 62-85%
STEADY_SNAPPED = 0.03  # there, an onset that strays goes back on its line if the attack search moved it more than this
                       # (s): it took another note's attack (one the search left, the DTW put there itself)
STEADY_MIN = 40        # onsets a recording needs for that check


def _unit_rows(x, floor=0.0):
    n = np.linalg.norm(x, axis=1, keepdims=True)
    if floor:
        nz = n[n > 1e-6]
        n = np.maximum(n, floor * (np.median(nz) if len(nz) else 1.0))
    return np.where(n > 1e-6, x / np.maximum(n, 1e-9), 0.0).astype(np.float32)


def _combine(level, flux, floor=0.0):
    return np.hstack([LEVEL_W * _unit_rows(level, floor), FLUX_W * _unit_rows(flux, floor)]) / np.hypot(LEVEL_W, FLUX_W)


def audio_features(y, fps):
    """Per-semitone loudness of the recording and how much of it is new (an onset detector per pitch)."""
    n_fft = 4096
    frames = _frames(y, n_fft, SR // fps)
    win = np.hanning(n_fft).astype(np.float32)
    ref = _stft_level(frames, win, 99.5, 20) + 1e-9
    M = _band_matrix(n_fft, LO_MIDI, HI_MIDI)
    scale = np.float32(30.0 / ref)
    L = np.empty((len(frames), NP), np.float32)
    for s in range(0, len(frames), 512):                 # (in blocks: never a long recording's whole spectrum)
        L[s:s + 512] = np.log1p(_mag(frames[s:s + 512], win) * scale) @ M
    L = np.maximum(L - np.percentile(L, 20, axis=0), 0)       # remove the steady noise floor of each pitch
    k = max(int(round(0.04 * fps)), 1)
    F = np.zeros_like(L)
    F[k:] = np.maximum(L[k:] - L[:-k], 0)
    return _combine(L, F, NORM_FLOOR)


PARTIALS = ((0, 1.0), (12, 0.6), (19, 0.45), (24, 0.3), (28, 0.2), (31, 0.15))   # semitones above the fundamental


def score_features(notes, fps, length):
    """What the MIDI should sound like in the same features: every note contributes its partials."""
    n = int(length * fps) + 2
    Lv = np.zeros((n, NP), np.float32)
    Fx = np.zeros((n, NP), np.float32)
    tail = np.exp(-np.arange(1, int(0.4 * fps) + 1) / (0.15 * fps))   # the ring after the key is released
    for pitch, start, end, *_ in notes:
        v = np.zeros(NP, np.float32)
        for off, w in PARTIALS:
            b = pitch + off - LO_MIDI
            if 0 <= b < NP:
                v[b] += w
        a = int(start * fps)
        e = max(int(end * fps), a + 1)
        Lv[a:e + 1] += v
        t = min(e + 1 + len(tail), n)
        Lv[e + 1:t] += tail[:t - e - 1, None] * v * 0.6
        Fx[a] += v
        if a + 1 < n:
            Fx[a + 1] += 0.5 * v
    return _combine(Lv, Fx)


# ------------------------------------------------------------------------------------ DTW
def _dtw(X, Y, lo, hi, penalty=None, fps=50, open_end=None, centre=None, pull=0.0, free_from=None):
    """Dynamic time warping of rows of X against rows of Y inside the window [lo[i], hi[i]) of every row.
    Cost is cosine distance; stepping along only one sequence costs `penalty` extra.  A diagonal step counts
    its cell DIAG_WEIGHT times (the symmetric form): otherwise a path that takes more steps -- one that lets a
    passage last longer or shorter in the recording than in the MIDI -- collects more cells and pays the
    typical mismatch of a cell (about 0.6 in dense, pedalled music) on top of `penalty` for every step it
    deviates, which squeezes slow passages and drags fast ones.  With `centre` (a column for every row) each
    cell also costs `pull` per second it lies away from it.  From row `free_from` on (the final chord, once it has
    sounded) the recording may advance alone at no extra cost: how long the last chord is held and rings is up
    to the performer.  Returns, for every row of X, the (float) column it is matched to."""
    penalty = PENALTY if penalty is None else penalty
    open_end = OPEN_END if open_end is None else open_end
    n, m = len(X), len(Y)
    free_from = n if free_from is None else free_from
    Ds = []
    prev, plo = None, 0
    for i in range(n):
        a, b = int(lo[i]), int(hi[i])
        c = (1.0 - Y[a:b] @ X[i]).astype(np.float64)
        if pull:
            c += pull * np.abs(np.arange(a, b) - centre[i]) / fps
        if prev is None:
            q = np.full(b - a, np.inf)
            if a == 0:                                         # the first note may sound a little after the recording starts
                late = np.arange(0, min(b, int(START_SLACK * fps) + 1))
                q[late] = c[late] + START_PENALTY * late / fps
        else:
            ext = np.full(m + 2, np.inf)                       # previous row, indexed by column + 1
            ext[plo + 1:plo + 1 + len(prev)] = prev
            j = np.arange(a, b)
            q = np.minimum(c + ext[j + 1] + penalty, DIAG_WEIGHT * c + ext[j])   # from above (+penalty) or diagonally
        T = np.cumsum(c + (penalty if i < free_from else 0.0))
        D = np.minimum.accumulate(q - T) + T                   # horizontal steps within the row
        Ds.append(D.astype(np.float32))
        prev, plo = D, a
    # backtrace from the best end point (open end: the recording may continue after the last note)
    i = n - 1
    a = int(lo[i])
    tail = np.maximum(m - 1 - np.arange(a, int(hi[i])), 0)
    j = a + int(np.argmin(Ds[i] + (END_COST * tail if open_end else np.where(tail > 0, np.inf, 0))))
    cols = [[] for _ in range(n)]
    cols[i].append(j)
    pen = np.float32(penalty)
    while i > 0 or j > 0:
        a = int(lo[i])
        best, step = np.inf, None
        if i > 0:
            pa = int(lo[i - 1])
            Dp = Ds[i - 1]
            if j - 1 >= pa and j - 1 - pa < len(Dp) and j - 1 >= 0:
                cell = 1.0 - float(Y[j] @ X[i]) + (pull * abs(j - centre[i]) / fps if pull else 0.0)
                extra = (DIAG_WEIGHT - 1.0) * cell                 # the diagonal step's cell counts again
                best, step = Dp[j - 1 - pa] + extra, (-1, -1)
            if pa <= j < pa + len(Dp) and Dp[j - pa] + pen < best:
                best, step = Dp[j - pa] + pen, (-1, 0)
        hpen = pen if i < free_from else np.float32(0.0)
        if j > a and Ds[i][j - 1 - a] + hpen < best:
            best, step = Ds[i][j - 1 - a] + hpen, (0, -1)
        if step is None:
            break
        i, j = i + step[0], j + step[1]
        cols[i].append(j)
    return np.array([np.mean(c) if c else np.nan for c in cols])


def _fill(a):
    idx = np.arange(len(a))
    good = ~np.isnan(a)
    return np.interp(idx, idx[good], a[good])


def _pool(X, k):
    """Every k frames of features as one (their mean, as a unit row again)."""
    n = -(-len(X) // k)
    P = np.zeros((n * k, X.shape[1]), np.float32)
    P[:len(X)] = X
    P = P.reshape(n, k, -1).mean(axis=1)
    norm = np.linalg.norm(P, axis=1, keepdims=True)
    return np.where(norm > 1e-6, P / np.maximum(norm, 1e-9), 0.0).astype(np.float32)


def _coarse_path(Xc, Yc, fc, free_from):
    """
    The coarse stage: for every MIDI frame, the recording's frame it's matched to (whole recording, no open end).
    Within COARSE_CELLS the whole matrix (the reference's way); beyond, the frames are pooled until it fits, that
    path found first, and this one searched within POOLED_CORRIDOR of it - its first frame at the start, its last at
    the end, as before.
    """
    nxc, nyc = len(Xc), len(Yc)
    if nxc * nyc <= COARSE_CELLS or min(nxc, nyc) < 40:
        lo, hi = np.zeros(nxc, int), np.full(nxc, nyc)
    else:
        k = int(np.ceil(np.sqrt(nxc * nyc / COARSE_CELLS)))
        wp = _coarse_path(_pool(Xc, k), _pool(Yc, k), fc / k,
                          None if free_from is None else free_from // k)
        centre = np.interp(np.arange(nxc), np.arange(len(wp)) * k + (k - 1) / 2, wp * k + (k - 1) / 2)
        r = int(POOLED_CORRIDOR * fc)
        lo = np.maximum.accumulate(np.clip(np.round(centre - r), 0, nyc - 1)).astype(int)
        hi = np.maximum.accumulate(np.clip(np.round(centre + r) + 1, 1, nyc)).astype(int)
        lo[0] = 0
        hi[max(0, nxc - r):] = nyc                     # (the last frames may reach the recording's end)
    wc = _dtw(Xc, Yc, lo, hi, fps=fc, free_from=free_from)
    return np.maximum.accumulate(_fill(wc))


@dataclass
class Alignment:
    nominal: np.ndarray       # the MIDI's seconds (one per onset)
    actual: np.ndarray        # matching seconds in the recording
    shifts: np.ndarray        # how far the refinement moved each onset from the DTW estimate (s)
    confidence: np.ndarray | None = None   # 0..1 per onset: how sure the algorithm is about it
    evidence: dict | None = None           # the separate measures the confidence is made of (per onset)
    steady: bool = False      # the recording keeps the MIDI's own timing (made from it: `steady_line`)

    @property
    def overall(self):
        """The headline confidence, 0..1 (see `overall_confidence`)."""
        return overall_confidence(self.confidence)


SILENCE = 0.02       # frames quieter than this fraction of the loudest one count as silence at the ends
NOISY = 0.3          # spectral flatness above which a frame is noise (applause, the hall, hiss), not music
TONAL_RUN = 5        # loud frames that sound like music within...
TONAL_SPAN = 0.5     # ...this many seconds make the start (or end) of the music
STRONG = 0.2         # frames louder than this share of the loudest are music whatever their spectrum...
QUIET = 0.005        # ...and tonal frames are music from this share on (a soft first note under SILENCE)
ATTACK_BACK = 0.3    # seconds of loud sound right before the first tonal run that are its attack


def _tonal(y, frames, hop):
    """Whether each of the given frames sounds like notes rather than noise (spectral flatness, 50 Hz - 4 kHz)."""
    n_fft = 2048
    out = np.zeros(len(frames), bool)
    for s in range(0, len(frames), 512):
        idx = frames[s:s + 512]
        seg = np.stack([np.pad(y[i * hop:i * hop + n_fft], (0, max(0, n_fft - len(y[i * hop:i * hop + n_fft]))))
                        for i in idx])
        mag = np.abs(np.fft.rfft(seg * np.hanning(n_fft), axis=1))[:, 5:372] + 1e-9
        out[s:s + 512] = np.exp(np.mean(np.log(mag), axis=1)) / np.mean(mag, axis=1) < NOISY
    return out


def _active_range(y, fps=50, floor=None):
    """(start, end) in seconds of the music in a recording: from the first to the last run of TONAL_RUN frames that
    sound like music -- tonal, or louder than STRONG of the loudest frame whatever they sound like -- starting and
    ending above `floor`.  Applause, the noise of a hall or a tape before or after the music can be louder than a
    soft first note, but it is not tonal.  Without such runs: the frames above `floor`."""
    floor = SILENCE if floor is None else floor
    hop = SR // fps
    n = len(y) // hop
    if n == 0:
        return 0.0, len(y) / SR
    rms = np.sqrt(np.mean(y[:n * hop].reshape(n, hop) ** 2, axis=1))
    loud = np.nonzero(rms > floor * rms.max())[0]
    if not len(loud):
        return 0.0, len(y) / SR

    strong = rms > STRONG * rms.max()      # far above any noise: music, however noisy its spectrum (big chords)
    span = int(TONAL_SPAN * fps)
    is_loud = rms > floor * rms.max()

    def first_run(order):
        """The first frame (in scan order) above the floor that sounds like music and is followed, within
        TONAL_SPAN, by TONAL_RUN frames that do -- tonal ones counting down to QUIET (a soft note fades fast)."""
        heard = order[rms[order] > QUIET * rms.max()]
        for s0 in range(0, len(heard), 256):
            block = heard[s0:s0 + 256 + 4 * span]
            ok = _tonal(y, block, hop) | strong[block]
            for k in range(min(256, len(block))):
                if not (ok[k] and is_loud[block[k]]):
                    continue
                near = np.abs(block[k:] - block[k]) <= span
                near = near[:np.argmin(near)] if not near.all() else near
                if ok[k:k + len(near)].sum() >= TONAL_RUN:
                    return int(block[k])
        return None
    a = first_run(np.arange(n))
    b = first_run(np.arange(n)[::-1])
    if a is None or b is None or b <= a:
        return loud[0] / fps, (loud[-1] + 1) / fps
    back = int(ATTACK_BACK * fps)        # the attack of the first sound is noisy (a hammer hitting strings): it
    level = 0.3 * rms[a:a + TONAL_RUN].max()     # belongs to the music when it is about as loud, right before it
    k = a
    while k > 0 and a - k < back and rms[k - 1] >= level:
        k -= 1
    return k / fps, (b + 1) / fps


def chord_rolls(onsets):
    """Groups of onsets (s, sorted) that are one chord played a few hundredths apart - as a performance's MIDI
    has them: each CHORD_GAP or less after the one before, the whole no wider than CHORD_SPAN. For `align`'s
    `rolls` (the reference's rolled chords): one event, snapped as one, its notes keeping their spacing."""
    out, group = [], []
    for t in onsets:
        if group and t - group[-1] <= CHORD_GAP and t - group[0] <= CHORD_SPAN:
            group.append(t)
            continue
        if len(group) > 1:
            out.append(tuple(group))
        group = [t]
    if len(group) > 1:
        out.append(tuple(group))
    return out


def _local_line(x, y, win, iters=4, keep=0.03):
    """y where a line through the points within +-win of each x (increasing) puts it: fitted by least squares, then
    again without the points further than `keep` (or three times the typical distance) from their lines; y itself
    where fewer than three points are left to draw one."""
    x0, y0 = x[0], y[0]
    x, y = x - x0, y - y0                              # (small numbers for the running sums)
    lo, hi = np.searchsorted(x, x - win, "left"), np.searchsorted(x, x + win, "right")
    w = np.ones(len(x))
    fit = y
    for _ in range(iters):
        n, sx, sy, sxx, sxy = (s[hi] - s[lo] for s in
                               (np.r_[0.0, np.cumsum(v)] for v in (w, w * x, w * y, w * x * x, w * x * y)))
        den = n * sxx - sx * sx
        ok = (n >= 3) & (den > 1e-9 * n * n)
        m = np.maximum(n, 1.0)
        slope = np.where(ok, (n * sxy - sx * sy) / np.where(ok, den, 1.0), 0.0)
        fit = np.where(ok, sy / m + slope * (x - sx / m), y)
        off = np.abs(y - fit)
        w = (off <= max(keep, 3 * float(np.median(off)))).astype(float)
    return fit + y0


def steady_line(nominal, actual):
    """Where each onset lies if the recording keeps the MIDI's own timing - made from it: rendered, or recorded with
    it -: on a line through its neighbours (`_local_line`, STEADY_WINDOW either side). None if it doesn't: too few
    onsets to tell, or more than STEADY_SHARE of them off their lines (another performance's own timing)."""
    x, y = np.asarray(nominal, float), np.asarray(actual, float)
    if len(x) < STEADY_MIN:
        return None
    line = _local_line(x, y, STEADY_WINDOW)
    if np.mean(np.abs(y - line) > STEADY_STRAY) > STEADY_SHARE:
        return None
    return line


def align(notes, y, rolls=None, spectra_out=None, heard=None):
    """
    The time map from the MIDI's seconds to the recording's: `notes` (midi pitch, start, end, ...) in seconds, `y`
    the recording (mono float32 at SR); `rolls`: groups of onset times played as one event (None: chord_rolls).
    `spectra_out` (a dict), if given, gets the refinement's spectra ("L", "flux", "fps", "a0") for `attacks_from`.
    `heard`: the recording's transcription (transcriber.Heard) - matched instead of its spectrum (`heard_features`,
    `_refine_heard`). Raises SyncError when there's nothing to fit.
    """
    notes = sorted(notes, key=lambda n: n[1])
    if len(notes) < MIN_NOTES:
        raise SyncError("the MIDI has too few notes to sync")
    if len(y) < SR // 2:
        raise SyncError("the recording is too short")
    a0, a1 = _active_range(y)
    s0, s1 = notes[0][1], max(n[2] for n in notes)
    if a1 - a0 < 0.5 * (s1 - s0) * 0.25:
        raise SyncError("the recording is much shorter than the MIDI")
    ya = y[int(a0 * SR):int(a1 * SR)]
    shifted = [(p, s - s0, e - s0) for p, s, e, *_ in notes]
    ls = s1 - s0
    held = shifted[-1][1] + HOLD_AFTER if HOLD_AFTER is not None else None   # the last chord has sounded
    onsets = np.unique(np.round([n[1] for n in shifted], 4))
    if rolls is None:
        rolls = chord_rolls(onsets)
        rolls_s = rolls
    else:
        rolls_s = [tuple(t - s0 for t in r) for r in rolls]

    def features(fps):
        if heard is None:
            return score_features(shifted, fps, ls), audio_features(ya, fps)
        return roll_features(shifted, fps, ls), heard_features(heard, a0, len(ya) // (SR // fps) + 1, fps)

    # coarse: the whole matrix at 10 frames/s
    fc = 10
    Xc, Yc = features(fc)
    nxc = len(Xc)
    wc = _coarse_path(Xc, Yc, fc, None if held is None else int(np.ceil(held * fc)))

    # fine: 50 frames/s inside a corridor around the coarse path
    ff = 50
    Xf, Yf = features(ff)
    nx, ny = len(Xf), len(Yf)
    centre = np.interp(np.arange(nx) / ff, np.arange(nxc) / fc, wc / fc) * ff
    r = np.full(nx, int(CORRIDOR * ff))
    r[max(nx - int(END_SPAN * ff), 0):] = int(END_CORRIDOR * ff)   # the last seconds: the final chord may ring on
    lo = np.maximum.accumulate(np.clip(np.round(centre - r), 0, ny - 1)).astype(int)
    hi = np.maximum.accumulate(np.clip(np.round(centre + r) + 1, 1, ny)).astype(int)
    lo[0] = 0
    free = None if held is None else int(np.ceil(held * ff))
    wf = _fill(_dtw(Xf, Yf, lo, hi, fps=ff, open_end=True, centre=centre, pull=PULL, free_from=free))
    wf = np.maximum.accumulate(wf) / ff                                  # recording time of each MIDI frame

    est = np.interp(onsets, np.arange(nx) / ff, wf)

    def judged(wf_, est_, shifts_, strength_, clarity_):
        # strictly increasing: an onset no later than the one before is lifted just past it (the reference added
        # 10 us per onset to them all - a ramp of 0.2 s by a long performance's 20,000th onset)
        k = np.arange(len(est_)) * 1e-5
        est_ = np.maximum.accumulate(est_ - k) + k
        conf_, ev_ = onset_confidence(Xf, Yf, wf_, onsets, est_, shifts_, strength_, clarity_, ff)
        return est_, shifts_, conf_, ev_

    if heard is None:
        spec = _spectra(ya, max(p for p, _, _ in shifted))
    else:
        spec = _heard_spectra(heard, a0, len(ya) / SR)
    est2, strength, clarity = _refine(spec, shifted, onsets, est, rolls_s, reach=False)
    fit, found = judged(wf, est2, est2 - est, strength, clarity), (strength, clarity)
    late2, lstrength, lclarity = _refine(spec, shifted, onsets, est, rolls_s)
    if late2[-1] - est2[-1] > ANCHOR_LATE:
        # The final chord may come well after where the alignment put it: the performer paused before it,
        # and the last chord (held at no cost) took over what was played before.  Align again with the final
        # chord held back to that attack, so that the music before it reaches up to where it is really
        # played -- and keep whichever of the two fits the recording better (the attack found that late may
        # be applause, a cough, or a passage the MIDI does not have).
        k = int(np.round(late2[-1] * ff))
        last_row = int(onsets[-1] * ff)
        lo2, hi2 = lo.copy(), hi.copy()
        lo2[last_row:] = np.maximum(lo2[last_row:], min(k, ny - 1))
        hi2[:last_row] = np.minimum(hi2[:last_row], k)
        hi2 = np.maximum(hi2, lo2 + 1)
        # every row's window reaches the next one's first column: the corridor ahead may have ended short of the
        # final chord's attack, and a path that can't get from one row to the next is no path at all
        hi2[:-1] = np.maximum(hi2[:-1], lo2[1:])
        w2 = _dtw(Xf, Yf, lo2, hi2, fps=ff, open_end=True, centre=centre, pull=PULL, free_from=free)
        if not np.isnan(w2).any():                      # (a path that broke off is no fit)
            wf2 = np.maximum.accumulate(w2) / ff
            e2 = np.interp(onsets, np.arange(nx) / ff, wf2)
            est3, strength3, clarity3 = _refine(spec, shifted, onsets, e2, rolls_s)
            other = judged(wf2, est3, est3 - e2, strength3, clarity3)
            if overall_confidence(other[2]) >= overall_confidence(fit[2]) - ANCHOR_TOLERANCE:
                fit, wf, found = other, wf2, (strength3, clarity3)
    elif late2[-1] - est2[-1] > 1e-3:
        fit, found = judged(wf, late2, late2 - est, lstrength, lclarity), (lstrength, lclarity)
    est, shifts, conf, evidence = fit
    # A recording made from the MIDI keeps its timing: there an onset the attack search took off the line through
    # its neighbours took another note's attack (a repeated chord's, a neighbour's) - back on the line with it
    line = steady_line(onsets, est)
    if line is not None:
        back = (np.abs(est - line) > STEADY_STRAY) & (np.abs(shifts) > STEADY_SNAPPED)
        if back.any():
            new = np.where(back, line, est)
            est, shifts, conf, evidence = judged(wf, new, shifts + (new - est), *found)
    if spectra_out is not None:
        spectra_out.update(spec, a0=a0)
    return Alignment(onsets + s0, est + a0 + ATTACK_LAG, shifts, conf, evidence, steady=line is not None)


# ------------------------------------------------------------------------------------ confidence
ATTACK_FLOOR, ATTACK_FULL = 1.5, 2.6   # attack specificity (onset energy in the note's bins vs the average bin) that counts as unmistakable
CLEAR_FLOOR, CLEAR_FULL = 1.8, 4.0   # broadband attack clarity (z-score against the surrounding seconds)
CLEAR_NEEDS_MATCH = 0.6      # match (0..1) at which a clear attack counts in full
MATCH_FULL = 0.13        # how far the fit's similarity must stand above that of unrelated moments to be fully convincing
MATCH_DECOYS = (-4.0, -2.5, -1.2, 1.2, 2.5, 4.0)   # seconds the recording is shifted by for the comparison
SIM_WINDOW = 0.15        # seconds after the onset over which the match is averaged
STEADY_FREE = 0.9        # a note's tempo may differ from its neighbours' by e^0.9 = 2.5x at no cost
STEADY_SPAN = 1.0
SNAP_FREE = 0.10         # snapping an onset by less than this (s) says nothing against it
SNAP_SPAN = 0.30
CONF_WEIGHTS = {"attack": 0.40, "match": 0.35, "steady": 0.15, "snap": 0.10}


def onset_confidence(Xf, Yf, wf, onsets, est, shifts, strength, clarity, ff):
    """How sure the alignment is about every onset (0..1), from four independent kinds of evidence:

    * attack  - did an attack turn up where the note was placed: one specific to the note's own pitches, or
                simply an unmistakable event (big chords after a rest)?
    * match   - does the recording sound like the MIDI around that moment (pitch content, along the path)?
    * steady  - is the local tempo believable compared with the notes around it (no sudden lurches)?
    * snap    - did the attack search agree with the coarse alignment, or did it have to drag the note far?
    Also returns the four components."""
    n = len(onsets)
    ny = len(Yf)
    cols = np.clip(np.round(wf * ff).astype(int), 0, ny - 1)
    has = np.linalg.norm(Xf, axis=1) > 1e-6           # frames where the MIDI has something to say

    def frame_sim(c):
        out = np.full(len(Xf), -1.0)
        for d in (-2, -1, 0, 1, 2):                   # a couple of frames of slack either way
            out = np.maximum(out, np.einsum("ij,ij->i", Yf[np.clip(c + d, 0, ny - 1)], Xf))
        return out

    sim = frame_sim(cols)
    # what the same MIDI frames would match if the recording were somewhere else: the typical similarity
    # of unrelated moments.  A fit is convincing when it stands out from that.
    base = np.mean([frame_sim(np.clip(cols + int(round(o * ff)), 0, ny - 1)) for o in MATCH_DECOYS], axis=0)
    w = max(int(SIM_WINDOW * ff), 1)
    match = np.zeros(n)
    sim_raw = np.zeros(n)
    for k, t in enumerate(onsets):
        i = int(round(t * ff))
        m = has[i:i + w]
        if m.any():
            match[k] = float(np.mean((sim - base)[i:i + w][m]))
            sim_raw[k] = float(np.mean(sim[i:i + w][m]))
    match_c = np.clip(match / MATCH_FULL, 0, 1)
    attack_c = np.clip((strength - ATTACK_FLOOR) / (ATTACK_FULL - ATTACK_FLOOR), 0, 1)
    clear_c = np.clip((clarity - CLEAR_FLOOR) / (CLEAR_FULL - CLEAR_FLOOR), 0, 1)
    # an attack that merely stands out counts only where the recording also sounds like the MIDI there
    attack_c = np.maximum(attack_c, clear_c * np.clip(match_c / CLEAR_NEEDS_MATCH, 0, 1))

    steady_c = np.ones(n)
    if n > 2:
        gaps = np.diff(onsets)
        r = np.diff(est) / np.maximum(gaps, 1e-3)
        lr = np.log(np.clip(r, 1e-3, 1e3))
        med = np.array([np.median(lr[max(0, i - 6):i + 7]) for i in range(len(lr))])
        g = np.clip(1 - np.maximum(np.abs(lr - med) - STEADY_FREE, 0) / STEADY_SPAN, 0, 1)
        steady_c = np.minimum(np.r_[g, g[-1]], np.r_[g[0], g])
    snap_c = np.clip(1 - np.maximum(np.abs(shifts) - SNAP_FREE, 0) / SNAP_SPAN, 0, 1)
    conf = (CONF_WEIGHTS["attack"] * attack_c + CONF_WEIGHTS["match"] * match_c +
            CONF_WEIGHTS["steady"] * steady_c + CONF_WEIGHTS["snap"] * snap_c)
    ev = {"attack": attack_c, "match": match_c, "steady": steady_c, "snap": snap_c, "sim": sim_raw, "margin": match}
    return np.clip(conf, 0, 1), ev


LOST_BELOW = 0.4         # a note this unsure counts as lost
MILD_WEIGHT = 0.4        # how much general, diffuse uncertainty weighs...
LOST_WEIGHT = 1.2        # ...against the share of notes that were lost (a few bad bars matter more)


def overall_confidence(conf):
    """One number (0..1) for the whole fit.  Real recordings leave a little doubt about many notes (dense
    chords, a pedalled bass), which says little about the result; notes that are plainly lost -- a skipped
    or misread bar -- say a lot.  So: 1 minus a small share of the average doubt, minus the share of lost
    notes times a larger factor.  Calibrated so that a good fit of a real performance with a few trouble
    spots lands around 90 %, and a recording of something else lands near zero."""
    if conf is None or len(conf) == 0:
        return 0.0
    c = np.asarray(conf, float)
    score = 1.0 - MILD_WEIGHT * np.mean(1.0 - c) - LOST_WEIGHT * np.mean(c < LOST_BELOW)
    # when the average itself is poor the recording is probably something else: never let the lenient
    # per-note weighting hide that
    score *= float(np.clip((c.mean() - 0.3) / 0.45, 0.0, 1.0))
    return float(np.clip(score, 0, 1)) + 0.0


SNAP_WINDOW = 0.55       # how far (s) from the DTW estimate an attack may be taken in dense music...
SNAP_SPARSE = 2.5        # ...and this many times the gap to the neighbouring notes in sparse music (a long pause)
SNAP_MAX = 3.0
SNAP_CANDIDATES = 10
SNAP_CAP = 6.0           # attacks stronger than this (z) count no more
SNAP_PEAK = 0.9          # an attack must stand this far (z) above the rest of the window to be a candidate
SNAP_FREE_RATIO = 2.2    # an interval between two notes may differ from the DTW's by this factor at no cost
SNAP_RATIO_COST = 1.5
SNAP_MATCH = 5.0         # weight of how well the sound after an attack holds the pitches of its notes
SNAP_NEAR = 0.2          # notes written closer than this (s) are expected to be played close together
SNAP_EARLY = 0.25        # ...and one that lies more than this ahead of the next one is suspicious
SNAP_TOGETHER = 0.03     # how close to the next note's attack a candidate must be to count as the same moment
SNAP_GRACE = 0.05        # notes written closer than this (s) before a chord are grace notes, played with it or before
FINAL_EVENT = 0.1        # onsets this close (s) before the last one belong to the final chord
SNAP_DIST_FREE = 0.03    # an attack this close (s) to the DTW's estimate costs nothing to snap to...
SNAP_DIST_COST = 1.0     # ...one further costs this much strength per 0.1 s beyond (a repeated chord's previous
                         # attack, a neighbour's, a low note's slow rise: most snaps of 80 ms or more were wrong)
SNAP_CONSENSUS = 2       # events either side whose moves (median) re-centre that cost in a second pass (0: none),
SNAP_CONSENSUS_COST = 2.0    # ...at this cost: a note or two snapped away from where their neighbours went come
                             # back, three or more moved together (the DTW off for a moment) keep their move (wider,
                             # such short runs were held where the DTW had them)


RUN_MIN = 8              # this many notes or more, written evenly...
RUN_GAP = 0.15           # ...at most this far apart (s), always going up or always going down, make a run
RUN_MAX = 48             # (longer even passages keep their rubato: they are not runs)
RUN_STEP = 5             # semitones a run moves at most from one note to the next (a scale, an arpeggio)
RUN_SLACK = 0.6          # how far (s) the start and the end of a run may move from the DTW estimate
RUN_BENDS = np.linspace(-0.75, 0.75, 13)   # accelerando (+) / ritardando (-) through a run


def _runs(onsets, by_time):
    """(first, last) onset index of every scale-like run: RUN_MIN to RUN_MAX notes written at one short, even
    spacing whose lowest pitch keeps going the same way in small steps."""
    gaps = np.diff(onsets)
    low = [min(by_time.get(round(t, 4), [0])) for t in onsets]
    out, i = [], 0

    def step(k):     # the direction from note k to note k + 1, 0 when it is no run step
        d = low[k + 1] - low[k]
        return np.sign(d) if 0 < abs(d) <= RUN_STEP else 0

    while i < len(gaps):
        j, way = i, step(i)
        while (j + 1 < len(gaps) and gaps[i] <= RUN_GAP and abs(gaps[j + 1] - gaps[i]) <= 0.05 * gaps[i]
               and way != 0 and step(j + 1) == way):
            j += 1
        if gaps[i] <= RUN_GAP and RUN_MIN <= j - i + 2 <= RUN_MAX and way != 0:
            out.append((i, j + 1))
        i = j + 1
    return out


def _fit_runs(flux, fps, binhz, by_time, onsets, est):
    """Re-time the DTW estimate of every run as one smooth curve.

    In a fast, pedalled run (a scale in octaves) every note shares its pitches with the note an octave further
    on, so neither the DTW nor the attack of a single note can tell where in the run the recording is; the DTW
    can run ahead and then wait at the top.  The whole run can: its notes are placed on the curve from a start
    to an end time, straight or bending (speeding up or slowing down), that best covers the attacks of each
    note's own fundamentals, searched within RUN_SLACK of the DTW's start and end."""
    est = np.array(est, float)
    nb = flux.shape[1]
    for i, j in _runs(onsets, by_time):
        lo_t, hi_t = est[i] - RUN_SLACK - 0.1, est[j] + RUN_SLACK + 0.1
        a, b = max(int(lo_t * fps), 2), min(int(hi_t * fps) + 1, len(flux))
        if b - a < 10:
            continue
        Z = []
        for k in range(i, j + 1):
            bins = []
            for p in by_time.get(round(onsets[k], 4), ()):
                c = int(round(440.0 * 2 ** ((p - 69) / 12) / binhz))
                if 1 <= c < nb - 1:
                    bins += [c - 1, c, c + 1]
            curve = flux[a:b][:, bins].sum(axis=1, dtype=np.float32) if bins else np.zeros(b - a)
            z = (curve - curve.mean()) / (curve.std() + 1e-6)
            Z.append(np.maximum.reduce([z, np.r_[z[1:], z[-1]], np.r_[z[0], z[:-1]]]))   # a frame of slack
        Z = np.array(Z)
        u = (onsets[i:j + 1] - onsets[i]) / (onsets[j] - onsets[i])
        lo_s = est[i - 1] + 0.02 if i > 0 else -np.inf
        hi_e = est[j + 1] - 0.02 if j + 1 < len(est) else np.inf
        starts = np.arange(max(est[i] - RUN_SLACK, lo_s), est[i] + RUN_SLACK, 1 / fps)
        ends = np.arange(est[j] - RUN_SLACK, min(est[j] + RUN_SLACK, hi_e), 1 / fps)
        best, arg = -np.inf, None
        rows = np.arange(len(u))[:, None]
        for bend in RUN_BENDS:
            shape = u + bend * u * (1 - u)                      # monotone for |bend| < 1
            for ts in starts:
                span = ends - ts
                ok = span > 0.5 * (onsets[j] - onsets[i])       # never squeeze a run to less than half its length
                if not ok.any():
                    continue
                t = ts + shape[:, None] * span[None, ok]        # (notes, end times)
                f = np.clip(np.round(t * fps).astype(int) - a, 0, b - a - 1)
                score = Z[rows, f].sum(axis=0)
                m = int(np.argmax(score))
                if score[m] > best:
                    best, arg = score[m], ts + shape * span[ok][m]
        if arg is not None:
            est[i:j + 1] = arg
    return est


ROLL_MATCH = 0.01        # how close (s) an onset must lie to a time of a roll to be one of its notes
ROLL_REACH = 0.08        # the attacks of the notes of a roll lie within twice this (s) of each other


def _events(onsets, rolls=()):
    """The first and last onset of the event every onset belongs to: a single note or chord, or all the notes of
    a rolled chord (or a chord played a little apart)."""
    n = len(onsets)
    first, last = np.arange(n), np.arange(n)
    for r in rolls:
        i = int(np.searchsorted(onsets, min(r) - ROLL_MATCH))
        j = int(np.searchsorted(onsets, max(r) + ROLL_MATCH, side="right")) - 1
        if j > i:
            first[i:j + 1] = np.minimum(first[i:j + 1], first[i])
            last[i:j + 1] = j
    return first, last


def _room(onsets, first, last):
    """Distance (s) from every onset to the nearest onset of another event.  The notes of a rolled chord are
    written a few hundredths apart; measured note by note they would look like the densest music and only be
    searched for close to the DTW estimate, even after a long pause the DTW got wrong."""
    n = len(onsets)
    before = np.where(first > 0, onsets - onsets[np.maximum(first - 1, 0)], np.inf)
    after = np.where(last < n - 1, onsets[np.minimum(last + 1, n - 1)] - onsets, np.inf)
    return np.minimum(before, after)


SPEC_TOP = 4000.0        # Hz: the attack's specificity and clarity are judged below this


def _spectra(ya, top_pitch=HI_MIDI + 24):
    """
    What the refinement (and the attacks for snapping) look at, worked out once, a block of frames at a time: the
    log spectrum L (frames of 10 ms x bins) and its onset flux - only up to the bins the notes' pitches (to
    `top_pitch`) and their third harmonics need, kept as float16 (a long recording's whole spectrum, twice, took
    gigabytes) - and two broadband curves: `bf`, the flux to SPEC_TOP (an attack's clarity), and `broad`, how much
    of the whole spectrum just rose (the attacks for snapping); with their frame rate and bin width.
    """
    hop, n_fft = 221, 2048                              # 10 ms
    binhz = SR / n_fft
    nb = n_fft // 2 + 1
    top = min(int(SPEC_TOP / binhz), nb)
    keep = int(min(nb, max(top + 1, round(440.0 * 2 ** ((top_pitch - 69) / 12) * 3 / binhz) + 3)))
    frames = _frames(ya, n_fft, hop)
    win = np.hanning(n_fft).astype(np.float32)
    scale = np.float32(30.0 / (_stft_level(frames, win, 99.5, 10) + 1e-9))
    n = len(frames)
    L = np.empty((n, keep), np.float16)
    flux = np.zeros((n, keep), np.float16)
    bf = np.zeros(n, np.float32)
    broad = np.zeros(n, np.float32)
    prev = None                                         # (the block before's last two frames: the flux looks back)
    for s in range(0, n, 512):
        Lb = np.log1p(_mag(frames[s:s + 512], win) * scale)
        ext = Lb if prev is None else np.vstack([prev, Lb])
        d = len(ext) - len(Lb)                          # (rows of ext before this block's first)
        f = np.zeros_like(Lb)
        r0 = max(2 - d, 0)                              # (the very first frames have nothing to look back on)
        f[r0:] = np.maximum(ext[d + r0:] - np.maximum(ext[d + r0 - 1:-1], ext[d + r0 - 2:-2]), 0)
        r1 = max(1 - d, 0)
        broad[s + r1:s + len(Lb)] = np.maximum(ext[d + r1:] - ext[d + r1 - 1:-1], 0).sum(axis=1)
        L[s:s + len(Lb)] = Lb[:, :keep]
        flux[s:s + len(Lb)] = f[:, :keep]
        bf[s:s + len(Lb)] = f[:, 5:top].sum(axis=1)
        prev = Lb[-2:]
    return {"L": L, "flux": flux, "bf": bf, "broad": broad, "fps": SR / hop, "binhz": binhz, "top": top,
            "dur": len(ya) / SR}


def _refine(spec, notes, onsets, est, rolls=(), reach=True):
    """Choose, for every onset, the attack of its own pitches that makes the best monotone sequence.

    Candidates are the peaks of a per-pitch onset detector around the DTW estimate; a Viterbi pass
    maximises their strength while keeping the order and not changing the spacing of neighbouring
    notes by more than SNAP_FREE_RATIO. (A transcription's spectra: `_refine_heard`.)"""
    if spec.get("heard"):
        return _refine_heard(spec, notes, onsets, est, rolls, reach)
    L, flux, fps, binhz = spec["L"], spec["flux"], spec["fps"], spec["binhz"]
    nb = flux.shape[1]                                  # (the bins kept: every one the notes' pitches need)
    by_time = {}
    for p, s, *_ in notes:
        by_time.setdefault(round(s, 4), []).append(p)
    est = _fit_runs(flux, fps, binhz, by_time, onsets, est)

    first, last = _events(onsets, rolls)
    room = _room(onsets, first, last)
    cands = []     # per onset: (times, strengths); the DTW estimate is always one of them
    norm = []      # per onset: (mean, std) of its onset curve in its window, to judge other moments the same way
    own_bins = []  # per onset: the spectrum bins of its notes' pitches (for judging the attack afterwards)
    last_chord = onsets[-1] - FINAL_EVENT    # the last chord (with the notes written just before it): a performer
    for (t, e), rm in zip(zip(onsets, est), room):     # may pause before it for as long as they like
        win = float(np.clip(SNAP_SPARSE * rm, SNAP_WINDOW, SNAP_MAX))
        far = spec["dur"] - e if reach and t >= last_chord else win
        bins = []
        for p in by_time.get(round(t, 4), ()):
            f0 = 440.0 * 2 ** ((p - 69) / 12)
            for h in (1, 2, 3):
                b = int(round(f0 * h / binhz))
                if 1 <= b < nb - 1:
                    bins += [b - 1, b, b + 1]
        own_bins.append(bins)
        a, b = max(int((e - win) * fps), 1), min(int((e + max(win, far)) * fps) + 1, len(flux) - 1)
        if not bins or b - a < 5:
            cands.append((np.array([e]), np.array([0.0])))
            norm.append(None)
            continue
        curve = flux[a:b][:, bins].sum(axis=1, dtype=np.float32)
        norm.append((curve.mean(), curve.std() + 1e-6))
        z = (curve - norm[-1][0]) / norm[-1][1]
        peaks = [i for i in range(1, len(z) - 1) if z[i] >= z[i - 1] and z[i] > z[i + 1] and z[i] > SNAP_PEAK]
        peaks = sorted(peaks, key=lambda i: -z[i])[:SNAP_CANDIDATES]
        times, strength = [], []
        for i in peaks:
            den = z[i - 1] - 2 * z[i] + z[i + 1]
            d = 0.5 * (z[i - 1] - z[i + 1]) / den if den else 0.0
            times.append((a + i + d) / fps - 0.005)
            strength.append(min(z[i], SNAP_CAP))
        times.append(e)
        strength.append(0.0)                            # no evidence for "keep the estimate"
        o = np.argsort(times)
        cands.append((np.array(times)[o], np.array(strength)[o]))

    n = len(onsets)
    if SNAP_MATCH:
        # Is the sound right after a candidate more like this event than the one before?  The ring of a chord
        # held through a pause otherwise passes for the attack of the next one (and every later chord of a run
        # of identical ones then takes the attack of the chord before it).
        fr = np.arange(nb) * binhz
        ok = np.nonzero((fr > 60.0) & (fr < 2000.0))[0]
        M = np.zeros((nb, 12), np.float32)
        M[ok, np.round(12 * np.log2(fr[ok] / 440.0) + 69).astype(int) % 12] = 1.0
        pc = np.concatenate([L[s:s + 4096].astype(np.float32) @ M for s in range(0, len(L), 4096)]) if len(L) \
            else np.zeros((0, 12), np.float32)
        cs = np.vstack([np.zeros(12), np.cumsum(pc, axis=0, dtype=np.float64)])

        def classes(g):
            v = np.zeros(12)
            for i in range(first[g], last[g] + 1):
                for p in by_time.get(round(onsets[i], 4), ()):
                    v[p % 12] = 1.0
            return v / (np.linalg.norm(v) + 1e-9)
        for k in range(1, n):
            if first[k] == 0:
                continue
            v, u = classes(k), classes(first[k] - 1)
            tk, sk = cands[k]
            a = np.clip(((tk + 0.03) * fps).astype(int), 0, len(cs) - 2)
            b = np.clip(((tk + 0.25) * fps).astype(int), a + 1, len(cs) - 1)
            c = cs[b] - cs[a]
            c = c / (np.linalg.norm(c, axis=1, keepdims=True) + 1e-9)
            cands[k] = (tk, sk + SNAP_MATCH * (c @ v - c @ u))

    # A roll is one event.  Its notes' attacks scatter by a few hundredths: gather them into clusters, each
    # judged by how well all the notes start there, at the moment of its strongest attack.
    for g in np.unique(first[last > first]):
        e = last[g]
        tt = np.concatenate([cands[k][0] for k in range(g, e + 1)])
        ss = np.concatenate([cands[k][1] for k in range(g, e + 1)])
        who = np.concatenate([np.full(len(cands[k][0]), k) for k in range(g, e + 1)])
        o = np.argsort(tt)
        tt, ss, who = tt[o], ss[o], who[o]
        ts, st = [], []
        i = 0
        while i < len(tt):
            j = i
            while j + 1 < len(tt) and tt[j + 1] - tt[j] <= SNAP_TOGETHER and tt[j + 1] - tt[i] <= 2 * ROLL_REACH:
                j += 1
            best = {}
            for t, v, k in zip(tt[i:j + 1], ss[i:j + 1], who[i:j + 1]):
                best[k] = max(best.get(k, 0.0), v)
            ts.append(tt[i + int(np.argmax(ss[i:j + 1]))])
            st.append(sum(best.values()) / (e - g + 1))
            i = j + 1
        cands[g] = (np.array(ts), np.array(st))

    # Viterbi over the candidates of the events (a roll by its first note)
    heads = np.nonzero(first == np.arange(n))[0]

    def worth(k, centre, cost):
        """A candidate's strength, less what lying far from `centre` costs. Not the final chord's: it may come after
        a pause, and were the refinements with and without `reach` to disagree over it, `align` would align again
        for nothing."""
        tk, sk = cands[k]
        if not cost or onsets[k] >= last_chord:
            return sk
        return sk - cost * np.maximum(np.abs(tk - centre) - SNAP_DIST_FREE, 0) / 0.1

    def viterbi(centres, cost):
        score = [worth(heads[0], centres[0], cost).copy()]
        back = []
        for i, (h, k) in enumerate(zip(heads[:-1], heads[1:])):
            tk, _ = cands[k]
            sk = worth(k, centres[i + 1], cost)
            tp, _ = cands[h]
            d_est = max(est[k] - est[h], 1e-3)
            dt = tk[:, None] - tp[None, :]                  # (cand k, cand h)
            ratio = np.abs(np.log(np.maximum(dt, 1e-3) / d_est))
            pen = SNAP_RATIO_COST * np.maximum(ratio - np.log(SNAP_FREE_RATIO), 0)
            pen = np.where(dt < 0.012, 1e3, pen)            # notes cannot be simultaneous or reversed
            tot = score[-1][None, :] - pen
            j = np.argmax(tot, axis=1)
            score.append(sk + tot[np.arange(len(tk)), j])
            back.append(j)
        pick = [int(np.argmax(score[-1]))]
        for i in range(len(heads) - 2, -1, -1):
            pick.append(int(back[i][pick[-1]]))
        return pick[::-1]
    pick = viterbi(est[heads], SNAP_DIST_COST)
    if SNAP_CONSENSUS and len(heads) > 2:
        # Again, each event now drawn towards where its neighbours went: the DTW may be off by a little for a
        # stretch (they all moved), or right where one attack alone pulled its note away (they stayed).
        moved = np.array([cands[h][0][j] for h, j in zip(heads, pick)]) - est[heads]
        w = SNAP_CONSENSUS
        padded = np.r_[np.full(w, np.nan), moved, np.full(w, np.nan)]
        either_side = np.r_[np.arange(w), np.arange(w + 1, 2 * w + 1)]      # (not the event itself)
        near = np.nanmedian(padded[np.arange(len(heads))[:, None] + either_side], axis=1)
        pick = viterbi(est[heads] + near, SNAP_CONSENSUS_COST)
    idx = [0] * n
    for h, j in zip(heads, pick):
        idx[h] = j
        for k in range(h + 1, last[h] + 1):             # the rest of a roll: at its first note's moment for now
            cands[k] = (cands[h][0][j:j + 1], cands[h][1][j:j + 1])
    # A note written right before the next one (a bass note under the first note of a run) can be played at the
    # very same instant, which the pairwise search above forbids; it then ends up at some earlier, fainter
    # attack of its own bins.  If a note sits far ahead of its neighbour while its own pitches also start at the
    # neighbour's moment, move it there.  That moment may lie outside the window the note's candidates were
    # taken from (the DTW can place such a note in the pause before the run), so it is judged directly.
    tempo = np.ones(n)
    for k in range(n):
        lo, hi = max(k - 4, 0), min(k + 4, n - 1)
        if onsets[hi] > onsets[lo]:
            tempo[k] = (est[hi] - est[lo]) / (onsets[hi] - onsets[lo])

    def attack(k, t):
        """How strongly the pitches of onset k start at moment t (z, as its candidates are judged)."""
        if norm[k] is None:
            return 0.0
        f = int(round((t + 0.005) * fps))
        tol = int(round(SNAP_TOGETHER * fps))
        z = (flux[max(f - tol, 0):f + tol + 1][:, own_bins[k]].sum(axis=1, dtype=np.float32) - norm[k][0]) \
            / norm[k][1]
        return min(float(z.max()), SNAP_CAP) if len(z) else 0.0
    for k in range(n - 1):
        near = onsets[k + 1] - onsets[k]
        t_k, t_next = cands[k][0][idx[k]], cands[k + 1][0][idx[k + 1]]
        if near < SNAP_NEAR and t_next - t_k > max(SNAP_EARLY, 2.5 * near * tempo[k]):
            # ...unless it is the next note that is late: grace notes struck in time, the chord they lead to
            # put at a later, weaker bump because its own attack lay outside the window searched.
            early = attack(k + 1, t_k) if near < SNAP_GRACE else 0.0
            if early > SNAP_PEAK and attack(k, t_k) + early > attack(k, t_next) + attack(k + 1, t_next):
                tn, sn = cands[k + 1]
                cands[k + 1] = (np.r_[tn, t_k], np.r_[sn, early])
                idx[k + 1] = len(tn)
                continue
            tk, sk = cands[k]
            close = [j for j in range(len(tk)) if abs(tk[j] - t_next) <= SNAP_TOGETHER and sk[j] > 0]
            if close:
                idx[k] = max(close, key=lambda j: sk[j])
            else:
                z = attack(k, t_next)
                if z > SNAP_PEAK:
                    cands[k] = (np.r_[tk, t_next], np.r_[sk, z])
                    idx[k] = len(tk)
    final = np.array([cands[k][0][idx[k]] for k in range(n)])
    # A roll unfolds from its moment at its written speed.
    for g in np.unique(first[last > first]):
        final[g:last[g] + 1] = final[g] + onsets[g:last[g] + 1] - onsets[g]
    # How specific is the attack at the chosen moment?  The onset energy in the note's own bins against the
    # average onset energy of the pitch range: about 1 for an unrelated moment (or noise), well above for a
    # note that really starts there.
    top = spec["top"]
    spec_ = np.zeros(n)
    for k, (t, bins) in enumerate(zip(final, own_bins)):
        f = int(round(t * fps))
        seg = flux[max(f - 2, 0):f + 3, :top].astype(np.float32)
        own = [b for b in bins if b < top]      # harmonics above the compared range do not count
        if own and len(seg):
            spec_[k] = float(seg[:, own].mean() / (seg.mean() + 1e-6))
    # How clear is the attack as an event?  The broadband onset energy there against the typical one of the
    # surrounding seconds.  Pitch specificity says little in sparse, heavy passages (a big chord lights up
    # every bin), but there an attack stands out as an event on its own.
    bf = spec["bf"]
    clarity = np.zeros(n)
    w = int(1.5 * fps)
    for k, t in enumerate(final):
        f = int(round(t * fps))
        loc = bf[max(f - w, 0):f + w]
        if len(loc) > 10:
            clarity[k] = (bf[max(f - 2, 0):f + 3].max() - np.median(loc)) / (loc.std() + 1e-9)
    return final, spec_, clarity


# ------------------------------------------------------------------------------------ syncing to a transcription
# The recording transcribed first (transcriber.py: which keys sound and which just started, 100 frames a second, and
# the onsets it hears) and the MIDI matched to that: the DTW compares the transcription with the MIDI's piano roll and
# its onsets (no partials: the model hears pitches), and every onset snaps to heard onsets of its own pitches. Tuned on
# rendered pairs (docs/ARCHITECTURE.md, "Syncing to a transcription").
TX_FPS = 100             # the transcription's frames a second (transcriber.FPS)
TX_FLOOR = 0.05          # model outputs below this are nothing
TX_AUDIO_NORM = 0.5      # a frame of the transcription is scaled up to full size from this size on
TX_TAIL = 0.6            # the MIDI's piano roll rings on after a note-off at this level (decaying: the pedal)
TX_LEVEL_W = 0.35        # weight of "which keys sound" against "which just started" (FLUX_W) in the DTW's match
TX_TOGETHER = 0.05       # heard onsets this close (s, the span) are one moment of an event
TX_STRENGTH = 6.0        # a candidate where all of an event's pitches start (as SNAP_CAP)
TX_SURE = 0.6            # a heard onset this sure (onset output) or more counts in full
TX_OWN = 0.05            # then each onset takes its own pitches' heard onsets within this (s) of its moment
TX_MIN_GAP = 0.012       # consecutive events at least this far apart (s)...
TX_CLOSE = 0.1           # ...unless written closer than this (s): then they may sound together
TX_LAG = 0.0025          # s the heard onsets are moved back by (the model's are 2-3 ms late on rendered pairs)


def _tx_pool(M, a0, n, fps, how):
    """n rows of the transcription's M (TX_FPS) from a0 (s) on, at fps: each the max or mean of the frames around
    its moment."""
    k = max(TX_FPS // fps, 1)
    s = int(round(a0 * TX_FPS)) - k // 2
    B = M[np.clip(np.arange(s, s + n * k), 0, len(M) - 1)].reshape(n, k, -1)
    return B.max(axis=1) if how == "max" else B.mean(axis=1)


def _scaled(x, floor):
    norm = np.linalg.norm(x, axis=1, keepdims=True)
    return (x / np.maximum(norm, floor)).astype(np.float32)


def _tx_combine(sounding, starting, floor):
    return np.hstack([TX_LEVEL_W * _scaled(sounding, floor), FLUX_W * _scaled(starting, floor)]) \
        / np.hypot(TX_LEVEL_W, FLUX_W)


def heard_features(heard, a0, n, fps):
    """n frames (fps) of a transcription from a0 (s) on, as audio_features has the recording: which keys sound (the
    frame output, averaged) and which just started (the onset output, its peak)."""
    sounding = np.maximum(_tx_pool(heard.frame, a0, n, fps, "mean") - TX_FLOOR, 0)
    starting = np.maximum(_tx_pool(heard.onset, a0, n, fps, "max") - TX_FLOOR, 0)
    return _tx_combine(sounding, starting, TX_AUDIO_NORM)


def roll_features(notes, fps, length):
    """What a transcription of the MIDI's notes would be (heard_features): its piano roll - ringing on a little after
    each note-off - and its onsets (blurred by a frame or two at 50 fps)."""
    n = int(length * fps) + 2
    sounding = np.zeros((n, 88), np.float32)
    starting = np.zeros((n, 88), np.float32)
    tail = TX_TAIL * np.exp(-np.arange(1, int(0.4 * fps) + 1) / (0.15 * fps))
    ker = ((-2, 0.2), (-1, 0.6), (0, 1.0), (1, 0.6), (2, 0.2)) if fps >= 50 else ((0, 1.0),)
    for pitch, start, end, *_ in notes:
        b = int(pitch) - 21
        if not 0 <= b < 88:
            continue
        a = min(int(round(start * fps)), n - 1)
        e = min(max(int(round(end * fps)), a + 1), n - 1)
        sounding[a:e + 1, b] = 1.0
        t = min(e + 1 + len(tail), n)
        sounding[e + 1:t, b] = np.maximum(sounding[e + 1:t, b], tail[:t - e - 1])
        for d, w in ker:
            if 0 <= a + d < n:
                starting[a + d, b] = max(starting[a + d, b], w)
    return _tx_combine(sounding, starting, 1.0)


def _heard_spectra(heard, a0, dur):
    """What `_refine_heard` looks at: the heard onsets (s from a0, pitch) of the music's stretch and how sure the
    model is of each (its onset output there)."""
    nt = np.asarray(heard.notes, float).reshape(-1, 2)
    keep = (nt[:, 0] >= a0 - 0.5) & (nt[:, 0] <= a0 + dur + 0.5)
    tn = nt[keep].copy()
    i = np.clip(np.round(tn[:, 0] * TX_FPS).astype(int), 0, len(heard.onset) - 1)
    sure = heard.onset[i, np.clip(tn[:, 1].astype(int) - 21, 0, 87)] if len(heard.onset) else np.zeros(len(tn))
    tn[:, 0] -= a0 + TX_LAG
    return {"heard": True, "notes": tn, "sure": np.asarray(sure, float), "dur": dur}


def _refine_heard(spec, notes, onsets, est, rolls=(), reach=True):
    """`_refine` on a transcription: every event's candidates are the moments where heard onsets of its own pitches
    gather (within TX_TOGETHER), each as strong as the share of its pitches heard starting there (how sure, up to
    TX_SURE); the Viterbi passes of `_refine` keep them in order (events written TX_CLOSE apart at least TX_MIN_GAP);
    then each onset takes its own pitches' heard onsets right there (TX_OWN). -> (times, strength, clarity), strength
    on `_refine`'s scale (ATTACK_FULL: every pitch heard)."""
    tn = spec["notes"]
    by_p = {}
    for p in np.unique(tn[:, 1]).astype(int):
        sel = tn[:, 1] == p
        o = np.argsort(tn[sel, 0])
        by_p[int(p)] = (tn[sel, 0][o], np.minimum(spec["sure"][sel][o] / TX_SURE, 1.0))
    by_time = {}
    for p, s, *_ in notes:
        by_time.setdefault(round(s, 4), []).append(int(p))
    first, last = _events(onsets, rolls)
    room = _room(onsets, first, last)
    n = len(onsets)
    last_chord = onsets[-1] - FINAL_EVENT
    heads = np.nonzero(first == np.arange(n))[0]
    cands = [None] * n
    for g in heads:
        e = est[g]
        win = float(np.clip(SNAP_SPARSE * room[g], SNAP_WINDOW, SNAP_MAX))
        far = spec["dur"] - e if reach and onsets[g] >= last_chord else win
        votes, who, sure, keys = [], [], [], 0
        for k in range(g, last[g] + 1):
            lag = onsets[k] - onsets[g]
            for p in sorted(set(by_time.get(round(onsets[k], 4), ()))):
                keys += 1
                if p not in by_p:
                    continue
                t, w = by_p[p]
                i0 = np.searchsorted(t, e - win + lag)
                i1 = np.searchsorted(t, e + max(win, far) + lag)
                votes += (t[i0:i1] - lag).tolist()
                sure += w[i0:i1].tolist()
                who += [keys] * (i1 - i0)
        ts, st = [e], [0.0]                              # (the DTW's estimate: no evidence for it)
        if votes:
            o = np.argsort(votes)
            v, wh, su = np.asarray(votes)[o], np.asarray(who)[o], np.asarray(sure)[o]
            i = 0
            while i < len(v):
                j = i
                while j + 1 < len(v) and v[j + 1] - v[i] <= TX_TOGETHER:
                    j += 1
                best = {}
                for key, s_ in zip(wh[i:j + 1], su[i:j + 1]):
                    best[key] = max(best.get(key, 0.0), s_)
                ts.append(float(np.median(v[i:j + 1])))
                st.append(TX_STRENGTH * sum(best.values()) / max(keys, 1))
                i = j + 1
        o = np.argsort(ts)
        cands[g] = (np.asarray(ts)[o], np.asarray(st)[o])

    def worth(k, centre, cost):
        tk, sk = cands[k]
        if not cost or onsets[k] >= last_chord:
            return sk
        return sk - cost * np.maximum(np.abs(tk - centre) - SNAP_DIST_FREE, 0) / 0.1

    def viterbi(centres, cost):
        score = [worth(heads[0], centres[0], cost).copy()]
        back = []
        for i, (h, k) in enumerate(zip(heads[:-1], heads[1:])):
            tk, _ = cands[k]
            sk = worth(k, centres[i + 1], cost)
            tp, _ = cands[h]
            d_est = max(est[k] - est[h], 1e-3)
            dt = tk[:, None] - tp[None, :]
            ratio = np.abs(np.log(np.maximum(dt, 1e-3) / d_est))
            pen = SNAP_RATIO_COST * np.maximum(ratio - np.log(SNAP_FREE_RATIO), 0)
            gap = TX_MIN_GAP if onsets[k] - onsets[last[h]] >= TX_CLOSE else 0.0
            pen = np.where(dt < gap, 1e3, pen)
            tot = score[-1][None, :] - pen
            j = np.argmax(tot, axis=1)
            score.append(sk + tot[np.arange(len(tk)), j])
            back.append(j)
        pick = [int(np.argmax(score[-1]))]
        for i in range(len(heads) - 2, -1, -1):
            pick.append(int(back[i][pick[-1]]))
        return pick[::-1]
    pick = viterbi(est[heads], SNAP_DIST_COST)
    if SNAP_CONSENSUS and len(heads) > 2:
        moved = np.array([cands[h][0][j] for h, j in zip(heads, pick)]) - est[heads]
        w = SNAP_CONSENSUS
        padded = np.r_[np.full(w, np.nan), moved, np.full(w, np.nan)]
        either_side = np.r_[np.arange(w), np.arange(w + 1, 2 * w + 1)]
        near = np.nanmedian(padded[np.arange(len(heads))[:, None] + either_side], axis=1)
        pick = viterbi(est[heads] + near, SNAP_CONSENSUS_COST)
    final = np.zeros(n)
    strength = np.zeros(n)
    for h, j in zip(heads, pick):
        t0, s0 = cands[h][0][j], cands[h][1][j]
        for k in range(h, last[h] + 1):
            tk = t0 + onsets[k] - onsets[h]
            own = []
            if s0 > 0:
                for p in set(by_time.get(round(onsets[k], 4), ())):
                    if p in by_p:
                        t = by_p[p][0]
                        i = np.searchsorted(t, tk - TX_OWN)
                        while i < len(t) and t[i] <= tk + TX_OWN:
                            own.append(t[i])
                            i += 1
            final[k] = float(np.median(own)) if own else tk
            strength[k] = ATTACK_FULL * s0 / TX_STRENGTH
    return final, strength, np.zeros(n)


def heard_attacks(heard, merge=0.015):
    """The recording's attacks for dragged notes to snap to, from its transcription: every heard onset (s), those
    closer than `merge` one moment."""
    t = np.sort(np.asarray(heard.onset_times(), float)) - TX_LAG
    if not len(t):
        return t
    return t[np.r_[True, np.diff(t) > merge]]


# ------------------------------------------------------------------------------------ attacks (snapping)
def attacks_from(spec, a0=0.0):
    """Times (s in the recording; the spectra start at `a0`) where something is struck: peaks of the broadband
    onset strength that stand out from the surrounding second. For dragged notes to snap to."""
    flux, fps = spec["broad"], spec["fps"]
    if len(flux) < 3:
        return np.zeros(0)
    w = int(round(fps))                                   # judged against the second around it
    pad = np.pad(flux, w, mode="edge")
    windows = sliding_window_view(pad, 2 * w + 1)[:len(flux)]
    z = (flux - np.median(windows, axis=1)) / (windows.std(axis=1) + 1e-9)
    peak = (flux[1:-1] >= flux[:-2]) & (flux[1:-1] > flux[2:]) & (z[1:-1] > 1.5)
    return (np.nonzero(peak)[0] + 1) / fps + a0 + ATTACK_LAG


# ------------------------------------------------------------------------------------ the editor's job
REJECT_BELOW = 0.65      # a fit less sure than this isn't offered: the recording is taken to be other music


def verdict(overall):
    """The reference's words for a fit's confidence (0..1)."""
    pct = int(round(overall * 100))
    return ("Few adjustments need to be made" if pct > 95 else
            "Some adjustments need to be made" if pct >= 85 else
            "Many adjustments need to be made")


def notes_of(columns):
    """[(pitch, start s, end s)] and the start ticks of the editor's pitched notes ({pitch, start, end, tick} columns:
    Document.planner_columns plus the ticks)."""
    p = columns["pitch"].tolist()
    s = columns["start"].tolist()
    e = columns["end"].tolist()
    return [(a, b, max(c, b + 0.02)) for a, b, c in zip(p, s, e)]


def sync_job(path, columns, heard=False, fetch=False, progress=None):
    """
    The worker's job: the recording at `path` decoded, the notes ({pitch, start, end (s), tick} columns) aligned
    to it, its attacks found. A dict of plain arrays: `ticks` (the first tick of each onset), `nominal` (its
    seconds in the MIDI), `actual` (in the recording), `confidence` (0..1 each), `overall`, `attacks` (s),
    `length` (the recording's, s), `snapped` (the share of onsets moved onto an attack), `heard`.
    `heard`: the recording is transcribed first (transcriber.heard: kept from before, or worked out - the model
    downloaded first if `fetch`) and the notes synced to that. `progress`: a jobs.Progress's path - the stages
    ("download", "transcribe", "sync") reported to it; the job stops (transcriber.Cancelled) once it's gone.
    """
    tick = None
    if progress:
        from .jobs import Progress
        tick = Progress(progress)
    y = decode_audio(path)
    tx = None
    if heard:
        from . import transcriber
        tx = transcriber.heard(path, tick.report if tick else None, tick.cancelled if tick else None, fetch)
        if tick:
            tick.report("sync", 0.0)
    notes = notes_of(columns)
    spec = {}
    al = align(notes, y, spectra_out=spec, heard=tx)
    # each onset's tick: the first of the notes that start then (rounded as `align` rounds them: 0.1 ms after the
    # first note)
    start = np.asarray(columns["start"], float)
    rel = np.round(start - start.min(), 4)
    ticks = np.asarray(columns["tick"], np.int64)
    order = np.lexsort((ticks, rel))
    first = order[np.r_[True, np.diff(rel[order]) > 0]]
    onset_ticks = ticks[first]
    if len(onset_ticks) != len(al.actual):              # (can't be: the same notes, rounded the same way)
        raise SyncError("the notes' onsets couldn't be matched up again")
    att = attacks_from(spec, spec.get("a0", 0.0)) if tx is None else heard_attacks(tx)
    del spec
    return {"ticks": onset_ticks, "nominal": np.asarray(al.nominal, float), "actual": np.asarray(al.actual, float),
            "confidence": np.asarray(al.confidence, float), "overall": float(al.overall),
            "attacks": np.asarray(att, float), "length": len(y) / SR,
            "snapped": float(np.mean(np.abs(al.shifts) > 0.001)) if len(al.shifts) else 0.0, "heard": tx is not None}

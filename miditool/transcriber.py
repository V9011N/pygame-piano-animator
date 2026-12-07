"""
transcriber.py - The notes a piano recording plays, heard by a neural network: Kong et al.'s high-resolution piano
transcription, its note model run in numpy (no PyTorch). For syncing to a recording (aligner.sync_job, `heard`).

Kong, Q., Li, B., Song, X., Wan, Y., Wang, Y.: High-resolution piano transcription with pedals by regressing onset
and offset times. IEEE/ACM Transactions on Audio, Speech, and Language Processing 29 (2021). The model as Qiuqiang
Kong's piano_transcription_inference has it (MIT licence); its trained weights (Zenodo record 4034264, CC BY 4.0) are
downloaded once, when the user agrees (`download`), into the app's cache folder (paths.cache_dir) and checked against
their MD5. The checkpoint is a pickle: `read_checkpoint` reads its tensors and refuses anything else in it.

`transcribe` runs the model over 20-second pieces of the recording (16 kHz) that overlap by 2.5 s either side - the
middle 15 s of each kept - a few at a time: for every 10 ms frame and each of the 88 keys how sure it is that a note
starts there (`onset`, the onset regression after its GRU) and that the key sounds (`frame`), and the onsets it hears
(the regression's peaks over ONSET_THRESHOLD, placed between frames as the package does). `heard` does that for a
recording's file - decoded by imageio-ffmpeg's ffmpeg - and keeps the result (`cache_path`, by the file's path, size
and time; the outputs to 1/255, `kept`), so syncing to it again is quick.
"""
from __future__ import annotations

import collections
import os
import pickle
import threading
import time
from dataclasses import dataclass

import numpy as np
from numpy.lib.stride_tricks import sliding_window_view

MODEL_URL = "https://zenodo.org/record/4034264/files/CRNN_note_F1%3D0.9677_pedal_F1%3D0.9186.pth?download=1"
MODEL_FILE = "CRNN_note_F1=0.9677_pedal_F1=0.9186.pth"
MODEL_MD5 = "22b961b77c1878239fec963362097045"
MODEL_BYTES = 171_966_578
MODEL_MB = 172
SR = 16000                # the model's sample rate...
FPS = 100                 # ...and frame rate (a hop of 160 samples)
KEYS = 88                 # A0 (MIDI 21) .. C8
SEGMENT = 20.0            # s of the recording the model sees at once...
MARGIN = 2.5              # ...of which this much either side only gives the middle context
BATCH = 4                 # pieces run side by side (the GRUs' steps cost the same for one or four)
CHUNK = 256               # frames the convolutions take at a time (their scratch arrays: ~90 MB a thread)
THREADS = 4               # the four acoustic models' convolutions run in threads of their own
ONSET_THRESHOLD = 0.3     # an onset regression peak this high is a note (the package's onset_threshold)
LEVELS = 255              # the outputs kept to 1/255 (`_pack`)
CACHE_FILES = 100         # transcriptions kept (the least recently used go first)...
CACHE_BYTES = 256 << 20   # ...within this much disk space (about 1 MB for 10 minutes of music)
CACHE_VERSION = 1         # (a change to what is cached makes the old files strangers)


class TranscribeError(RuntimeError):
    """The model can't be had or read, or the recording can't be transcribed: the message says why."""


class Cancelled(Exception):
    """The job was cancelled while it ran (the app closed its jobs.Progress)."""


@dataclass
class Heard:
    """A recording's transcription, on its clock from its first sample: 100 frames a second over the 88 keys."""
    onset: np.ndarray         # (frames, 88) float32: how sure the model is that a note of the key starts in the frame
    frame: np.ndarray         # (frames, 88) float32: ...that the key sounds
    notes: np.ndarray         # (n, 2): every onset it hears - seconds, MIDI pitch - by time
    duration: float           # s of the recording

    def onset_times(self):
        return self.notes[:, 0] if len(self.notes) else np.zeros(0)


# ------------------------------------------------------------------------------------ the model's weights
def model_dir():
    import paths
    return os.path.join(paths.cache_dir(), "models")


def model_path():
    return os.path.join(model_dir(), MODEL_FILE)


def have_model(path=None):
    """Is the model downloaded (the whole file)?"""
    p = path or model_path()
    return os.path.isfile(p) and os.path.getsize(p) == MODEL_BYTES


def download(dest=None, report=None, cancelled=None, url=MODEL_URL, md5=MODEL_MD5, size=MODEL_BYTES, timeout=30):
    """The model's checkpoint from Zenodo to `dest` (model_path()): streamed into a .part file, its MD5 checked, then
    moved into place. report(fraction) as it comes; cancelled() is asked between pieces. Raises TranscribeError."""
    import hashlib
    import http.client
    import urllib.request
    dest = dest or model_path()
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    h = hashlib.md5()
    got, last = 0, 0.0
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Hand-thesia"})
        with urllib.request.urlopen(req, timeout=timeout) as resp, open(part, "wb") as fh:
            total = int(resp.headers.get("Content-Length") or size or 0)
            while True:
                if cancelled is not None and cancelled():
                    raise Cancelled()
                block = resp.read(1 << 20)
                if not block:
                    break
                fh.write(block)
                h.update(block)
                got += len(block)
                if report is not None and total and time.perf_counter() - last > 0.2:
                    last = time.perf_counter()
                    report(min(got / total, 1.0))
    except Cancelled:
        _remove(part)
        raise
    except (OSError, ValueError, http.client.HTTPException) as exc:     # (offline, refused, cut off...)
        _remove(part)
        raise TranscribeError(f"couldn't download the transcription model ({exc})") from exc
    if (size and got != size) or h.hexdigest() != md5:
        _remove(part)
        raise TranscribeError("the transcription model didn't download whole (its checksum is wrong) - try again")
    os.replace(part, dest)
    if report is not None:
        report(1.0)
    return dest


def _remove(path):
    try:
        os.remove(path)
    except OSError:
        pass


# a legacy (before PyTorch 1.6) torch.save file: pickles of the magic number, the protocol version and the system's
# sizes, then the object itself - its tensors' storages as persistent ids -, then the storages' keys, then each
# storage's bytes after its length (8 bytes, little-endian)
MAGIC = 0x1950a86a20f9469cfc6c
_STORAGES = {"FloatStorage": np.float32, "DoubleStorage": np.float64, "HalfStorage": np.float16,
             "LongStorage": np.int64, "IntStorage": np.int32}


class _Storage:
    def __init__(self, dtype, numel):
        self.dtype, self.numel, self.data = np.dtype(dtype), int(numel), None


class _Tensor:
    def __init__(self, storage, offset, size, stride):
        self.storage, self.offset, self.size, self.stride = storage, int(offset), tuple(size), tuple(stride)

    def array(self):
        d = self.storage.data
        n = 1 + sum((s - 1) * st for s, st in zip(self.size, self.stride)) if all(self.size) else 0
        if self.offset < 0 or self.offset + n > len(d) or any(s < 0 for s in self.stride):
            raise TranscribeError("the transcription model's file is damaged")
        a = np.lib.stride_tricks.as_strided(d[self.offset:], self.size, [s * d.itemsize for s in self.stride])
        return np.array(a)


def _rebuild_tensor_v2(storage, offset, size, stride, *rest):
    if not isinstance(storage, _Storage):
        raise pickle.UnpicklingError("a tensor without a storage")
    return _Tensor(storage, offset, size, stride)


class _Unpickler(pickle.Unpickler):
    """Only what a checkpoint of tensors holds: dicts, numbers, strings - nothing that runs code."""

    def __init__(self, fh, storages=None):
        super().__init__(fh)
        self.storages = storages

    def find_class(self, module, name):
        if (module, name) == ("collections", "OrderedDict"):
            return collections.OrderedDict
        if (module, name) == ("torch._utils", "_rebuild_tensor_v2"):
            return _rebuild_tensor_v2
        if module == "torch" and name in _STORAGES:
            return _STORAGES[name]
        raise pickle.UnpicklingError(f"{module}.{name} has no place in a model's checkpoint")

    def persistent_load(self, pid):
        if self.storages is None or not (isinstance(pid, tuple) and len(pid) >= 5 and pid[0] == "storage") \
                or (len(pid) > 5 and pid[5] is not None) or pid[1] not in _STORAGES.values():
            raise pickle.UnpicklingError("an unexpected reference in a model's checkpoint")
        _, dtype, key, _, numel = pid[:5]
        if key not in self.storages:
            self.storages[key] = _Storage(dtype, numel)
        return self.storages[key]


def read_checkpoint(path, pick):
    """The arrays of a legacy torch checkpoint's tensors that pick(the unpickled object) selects ({name: tensor});
    the storages nothing selected are skipped."""
    storages = {}
    try:
        with open(path, "rb") as fh:
            if _Unpickler(fh).load() != MAGIC or _Unpickler(fh).load() != 1001:
                raise TranscribeError("it isn't a checkpoint the transcriber can read")
            info = _Unpickler(fh).load()
            if not (isinstance(info, dict) and info.get("little_endian")):
                raise TranscribeError("it isn't a checkpoint the transcriber can read")
            obj = _Unpickler(fh, storages).load()
            keys = _Unpickler(fh).load()
            tensors = pick(obj)
            need = {id(t.storage) for t in tensors.values()}
            for key in keys:
                st = storages[key]
                if int.from_bytes(fh.read(8), "little") != st.numel:
                    raise TranscribeError("the transcription model's file is damaged")
                nbytes = st.numel * st.dtype.itemsize
                if id(st) in need:
                    st.data = np.frombuffer(fh.read(nbytes), st.dtype)
                    if len(st.data) != st.numel:
                        raise TranscribeError("the transcription model's file is cut short")
                else:
                    fh.seek(nbytes, 1)
            return {k: t.array() for k, t in tensors.items()}
    except (pickle.UnpicklingError, EOFError, KeyError, TypeError, AttributeError, ValueError) as exc:
        raise TranscribeError(f"the transcription model's file can't be read ({exc})") from exc


# ------------------------------------------------------------------------------------ the model
def _bn(w, prefix, eps=0.01):
    """A batch norm in eval as (scale, shift). (The model gives its convolutions' and bn0's their momentum, 0.01,
    where BatchNorm2d takes eps.)"""
    s = w[prefix + ".weight"] / np.sqrt(w[prefix + ".running_var"] + eps)
    return s.astype(np.float32), (w[prefix + ".bias"] - w[prefix + ".running_mean"] * s).astype(np.float32)


def _gru_dirs(w, prefix, layer):
    """[(W_ih^T, input bias, W_hh^T with b_hn appended as a last row)] of a GRU layer's forward and reverse
    directions."""
    out = []
    for suf in ("", "_reverse"):
        Wih, Whh = w[f"{prefix}.weight_ih_l{layer}{suf}"], w[f"{prefix}.weight_hh_l{layer}{suf}"]
        bih, bhh = w[f"{prefix}.bias_ih_l{layer}{suf}"], w[f"{prefix}.bias_hh_l{layer}{suf}"]
        H = Whh.shape[1]
        b = bih.astype(np.float32)
        b[:2 * H] += bhh[:2 * H]                       # (the reset and update gates': both biases simply add)
        Wh = np.zeros((H + 1, 3 * H), np.float32)      # (h with a 1 after it: W_hh h + (0, 0, b_hn))
        Wh[:H] = Whh.T
        Wh[H, 2 * H:] = bhh[2 * H:]
        out.append((np.ascontiguousarray(Wih.T, np.float32), b, Wh))
    return out


class _Acoustic:
    """One of the four acoustic models (AcousticModelCRnn8Dropout): four conv blocks, fc5, two GRU layers, fc."""

    def __init__(self, w, prefix):
        self.blocks = []
        for i in range(1, 5):
            convs = []
            for j in (1, 2):
                W = w[f"{prefix}.conv_block{i}.conv{j}.weight"]           # (out, in, time, freq)
                s, b = _bn(w, f"{prefix}.conv_block{i}.bn{j}")
                W = W * s[:, None, None, None]
                if j == 1 and i > 1:
                    W = W * 0.5                         # (the block before summed its pairs of bins: their mean)
                cout, cin = W.shape[:2]
                # rows: (freq tap, in) as _conv lays the input's three shifted copies side by side; columns (time
                # tap, out): one matmul gives every tap's share, added up a row apart
                convs.append((np.ascontiguousarray(W.transpose(3, 1, 2, 0).reshape(3 * cin, 3 * cout), np.float32),
                              b))
            self.blocks.append(convs)
        W5 = w[f"{prefix}.fc5.weight"]                                    # (768, 128 channels x 14 bins)
        s, b = _bn(w, f"{prefix}.bn5", 1e-5)
        n_out, n_in = W5.shape
        ch = self.blocks[-1][1][0].shape[1] // 3                           # (the last convolution's channels)
        W5 = 0.5 * (W5 * s[:, None]).reshape(n_out, ch, n_in // ch).transpose(0, 2, 1).reshape(n_out, n_in)
        self.fc5 = (np.ascontiguousarray(W5.T, np.float32), b)          # (bins x channels, as _stack has them)
        self.gru = [_gru_dirs(w, f"{prefix}.gru", 0), _gru_dirs(w, f"{prefix}.gru", 1)]
        self.fc = (np.ascontiguousarray(w[f"{prefix}.fc.weight"].T, np.float32), w[f"{prefix}.fc.bias"].astype(np.float32))


class _Space:
    """Scratch arrays kept from chunk to chunk (fresh memory costs a page fault every 4 kB)."""

    def __init__(self):
        self.flat = {}

    def view(self, name, shape):
        n = int(np.prod(shape))
        a = self.flat.get(name)
        if a is None or a.size < n:
            a = self.flat[name] = np.empty(max(n, 1), np.float32)
        return a[:n].reshape(shape)


def _conv(ws, x, W, b, lo, hi, total):
    """A 3x3 convolution of x (rows, bins, channels) - rows lo..hi of a piece of `total` - with its batch norm (folded
    into W and b) and ReLU. Zeros lie beyond the piece; the row at a cut inside it only feeds its neighbour, so the
    result's rows are lo..hi less those. -> (out, lo', hi') (out a scratch array: used before the next call)."""
    n, F, C = x.shape
    co = W.shape[1] // 3
    xp = ws.view("xp", (n + 2, F, 3 * C))          # the bin below, the bin, the bin above, side by side
    xp[0] = 0.0
    xp[n + 1] = 0.0
    xp[1:-1, 0, :C] = 0.0
    xp[1:-1, 1:, :C] = x[:, :-1]
    xp[1:-1, :, C:2 * C] = x
    xp[1:-1, :-1, 2 * C:] = x[:, 1:]
    xp[1:-1, F - 1, 2 * C:] = 0.0
    R = ws.view("R", (n + 2, F, 3 * co))
    np.matmul(xp.reshape(-1, 3 * C), W, out=R.reshape(-1, 3 * co))
    a, z = (0 if lo == 0 else 1), (n if hi == total else n - 1)
    out = ws.view("out", (z - a, F, co))
    np.add(R[a:z, :, :co], R[a + 1:z + 1, :, co:2 * co], out=out)
    np.add(out, R[a + 2:z + 2, :, 2 * co:], out=out)
    out += b
    np.maximum(out, 0.0, out=out)
    return out, lo + a, lo + z


HALO = 8                  # frames a chunk needs either side through the four blocks (each convolution takes one)


def _stack(ws, x0, ac, out):
    """An acoustic model's conv blocks and fc5 (+ bn5, ReLU) over one piece's log-mel x0 (frames, 229) into out
    (frames, 768), CHUNK frames at a time."""
    T = len(x0)
    for t0 in range(0, T, CHUNK):
        t1 = min(t0 + CHUNK, T)
        lo, hi = max(t0 - HALO, 0), min(t1 + HALO, T)
        x = x0[lo:hi, :, None]
        for c1, c2 in ac.blocks:
            x, lo, hi = _conv(ws, x, *c1, lo, hi, T)
            x, lo, hi = _conv(ws, x, *c2, lo, hi, T)
            half = x.shape[1] // 2
            p = ws.view("pool", (x.shape[0], half, x.shape[2]))
            np.add(x[:, 0:2 * half:2], x[:, 1:2 * half:2], out=p)    # (the mean's half: in the next weights)
            x = p
        y = out[t0:t1]
        np.matmul(x[t0 - lo:t1 - lo].reshape(t1 - t0, -1), ac.fc5[0], out=y)
        y += ac.fc5[1]
        np.maximum(y, 0.0, out=y)


def _gru(xs, layers):
    """Bidirectional GRU layers, one for each input, run side by side: xs [(frames, batch, in)], layers [[forward,
    reverse]] (_gru_dirs) -> [(frames, batch, 2 x hidden)]."""
    T, B = xs[0].shape[:2]
    H = layers[0][0][2].shape[0] - 1
    D = 2 * len(xs)
    gi = np.empty((T, D, B, 3 * H), np.float32)
    Wh = np.empty((D, H + 1, 3 * H), np.float32)
    for m, (x, dirs) in enumerate(zip(xs, layers)):
        for d, (WiT, bi, Whd) in enumerate(dirs):
            g = (x.reshape(T * B, -1) @ WiT + bi).reshape(T, B, 3 * H)
            gi[:, 2 * m + d] = g if d == 0 else g[::-1]    # (the reverse direction runs forward over reversed time)
            Wh[2 * m + d] = Whd
    gi[..., :2 * H] *= 0.5                               # sigmoid(v) = (1 + tanh(v / 2)) / 2
    Wh[..., :2 * H] *= 0.5
    h = np.zeros((D, B, H + 1), np.float32)
    h[..., H] = 1.0
    hs = h[..., :H]
    out = np.empty((T, D, B, H), np.float32)
    gh = np.empty((D, B, 3 * H), np.float32)
    rz = np.empty((D, B, 2 * H), np.float32)
    n = np.empty((D, B, H), np.float32)
    for t in range(T):
        np.matmul(h, Wh, out=gh)
        g = gi[t]
        np.add(g[..., :2 * H], gh[..., :2 * H], out=rz)
        np.tanh(rz, out=rz)
        rz += 1.0
        rz *= 0.5                                        # (reset, update)
        np.multiply(rz[..., :H], gh[..., 2 * H:], out=n)
        n += g[..., 2 * H:]
        np.tanh(n, out=n)                                # (new)
        hs -= n
        hs *= rz[..., H:]
        hs += n                                          # h = (1 - z) n + z h
        out[t] = hs
    return [np.concatenate([out[:, 2 * m], out[::-1, 2 * m + 1]], axis=2) for m in range(len(xs))]


def _sigmoid(x):
    return (0.5 + 0.5 * np.tanh(0.5 * x)).astype(np.float32)


def _dense(x, W):
    T, B = x.shape[:2]
    return (x.reshape(T * B, -1) @ W[0] + W[1]).reshape(T, B, -1)


class NoteModel:
    """The note model (Regress_onset_offset_frame_velocity_CRNN) in eval, from its checkpoint's tensors."""
    MODELS = ("frame_model", "reg_onset_model", "reg_offset_model", "velocity_model")

    def __init__(self, w):
        try:
            self.window = w["spectrogram_extractor.stft.conv_real.weight"][0, 0].astype(np.float32)  # (its cos 0 row)
            self.melW = w["logmel_extractor.melW"].astype(np.float32)                                 # (1025, 229)
            self.bn0 = _bn(w, "bn0")
            self.ac = [_Acoustic(w, m) for m in self.MODELS]
            self.onset_gru = _gru_dirs(w, "reg_onset_gru", 0)
            self.onset_fc = (np.ascontiguousarray(w["reg_onset_fc.weight"].T, np.float32), w["reg_onset_fc.bias"])
            self.frame_gru = _gru_dirs(w, "frame_gru", 0)
            self.frame_fc = (np.ascontiguousarray(w["frame_fc.weight"].T, np.float32), w["frame_fc.bias"])
        except (KeyError, ValueError, IndexError) as exc:
            raise TranscribeError(f"the transcription model's file isn't the model expected ({exc})") from exc
        if self.window.shape != (2048,) or self.melW.shape != (1025, 229):
            raise TranscribeError("the transcription model's file isn't the model expected")

    def logmel(self, pieces):
        """(frames, pieces, 229): the log-mel spectrogram (2048-sample Hann window, centred, reflected at the ends),
        batch-normalised (bn0)."""
        x = np.pad(np.asarray(pieces, np.float32), ((0, 0), (1024, 1024)), mode="reflect")
        fr = sliding_window_view(x, 2048, axis=1)[:, ::SR // FPS]
        spec = np.abs(np.fft.rfft(fr * self.window, axis=2)) ** 2
        lm = 10.0 * np.log10(np.maximum(spec.astype(np.float32) @ self.melW, 1e-10))
        s, b = self.bn0
        return np.ascontiguousarray((lm * s + b).transpose(1, 0, 2), np.float32)

    def forward(self, pieces, pool=None):
        """pieces (n, samples) at 16 kHz -> (onset, frame), each (n, frames, 88). `pool`: a thread pool for the
        acoustic models' convolutions."""
        x0 = self.logmel(pieces)
        T, B = x0.shape[:2]
        n5 = self.ac[0].fc5[0].shape[1]                # (768)
        feats = [np.empty((T, B, n5), np.float32) for _ in self.ac]
        spaces = {}                                  # (a thread's scratch arrays: let go of before the GRUs)

        def run(job):
            k, b = job
            ws = spaces.setdefault(threading.get_ident(), _Space())
            out = np.empty((T, n5), np.float32)
            _stack(ws, x0[:, b], self.ac[k], out)
            feats[k][:, b] = out
        jobs = [(k, b) for b in range(B) for k in range(len(self.ac))]
        if pool is not None:
            list(pool.map(run, jobs))
        else:
            for j in jobs:
                run(j)
        spaces.clear()
        h = _gru(feats, [ac.gru[0] for ac in self.ac])
        h = _gru(h, [ac.gru[1] for ac in self.ac])
        frame0, onset0, offset0, velocity = (_sigmoid(_dense(x, ac.fc)) for x, ac in zip(h, self.ac))
        x = np.concatenate([onset0, np.sqrt(onset0) * velocity], axis=2)       # the velocities condition the onsets
        onset = _sigmoid(_dense(_gru([x], [self.onset_gru])[0], self.onset_fc))
        x = np.concatenate([frame0, onset, offset0], axis=2)                    # the onsets and offsets the frames
        frame = _sigmoid(_dense(_gru([x], [self.frame_gru])[0], self.frame_fc))
        return onset.transpose(1, 0, 2), frame.transpose(1, 0, 2)


def load_model(path=None):
    """The note model from its checkpoint (model_path()). Raises TranscribeError."""
    path = path or model_path()
    if not os.path.isfile(path):
        raise TranscribeError("the transcription model isn't downloaded")

    def pick(obj):
        try:
            sd = obj["model"]["note_model"]
        except (KeyError, TypeError) as exc:
            raise TranscribeError("the file isn't the piano transcription model") from exc
        return {k: v for k, v in sd.items() if isinstance(v, _Tensor) and not k.endswith("num_batches_tracked")}
    return NoteModel(read_checkpoint(path, pick))


# ------------------------------------------------------------------------------------ transcribing
def onsets_from(onset, threshold=ONSET_THRESHOLD, neighbour=2):
    """The notes' onsets in the model's onset regression (frames, 88): every frame that is over `threshold` and that
    the curve rises to and falls from for `neighbour` frames either side, placed between frames by the curve's
    shape (as piano_transcription_inference's get_binarized_output_from_regression). -> (n, 2): seconds, pitch."""
    x = np.asarray(onset, np.float32)
    T = len(x)
    if T <= 2 * neighbour:
        return np.zeros((0, 2))
    c = slice(neighbour, T - neighbour)
    ok = x[c] > threshold
    for i in range(neighbour):
        ok &= x[neighbour - i:T - neighbour - i] >= x[neighbour - i - 1:T - neighbour - i - 1]
        ok &= x[neighbour + i:T - neighbour + i] >= x[neighbour + i + 1:T - neighbour + i + 1]
    f, k = np.nonzero(ok)
    f = f + neighbour
    a, m, z = x[f - 1, k].astype(float), x[f, k].astype(float), x[f + 1, k].astype(float)
    with np.errstate(divide="ignore", invalid="ignore"):
        shift = np.where(a > z, (z - a) / (m - z), (z - a) / (m - a)) / 2
    shift = np.where(np.isfinite(shift), shift, 0.0)
    out = np.column_stack([(f + shift) / FPS, k + 21.0])
    return out[np.lexsort((out[:, 1], out[:, 0]))]


def transcribe(y, model=None, report=None, cancelled=None):
    """The model over a recording y (16 kHz mono) -> Heard. report(fraction) after each batch of pieces; cancelled()
    is asked before each (raises Cancelled)."""
    model = model or load_model()
    y = np.asarray(y, np.float32)
    n = len(y)
    seg, m = int(SEGMENT * SR), int(MARGIN * SR)
    hop = seg - 2 * m
    x = np.concatenate([np.zeros(m, np.float32), y, np.zeros(seg, np.float32)])
    starts = np.arange(0, n + m, hop)
    fm, fh = int(round(MARGIN * FPS)), int(round(hop / SR * FPS))
    frames = int(np.ceil(n / SR * FPS)) + 1
    onset = np.zeros((len(starts) * fh, KEYS), np.float32)
    frame = np.zeros_like(onset)
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(THREADS) as pool:
        for i in range(0, len(starts), BATCH):
            if cancelled is not None and cancelled():
                raise Cancelled()
            pieces = np.stack([x[s:s + seg] for s in starts[i:i + BATCH]])
            on, fr = model.forward(pieces, pool)
            k = len(pieces)
            onset[i * fh:(i + k) * fh] = on[:, fm:fm + fh].reshape(-1, KEYS)
            frame[i * fh:(i + k) * fh] = fr[:, fm:fm + fh].reshape(-1, KEYS)
            if report is not None:
                report((i + k) / len(starts))
    onset, frame = onset[:frames], frame[:frames]
    return Heard(onset, frame, onsets_from(onset), n / SR)


# ------------------------------------------------------------------------------------ a recording's transcription
def cache_dir():
    import paths
    return os.path.join(paths.cache_dir(), "transcriptions")


def cache_path(path):
    """Where a recording's transcription is kept: by its path, size and modification time (and the model's)."""
    import hashlib
    st = os.stat(path)
    key = f"{os.path.normcase(os.path.abspath(path))}|{st.st_size}|{st.st_mtime_ns}|{MODEL_MD5}|{CACHE_VERSION}"
    return os.path.join(cache_dir(), hashlib.sha1(key.encode("utf-8", "surrogatepass")).hexdigest()[:24] + ".npz")


def _pack(x):
    """An output (0..1) as it is kept: to 1/LEVELS, a byte each - nearly all of it next to nothing, so it packs
    small (a 10-minute recording's in about 1 MB; as float16, 14 MB). The aligner's features ignore all below
    aligner.TX_FLOOR (0.05) anyway."""
    return np.round(np.clip(np.asarray(x, np.float32), 0.0, 1.0) * LEVELS).astype(np.uint8)


def _unpack(q):
    return np.asarray(q).astype(np.float32) / LEVELS


def kept(heard):
    """`heard` as its kept copy has it (`load_cached`): the same whether just transcribed or kept from before."""
    return Heard(_unpack(_pack(heard.onset)), _unpack(_pack(heard.frame)), heard.notes, heard.duration)


def load_cached(path):
    """The kept transcription of the recording at `path`, or None."""
    try:
        cp = cache_path(path)
        with np.load(cp) as d:
            if d["onset"].dtype != np.uint8 or d["frame"].dtype != np.uint8:
                return None
            got = Heard(_unpack(d["onset"]), _unpack(d["frame"]), np.asarray(d["notes"], float).reshape(-1, 2),
                        float(d["duration"]))
        os.utime(cp)                                     # (recently used: kept longest)
        return got
    except (OSError, KeyError, ValueError, EOFError):
        return None


def save_cached(path, heard):
    """Keep a recording's transcription; the least recently used go beyond CACHE_FILES / CACHE_BYTES."""
    try:
        cp = cache_path(path)
        os.makedirs(os.path.dirname(cp), exist_ok=True)
        tmp = cp[:-4] + ".tmp.npz"
        np.savez_compressed(tmp, onset=_pack(heard.onset), frame=_pack(heard.frame),
                            notes=np.asarray(heard.notes, float).reshape(-1, 2), duration=heard.duration)
        os.replace(tmp, cp)
        files = sorted((os.path.join(cache_dir(), f) for f in os.listdir(cache_dir()) if f.endswith(".npz")
                        and not f.endswith(".tmp.npz")), key=os.path.getmtime, reverse=True)
        used = 0
        for i, f in enumerate(files):
            used += os.path.getsize(f)
            if i >= CACHE_FILES or used > CACHE_BYTES:
                _remove(f)
    except OSError:
        pass                                             # (not kept: transcribed again next time)


def _low_priority():
    """This process below normal priority while it transcribes (the window keeps its frame rate), and back after."""
    import contextlib
    if os.name != "nt":
        return contextlib.nullcontext()

    @contextlib.contextmanager
    def lowered():
        import ctypes
        k32 = ctypes.windll.kernel32
        me = k32.GetCurrentProcess()
        before = k32.GetPriorityClass(me)
        k32.SetPriorityClass(me, 0x4000)                 # BELOW_NORMAL_PRIORITY_CLASS
        try:
            yield
        finally:
            k32.SetPriorityClass(me, before or 0x20)     # (NORMAL_PRIORITY_CLASS)
    return lowered()


def heard(path, report=None, cancelled=None, fetch=False):
    """The transcription of the recording at `path`: kept from before, or worked out (and kept). report(stage,
    fraction) - stage "download" or "transcribe"; cancelled() is asked now and then (raises Cancelled). `fetch`: the
    model may be downloaded first (the user agreed). Raises TranscribeError."""
    got = load_cached(path)
    if got is not None:
        return got
    if not have_model():
        if not fetch:
            raise TranscribeError("the transcription model isn't downloaded")
        download(report=None if report is None else (lambda f: report("download", f)), cancelled=cancelled)
    from .aligner import decode_audio
    with _low_priority():
        if report is not None:
            report("transcribe", 0.0)
        y = decode_audio(path, SR)
        try:
            model = load_model()
        except TranscribeError:
            _remove(model_path())                        # (damaged: downloaded again next time)
            raise
        got = kept(transcribe(y, model, None if report is None else (lambda f: report("transcribe", f)), cancelled))
    save_cached(path, got)
    return got

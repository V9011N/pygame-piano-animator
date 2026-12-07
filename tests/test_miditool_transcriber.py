"""
The transcriber (miditool.transcriber) without its model: its checkpoint reader takes tensors and nothing else; the
note model in numpy matches the network written out plainly (a tiny one, random weights, read from a checkpoint);
onsets are picked as the package picks them; long recordings go through in pieces; transcriptions are kept; the
model downloads only whole; and jobs report how far they've got (jobs.Progress) - and stop when no longer wanted.
"""
import collections
import hashlib
import io
import os
import pickle
import sys
import types
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor

import numpy as np
import pytest

from miditool import jobs
from miditool import transcriber as tr


# --------------------------------------------------------------------------- a checkpoint, as torch writes them
class _Store:
    """A storage: its key and data."""

    def __init__(self, key, data):
        self.key, self.data = key, np.asarray(data)


class _Ref:
    """A tensor as torch pickles it: its storage, offset, size and stride."""

    def __init__(self, store, offset, size, stride):
        self.store, self.offset, self.size, self.stride = store, offset, tuple(size), tuple(stride)

    def __reduce__(self):
        rebuild = sys.modules["torch._utils"]._rebuild_tensor_v2
        return rebuild, (self.store, self.offset, self.size, self.stride, False, collections.OrderedDict())


def _fake_torch(monkeypatch):
    """Stand-ins for the names torch.save writes (the reader never imports torch: it only knows them)."""
    torch, utils = types.ModuleType("torch"), types.ModuleType("torch._utils")
    for name in ("FloatStorage", "LongStorage", "ByteStorage"):
        cls = type(name, (), {})
        cls.__module__, cls.__qualname__ = "torch", name
        setattr(torch, name, cls)

    def _rebuild_tensor_v2(*args):
        raise AssertionError("only written here")
    _rebuild_tensor_v2.__module__, _rebuild_tensor_v2.__qualname__ = "torch._utils", "_rebuild_tensor_v2"
    utils._rebuild_tensor_v2 = _rebuild_tensor_v2
    torch._utils = utils
    monkeypatch.setitem(sys.modules, "torch", torch)
    monkeypatch.setitem(sys.modules, "torch._utils", utils)
    return torch


def write_checkpoint(path, obj, stores, monkeypatch, storage_type="FloatStorage"):
    """A legacy torch.save file of `obj` (its tensors _Refs into `stores`)."""
    torch = _fake_torch(monkeypatch)
    kinds = {np.dtype(np.float32): torch.FloatStorage, np.dtype(np.int64): torch.LongStorage}

    class Pickler(pickle.Pickler):
        def persistent_id(self, o):
            if isinstance(o, _Store):
                kind = getattr(torch, storage_type) if storage_type != "FloatStorage" else kinds[o.data.dtype]
                return "storage", kind, o.key, "cpu", o.data.size, None
            return None
    with open(path, "wb") as fh:
        for head in (tr.MAGIC, 1001, {"protocol_version": 1001, "little_endian": True,
                                      "type_sizes": {"short": 2, "int": 4, "long": 4}}):
            pickle.dump(head, fh, protocol=2)
        Pickler(fh, protocol=2).dump(obj)
        keys = sorted(stores)
        pickle.dump(keys, fh, protocol=2)
        for k in keys:
            fh.write(int(stores[k].data.size).to_bytes(8, "little"))
            fh.write(stores[k].data.tobytes())


def checkpoint_of(path, weights, monkeypatch):
    """`weights` ({name: array}) as the model's checkpoint has them ({"model": {"note_model": ...}}), one storage
    each - but a few as views: two biases in one storage, a weight stored transposed."""
    stores, sd = {}, collections.OrderedDict()
    both = ("reg_onset_fc.bias", "frame_fc.bias")
    if all(k in weights for k in both):
        s = stores["biases"] = _Store("biases", np.concatenate([weights[k] for k in both]).astype(np.float32))
        for i, k in enumerate(both):
            sd[k] = _Ref(s, i * len(weights[k]), weights[k].shape, (1,))
    for name, a in weights.items():
        if name in sd:
            continue
        a = np.asarray(a)
        a = a.astype(np.int64 if a.dtype.kind == "i" else np.float32)
        key = str(len(stores))
        if name == "frame_fc.weight":                                   # (stored transposed)
            s = stores[key] = _Store(key, np.ascontiguousarray(a.T))
            sd[name] = _Ref(s, 0, a.shape, (1, a.shape[0]))
        else:
            s = stores[key] = _Store(key, a.ravel())
            sd[name] = _Ref(s, 0, a.shape, tuple(int(np.prod(a.shape[i + 1:])) for i in range(a.ndim)))
    pedal = stores["pedal"] = _Store("pedal", np.arange(5, dtype=np.float32))  # (the pedal model's: skipped)
    write_checkpoint(path, {"model": {"note_model": sd, "pedal_model": collections.OrderedDict(
        w=_Ref(pedal, 0, (5,), (1,)))}}, stores, monkeypatch)
    return str(path)


def test_the_checkpoint_reader_takes_tensors(tmp_path, monkeypatch):
    w = {"a": np.arange(6, dtype=np.float32).reshape(2, 3), "b.num_batches_tracked": np.array(3),
         "frame_fc.weight": np.arange(8, dtype=np.float32).reshape(4, 2),
         "reg_onset_fc.bias": np.array([1.5, 2.5], np.float32), "frame_fc.bias": np.array([-1.0, 4.0], np.float32)}
    path = checkpoint_of(tmp_path / "m.pth", w, monkeypatch)
    got = tr.read_checkpoint(path, lambda obj: dict(obj["model"]["note_model"]))
    assert set(got) == set(w)
    for k in w:
        assert np.array_equal(got[k], w[k]) and got[k].dtype == (np.int64 if k.endswith("tracked") else np.float32)


def _boom():
    raise AssertionError("ran code from a checkpoint")


class _Evil:
    def __reduce__(self):
        return _boom, ()


@pytest.mark.parametrize("bad", ["code", "storage type", "reference", "magic", "cut short", "out of bounds"])
def test_the_checkpoint_reader_refuses_anything_else(tmp_path, monkeypatch, bad):
    path = tmp_path / "m.pth"
    store = _Store("0", np.arange(6, dtype=np.float32))
    sd = collections.OrderedDict(a=_Ref(store, 0, (2, 3), (3, 1)))
    stores = {"0": store}
    kw = {}
    if bad == "code":
        sd["x"] = _Evil()
    elif bad == "storage type":
        kw["storage_type"] = "ByteStorage"
    elif bad == "out of bounds":
        sd["a"] = _Ref(store, 4, (2, 3), (3, 1))
    write_checkpoint(path, {"model": {"note_model": sd}}, stores, monkeypatch, **kw)
    data = path.read_bytes()
    if bad == "reference":                               # (a persistent id that isn't a storage)
        data = data.replace(b"storage", b"module!")
    elif bad == "magic":
        data = pickle.dumps(12345, protocol=2) + data[len(pickle.dumps(tr.MAGIC, protocol=2)):]
    elif bad == "cut short":
        data = data[:-8]
    path.write_bytes(data)
    with pytest.raises(tr.TranscribeError):
        tr.read_checkpoint(str(path), lambda obj: dict(obj["model"]["note_model"]))


# --------------------------------------------------------------------------- the note model, plainly
def _sig(x):
    return 1.0 / (1.0 + np.exp(-x))


def _bn_ref(w, p, x, eps, axis):
    shape = [1] * x.ndim
    shape[axis] = -1

    def g(k):
        return w[f"{p}.{k}"].astype(float).reshape(shape)
    return (x - g("running_mean")) / np.sqrt(g("running_var") + eps) * g("weight") + g("bias")


def _gru_ref(w, p, layer, x):
    """A bidirectional GRU layer as PyTorch has it (gates: reset, update, new)."""
    def run(x, suf):
        Wi, Wh = w[f"{p}.weight_ih_l{layer}{suf}"], w[f"{p}.weight_hh_l{layer}{suf}"]
        bi, bh = w[f"{p}.bias_ih_l{layer}{suf}"], w[f"{p}.bias_hh_l{layer}{suf}"]
        H = Wh.shape[1]
        h, out = np.zeros(H), []
        for xt in x:
            gi, gh = Wi @ xt + bi, Wh @ h + bh
            r, z = _sig(gi[:H] + gh[:H]), _sig(gi[H:2 * H] + gh[H:2 * H])
            n = np.tanh(gi[2 * H:] + r * gh[2 * H:])
            h = (1 - z) * n + z * h
            out.append(h)
        return np.array(out)
    return np.hstack([run(x, ""), run(x[::-1], "_reverse")[::-1]])


def _acoustic_ref(w, p, x):
    """AcousticModelCRnn8Dropout in eval: four conv blocks (3x3 convolutions, batch norm - the package passes its
    momentum, 0.01, where eps goes -, ReLU; the bins' pairs averaged), fc5, bn5, two GRU layers, fc."""
    h = x[None]                                                         # (channels, frames, bins)
    for i in range(1, 5):
        for j in (1, 2):
            W = w[f"{p}.conv_block{i}.conv{j}.weight"]
            T, F = h.shape[1:]
            hp = np.pad(h, ((0, 0), (1, 1), (1, 1)))
            h = sum(np.einsum("oc,ctf->otf", W[:, :, a, b], hp[:, a:a + T, b:b + F]) for a in range(3) for b in range(3))
            h = np.maximum(_bn_ref(w, f"{p}.conv_block{i}.bn{j}", h, 0.01, 0), 0)
        F2 = h.shape[2] // 2
        h = h[:, :, :2 * F2].reshape(h.shape[0], h.shape[1], F2, 2).mean(axis=3)
    h = h.transpose(1, 0, 2).reshape(h.shape[1], -1)                    # (frames, channels x bins)
    h = np.maximum(_bn_ref(w, f"{p}.bn5", h @ w[f"{p}.fc5.weight"].T, 1e-5, 1), 0)
    h = _gru_ref(w, f"{p}.gru", 1, _gru_ref(w, f"{p}.gru", 0, h))
    return _sig(h @ w[f"{p}.fc.weight"].T + w[f"{p}.fc.bias"])


def _logmel_ref(w, y):
    win = w["spectrogram_extractor.stft.conv_real.weight"][0, 0].astype(float)
    yp = np.pad(y.astype(float), 1024, mode="reflect")
    T = len(y) // 160 + 1
    spec = np.abs(np.fft.rfft(np.stack([yp[t * 160:t * 160 + 2048] for t in range(T)]) * win, axis=1)) ** 2
    return 10 * np.log10(np.maximum(spec @ w["logmel_extractor.melW"], 1e-10))


def reference(w, y):
    """Regress_onset_offset_frame_velocity_CRNN in eval over one piece y (16 kHz) -> (onset, frame) (frames, 88)."""
    x = _bn_ref(w, "bn0", _logmel_ref(w, y), 0.01, 1)
    frame0, onset0, offset0, velocity = (_acoustic_ref(w, m, x) for m in tr.NoteModel.MODELS)
    h = _gru_ref(w, "reg_onset_gru", 0, np.hstack([onset0, np.sqrt(onset0) * velocity]))
    onset = _sig(h @ w["reg_onset_fc.weight"].T + w["reg_onset_fc.bias"])
    h = _gru_ref(w, "frame_gru", 0, np.hstack([frame0, onset, offset0]))
    return onset, _sig(h @ w["frame_fc.weight"].T + w["frame_fc.bias"])


def tiny_weights(y, seed=0, ch=(3, 4, 4, 5), n5=12, H=6):
    """The note model's tensors, its convolutions and GRUs made tiny, random (bn0 normalising y's log-mel)."""
    rng = np.random.default_rng(seed)
    w = {}

    def bn(p, n, mean=None, var=None):
        w[f"{p}.weight"] = rng.uniform(0.5, 1.5, n)
        w[f"{p}.bias"] = rng.normal(0, 0.2, n)
        w[f"{p}.running_mean"] = rng.normal(0, 0.2, n) if mean is None else mean
        w[f"{p}.running_var"] = rng.uniform(0.5, 1.5, n) if var is None else var
        w[f"{p}.num_batches_tracked"] = np.array(1000)

    def gru(p, n_in, layers):
        for layer in range(layers):
            k = n_in if layer == 0 else 2 * H
            for suf in ("", "_reverse"):
                w[f"{p}.weight_ih_l{layer}{suf}"] = rng.normal(0, 1 / np.sqrt(k), (3 * H, k))
                w[f"{p}.weight_hh_l{layer}{suf}"] = rng.normal(0, 1 / np.sqrt(H), (3 * H, H))
                w[f"{p}.bias_ih_l{layer}{suf}"] = rng.normal(0, 0.3, 3 * H)
                w[f"{p}.bias_hh_l{layer}{suf}"] = rng.normal(0, 0.3, 3 * H)

    def fc(p, n_out, n_in):
        w[f"{p}.weight"] = rng.normal(0, 1 / np.sqrt(n_in), (n_out, n_in))
        w[f"{p}.bias"] = rng.normal(0, 0.3, n_out)
    hann = 0.5 - 0.5 * np.cos(2 * np.pi * np.arange(2048) / 2048)
    w["spectrogram_extractor.stft.conv_real.weight"] = np.tile(hann, (2, 1, 1))     # (only its first row counts)
    w["logmel_extractor.melW"] = rng.uniform(0, 2 / 1025, (1025, 229))
    lm = _logmel_ref(w, y)
    bn("bn0", 229, lm.mean(axis=0), lm.var(axis=0) + 1.0)
    for m in tr.NoteModel.MODELS:
        c_in = 1
        for i, c in enumerate(ch, start=1):
            for j in (1, 2):
                w[f"{m}.conv_block{i}.conv{j}.weight"] = rng.normal(0, 1 / np.sqrt(9 * c_in), (c, c_in, 3, 3))
                bn(f"{m}.conv_block{i}.bn{j}", c)
                c_in = c
        fc(f"{m}.fc5", n5, ch[-1] * 14)                                    # (229 bins halved four times: 14)
        del w[f"{m}.fc5.bias"]
        bn(f"{m}.bn5", n5)
        gru(f"{m}.gru", n5, 2)
        fc(f"{m}.fc", 88, 2 * H)
    gru("reg_onset_gru", 176, 1)
    fc("reg_onset_fc", 88, 2 * H)
    gru("frame_gru", 264, 1)
    fc("frame_fc", 88, 2 * H)
    return w


def test_the_note_model_is_the_network_written_out(tmp_path, monkeypatch):
    rng = np.random.default_rng(4)
    t = np.arange(9600) / tr.SR                                         # (two pieces of 0.6 s: 61 frames)
    pieces = np.stack([0.3 * np.sin(2 * np.pi * f * t) * np.exp(-t * 3) + 0.01 * rng.standard_normal(len(t))
                       for f in (220.0, 523.0)]).astype(np.float32)
    w = tiny_weights(pieces[0])
    model = tr.load_model(checkpoint_of(tmp_path / "tiny.pth", w, monkeypatch))
    want = [reference(w, p) for p in pieces]
    assert np.std(want[0][0]) > 0.02                                    # (not all one value: a real comparison)
    monkeypatch.setattr(tr, "CHUNK", 16)                                # (frames in chunks: their edges matter)
    with ThreadPoolExecutor(3) as pool:
        for chunk, p in ((16, None), (16, pool), (1024, None)):
            monkeypatch.setattr(tr, "CHUNK", chunk)
            onset, frame = model.forward(pieces, p)
            for b in range(len(pieces)):
                assert np.abs(onset[b] - want[b][0]).max() < 1e-4 and np.abs(frame[b] - want[b][1]).max() < 1e-4


def test_a_file_that_isnt_the_model_is_refused(tmp_path, monkeypatch):
    with pytest.raises(tr.TranscribeError, match="isn't downloaded"):
        tr.load_model(str(tmp_path / "none.pth"))
    with pytest.raises(tr.TranscribeError):
        tr.load_model(checkpoint_of(tmp_path / "other.pth", {"x": np.zeros(3, np.float32)}, monkeypatch))


# --------------------------------------------------------------------------- onsets, pieces
def _package_onsets(x, threshold=0.3, neighbour=2):
    """piano_transcription_inference's get_binarized_output_from_regression: every peak over the threshold that the
    curve rises to and falls from for `neighbour` frames, moved between frames by its neighbours."""
    out = []
    T, K = x.shape
    for k in range(K):
        for n in range(neighbour, T - neighbour):
            if x[n, k] > threshold and all(x[n - i, k] >= x[n - i - 1, k] and x[n + i, k] >= x[n + i + 1, k]
                                           for i in range(neighbour)):
                a, m, z = x[n - 1, k], x[n, k], x[n + 1, k]
                shift = (z - a) / (m - z) / 2 if a > z else (z - a) / (m - a) / 2
                out.append(((n + shift) / 100, k + 21))
    return np.array(sorted(out))


def test_onsets_are_picked_as_the_package_picks_them():
    rng = np.random.default_rng(2)
    x = rng.random((300, 88)).astype(np.float32)
    x[100:105, 40] = [0.2, 0.6, 0.9, 0.7, 0.1]                          # (and one plain peak: 102 and a bit)
    got, want = tr.onsets_from(x), _package_onsets(x.astype(float))
    assert len(got) > 100 and got.shape == want.shape and np.allclose(got, want)
    assert any(np.isclose(t, 1.02 + (0.7 - 0.6) / (0.9 - 0.6) / 200) and p == 61 for t, p in got)
    assert tr.onsets_from(np.zeros((3, 88))).shape == (0, 2)


class _Echo:
    """A model that hears, in every key, the recording's sample in the middle of each frame."""

    def forward(self, pieces, pool=None):
        x = np.pad(pieces, ((0, 0), (0, 1)))[:, ::tr.SR // tr.FPS]
        out = np.repeat(x[:, :, None], tr.KEYS, axis=2)
        return out, out * 0.5


def test_a_long_recording_goes_through_in_pieces():
    y = (np.arange(70 * tr.SR) / tr.SR).astype(np.float32)             # (each sample: its time)
    seen = []
    h = tr.transcribe(y, _Echo(), seen.append)
    assert seen == [0.8, 1.0] and h.duration == 70.0                    # (five pieces of 20 s, four at a time)
    assert len(h.onset) == 7001 and np.allclose(h.onset[:7000, 5], np.arange(7000) / 100, atol=1e-4)
    assert np.allclose(h.frame[:7000, 60], np.arange(7000) / 200, atol=1e-4) and not h.onset[7000].any()
    with pytest.raises(tr.Cancelled):
        tr.transcribe(y, _Echo(), seen.append, cancelled=lambda: len(seen) > 2)


# --------------------------------------------------------------------------- kept transcriptions
@pytest.fixture
def transcribing(monkeypatch):
    """transcriber.heard with the model's work stood in for: the transcriptions made go into the list returned."""
    from miditool import aligner
    made = []

    def transcribe(y, model, report=None, cancelled=None):
        rng = np.random.default_rng(len(made))
        on = rng.random((50, tr.KEYS)).astype(np.float32) ** 8
        made.append(on)
        if report is not None:
            report(1.0)
        return tr.Heard(on, on[::-1].copy(), tr.onsets_from(on), 0.5)
    monkeypatch.setattr(tr, "transcribe", transcribe)
    monkeypatch.setattr(tr, "load_model", lambda path=None: "model")
    monkeypatch.setattr(tr, "have_model", lambda path=None: True)
    monkeypatch.setattr(aligner, "decode_audio", lambda path, sr=None: np.zeros(8000, np.float32))
    return made


def test_a_transcription_is_kept(tmp_path, transcribing):
    rec = tmp_path / "a.wav"
    rec.write_bytes(b"a recording")
    stages = []
    h = tr.heard(str(rec), lambda s, f: stages.append((s, f)))
    assert len(transcribing) == 1 and stages == [("transcribe", 0.0), ("transcribe", 1.0)]
    assert np.abs(h.onset - transcribing[0]).max() <= 0.5 / tr.LEVELS + 1e-7     # (to 1/255: as kept)
    assert os.path.dirname(tr.cache_path(str(rec))).startswith(str(tmp_path))
    again = tr.heard(str(rec))
    assert len(transcribing) == 1                                       # kept: not transcribed again...
    assert all(np.array_equal(getattr(h, k), getattr(again, k)) for k in ("onset", "frame", "notes"))
    assert again.duration == h.duration and os.path.getsize(tr.cache_path(str(rec))) < 20_000
    st = os.stat(rec)
    os.utime(rec, ns=(st.st_atime_ns, st.st_mtime_ns + 10 ** 9))       # ...until the recording changes
    tr.heard(str(rec))
    assert len(transcribing) == 2


def test_the_least_recently_used_transcriptions_go(tmp_path, transcribing, monkeypatch):
    monkeypatch.setattr(tr, "CACHE_FILES", 2)
    recs = []
    for i, name in enumerate("abc"):
        rec = tmp_path / f"{name}.wav"
        rec.write_bytes(bytes([i]) * 10)
        tr.heard(str(rec))
        os.utime(tr.cache_path(str(rec)), (1000 + i, 1000 + i))      # (used one after another)
        recs.append(str(rec))
    assert [os.path.exists(tr.cache_path(r)) for r in recs] == [False, True, True]


def test_the_model_is_downloaded_only_if_the_user_agreed(tmp_path, transcribing, monkeypatch):
    rec = tmp_path / "a.wav"
    rec.write_bytes(b"a recording")
    monkeypatch.setattr(tr, "have_model", lambda path=None: False)
    fetched = []

    def download(dest=None, report=None, cancelled=None):
        fetched.append(dest)
        report(0.5)
    monkeypatch.setattr(tr, "download", download)
    with pytest.raises(tr.TranscribeError, match="isn't downloaded"):
        tr.heard(str(rec))
    assert not fetched and not transcribing
    stages = []
    tr.heard(str(rec), lambda s, f: stages.append((s, f)), fetch=True)
    assert fetched == [None] and stages[0] == ("download", 0.5) and len(transcribing) == 1


def test_a_damaged_model_is_let_go_of(tmp_path, transcribing, monkeypatch):
    rec = tmp_path / "a.wav"
    rec.write_bytes(b"a recording")
    os.makedirs(tr.model_dir())
    with open(tr.model_path(), "wb") as fh:
        fh.write(b"not a model")

    def damaged(path=None):
        raise tr.TranscribeError("the transcription model's file is damaged")
    monkeypatch.setattr(tr, "load_model", damaged)
    with pytest.raises(tr.TranscribeError, match="damaged"):
        tr.heard(str(rec))
    assert not os.path.exists(tr.model_path())                         # (downloaded again next time)


class _Response(io.BytesIO):
    def __init__(self, data):
        super().__init__(data)
        self.headers = {"Content-Length": str(len(data))}


def test_the_model_downloads_only_whole(tmp_path, monkeypatch):
    data = bytes(range(256)) * 9000                                     # (2.3 MB: three pieces)
    md5 = hashlib.md5(data).hexdigest()
    asked = []

    def urlopen(req, timeout=None):
        asked.append((req.full_url, req.get_header("User-agent")))
        return _Response(data)
    monkeypatch.setattr(urllib.request, "urlopen", urlopen)
    url = "https://example.invalid/model.pth"
    dest = str(tmp_path / "models" / "model.pth")
    seen = []
    assert tr.download(dest, seen.append, url=url, md5=md5, size=len(data)) == dest
    with open(dest, "rb") as fh:
        assert fh.read() == data
    assert seen[-1] == 1.0 and asked == [(url, "Hand-thesia")]          # (no more about the user than the app's name)
    assert not tr.have_model(dest)                                      # (not the model's size)
    monkeypatch.setattr(tr, "MODEL_BYTES", len(data))
    assert tr.have_model(dest)
    os.remove(dest)
    with pytest.raises(tr.TranscribeError, match="checksum"):
        tr.download(dest, url=url, md5="0" * 32, size=len(data))
    with pytest.raises(tr.Cancelled):
        tr.download(dest, cancelled=lambda: True, url=url, md5=md5, size=len(data))

    def offline(req, timeout=None):
        raise urllib.error.URLError("no network")
    monkeypatch.setattr(urllib.request, "urlopen", offline)
    with pytest.raises(tr.TranscribeError, match="couldn't download"):
        tr.download(dest, url=url, md5=md5, size=len(data))
    assert os.listdir(tmp_path / "models") == []                        # (nothing half-done left behind)


# --------------------------------------------------------------------------- a job's progress
def test_a_jobs_progress_goes_both_ways():
    p = jobs.Progress()                                                 # (the app's end...)
    job = jobs.Progress(p.path)                                         # (...and the job's, in its process)
    assert os.path.exists(p.path) and p.read() == (None, 0.0) and not job.cancelled()
    job.report("transcribe", 0.25)
    assert p.read() == ("transcribe", 0.25)
    job.report("sync", 1.7)
    assert p.read() == ("sync", 1.0)
    p.close()                                                           # no longer wanted:
    assert job.cancelled() and not os.path.exists(p.path)               # the job finds it gone...
    job.report("sync", 0.5)
    assert not os.path.exists(p.path)                                   # ...and never makes it again


def test_a_progress_file_in_use_goes_later():
    p = jobs.Progress()
    fh = open(p.path)                                                   # (the job reporting that very moment)
    p.close()
    fh.close()
    jobs.Jobs().poll()
    assert not os.path.exists(p.path) and not jobs.Progress._doomed

"""
editor_check.py - Open every MIDI file in a folder (the MAESTRO dataset) in the
fingering editor, work it like a user, frame by frame, and find where it lags.

Each file is opened as the app opens it (main.App.edit: miditool.app.EditorMode,
offscreen, the keyboard and hands shown), its fingering worked out and its hands
built (the editor's jobs - here in this process, their time counted apart, as
the app runs them in worker processes) and then worked through a set of situations
(SITUATIONS): the opening view, hovering, zooming, the whole piece in view,
scrolling, playing, scrubbing the ruler, the fingering shown, dragging a note,
the velocity / pedal / tempo lanes, selecting everything and moving it, drawing
a note, sequential fingering, hiding the hands. Every frame is timed as main.App
runs it: the frame's input, update() and render(), then the rest of its time to
the hands' work ahead (idle) - what that runs over its budget counts to the
frame. A frame over --slow-ms (a sustained frame rate under 1000 / that) is a
slow frame, reported with what it was spent on: each timed function's own time
in it, and the document's caches built again in it ("cache: name"). Frames run
while the hands were being built again (after an edit) are marked.

What lags with some files and not others is what this looks for: a frame that
does work for the whole document - all of its notes, events or tempo changes -
rather than for what's on the screen. So the report sets each situation's
typical frame against the files' sizes (notes, events, tempo changes): a
situation whose frames grow with the document is listed first.

    python tools/editor_check.py PATH/TO/MAESTRO --pianist Ninthie
    python tools/editor_check.py PATH --match Chopin --limit 20 --workers 4
    python tools/editor_check.py PATH --quick        # no planner: hands by register (much faster)
    python tools/editor_check.py PATH --situations view,whole,drag-note
    python tools/editor_check.py PATH --report-only

PATH, --map, --pianist, --match, --limit, --size and --workers are as for
tools/perf_check.py (renamed files and a rename map work the same; timing wants
each worker a core of its own). Output (--out, default ./editor_check):
results.jsonl (one line a file, appended - run again to carry on), report.md and
slow_frames.csv.
"""
import argparse
import collections
import concurrent.futures as cf
import contextlib
import csv
import io
import json
import math
import multiprocessing
import os
import pickle
import random
import sys
import tempfile
import threading
import time
import zlib
from multiprocessing.managers import SyncManager

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.dirname(os.path.abspath(__file__))
for p in (ROOT, TOOLS):
    if p not in sys.path:
        sys.path.insert(0, p)
import maestro_check as mc                           # noqa: E402  (files, names, pianists, the progress block)
import perf_check as pc                              # noqa: E402  (the per-frame timer, the heartbeat)

RESULTS_FORMAT = 1
FRAME_T = 1.0 / 60                                   # each frame's time (the app's default frame rate cap)
LIST_SLOW = 25                                       # the report lists each worst file's this many slowest frames
# what's timed by its own time in every frame: (module, class or None, methods - None for all of them)
CULPRITS = [
    ("miditool.app", "EditorMode", None),
    ("miditool.editor", "Editor", None),
    ("miditool.render", "RenderMixin", None),
    ("miditool.lanes", "LanesMixin", None),
    ("miditool.fingering_ui", "FingeringMixin", None),
    ("miditool.compare", "CompareMixin", None),
    ("miditool.hands_panel", "HandsPanel", None),
    ("miditool.playback", "Player", None),
    ("miditool.document", "Document", ("put_note", "put_notes", "move_notes", "put_event", "remove_note",
                                       "remove_notes", "remove_event", "commit", "undo", "redo", "note_seconds",
                                       "planner_columns", "_sorted_events")),
    ("miditool.tempo", None, ("keyframes", "segment_points", "bpm_at", "governing")),
    ("hands", "HandAnimator", ("pose", "prepare", "exact_ready")),
    ("hands", None, ("live_poses", "hands_waiting", "prepare_hands", "draw_hands", "settle_heap")),
    ("skins", None, ("draw_poses",)),
    ("common", "Keyboard", ("draw",)),
]
# called thousands of times a frame and cheap each: timing them would cost more than they do
SKIP = {"x_of", "t_of", "y_of", "u_of", "row_h", "ticks_per_px", "visible", "_label", "text", "ppq", "say",
        "snap", "snap_step", "hand_of", "wants_fingering", "suggestions_ready", "_fing_key", "top", "ready",
        "building", "tooltip", "hands_time", "scrubbing", "tick_position", "end_seconds", "roll_at"}


# --------------------------------------------------------------------------- #
# Timing (in a worker)
# --------------------------------------------------------------------------- #
class Clock:
    """The time spent in the editor's jobs (run here, in the app a worker process's): not the frame's."""

    def __init__(self):
        self.jobs = 0.0
        self.done = []                                # [(kind, seconds)] since the file was opened

    def take(self):
        out, self.jobs = self.jobs, 0.0
        return out


_OPTS, _TIMER, _CLOCK, _MOUSE = {}, None, Clock(), [(0, 0)]


def install_timer(timer):
    """Time CULPRITS by their own time per frame (perf_check.Timer), and each document cache built ("cache: name")."""
    import importlib
    from miditool import document
    mods = [importlib.import_module(m) for m in ("hands", "skins", "common", "miditool.hands_panel", "miditool.app")]
    for mod, cls, names in CULPRITS:
        owner = importlib.import_module(mod)
        if cls:
            owner = getattr(owner, cls)
        if names is None:
            names = [n for n, v in vars(owner).items() if callable(v) and not n.startswith("__") and n not in SKIP
                     and not isinstance(v, (staticmethod, classmethod, type, property))]
        for n in names:
            f = vars(owner).get(n) if cls else getattr(owner, n, None)
            if f is None or getattr(f, "__wrapped__", None) or isinstance(f, (staticmethod, classmethod, type)):
                continue
            timed = timer.wrap(f"{cls + '.' if cls else mod + '.'}{n}", f)
            setattr(owner, n, timed)
            if not cls:                               # (imported elsewhere by name)
                for m in mods:
                    if getattr(m, n, None) is f:
                        setattr(m, n, timed)
    plain = document.Document._cached

    def _cached(self, key, rev, make):
        got = self._cache.get(key)
        if got is None or got[0] != rev:
            return plain(self, key, rev, timer.wrap("cache: " + key, make))
        return got[1]
    document.Document._cached = _cached


def install_jobs(quick):
    """The editor's jobs run here and now (jobs.INLINE), their time kept apart (_CLOCK); --quick: no planner."""
    from miditool import fingerjob, jobs
    jobs.INLINE = True
    start = jobs.Jobs._start

    def _start(self, kind, fn, make_args, token):
        def timed(*a):
            # the job's own time, and its result pickled (in the app the worker sends it), aren't the frame's;
            # the result unpickled (in the app, by this process) is
            t0 = time.perf_counter()
            try:
                data = pickle.dumps(fn(*a), protocol=pickle.HIGHEST_PROTOCOL)
            finally:
                el = time.perf_counter() - t0
                _CLOCK.jobs += el
                _CLOCK.done.append((kind, el))
                if _TIMER is not None and _TIMER.stack:
                    _TIMER.stack[-1] += el            # (not the own time of what asked for it either)
            return pickle.loads(data)
        return start(self, kind, timed, make_args, token)
    jobs.Jobs._start = _start
    if quick:
        def suggest(rows, tracks, planner=None):
            """Every note its own hand, else by register; fingers in turn up each hand (not the planner's)."""
            out, k = {}, collections.Counter()
            for r in sorted(fingerjob.as_rows(rows), key=lambda r: (r[2], r[1])):
                hand = r[6] or ("L" if r[1] < 60 else "R")
                k[hand] += 1
                out[r[0]] = (hand, r[7] or 1 + k[hand] % 5, bool(r[8]))
            return out
        fingerjob.suggest = suggest


def _init_worker(opts, status=None):
    global _TIMER
    os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
    os.environ.setdefault("SDL_AUDIODRIVER", "dummy")
    os.environ["PYGAME_HIDE_SUPPORT_PROMPT"] = "1"
    import pianist
    pianist.FOLDER = tempfile.mkdtemp(prefix="editor_check_")
    pianist.SETTINGS = os.path.join(pianist.FOLDER, "settings.json")
    if opts.get("pianist"):
        with open(opts["pianist"], encoding="utf-8") as fh:
            d = json.load(fh)
        pianist._active = pianist.Pianist.from_json(d.get("id", "checked"), d)
    else:
        pianist._active = pianist.default_pianist()
    pianist.set_app_setting("editor_hands", True)
    import pygame
    pygame.init()
    pygame.display.set_mode(tuple(opts["size"]))
    # the mouse where the check puts it (SDL's dummy video driver doesn't move it)
    pygame.mouse.set_pos = lambda *p: _MOUSE.__setitem__(0, tuple(p[0] if len(p) == 1 else p))
    pygame.mouse.get_pos = lambda: _MOUSE[0]
    install_jobs(opts.get("quick"))
    _TIMER = pc.Timer()
    install_timer(_TIMER)
    _OPTS.update(opts)
    if status is not None:
        threading.Thread(target=pc._heartbeat, args=(status,), daemon=True).start()


# --------------------------------------------------------------------------- #
# What the check does with each file
# --------------------------------------------------------------------------- #
def _ev(kind, **kw):
    import pygame
    if kind == pygame.KEYDOWN:
        kw.setdefault("mod", 0)
        kw.setdefault("unicode", "")
    if kind == pygame.MOUSEMOTION:
        kw.setdefault("rel", (0, 0))
        kw.setdefault("buttons", (1, 0, 0) if kw.pop("held", False) else (0, 0, 0))
    return pygame.event.Event(kind, **kw)


def _drag(a, b, steps, button=1, mod=0):
    """A drag from a to b: the press, `steps` moves, the release - one frame each."""
    import pygame
    yield [_ev(pygame.MOUSEMOTION, pos=a), _ev(pygame.MOUSEBUTTONDOWN, pos=a, button=button)]
    for k in range(1, steps + 1):
        p = (a[0] + (b[0] - a[0]) * k // steps, a[1] + (b[1] - a[1]) * k // steps)
        yield [_ev(pygame.MOUSEMOTION, pos=p, held=True)]
    yield [_ev(pygame.MOUSEBUTTONUP, pos=b, button=button)]


def _still(n):
    for _ in range(n):
        yield []


def _key(k, mod=0):
    import pygame
    return [_ev(pygame.KEYDOWN, key=k, mod=mod)]


def _a_note(ed):
    """A note well inside the roll's view (one to click and drag), or None."""
    r = ed.roll
    best = None
    for n in ed.doc.notes.values():
        if not ed.visible(n):
            continue
        x, y = ed.x_of(n.start), ed.y_of(n.pitch + 0.5)
        if r.x + 40 < x < r.right - 140 and r.y + 30 < y < r.bottom - 30 and ed.x_of(n.end) - x >= 8:
            if best is None or n.start < best.start:
                best = n
    return best


def _note_pos(ed, n):
    return int(ed.x_of(n.start)) + 4, int(ed.y_of(n.pitch + 0.5))


def sit_view(m, ed, rng):
    yield from _still(30)


def sit_hover(m, ed, rng):
    import pygame
    pts = []
    for rect in [ed.roll, ed.gutter, ed.ruler] + [body for _, body in ed.lane_rects.values()]:
        pts += [(rect.x + rect.w * k // 8, rect.y + rect.h * (1 + k % 3) // 4) for k in range(1, 8)]
    for p in pts[:60]:
        yield [_ev(pygame.MOUSEMOTION, pos=p)]


def sit_zoom(m, ed, rng):
    import pygame
    at = (ed.roll.x + ed.roll.w // 3, ed.roll.centery)
    yield [_ev(pygame.MOUSEMOTION, pos=at)]
    for d in [-1] * 8 + [1] * 8:                       # out, then in again (Ctrl+wheel), easing between
        pygame.key.set_mods(pygame.KMOD_CTRL)
        yield [_ev(pygame.MOUSEWHEEL, x=0, y=d, precise_x=0.0, precise_y=float(d), flipped=False)]
        pygame.key.set_mods(0)
        yield []
    yield from _still(10)


def sit_whole(m, ed, rng):
    ed.fit_view()
    yield from _still(40)


def sit_scroll(m, ed, rng):
    span = ed.doc.tempo_map().tick(20.0) or ed.ppq * 40
    ed.vx.jump(0, span)
    yield []
    ed.sync_scrollbars()
    t = ed.hscroll.thumb()
    yield from _drag(t.center, (ed.hscroll.rect.right - 2, t.centery), 60)
    yield from _still(10)


def sit_play(m, ed, rng):
    end = ed.doc.end_tick()
    for frac in (0.05, 0.45, 0.85):
        ed.vx.jump(0, ed.doc.tempo_map().tick(12.0) or ed.ppq * 24)
        ed.cursor = int(end * frac)
        m.toggle_play()
        yield from _still(90)
        m.toggle_play()
        yield []


def sit_scrub(m, ed, rng):
    r = ed.ruler
    yield from _drag((r.x + 10, r.centery), (r.right - 10, r.centery), 50)
    yield from _still(15)


def sit_fingering(m, ed, rng):
    ed.toggle_fingering()
    yield from _still(20)
    ed.fit_view()
    yield from _still(25)
    ed.toggle_fingering()
    yield []


def sit_drag_note(m, ed, rng):
    n = _a_note(ed)
    if n is None:
        return
    a = _note_pos(ed, n)
    yield from _drag(a, (a[0] + 60, a[1] - 3 * max(1, int(ed.row_h()))), 25)
    yield from _still(30)
    yield _key(_pg().K_z, _pg().KMOD_CTRL)
    yield from _still(10)


def sit_velocity(m, ed, rng):
    body = ed.lane_rects["velocity"][1]
    yield from _drag((body.x + 30, body.centery), (body.right - 30, body.y + 6), 25)
    yield from _still(30)
    yield _key(_pg().K_z, _pg().KMOD_CTRL)
    yield from _still(10)


def sit_pedal(m, ed, rng):
    body = ed.lane_rects["pedal"][1]
    yield from _drag((body.x + 30, body.centery), (body.right - 30, body.y + 6), 25)
    yield from _still(30)
    yield _key(_pg().K_z, _pg().KMOD_CTRL)
    yield from _still(10)


def sit_tempo(m, ed, rng):
    body = ed.lane_rects["tempo"][1]
    x = body.x + body.w // 2
    yield from _drag((x, body.centery), (x, body.y + 8), 25)
    yield from _still(30)
    yield _key(_pg().K_z, _pg().KMOD_CTRL)
    yield from _still(10)


def sit_select_all(m, ed, rng):
    pg = _pg()
    yield _key(pg.K_a, pg.KMOD_CTRL)
    yield _key(pg.K_UP)
    yield from _still(30)
    yield _key(pg.K_z, pg.KMOD_CTRL)
    yield from _still(20)
    ed.selection.clear()


def sit_move_all(m, ed, rng):
    pg = _pg()
    n = _a_note(ed)
    if n is None:
        return
    yield _key(pg.K_a, pg.KMOD_CTRL)
    a = _note_pos(ed, n)
    yield from _drag(a, (a[0] + 30, a[1]), 10)
    yield from _still(30)
    yield _key(pg.K_z, pg.KMOD_CTRL)
    yield from _still(20)
    ed.selection.clear()


def sit_draw(m, ed, rng):
    pg = _pg()
    ed.toggle_draw()
    r = ed.roll
    a = (r.x + r.w // 2 + 3, r.y + r.h // 3)
    yield from _drag(a, (a[0] + 90, a[1]), 20)
    ed.toggle_draw()
    yield from _still(30)
    yield _key(pg.K_z, pg.KMOD_CTRL)
    yield from _still(10)


def sit_sequential(m, ed, rng):
    pg = _pg()
    n = _a_note(ed)
    if n is None:
        return
    ed.show_fingering = True
    ed.start_sequential(n.id)
    for k in (pg.K_1, pg.K_2, pg.K_3, pg.K_1, pg.K_2, pg.K_3, pg.K_4, pg.K_5, pg.K_1, pg.K_3):
        yield [_ev(pg.KEYDOWN, key=k, mod=0, unicode=pg.key.name(k))]
        yield []
    yield _key(pg.K_ESCAPE)
    yield from _still(30)
    for _ in range(10):
        yield _key(pg.K_z, pg.KMOD_CTRL)
    ed.show_fingering = False
    yield from _still(10)


def sit_hide_hands(m, ed, rng):
    yield [_ev(_pg().MOUSEBUTTONDOWN, pos=m.panel.arrow.center, button=1)]
    yield from _still(15)
    yield [_ev(_pg().MOUSEBUTTONDOWN, pos=m.panel.arrow.center, button=1)]
    yield from _still(15)


def _pg():
    import pygame
    return pygame


SITUATIONS = [("view", sit_view), ("hover", sit_hover), ("zoom", sit_zoom), ("whole", sit_whole),
              ("scroll", sit_scroll), ("play", sit_play), ("scrub", sit_scrub), ("fingering", sit_fingering),
              ("drag-note", sit_drag_note), ("velocity", sit_velocity), ("pedal", sit_pedal), ("tempo", sit_tempo),
              ("select-all", sit_select_all), ("move-all", sit_move_all), ("draw", sit_draw),
              ("sequential", sit_sequential), ("hide-hands", sit_hide_hands)]


def _stats(ms):
    s = sorted(ms)
    if not s:
        return {}
    return {"n": len(s), "median": round(s[len(s) // 2], 2), "p90": round(s[int(0.9 * (len(s) - 1))], 2),
            "max": round(s[-1], 2)}


def check_file(path, key=None):
    """{file, sizes, open_s, plan_s, situations: {name: frame stats}, slow: [frames], ...} for one file."""
    import pygame
    import main
    out = {"file": path, "key": key, "format": RESULTS_FORMAT, "error": None, "situations": {}, "slow": [],
           "log": [], "builds": [], "quick": bool(_OPTS.get("quick"))}
    t_start = time.perf_counter()
    pc._NOW.update(key=key or path, phase="opening", frac=0.0, start=time.time())
    buf = io.StringIO()
    app = None
    _CLOCK.done.clear()
    try:
        with contextlib.redirect_stdout(buf):
            screen = pygame.display.get_surface()
            app = main.App(screen, sound=False)
            t0 = time.perf_counter()
            app.edit(path)
            out["open_s"] = round(time.perf_counter() - t0, 3)
            m = app.mode
            ed = m.editor
            doc = ed.doc
            out.update(notes=len(doc.notes), events=len(doc.events), tempos=len(doc.tempo_events()),
                       duration=round(doc.tempo_map().sec(doc.end_tick()), 1))
            rng = random.Random(zlib.crc32((key or path).encode("utf-8")))
            _TIMER.take()
            _CLOCK.take()
            frames = []                               # (situation, i, ms, building, spent)

            def frame(events, sit, i):
                _TIMER.take()
                _CLOCK.take()                         # (nothing from between frames counts)
                f0 = time.perf_counter()
                building = m.panel.building
                for e in events:
                    if "pos" in e.dict:
                        _MOUSE[0] = e.pos
                    if app.handle_event(e) is not True and app.mode is not m:
                        raise RuntimeError(f"the editor closed in {sit}")
                m.update(FRAME_T)
                m.render()
                work = time.perf_counter() - f0 - _CLOCK.take()
                spent = _TIMER.take()
                spare = FRAME_T - work - main.IDLE_MARGIN_T
                i0 = time.perf_counter()
                m.idle(spare)
                over = max(0.0, time.perf_counter() - i0 - max(0.0, spare))
                ahead = _TIMER.take()
                if over > 0.0005:
                    spent.update({"ahead: " + n: v for n, v in ahead.items()})
                ms = 1000.0 * (work + over)
                frames.append((sit, i, ms, building or m.panel.building, spent))

            # opening: the suggestions worked out (their time apart), then frames until the hands are built
            pc._NOW["phase"] = "planning"
            t0 = time.perf_counter()
            i = 0
            while (doc.notes and (m.panel.building or m.panel.built_for != m.panel._key())
                   and time.perf_counter() - t0 < _OPTS["open_wait"]):
                frame([], "opening", i)
                i += 1
            out["plan_s"] = round(sum(el for kind, el in _CLOCK.done if kind == "fingering"), 2)
            out["hands_s"] = round(sum(el for kind, el in _CLOCK.done if kind == "hands"), 2)
            m.settle(timeout=_OPTS["open_wait"])
            wanted = [s for s in SITUATIONS if not _OPTS.get("situations") or s[0] in _OPTS["situations"]]
            for k, (name, sit) in enumerate(wanted):
                pc._NOW.update(phase=name, frac=k / len(wanted))
                gen = sit(m, ed, rng)
                i = 0
                for events in gen:
                    frame(events, name, i)
                    i += 1
                # each situation from the same start: nothing playing, nothing pressed, the hands built
                if m.player.playing:
                    m.toggle_play()
                ed.press = None
                m.settle(timeout=_OPTS["open_wait"])
            t0 = time.perf_counter()
            doc.export(os.path.join(tempfile.mkdtemp(prefix="editor_check_"), "export.mid"))
            out["export_s"] = round(time.perf_counter() - t0, 3)
        by_sit = collections.defaultdict(list)
        for sit, i, ms, building, spent in frames:
            by_sit[sit].append(ms)
        out["situations"] = {s: _stats(v) for s, v in by_sit.items()}
        out["building_frames"] = sum(1 for f in frames if f[3])
        whole = collections.Counter()
        for f in frames:
            whole.update(f[4])
        out["spent_s"] = {n: round(v, 3) for n, v in whole.most_common(15)}
        for sit, i, ms, building, spent in frames:
            if ms > _OPTS["slow_ms"]:
                tot = sum(spent.values()) or 1.0
                out["slow"].append({"situation": sit, "frame": i, "ms": round(ms, 1), "building": building,
                                    "culprits": [(n, round(1000 * v, 1), round(100 * v / tot))
                                                 for n, v in spent.most_common(4)]})
        out["frames"] = len(frames)
    except Exception as exc:
        import traceback
        out["error"] = f"{type(exc).__name__}: {exc}"
        out["traceback"] = traceback.format_exc()[-2000:]
    finally:
        out["builds"] = [round(el, 2) for kind, el in _CLOCK.done if kind == "hands"]
        if app is not None:
            with contextlib.redirect_stdout(buf):
                app.close()
    out["log"] = [ln for ln in buf.getvalue().splitlines() if ln.strip()][:50]
    out["seconds"] = round(time.perf_counter() - t_start, 1)
    pc._NOW["key"] = None
    return out


# --------------------------------------------------------------------------- #
# The run
# --------------------------------------------------------------------------- #
def load_results(path):
    done = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as fh:
            for line in fh:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if str(r.get("error") or "").startswith("worker failed") or r.get("format") != RESULTS_FORMAT:
                    continue
                done[r.get("key") or r["file"]] = r
    return done


def _worst_median(r):
    return max((s.get("median", 0) for s in r.get("situations", {}).values()), default=0.0)


def run(args, meta):
    files = mc.find_midis(args.path)
    keys = {f: mc.file_key(f, args.path) for f in files}
    if args.match:
        files = [f for f in files if args.match.lower() in keys[f].lower()
                 or args.match.lower() in mc.label(keys[f], meta).lower()]
    if args.limit:
        files = files[:args.limit]
    os.makedirs(args.out, exist_ok=True)
    res_path = os.path.join(args.out, "results.jsonl")
    done = load_results(res_path)
    todo = [f for f in files if keys[f] not in done]
    print(f"{len(files)} MIDI files, {len(files) - len(todo)} already checked, {len(todo)} to go, "
          f"{args.workers} workers -> {args.out}" + ("  (--quick: no planner)" if args.quick else ""))
    if not todo:
        return
    opts = {"pianist": args.pianist, "size": args.size, "slow_ms": args.slow_ms, "quick": args.quick,
            "situations": args.situations, "open_wait": args.open_wait}
    sizes = {f: max(1, os.path.getsize(f)) for f in todo}
    view = mc.Status(args.progress_every)
    by_key = {keys[f]: f for f in todo}
    n_done, done_work, slow_so_far = 0, 0, 0
    t0 = time.perf_counter()
    ctx = multiprocessing.get_context("spawn")
    mgr = SyncManager(ctx=ctx)
    mgr.start(mc._ignore_sigint)
    status = mgr.dict()
    ex = cf.ProcessPoolExecutor(args.workers, mp_context=ctx, initializer=_init_worker, initargs=(opts, status))
    stopped, broken = False, None
    try:
        with open(res_path, "a", encoding="utf-8") as fh:
            futs = {ex.submit(check_file, f, keys[f]): f for f in todo}
            pending = set(futs)
            while pending and broken is None:
                fin, pending = cf.wait(pending, timeout=1.0, return_when=cf.FIRST_COMPLETED)
                for fut in fin:
                    f = futs[fut]
                    try:
                        r = fut.result()
                    except cf.process.BrokenProcessPool as exc:
                        broken = exc
                        continue
                    except Exception as exc:
                        r = {"file": f, "error": f"worker failed: {exc}", "situations": {}, "slow": []}
                    r["key"] = keys[f]
                    fh.write(json.dumps(r) + "\n")
                    fh.flush()
                    n_done += 1
                    done_work += sizes[f]
                    slow_so_far += len(r.get("slow", []))
                    w = len(str(len(todo)))
                    worst = max(r.get("situations", {}).items(), key=lambda kv: kv[1].get("median", 0),
                                default=("-", {}))
                    state = (f"FAILED: {r['error']}" if r.get("error") else
                             f"{r.get('notes', 0):>6} notes {r.get('events', 0):>6} events  plan {r.get('plan_s', 0):5.1f} s  "
                             f"slowest typical frame: {worst[0]} {worst[1].get('median', 0):5.1f} ms  "
                             f"{len(r.get('slow', []))} slow frames")
                    view.log(f"[{n_done:>{w}}/{len(todo)}] {mc.fmt_dur(r.get('seconds', 0)):>7}  "
                             f"{mc.label(keys[f], meta)}\n{'':>{2 * w + 12}}{state}")
                try:
                    now = dict(status)
                except Exception:
                    now = {}
                running = {futs[x] for x in pending}
                busy, part = [], 0.0
                for key, phase, frac, started in now.values():
                    f = by_key.get(key)
                    if f is None or f not in running:
                        continue
                    share = 0.3 * frac if phase in ("planning", "opening") else 0.3 + 0.7 * frac
                    part += sizes[f] * share
                    busy.append((mc.label(key, meta), phase, frac, time.time() - started))
                el = time.perf_counter() - t0
                work = (done_work + part) / sum(sizes.values())
                eta = f"about {mc.fmt_dur(el / work * (1 - work))} left" if work > 0.002 and el > 20 else "estimating time left"
                head = (f"{n_done} of {len(todo)} files done, {100 * work:.1f}% of the work - {mc.fmt_dur(el)} so far, "
                        f"{eta} - slow frames so far: {slow_so_far}")
                rows = [f"    {phase:<11} {mc.fmt_dur(t):>7}  {name}" for name, phase, frac, t in
                        sorted(busy, key=lambda b: -b[3])]
                view.show([head] + rows)
    except KeyboardInterrupt:
        stopped = True
    finally:
        view.clear()
        if stopped or broken is not None:
            for proc in list(getattr(ex, "_processes", {}).values()):
                proc.terminate()
        ex.shutdown(wait=not (stopped or broken is not None), cancel_futures=True)
        mgr.shutdown()
    el = time.perf_counter() - t0
    if broken is not None:
        print(f"Stopped after {mc.fmt_dur(el)}: the worker processes ended ({broken}); run again to carry on "
              f"(with fewer --workers if memory ran out).")
    elif stopped:
        print(f"Stopped after {mc.fmt_dur(el)}: run the same command again to carry on.")
    else:
        print(f"Done: {n_done} file{'s' * (n_done != 1)} in {mc.fmt_dur(el)}.")


# --------------------------------------------------------------------------- #
# The report
# --------------------------------------------------------------------------- #
def _rank(xs):
    order = sorted(range(len(xs)), key=lambda i: xs[i])
    r = [0.0] * len(xs)
    i = 0
    while i < len(order):
        j = i
        while j + 1 < len(order) and xs[order[j + 1]] == xs[order[i]]:
            j += 1
        for k in range(i, j + 1):
            r[order[k]] = (i + j) / 2.0
        i = j + 1
    return r


def spearman(xs, ys):
    """Rank correlation of two lists (0 when either doesn't vary)."""
    if len(xs) < 3:
        return 0.0
    rx, ry = _rank(xs), _rank(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    sxy = sum((a - mx) * (b - my) for a, b in zip(rx, ry))
    sx = math.sqrt(sum((a - mx) ** 2 for a in rx))
    sy = math.sqrt(sum((b - my) ** 2 for b in ry))
    return sxy / (sx * sy) if sx > 0 and sy > 0 else 0.0


def growth(ok, sit, size):
    """(rank correlation, the biggest quarter's median frame / the smallest quarter's) of a situation's typical
    frame against a document size ("notes", "events", "tempos") over the files."""
    pts = [(r.get(size, 0), r["situations"][sit]["median"]) for r in ok if sit in r.get("situations", {})]
    if len(pts) < 8:
        return 0.0, 1.0
    pts.sort()
    q = max(1, len(pts) // 4)
    med = lambda v: sorted(v)[len(v) // 2]
    lo, hi = med([y for _, y in pts[:q]]), med([y for _, y in pts[-q:]])
    return spearman([x for x, _ in pts], [y for _, y in pts]), hi / max(0.1, lo)


def report(args, meta):
    results = list(load_results(os.path.join(args.out, "results.jsonl")).values())
    ok = [r for r in results if not r.get("error")]
    bad = [r for r in results if r.get("error")]
    sits = [s for s, _ in SITUATIONS if any(s in r.get("situations", {}) for r in ok)]
    if any("opening" in r.get("situations", {}) for r in ok):
        sits = ["opening"] + sits
    frames = sum(r.get("frames", 0) for r in ok)
    slow = [(r, f) for r in ok for f in r.get("slow", [])]
    lines = ["# The fingering editor, file by file", "",
             f"{len(results)} files opened in the editor ({len(bad)} failed), {frames:,} frames; window "
             f"{args.size[0]}x{args.size[1]}; pianist {getattr(args, 'pianist_name', None) or 'the default'}"
             + ("; --quick (no planner: hands by register, fingers in turn)" if any(r.get("quick") for r in ok)
                else "") + ".", "",
             f"A frame is the frame's input, update() and render(), then the hands' work ahead in its spare time "
             f"({1000 * FRAME_T:.1f} ms a frame; what that runs over counts). **Slow**: over {args.slow_ms:g} ms. "
             "The editor's jobs - the planner, building the hands - run in worker processes in the app: their time "
             "is counted apart (unpickling what they send back is the frame's). Frames while the hands were being "
             "built again (after an edit) are marked \"building\".", "",
             "## Situations", "",
             "Each situation's typical (median) frame per file: over the files, the median and the worst; then "
             "how it grows with the files' sizes - the rank correlation with their notes, events (pedals and the "
             "rest) and tempo changes, and the biggest quarter of the files' typical frame over the smallest "
             "quarter's. A frame that grows with the document is doing work for all of it, not for what's on the "
             "screen.", "",
             "| situation | median (ms) | worst (ms) | slow frames | vs notes | vs events | vs tempos | worst file |",
             "|---|---:|---:|---:|---|---|---|---|"]
    flagged = []
    for s in sits:
        meds = [(r["situations"][s]["median"], r) for r in ok if s in r.get("situations", {})]
        if not meds:
            continue
        meds.sort(key=lambda x: x[0])
        n_slow = sum(1 for _, f in slow if f["situation"] == s)
        cells = []
        for size in ("notes", "events", "tempos"):
            rho, ratio = growth(ok, s, size)
            cells.append(f"{rho:+.2f} ({ratio:.1f}x)")
            if rho > 0.5 and ratio > 1.5:
                flagged.append((s, size, rho, ratio))
        worst = meds[-1][1]
        lines.append(f"| {s} | {meds[len(meds) // 2][0]:.1f} | {meds[-1][0]:.1f} | {n_slow:,} | " + " | ".join(cells)
                     + f" | {mc.label(worst['key'], meta)} |")
    if flagged:
        lines += ["", "**Growing with the document** (rank correlation over 0.5, the biggest quarter over 1.5 times "
                  "the smallest): " + "; ".join(f"{s} with {size} ({rho:+.2f}, {ratio:.1f}x)"
                                                for s, size, rho, ratio in flagged) + "."]
    culprit_ms, culprit_n = collections.Counter(), collections.Counter()
    for _, f in slow:
        for n, ms, _ in f["culprits"]:
            culprit_ms[n] += ms
        if f["culprits"]:
            culprit_n[f["culprits"][0][0]] += 1
    lines += ["", "## What the slow frames were spent on", "",
              "Own time (what a timed function called that's also timed counted apart; \"cache: name\" - a "
              "document cache built again; \"ahead:\" - the hands' work ahead past its budget).", "",
              "| function | ms in slow frames | slow frames it led |", "|---|---:|---:|"]
    lines += [f"| {n} | {ms:,.0f} | {culprit_n[n]:,} |" for n, ms in culprit_ms.most_common(20)]
    by_sit_building = collections.Counter((f["situation"], f["building"]) for _, f in slow)
    if slow:
        lines += ["", "Slow frames by situation (while the hands were being built / not): " +
                  ", ".join(f"{s} {by_sit_building[(s, True)]} / {by_sit_building[(s, False)]}"
                            for s in sorted({f["situation"] for _, f in slow}))]
    whole = collections.Counter()
    for r in ok:
        whole.update(r.get("spent_s", {}))
    lines += ["", "## Where the time goes over all frames", "", "| function | seconds |", "|---|---:|"]
    lines += [f"| {n} | {v:,.1f} |" for n, v in whole.most_common(15)]
    worst = sorted(ok, key=lambda r: (-_worst_median(r), r["key"]))
    lines += ["", "## Files with the slowest typical frames", "",
              "| # | piece | notes | events | tempos | worst situation | its median (ms) | slow frames | plan (s) | "
              "hands (s) | file |", "|---:|---|---:|---:|---:|---|---:|---:|---:|---:|---|"]
    for k, r in enumerate(worst[:args.top], 1):
        s, st = max(r["situations"].items(), key=lambda kv: kv[1].get("median", 0))
        lines.append(f"| {k} | {mc.label(r['key'], meta)} | {r.get('notes', 0):,} | {r.get('events', 0):,} | "
                     f"{r.get('tempos', 0):,} | {s} | {st['median']:.1f} | {len(r.get('slow', []))} | "
                     f"{r.get('plan_s', 0):.1f} | {r.get('hands_s', 0):.1f} | `{r['key']}` |")
    for label, field in (("Slowest openings (the file read, the editor made)", "open_s"),
                         ("Slowest planning (the suggestions; a worker process in the app)", "plan_s"),
                         ("Slowest exports (written and read back)", "export_s")):
        top = sorted(ok, key=lambda r: -r.get(field, 0))[:8]
        lines += ["", f"## {label}", "", "| piece | seconds | notes | events | file |", "|---|---:|---:|---:|---|"]
        lines += [f"| {mc.label(r['key'], meta)} | {r.get(field, 0):.2f} | {r.get('notes', 0):,} | "
                  f"{r.get('events', 0):,} | `{r['key']}` |" for r in top]
    builds = sorted(((max(r.get("builds") or [0]), r) for r in ok), key=lambda b: b[0])
    if builds:
        lines += ["", f"Building the hands (a worker process): the longest build per file median "
                  f"{builds[len(builds) // 2][0]:.1f} s, worst {builds[-1][0]:.1f} s "
                  f"({mc.label(builds[-1][1]['key'], meta)})."]
    if bad:
        lines += ["", "## Failed", ""] + [f"- `{r['key']}`: {r['error']}" for r in bad]
    with open(os.path.join(args.out, "slow_frames.csv"), "w", newline="", encoding="utf-8-sig") as fh:
        w = csv.writer(fh)
        w.writerow(["piece", "file", "situation", "frame", "ms", "building", "culprit", "culprit_ms", "culprit_share",
                    "others"])
        for r, f in sorted(slow, key=lambda x: (x[0]["key"], x[1]["situation"], x[1]["frame"])):
            c = f["culprits"]
            w.writerow([mc.label(r["key"], meta), r["key"], f["situation"], f["frame"], f["ms"], int(f["building"]),
                        c[0][0] if c else "", c[0][1] if c else "", c[0][2] if c else "",
                        "; ".join(f"{n} {v}" for n, v, _ in c[1:])])
    lines += ["", "## The worst files' slow frames", "",
              f"The files above, worst first: each one's {LIST_SLOW} slowest frames. Every slow frame is in "
              "slow_frames.csv."]
    for r in worst[:args.top]:
        fr = sorted(r.get("slow", []), key=lambda f: -f["ms"])[:LIST_SLOW]
        if not fr:
            continue
        lines += ["", f"### {mc.label(r['key'], meta)}", "",
                  f"`{r['key']}` - {r.get('notes', 0):,} notes, {r.get('events', 0):,} events, "
                  f"{r.get('tempos', 0):,} tempo changes; typical frames: " +
                  ", ".join(f"{s} {st['median']:.0f}" for s, st in r["situations"].items()) + " ms", "", "```"]
        for f in fr:
            lines.append(f"{f['situation']:<13} frame {f['frame']:>3}  {f['ms']:7.0f} ms"
                         f"{' (building)' if f['building'] else ''}  " +
                         ", ".join(f"{n} {v:.0f} ms ({p}%)" for n, v, p in f["culprits"][:3]))
        lines.append("```")
    with open(os.path.join(args.out, "report.md"), "w", encoding="utf-8") as fh:
        fh.write("\n".join(lines) + "\n")
    print(f"Report: {os.path.join(args.out, 'report.md')} (and slow_frames.csv)")
    print(f"{len(slow):,} slow frames over {len(ok)} files")
    if flagged:
        print("Growing with the document: " + "; ".join(f"{s} with {size} ({ratio:.1f}x)" for s, size, _, ratio in flagged))
    if culprit_ms:
        print("Slow frames spent most on: " + ", ".join(f"{n} {ms:,.0f} ms" for n, ms in culprit_ms.most_common(5)))


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    ap.add_argument("path", help="folder of MIDI files (searched recursively) - or one file")
    ap.add_argument("--map", help="the rename map (as maestro_check.py)")
    ap.add_argument("--out", default="editor_check", help="output folder (default ./editor_check)")
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) // 2 - 1),
                    help="files checked at once (default: half the logical CPUs, less one - timing wants each "
                         "worker a core of its own)")
    ap.add_argument("--pianist", help="a pianist's name or .json (default: the default pianist)")
    ap.add_argument("--size", default="1920x1080", help="the window (default 1920x1080)")
    ap.add_argument("--quick", action="store_true",
                    help="no planner: every note's hand by register, fingers in turn (the frames are the same "
                         "work; much faster with big files)")
    ap.add_argument("--situations", help="only these, comma-separated: " + ", ".join(s for s, _ in SITUATIONS))
    ap.add_argument("--slow-ms", type=float, default=50.0, help="a slow frame: over this many ms (default 50)")
    ap.add_argument("--open-wait", type=float, default=600.0, help="s to wait for the hands to be built, at most")
    ap.add_argument("--match", help="only files whose name contains this")
    ap.add_argument("--limit", type=int, help="only the first N files")
    ap.add_argument("--top", type=int, default=30, help="files in the report's worst-first table")
    ap.add_argument("--progress-every", type=float, default=60, help="with the output to a file: progress every N s")
    ap.add_argument("--report-only", action="store_true")
    args = ap.parse_args()
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError):
            pass
    args.size = tuple(int(x) for x in args.size.lower().split("x"))
    args.path = os.path.abspath(args.path)
    args.situations = [s.strip() for s in args.situations.split(",")] if args.situations else None
    unknown = set(args.situations or ()) - {s for s, _ in SITUATIONS}
    if unknown:
        ap.error(f"no such situation: {', '.join(sorted(unknown))}")
    args.pianist, args.pianist_name = mc.resolve_pianist(args.pianist)
    args.map = mc.find_rename_map(args.path, args.map)
    meta, _ = mc.dataset_meta(args.path, args.map)
    if not args.report_only:
        run(args, meta)
    report(args, meta)


if __name__ == "__main__":
    main()

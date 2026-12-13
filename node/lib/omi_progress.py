"""Progress reports and graceful stopping for long omi commands (Python 3.8+ standard library only).

Progress goes to stderr only, so stdout stays clean (pure JSON with --json). Every write is
flushed at once.

- On a terminal (TTY): one status line, redrawn in place at most about 4 times a second, cleared
  when the command ends; a summary line per source stays on screen.
- Not on a terminal (`docker compose exec -T`, container logs, cron, the container's import loop):
  plain timestamped lines, at most one every OMI_PROGRESS_INTERVAL seconds (default 10), plus one
  line per stage change, one per finished source and a final summary.
- OMI_PROGRESS=auto|tty|plain|off overrides the detection; --quiet turns progress off.

When a network request has been waiting for more than about 2 seconds, the status shows what it
waits for (host and path only: no query string, nothing secret).

Stopping: handle_signals() makes the first SIGINT (Ctrl+C) or SIGTERM ask the command to stop.
A network wait in progress is abandoned at once; otherwise the command stops at its next safe
point (between records, before the next event is published). Completed work and caches are
saved, and the command exits with 130 (SIGINT) or 143 (SIGTERM). A second signal exits at once;
every state file is written to a temporary file first and renamed into place, so even then no
file is left half written. After SIGTERM the command exits on its own after
OMI_STOP_TIMEOUT seconds (default 20) if it has not finished stopping, so a container stops
within its grace period.
"""

import contextlib
import os
import shutil
import signal
import sys
import threading
import time
import urllib.parse

MODES = ("auto", "tty", "plain", "off")
SIGNAL_NAMES = {signal.SIGINT: "SIGINT", signal.SIGTERM: "SIGTERM"}
WAIT_SHOWN_AFTER = 2.0     # seconds a request may take before the status names it
TTY_INTERVAL = 0.25        # at most 4 redraws a second


def resolve_mode(quiet=False, env=None, stream=None):
    """off, tty or plain: --quiet, then OMI_PROGRESS, then whether stderr is a terminal."""
    if quiet:
        return "off"
    env = os.environ if env is None else env
    v = (env.get("OMI_PROGRESS") or "auto").strip().lower()
    if v not in MODES:
        v = "auto"
    if v != "auto":
        return v
    s = stream if stream is not None else sys.stderr
    try:
        return "tty" if s.isatty() else "plain"
    except (AttributeError, ValueError, OSError):
        return "plain"


def plain_interval(env=None):
    env = os.environ if env is None else env
    try:
        v = float((env.get("OMI_PROGRESS_INTERVAL") or "").strip() or 10)
    except ValueError:
        v = 10.0
    return max(0.5, v)


def describe_url(url, limit=80):
    """host/path of a URL for display: no scheme, user, query or fragment."""
    try:
        p = urllib.parse.urlsplit(url)
        text = (p.hostname or "?") + (p.path or "/")
    except ValueError:
        text = "?"
    return text if len(text) <= limit else text[:limit - 3] + "..."


def elapsed_text(seconds):
    s = int(seconds)
    h, rem = divmod(s, 3600)
    m, s = divmod(rem, 60)
    return "%d:%02d:%02d" % (h, m, s) if h else "%d:%02d" % (m, s)


COUNT_ORDER = ("admitted", "review", "published", "deferred", "rejected", "denied", "unchanged")


class Progress:
    """Status of one long command. Cheap to update from the main thread; a background thread
    redraws (TTY) or prints heartbeat lines (plain). mode off: every method does nothing."""

    def __init__(self, command, mode="off", interval=10.0, stream=None, clock=time.monotonic,
                 wall=time.time, width=None, threaded=True):
        self.command = command
        self.mode = mode if mode in ("tty", "plain") else "off"
        self.interval = interval
        self._stream = stream
        self.clock = clock
        self.wall = wall
        self.width = width
        self.threaded = threaded
        self.started = clock()
        self.source = None
        self.stage_name = None
        self.done = 0
        self.total = None
        self.unit = "records"
        self.counts = {}
        self.requests = None          # callable -> (used, budget or None)
        self._waiting = None          # (label, since)
        self._lock = threading.RLock()
        self._wake = threading.Event()
        self._stop = threading.Event()
        self._thread = None
        self._last_draw = None        # clock time of the last line drawn or printed
        self._drawn = False           # TTY: a status line is on screen
        self._source_started = None

    # ------------------------------------------------ setup

    @property
    def stream(self):
        return self._stream if self._stream is not None else sys.stderr

    @property
    def on(self):
        return self.mode != "off"

    def start(self):
        if self.on and self.threaded and self._thread is None:
            self._thread = threading.Thread(target=self._loop, name="omi-progress", daemon=True)
            self._thread.start()
        return self

    def __enter__(self):
        return self.start()

    def __exit__(self, *exc):
        self.finish()
        return False

    # ------------------------------------------------ updates (main thread)

    def set_source(self, source):
        with self._lock:
            self.source = source
            self._source_started = self.clock()
            self.counts = {}

    def stage(self, name, total=None, source=None, unit="records"):
        """A new processing stage: always reported (TTY redraw, plain line). unit: what step() counts."""
        if not self.on:
            return
        with self._lock:
            if source is not None and source != self.source:
                self.set_source(source)
            self.stage_name = name
            self.done = 0
            self.total = total
            self.unit = unit
            self._emit(force=True)

    def step(self, n=1):
        if self.on:
            self.done += n

    def set_total(self, total):
        if self.on:
            self.total = total

    def count(self, key, n=1):
        if self.on:
            self.counts[key] = self.counts.get(key, 0) + n

    @contextlib.contextmanager
    def waiting(self, label):
        """Around a blocking wait (a network request): named in the status after ~2 s."""
        if not self.on:
            yield
            return
        prev = self._waiting
        self._waiting = (label, self.clock())
        try:
            yield
        finally:
            self._waiting = prev

    def note(self, text):
        """A message line (warning, retry notice) that stays on screen above the status line."""
        if not self.on:
            self.stream.write(text.rstrip("\n") + "\n")
            self._flush()
            return
        with self._lock:
            self._clear()
            self._write(self._stamp() + text.rstrip("\n") + "\n")
            if self.mode == "tty":
                self._draw_tty()

    def clear(self):
        """Remove the TTY status line before other output goes to the same terminal; the next
        update draws it again."""
        if self.on:
            with self._lock:
                self._clear()

    def source_done(self, text):
        """Summary line for one finished source (kept on screen)."""
        if not self.on:
            return
        with self._lock:
            el = self.clock() - (self._source_started or self.started)
            self._clear()
            self._write("%s%s: source %s done in %s: %s\n" % (self._stamp(), self.command, self.source,
                                                            elapsed_text(el), text))
            self._last_draw = self.clock()
            self.stage_name, self.done, self.total = None, 0, None
            if self.mode == "tty":
                self._draw_tty()

    def finish(self, text=None):
        """Stop the background thread, clear the status line, print the final summary line."""
        self._stop.set()
        self._wake.set()
        t = self._thread
        if t is not None and t is not threading.current_thread():
            t.join(2)
        self._thread = None
        if not self.on:
            return
        with self._lock:
            self._clear()
            if text:
                self._write("%s%s: %s (%s)\n" % (self._stamp(), self.command, text,
                                                 elapsed_text(self.clock() - self.started)))
            self.mode = "off"   # nothing more is drawn after finish

    # ------------------------------------------------ rendering

    def status_text(self, now=None):
        now = self.clock() if now is None else now
        parts = []
        if self.source:
            parts.append("source %s" % self.source)
        if self.stage_name:
            parts.append(self.stage_name)
        if self.done or self.total:
            parts.append("%s %d/%d" % (self.unit, self.done, self.total) if self.total else
                         "%s %d" % (self.unit, self.done))
        if self.requests is not None:
            with contextlib.suppress(Exception):
                used, budget = self.requests()
                parts.append("requests %d/%d" % (used, budget) if budget else "requests %d" % used)
        c = self.counts
        shown = ["%s %d" % (k, c[k]) for k in COUNT_ORDER if c.get(k)]
        if shown:
            parts.append(" ".join(shown))
        parts.append("elapsed %s" % elapsed_text(now - self.started))
        w = self._waiting
        if w and now - w[1] >= WAIT_SHOWN_AFTER:
            parts.append("waiting %ds for %s" % (now - w[1], w[0]))
        return ", ".join(parts)

    def _stamp(self):
        if self.mode != "plain":
            return ""
        return time.strftime("%Y-%m-%dT%H:%M:%SZ ", time.gmtime(self.wall()))

    def _flush(self):
        with contextlib.suppress(OSError, ValueError):
            self.stream.flush()

    def _write(self, s):
        try:
            self.stream.write(s)
        except (OSError, ValueError):
            return
        self._flush()

    def _clear(self):
        if self.mode == "tty" and self._drawn:
            self._write("\r\x1b[2K")
            self._drawn = False

    def _cols(self):
        if self.width:
            return self.width
        with contextlib.suppress(Exception):
            return max(20, shutil.get_terminal_size((100, 24)).columns)
        return 100

    def _draw_tty(self):
        line = "%s: %s" % (self.command, self.status_text())
        cols = self._cols() - 1
        if len(line) > cols:
            line = line[:cols - 3] + "..."
        self._write("\r\x1b[2K" + line)
        self._drawn = True
        self._last_draw = self.clock()

    def _emit(self, force=False):
        """Draw (TTY) or print (plain) now if due; force: a stage change."""
        now = self.clock()
        if self.mode == "tty":
            if force or self._last_draw is None or now - self._last_draw >= TTY_INTERVAL:
                self._draw_tty()
        elif self.mode == "plain":
            if force or self._last_draw is None or now - self._last_draw >= self.interval:
                self._write("%s%s: %s\n" % (self._stamp(), self.command, self.status_text(now)))
                self._last_draw = now

    def tick(self):
        """One redraw or heartbeat check (the background thread calls this; tests call it directly)."""
        if not self.on:
            return
        with self._lock:
            if self.mode == "off":
                return
            self._emit()

    def _loop(self):
        step = TTY_INTERVAL if self.mode == "tty" else min(1.0, self.interval)
        while not self._stop.is_set():
            self._wake.wait(step)
            if self._stop.is_set():
                return
            self.tick()


def make(command, quiet=False, env=None):
    env = os.environ if env is None else env
    return Progress(command, resolve_mode(quiet, env), plain_interval(env))


# ---------------------------------------------------------------- stopping

class Stopped(BaseException):
    """Raised to stop a command after SIGINT or SIGTERM. A BaseException, like KeyboardInterrupt,
    so that `except Exception` blocks in importers and network code do not swallow it."""

    def __init__(self, signum):
        BaseException.__init__(self, SIGNAL_NAMES.get(signum, "signal %d" % signum))
        self.signum = signum

    @property
    def code(self):
        return 128 + self.signum


class Cancel:
    """Stop requests from signals. check() at safe points; interruptible() around waits that may
    be abandoned at once (network requests, sleeps)."""

    def __init__(self):
        self.reset()

    def reset(self):
        self.requested = None
        self._depth = 0
        self.on_request = None   # callable(signum): announce that the command is stopping

    @property
    def code(self):
        return 128 + self.requested if self.requested else 0

    def check(self):
        if self.requested:
            raise Stopped(self.requested)

    @contextlib.contextmanager
    def interruptible(self):
        self._depth += 1
        try:
            self.check()
            yield
        finally:
            self._depth -= 1

    def sleep(self, seconds):
        with self.interruptible():
            time.sleep(seconds)

    def request(self, signum):
        """First signal: remember it; abandon a wait in progress. Second: exit at once."""
        if self.requested:
            _write_err("\n%s again: stopping now. Files are written atomically; run again to continue.\n"
                       % SIGNAL_NAMES.get(signum, "signal"))
            os._exit(128 + signum)
        self.requested = signum
        if self.on_request:
            with contextlib.suppress(Exception):
                self.on_request(signum)
        if signum == signal.SIGTERM:
            _exit_later(128 + signum, _stop_timeout())
        if self._depth > 0:
            raise Stopped(signum)


CANCEL = Cancel()


def _write_err(text):
    with contextlib.suppress(OSError, ValueError):
        sys.stderr.write(text)
        sys.stderr.flush()


def _stop_timeout(env=None):
    env = os.environ if env is None else env
    try:
        return max(1.0, float((env.get("OMI_STOP_TIMEOUT") or "").strip() or 20))
    except ValueError:
        return 20.0


def _exit_later(code, seconds):
    def run():
        time.sleep(seconds)
        _write_err("\nstill stopping after %ds: exiting now. Files are written atomically; run again to "
                   "continue.\n" % seconds)
        os._exit(code)
    threading.Thread(target=run, name="omi-stop-timeout", daemon=True).start()


@contextlib.contextmanager
def handle_signals(cancel=CANCEL, progress=None):
    """SIGINT and SIGTERM ask `cancel` to stop (see Cancel.request). Main thread only; elsewhere
    this does nothing. The previous handlers are restored afterwards."""
    if threading.current_thread() is not threading.main_thread():
        yield cancel
        return
    cancel.reset()

    def announce(signum):
        msg = ("%s received: stopping after the current step and saving completed work (press Ctrl+C "
               "again to stop at once)" % SIGNAL_NAMES.get(signum, "signal"))
        if progress is not None and progress.on:
            progress.note(msg)
        else:
            _write_err(msg + "\n")

    cancel.on_request = announce
    old = {}
    for s in (signal.SIGINT, signal.SIGTERM):
        old[s] = signal.getsignal(s)
        signal.signal(s, lambda signum, frame: cancel.request(signum))
    try:
        yield cancel
    finally:
        for s, h in old.items():
            with contextlib.suppress(Exception):
                signal.signal(s, h if h is not None else signal.SIG_DFL)


def stopped_message(saved):
    return "Stopped. %d record%s saved; run again to continue." % (saved, "" if saved == 1 else "s")

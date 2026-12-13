"""Helpers shared by rmx_ci.py and upstream.py.

Both scripts run as `python3 -I`, which keeps this directory off sys.path, so
each loads this file by path under one sys.modules name: in a process that
loads both (test_ci.py), they share one module object.
"""
import http.client
import os
from pathlib import Path
import signal
import time
import urllib.error
import urllib.request

REPO = Path(__file__).resolve().parents[2]
GIT_ENV = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1',
               GIT_TERMINAL_PROMPT='0', LC_ALL='C')
TRIES = 6


def die(msg):
    print('FAIL: ' + msg, flush=True)
    raise SystemExit(1)


def kill_marked(marker):
    """SIGKILL every process started with RMX_GIT_CALL=marker in its environment:
    a timed-out git and the remote helpers it started, which survive git's own
    death (also when reparented) and stay connected to a stalled server."""
    entry = ('RMX_GIT_CALL=' + marker).encode()
    for p in Path('/proc').iterdir():
        if not p.name.isdigit() or int(p.name) == os.getpid():
            continue
        try:
            if entry in (p / 'environ').read_bytes().split(b'\0'):
                os.kill(int(p.name), signal.SIGKILL)
        except OSError:
            continue


def close_response(e):
    """Close the response an HTTPError carries, so its connection is released
    now instead of at garbage collection; an error without one is left alone."""
    try:
        e.close()
    except (AttributeError, OSError):
        pass


def open_url(req, timeout=300):
    """urlopen with bounded retry. HTTP 429 is returned before the request is
    processed, so any method is repeated (Forgejo rate-limits bursts). A
    connection error, timeout or HTTP 5xx is repeated only for GET: a POST or
    PATCH may already have been applied. Returns (status, body) for every HTTP
    answer; a request that gets none fails with a FAIL line."""
    method, where = req.get_method(), req.full_url.split('?', 1)[0]
    for attempt in range(1, TRIES + 1):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, r.read()
        except urllib.error.HTTPError as e:
            try:
                if not (e.code == 429 or (method == 'GET' and e.code in (500, 502, 503, 504))) \
                        or attempt == TRIES:
                    try:
                        return e.code, e.read()
                    except (OSError, http.client.HTTPException):
                        # the error body is only a hint; every caller acts on the status
                        return e.code, b''
                try:
                    wait = max(0, min(int(e.headers.get('Retry-After')), 300))
                except (TypeError, ValueError):
                    wait = 10 * attempt
                why = 'HTTP %d' % e.code
            finally:
                close_response(e)
        except (OSError, http.client.HTTPException) as e:
            # URLError, timeouts and resets are OSError; IncompleteRead is not.
            why = str(getattr(e, 'reason', None) or e) or type(e).__name__
            if method != 'GET' or attempt == TRIES:
                die('%s %s failed: %s' % (method, where, why))
            wait = 10 * attempt
        print('%s from %s %s, retrying in %d s' % (why, method, where, wait), flush=True)
        time.sleep(wait)


class Scrub:
    """Keep host paths out of the public job log (tracebacks included)."""

    def __init__(self, stream):
        self._stream = stream

    def write(self, text):
        for old, new in ((str(REPO), '.'), (os.path.expanduser('~'), '~')):
            text = text.replace(old, new)
        return self._stream.write(text)

    def __getattr__(self, name):
        return getattr(self._stream, name)

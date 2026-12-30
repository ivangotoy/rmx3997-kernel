#!/usr/bin/env python3
"""RMX3997 upstream watcher and automatic release.

check         compare every pinned upstream in upstreams.json with its live branch
              (the kernel.org LLVM entry: the newest release of its series)
fresh         freshness gate, no stage needed: one line per component (name, pin,
              live, current|BEHIND); fails if any pin is behind its live
              upstream or any lookup fails
candidate     build the candidate on top of main in the stage (local only): merge
              the new AOSP LTS, cherry-pick new android13-5.15 security commits,
              3-way apply component updates; fails, naming the component and the
              reason, if any component that moved upstream could not be applied
refresh-commit  commit production.config when olddefconfig only added symbols
plan-release  pick the next rmx3997-vN tag, add the README and release notes
              commit and create the annotated tag locally
promote       after every gate passed: fast-forward main to the candidate and
              push the tag, in one atomic push
report        post the result to the tracking issue
verify        prove the vendored files equal the pinned upstream blobs
preview       read-only: for every subtree and report component whose upstream
              moved, what a port would touch (commits, files against
              local_modified and manual_paths, the donor files a report
              component lists as carried, the bakasu tag at the tip, the
              NoMount metamodule release); fetches into the caches only

No branch other than main is ever pushed. Nothing is pushed unless the build,
every acceptance gate and packaging passed. Nothing is built, tagged or
released from a tree that had a component behind its live upstream when the
run checked the upstreams; a component that moves during the build is taken
by the next weekly run.
"""
import argparse
import base64
import datetime
import http.client
import importlib.util
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

REPO = Path(__file__).resolve().parents[2]
MANIFEST = 'rmx3997/ci/upstreams.json'
CACHE = Path.home() / '.cache/rmx3997-ci/upstream'
ISSUE_TITLE = 'Upstream updates'
IDENT = ['-c', 'user.name=Ivan Angelov', '-c', 'user.email=ivangotoy@gmail.com']


def _load_common():
    """ci_common.py by path (python3 -I keeps this directory off sys.path),
    once per process, so rmx_ci.py and upstream.py share one module object."""
    name = 'rmx3997_ci_common'
    if name not in sys.modules:
        spec = importlib.util.spec_from_file_location(name, Path(__file__).resolve().parent / 'ci_common.py')
        sys.modules[name] = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(sys.modules[name])
    return sys.modules[name]


common = _load_common()
GIT_ENV, TRIES, die, kill_marked, close_response, open_url = (
    common.GIT_ENV, common.TRIES, common.die, common.kill_marked, common.close_response, common.open_url)


# Network git calls get their own deadline instead of only the job timeout.
GIT_LS_REMOTE_TIMEOUT = 120
GIT_TRANSFER_TIMEOUT = 1800
# ls-remote only: git's HTTP layer aborts a transfer that stays below 1000 B/s
# for 60 s, so a stalled remote helper ends itself before the timeout. Not for
# fetch/push: a large fetch can be quiet while the server packs.
LS_REMOTE_ENV = {'GIT_HTTP_LOW_SPEED_LIMIT': '1000', 'GIT_HTTP_LOW_SPEED_TIME': '60'}


def git(*args, cwd=None, check=True, inp=None, env=None, timeout=None):
    text = inp is None or isinstance(inp, str)
    call_env = dict(GIT_ENV, **(env or {}))
    if timeout is not None:
        # Marks this call's processes, so a timeout can end all of them.
        call_env['RMX_GIT_CALL'] = marker = os.urandom(8).hex()
    try:
        r = subprocess.run(['git', *args], cwd=cwd, env=call_env, input=inp,
                           capture_output=True, text=text, timeout=timeout)
    except subprocess.TimeoutExpired:
        kill_marked(marker)
        if check:
            die('git %s: timed out after %d s' % (' '.join(args[:3]), timeout))
        empty = '' if text else b''
        return subprocess.CompletedProcess(['git', *args], 124, empty, 'timed out after %d s' % timeout)
    if check and r.returncode:
        die('git %s: %s' % (' '.join(args[:3]), (r.stderr or '').strip()[-600:]))
    return r


def out(*args, cwd=None):
    return git(*args, cwd=cwd).stdout.strip()


def load(src=REPO):
    return json.loads((Path(src) / MANIFEST).read_text())


LS_REMOTE_TRIES = 3


def live_tip(c):
    """Live upstream of one manifest component: the newest kernel.org LLVM
    release of its series, or the head of its git branch."""
    if c['mode'] == 'kernel-org-llvm':
        return latest_llvm(c['url'], c['series'])
    return remote_head(c['url'], c['ref'])


def remote_head(url, ref):
    """Live head of one upstream branch (check and fresh). A failed ls-remote
    is repeated up to LS_REMOTE_TRIES times within one GIT_LS_REMOTE_TIMEOUT
    budget for all attempts and pauses: a stalled upstream (low-speed abort
    after 60 s, or the deadline) costs at most that budget."""
    deadline = time.monotonic() + GIT_LS_REMOTE_TIMEOUT
    for attempt in range(1, LS_REMOTE_TRIES + 1):
        r = git('ls-remote', url, 'refs/heads/' + ref, check=False, env=LS_REMOTE_ENV,
                timeout=max(1, int(deadline - time.monotonic())))
        if not r.returncode:
            break
        if r.returncode == 124 or attempt == LS_REMOTE_TRIES or deadline - time.monotonic() <= 5 * attempt:
            die('git ls-remote %s refs/heads/%s: %s' % (url, ref, r.stderr.strip()[-600:]))
        print('ls-remote %s attempt %d failed: %s' % (url, attempt, r.stderr.strip()[-300:]), flush=True)
        time.sleep(5 * attempt)
    lines = r.stdout.strip().splitlines()
    if len(lines) != 1:
        die('ls-remote %s %s returned %d refs' % (url, ref, len(lines)))
    return lines[0].split()[0]


def latest_llvm(url, series):
    """Newest kernel.org LLVM release of one major series: the highest
    <series>.<minor>.<patch> of the llvm-*-x86_64.tar.xz archives named in the
    checksum list at url (anonymous GET). A connection error, timeout,
    truncated answer or HTTP 5xx is repeated, bounded; any other HTTP error (a
    403/429 rate limit included) raises at once, and a list that names no
    release of the series raises ValueError: the lookup fails closed."""
    for attempt in range(1, TRIES + 1):
        req = urllib.request.Request(url)
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                text = r.read().decode('utf-8', 'replace')
            found = re.findall(r'^[0-9a-f]{64}  llvm-(%s\.\d+\.\d+)-x86_64\.tar\.xz$' % re.escape(series),
                               text, re.M)
            if not found:
                raise ValueError('%s names no llvm-%s.x x86_64 release' % (url, series))
            return max(found, key=lambda v: tuple(int(x) for x in v.split('.')))
        except urllib.error.HTTPError as e:
            close_response(e)
            if e.code not in (500, 502, 503, 504) or attempt == TRIES:
                raise
            why = 'HTTP %d' % e.code
        except (OSError, http.client.HTTPException) as e:
            why = str(getattr(e, 'reason', None) or e) or type(e).__name__
            if attempt == TRIES:
                # an OSError, so callers report it as a failed lookup
                raise OSError('GET %s failed: %s' % (url, why)) from e
        print('%s from GET %s, retrying in %d s' % (why, url, 10 * attempt), flush=True)
        time.sleep(10 * attempt)


# ------------------------------------------------------------------- check
def cmd_check(a):
    m = load()
    rows, updates = [], 0
    for name, c in m['components'].items():
        try:
            tip = live_tip(c)
        except (OSError, KeyError, ValueError) as e:
            die('%s lookup: %s' % (name, e))
        new = tip != c['pin']
        updates += new
        rows.append({'name': name, 'mode': c['mode'], 'pin': c['pin'], 'tip': tip, 'new': new})
        print('%-15s %-9s %s %s' % (name, c['mode'], 'NEW' if new else 'current',
                                    tip[:12] if new else c['pin'][:12]))
    stage = Path(a.stage)
    stage.mkdir(parents=True, exist_ok=True)
    (stage / 'check.json').write_text(json.dumps(rows, indent=2) + '\n')
    # check sees only the live heads: a conflict or a change under manual_paths
    # shows first in the candidate step, so these counts go by mode alone.
    report = sum(r['new'] and m['components'][r['name']]['mode'] in ('report', 'kernel-org-llvm') for r in rows)
    print('updates: %d (%d to apply in the candidate step, %d report-only; conflicts and '
          'manual-port files show only there)' % (updates, updates - report, report))
    env = os.environ.get('FORGEJO_ENV') or os.environ.get('GITHUB_ENV')
    if env:
        with open(env, 'a') as f:
            f.write('RMX_UPDATES=%d\n' % (updates > 0))


# ------------------------------------------------------------------- fresh
def cmd_fresh(a):
    """Freshness gate: every pin must equal the live head of its upstream."""
    m = json.loads(Path(a.manifest).read_text()) if a.manifest else load()
    behind, failed = [], []
    for name, c in m['components'].items():
        try:
            live = live_tip(c)
        except (SystemExit, OSError, KeyError, ValueError) as e:
            if not isinstance(e, SystemExit):
                print('FAIL: %s lookup: %s' % (name, e), flush=True)
            failed.append(name)
            print('%-15s %s %s LOOKUP-FAILED' % (name, c['pin'], '-'), flush=True)
            continue
        if live != c['pin']:
            behind.append(name)
        print('%-15s %s %s %s' % (name, c['pin'], live, 'BEHIND' if live != c['pin'] else 'current'),
              flush=True)
    if behind or failed:
        die('stale tree: behind live upstream: %s; lookup failed: %s' % (
            ', '.join(behind) or 'none', ', '.join(failed) or 'none'))
    print('all %d components are at their live upstream' % len(m['components']))


# ------------------------------------------------------------------ caches
def cache(name, url, refs, shallow_since=None):
    d = CACHE / (name + '.git')
    if not d.is_dir():
        d.parent.mkdir(parents=True, exist_ok=True)
        git('init', '-q', '--bare', str(d))
    # --prune: refs (tags included) that the remote no longer has are dropped,
    # so a cache reused after a url change (bakasu moved to a fork) carries no
    # tags of the old remote into bakasu_identity()'s git describe.
    args = ['-C', str(d), 'fetch', '-q', '--no-tags', '--prune']
    if shallow_since:
        args.append('--shallow-since=' + shallow_since)
    specs = ['+refs/heads/%s:refs/heads/%s' % (r, r) for r in refs]
    if name == 'bakasu':
        # bakasu_identity() needs the release tags for git describe
        specs.append('+refs/tags/*:refs/tags/*')
    git(*args, url, *specs, timeout=GIT_TRANSFER_TIMEOUT)
    return d


def tip_of(d, ref):
    return out('-C', str(d), 'rev-parse', 'refs/heads/' + ref)


# --------------------------------------------------------------- candidate
def apply_subtree(ws, cdir, c, pin, tip):
    """3-way apply upstream pin..tip of the mapped paths. Returns (status, detail)."""
    # --no-renames: a manual_paths file that upstream renames is named at its
    # old path too, so the move needs a manual port (as in preview)
    touched = out('-C', str(cdir), 'diff', '--no-renames', '--name-only', pin, tip).splitlines()
    manual = [p for p in touched if any(p.startswith(x) for x in c.get('manual_paths', []))]
    if manual:
        return 'manual', 'changed upstream files need a manual port: ' + ', '.join(manual)
    for up, local in c['paths'].items():
        filt = [p for p in c['files'] if p.startswith(up)] if c.get('files') else [up or '.']
        args = ['-C', str(cdir), 'diff', '--full-index', '--binary', pin, tip]
        if up:
            args.insert(4, '--relative=' + up)
        patch = git(*args, '--', *filt).stdout
        if not patch:
            continue
        r = git('apply', '-3', '--index', *(['--directory=' + local] if local else []), cwd=ws,
                check=False, inp=patch)
        if r.returncode:
            conflicts = out('diff', '--name-only', '--diff-filter=U', cwd=ws).splitlines()
            git('reset', '-q', '--hard', 'HEAD', cwd=ws)
            return 'conflict', 'conflicts: ' + ', '.join(conflicts or [r.stderr.strip()[-300:]])
    return 'applied', None


def bakasu_identity(ws, cdir, tip):
    count = int(out('-C', str(cdir), 'rev-list', '--count', tip))
    tag = out('-C', str(cdir), 'describe', '--tags', '--abbrev=0', tip)
    (ws / 'drivers/kernelsu/UPSTREAM_COMMIT').write_text(tip + '\n')
    kb = ws / 'drivers/kernelsu/Kbuild'
    t = kb.read_text()
    subs = [(r'(ifneq \(\$\(BAKASU_UPSTREAM\),)[0-9a-f]{40}\)', r'\g<1>%s)' % tip),
            (r'(BakaSU )[0-9a-f]{40}\.', r'\g<1>%s.' % tip),
            (r'KSU_LOCAL_VERSION := \d+', 'KSU_LOCAL_VERSION := %d' % count),
            (r'KSU_VERSION := \d+', 'KSU_VERSION := %d' % (30700 + count)),
            (r'KSU_TAG_NAME := \S+', 'KSU_TAG_NAME := ' + tag),
            (r'KSU_COMMIT_SHA := [0-9a-f]+', 'KSU_COMMIT_SHA := ' + tip[:8])]
    for pat, rep in subs:
        t, n = re.subn(pat, rep, t)
        if n != 1:
            return 'conflict: Kbuild identity line not found: ' + pat
    kb.write_text(t)
    git('add', 'drivers/kernelsu/UPSTREAM_COMMIT', 'drivers/kernelsu/Kbuild', cwd=ws)
    return None


def makefile_field(text, key):
    """VERSION/PATCHLEVEL/SUBLEVEL from a kernel Makefile; absent fails cleanly."""
    m = re.search(r'^%s = (\d+)$' % key, text, re.M)
    if not m:
        die('kernel Makefile has no %s line' % key)
    return m.group(1)


def subjects(cdir, rng, limit=40):
    s = out('-C', str(cdir), 'log', '--no-merges', '--format=- %h %s', rng).splitlines()
    return s[:limit] + (['- ... %d more' % (len(s) - limit)] if len(s) > limit else [])


def carried_state(name, c, tip):
    """Whether pin..tip of a moved report donor touches its carried files: a
    move that leaves them unchanged needs only a reviewed pin update. Returns
    (pin_only, text); a failed check says so and never changes the run."""
    try:
        d = cache(name, c['url'], [c['ref']])
        missing = [p for p in c['carried'] if git('-C', str(d), 'cat-file', '-e', '%s:%s' % (c['pin'], p),
                                                  check=False).returncode]
        if missing:
            return False, 'carried check failed: not at pin %s: %s' % (c['pin'][:12], ', '.join(missing))
        # --no-renames: a moved carried file counts as changed (as in preview)
        touched = out('-C', str(d), 'diff', '--no-renames', '--name-only', c['pin'], tip).splitlines()
    except SystemExit:
        return False, 'carried check failed (see run log)'
    changed = [p for p in c['carried'] if p in touched]
    if changed:
        return False, 'carried files changed: ' + ', '.join(changed)
    return True, 'carried files unchanged %s..%s' % (c['pin'][:12], tip[:12])


def commit(ws, msg):
    git(*IDENT, 'commit', '-q', '--no-verify', '-m', msg, cwd=ws)


def cmd_candidate(a):
    stage = Path(a.stage)
    rows = {r['name']: r for r in json.loads((stage / 'check.json').read_text())}
    m = load()
    ws = stage / 'src'
    if ws.exists():
        die('candidate workspace exists: ' + str(ws))
    rmx = cache('rmx', a.repo_url, ['main'])
    since = (datetime.date.today() - datetime.timedelta(days=240)).isoformat()
    caches = {}
    for name, c in m['components'].items():
        if rows[name]['new'] and c['mode'] in ('lts-merge', 'security-backports', 'subtree'):
            key = 'aosp' if c['mode'] != 'subtree' else name
            if key not in caches:
                caches[key] = cache(key, c['url'], sorted({x['ref'] for x in m['components'].values()
                                                          if x.get('url') == c['url']}),
                                    since if key == 'aosp' else None)
    ws.mkdir(parents=True)
    git('init', '-q', cwd=ws)
    alt = [str(rmx / 'objects')] + [str(d / 'objects') for d in caches.values()]
    (ws / '.git/objects/info/alternates').write_text('\n'.join(alt) + '\n')
    git('fetch', '-q', '--no-tags', str(rmx), '+refs/heads/main:refs/remotes/origin/main', cwd=ws)
    base = out('rev-parse', 'refs/remotes/origin/main', cwd=ws)
    if base != a.expect_main:
        die('main moved: cache has %s, run started at %s' % (base, a.expect_main))
    git('checkout', '-q', '--detach', base, cwd=ws)
    results = []
    for name, c in m['components'].items():
        r = rows[name]
        res = {'name': name, 'mode': c['mode'], 'pin': c['pin'], 'tip': r['tip']}
        results.append(res)
        if not r['new']:
            res['status'] = 'current'
            continue
        if c['mode'] in ('report', 'kernel-org-llvm'):
            res['status'] = 'report'
            res['detail'] = c.get('note', 'manual update')
            if c.get('carried'):
                res['pin_only'], said = carried_state(name, c, r['tip'])
                res['detail'] += '; ' + said
            continue
        cdir = caches['aosp' if c['mode'] != 'subtree' else name]
        tip = tip_of(cdir, c['ref'])
        if tip != r['tip']:
            res.update(status='skipped', detail='branch moved during the run')
            continue
        head0 = out('rev-parse', 'HEAD', cwd=ws)
        if c['mode'] == 'lts-merge':
            mk = git('-C', str(cdir), 'show', tip + ':Makefile').stdout
            ver = '5.%s.%s' % tuple(makefile_field(mk, k) for k in ('PATCHLEVEL', 'SUBLEVEL'))
            snap = out(*IDENT, 'commit-tree', tip + '^{tree}', '-p', c['snapshot'], '-m',
                       'AOSP %s at %s (%s)\n\nTree of %s %s %s; the parentless snapshot keeps\n'
                       'the AOSP history out of this repository.' %
                       (c['ref'], tip[:12], ver, c['url'], c['ref'], tip), cwd=ws)
            mr = git(*IDENT, 'merge', '--no-ff', '-q', '-m', 'Merge AOSP %s %s (%s)' %
                     (c['ref'], tip[:12], ver), snap, cwd=ws, check=False)
            if mr.returncode:
                conflicts = out('diff', '--name-only', '--diff-filter=U', cwd=ws).splitlines()
                git('merge', '--abort', cwd=ws, check=False)
                res.update(status='conflict', detail='conflicts: ' + ', '.join(conflicts))
                continue
            c['snapshot'] = snap
            res['version'] = ver
        elif c['mode'] == 'security-backports':
            lts_tip = tip_of(cdir, m['components']['aosp-lts']['ref'])
            todo = out('-C', str(cdir), 'rev-list', '--reverse', '--no-merges',
                       '%s..%s' % (c['pin'], tip), '^' + lts_tip).splitlines()
            done, skipped = 0, 0
            for sha in todo:
                cp = git(*IDENT, 'cherry-pick', '-x', sha, cwd=ws, check=False)
                if cp.returncode:
                    if not out('status', '--porcelain', '--untracked-files=no', cwd=ws):
                        git('cherry-pick', '--skip', cwd=ws, check=False)
                        skipped += 1
                        continue
                    git('cherry-pick', '--abort', cwd=ws, check=False)
                    git('reset', '-q', '--hard', head0, cwd=ws)
                    res.update(status='conflict', detail='%s does not apply: %s' % (
                        sha[:12], out('-C', str(cdir), 'log', '-1', '--format=%s', sha)))
                    break
                done += 1
            if res.get('status'):
                continue
            # The range's commits that the LTS branch already has are not
            # picked; name them, so the counts add up to the range.
            in_lts = int(out('-C', str(cdir), 'rev-list', '--count', '--no-merges',
                             '%s..%s' % (c['pin'], tip))) - len(todo)
            res['detail'] = '%d applied, %d already present, %d carried by the LTS branch' % (
                done, skipped, in_lts)
        else:
            st, detail = apply_subtree(ws, cdir, c, c['pin'], tip)
            if st == 'applied' and name == 'bakasu':
                detail = bakasu_identity(ws, cdir, tip)
                st = 'conflict' if detail else st
                if detail:
                    git('reset', '-q', '--hard', head0, cwd=ws)
            if st != 'applied':
                res.update(status=st, detail=detail)
                continue
            if not out('diff', '--cached', '--name-only', cwd=ws):
                detail = 'upstream changes already present in the tree'
            else:
                commit(ws, 'upstream: %s %s..%s\n\n%s %s\n\n%s' % (
                    name, c['pin'][:12], tip[:12], c['url'], c['ref'],
                    '\n'.join(subjects(cdir, '%s..%s' % (c['pin'], tip)))))
            res['detail'] = detail or c.get('note')
        res['status'] = 'applied'
        res['commits'] = subjects(cdir, '%s..%s' % (c['pin'], tip))
        res['count'] = int(out('-C', str(cdir), 'rev-list', '--count', '--no-merges',
                               '%s..%s' % (c['pin'], tip)))
        c['pin'] = tip
    (ws / MANIFEST).write_text(json.dumps(m, indent=2) + '\n')
    git('add', MANIFEST, cwd=ws)
    applied = [r['name'] for r in results if r['status'] == 'applied']
    if applied:
        commit(ws, 'upstream: record pins (%s)' % ', '.join(applied))
    # A component that moved upstream and was not applied leaves the tree
    # behind: the run fails here and nothing is built, tagged or released.
    blocked = ['%s: %s%s' % (r['name'], ('needs a reviewed pin update; ' if r.get('pin_only') else
                                         'needs a manual port and pin update; ')
                             if r['status'] == 'report' else '', r.get('detail') or r['status'])
               for r in results if r['status'] not in ('current', 'applied')]
    state = {'base': base, 'components': results, 'changed': bool(applied) and not blocked,
             'blocked': blocked}
    (stage / 'candidate.json').write_text(json.dumps(state, indent=2) + '\n')
    for r in results:
        print('%-15s %-10s %s' % (r['name'], r['status'], r.get('detail') or ''), flush=True)
    if blocked:
        for b in blocked:
            print('FAIL: not at live upstream, ' + b, flush=True)
        die('%d component(s) could not be brought to their live upstream; nothing is built or released'
            % len(blocked))
    env = os.environ.get('FORGEJO_ENV') or os.environ.get('GITHUB_ENV')
    if env:
        with open(env, 'a') as f:
            f.write('RMX_CAND_SRC=%s\nRMX_CAND_CHANGED=%d\n' % (ws, bool(applied)))


def cmd_refresh_commit(a):
    """Commit production.config if build.sh RMX_REFRESH_CONFIG changed it."""
    ws = Path(a.src)
    if out('status', '--porcelain', '--', 'rmx3997/config/production.config', cwd=ws):
        git('add', 'rmx3997/config/production.config', cwd=ws)
        commit(ws, 'config: olddefconfig after upstream update\n\nOnly new symbols were added; '
               'no existing option changed.')
        print('production.config refreshed and committed')
    else:
        print('production.config unchanged')


# ----------------------------------------------------------------- release
DISPLAY = {'aosp-lts': 'AOSP `android13-5.15-lts`', 'aosp-security': '`android13-5.15` security branch',
           'bakasu': 'BakaSU', 'susfs': 'SUSFS', 'nomount': 'NoMount',
           'baseband-guard': 'Baseband Guard'}


def api(method, url, token, data=None):
    """JSON call with the retry policy of ci_common.open_url (120 s per
    attempt); an HTTP error answer is returned as (status, None)."""
    body = json.dumps(data).encode() if data is not None else None
    req = urllib.request.Request(url, method=method, data=body,
                                 headers={'Authorization': 'token ' + token,
                                          'Content-Type': 'application/json'})
    status, raw = open_url(req, timeout=120)
    if status >= 400:
        return status, None
    return status, json.loads(raw) if raw else None


def auth(token):
    """The job token as http.extraHeader in the environment of one git call:
    never in argv (/proc/PID/cmdline) or in a FAIL line."""
    basic = base64.b64encode(('x-access-token:' + token).encode()).decode()
    return {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': 'http.extraHeader',
            'GIT_CONFIG_VALUE_0': 'Authorization: basic ' + basic}


def remote_refs(url, token, *patterns):
    """ls-remote with bounded retry; {refname: sha}, peeled tags as <name>^{}."""
    for attempt in range(1, TRIES + 1):
        r = git('ls-remote', url, *patterns, check=False, env=dict(auth(token), **LS_REMOTE_ENV),
                timeout=GIT_LS_REMOTE_TIMEOUT)
        if not r.returncode:
            return {l.split('\t', 1)[1]: l.split('\t', 1)[0] for l in r.stdout.splitlines() if l}
        print('ls-remote attempt %d failed: %s' % (attempt, r.stderr.strip()[-300:]), flush=True)
        if attempt < TRIES:
            time.sleep(5 * attempt)
    die('ls-remote %s failed %d times' % (url, TRIES))


# Numbers of withdrawn rmx3997-vN releases whose tags were deleted: never used again.
RETIRED_TAG_NUMBERS = frozenset({28, 29})


def tag_number_after(n):
    """The release number that follows n, skipping retired numbers."""
    n += 1
    while n in RETIRED_TAG_NUMBERS:
        n += 1
    return n


def next_tag(url, token):
    """(next rmx3997-vN tag, commit of the previous one or None)."""
    nums = set()
    refs = remote_refs(url, token, 'refs/tags/rmx3997-v*')
    for name in refs:
        if name.endswith('^{}'):
            continue
        m = re.fullmatch(r'refs/tags/rmx3997-v([1-9][0-9]*)', name)
        if not m:
            die('unexpected tag on the server: ' + name)
        nums.add(int(m.group(1)))
    if not nums or nums != set(range(1, max(nums) + 1)) - RETIRED_TAG_NUMBERS:
        die('rmx3997-v tags on the server are not v1..vN without gaps (retired numbers %s left out): %s'
            % (sorted(RETIRED_TAG_NUMBERS), sorted(nums)))
    prev = 'refs/tags/rmx3997-v%d' % max(nums)
    return 'rmx3997-v%d' % tag_number_after(max(nums)), refs.get(prev + '^{}') or refs.get(prev)


def shipped(path):
    """True for files that reach the release ZIP: the kernel tree and the
    production config. CI scripts, workflows, docs and development tools do
    not; the installer is stock AnyKernel3 at its upstreams.json pin."""
    if path.startswith('rmx3997/config/'):
        return True
    return not path.startswith(('rmx3997/', '.forgejo/')) and path not in ('README.md', '.gitignore')


def other_changes(ws, prev, base, limit=40):
    """Subjects of the commits on main from the previous release tag to the
    candidate base that change shipped files: changes landed by hand, never the
    job's own commits (they all come after base). [] when that history is not
    in the workspace."""
    if not prev or git('cat-file', '-e', prev + '^{commit}', cwd=ws, check=False).returncode \
            or git('merge-base', '--is-ancestor', prev, base, cwd=ws, check=False).returncode:
        print('previous release %s is not in the candidate history; no "Other changes" list'
              % (prev or 'commit')[:12], flush=True)
        return []
    # --no-renames: a shipped file moved out of the kernel tree is named at
    # its old path too, so that commit is listed
    r = git('log', '--first-parent', '--diff-merges=first-parent', '--no-renames', '--name-only',
            '--format=%x00%s', '%s..%s' % (prev, base), cwd=ws, check=False)
    if r.returncode:
        print('git log %s..%s failed; no "Other changes" list' % (prev[:12], base[:12]), flush=True)
        return []
    s = []
    for entry in r.stdout.split('\0')[1:]:
        subject, _, names = entry.partition('\n')
        if any(shipped(f) for f in names.split()):
            s.append(subject)
    return s[:limit] + (['... %d more' % (len(s) - limit)] if len(s) > limit else [])


def pin_at(ws, rev, name):
    """Pin of component name in rev's upstreams.json; None when unreadable."""
    r = git('show', '%s:%s' % (rev, MANIFEST), cwd=ws, check=False)
    try:
        return json.loads(r.stdout)['components'][name]['pin'] if not r.returncode else None
    except (ValueError, KeyError, TypeError):
        return None


def sub_once(text, pat, rep, what):
    new, n = re.subn(pat, rep, text, flags=re.M)
    if n != 1:
        die('%s: expected exactly one line matching %r, found %d' % (what, pat, n))
    return new


def metamodule_code(tip):
    """versionCode of the NoMount metamodule release for commit tip, as the
    fork publishes it in .forgejo/update.json at that commit. The module
    release commit and the update.json commit differ, so a commit count of
    tip is not the released versionCode. Kernel commits pushed after a release
    keep the previous update.json until the next one, so the release commit
    (from the changelog URL) must have tip's vendored NoMount files; otherwise
    no metamodule release exists for this kernel source yet and this stops."""
    d = str(CACHE / 'nomount.git')
    r = git('-C', d, 'show', tip + ':.forgejo/update.json', check=False)
    if r.returncode:
        die('nomount %s: .forgejo/update.json not found' % tip[:12])
    try:
        info = json.loads(r.stdout)
        code = info['versionCode']
    except (ValueError, KeyError, TypeError):
        die('nomount %s: .forgejo/update.json has no versionCode' % tip[:12])
    if type(code) is not int or code <= 0:
        die('nomount %s: .forgejo/update.json versionCode %r is not a positive integer' % (tip[:12], code))
    m = re.search(r'/commit/([0-9a-f]{40})/', str(info.get('changelog')))
    if not m or git('-C', d, 'cat-file', '-e', m.group(1) + '^{commit}', check=False).returncode:
        die('nomount %s: .forgejo/update.json names no release commit of the fork' % tip[:12])
    paths = list(load()['components']['nomount']['paths'])
    diff = git('-C', d, 'diff', '--quiet', m.group(1), tip, '--', *paths, check=False).returncode
    if diff not in (0, 1):
        die('nomount %s: git diff against release commit %s failed' % (tip[:12], m.group(1)[:12]))
    if diff:
        die('nomount %s: metamodule release %d was built from %s, whose %s differs from this commit; '
            'no metamodule release for this kernel source yet' % (tip[:12], code, m.group(1)[:12],
                                                                 ', '.join(paths)))
    return code


NOMOUNT_ROWS = (
    ('README.md', r'^(\| Metamodule support \| NoMount protocol )\d+( \(metamodule versionCode )\d+(\) \|)$'),
    ('rmx3997/ci/release-notes.md',
     r'^(\| Module mounting \| NoMount, protocol )\d+( \(metamodule versionCode )\d+(\) \|)$'),
)


def save_candidate(stage, cand):
    (stage / 'candidate.json').write_text(json.dumps(cand, indent=2) + '\n')


def cmd_plan_release(a):
    """Next tag, README and release notes commit, annotated tag (all local)."""
    stage = Path(a.stage)
    cand = json.loads((stage / 'candidate.json').read_text())
    if not cand['changed'] or cand.get('release'):
        die('candidate has nothing to release or is already planned')
    ws = stage / 'src'
    if out('status', '--porcelain', cwd=ws):
        die('candidate tree is not clean')
    tag, prev = next_tag(a.repo_url, os.environ.get('TOKEN', ''))
    mk = (ws / 'Makefile').read_text()
    version = '.'.join(makefile_field(mk, k) for k in ('VERSION', 'PATCHLEVEL', 'SUBLEVEL'))
    d = git('diff', '--quiet', cand['base'], 'HEAD', '--', 'rmx3997/config/production.config',
            cwd=ws, check=False).returncode
    if d not in (0, 1):
        die('git diff of production.config failed')
    config_changed = d == 1
    m = load(ws)
    readme = (ws / 'README.md').read_text()
    phrases, bullets = [], []
    nomount = None
    for r in cand['components']:
        if r['status'] != 'applied':
            continue
        name, old, new = r['name'], r['pin'], r['tip']
        c = m['components'][name]
        phrase = '%s `%s`' % (DISPLAY.get(name, name), new[:8])
        extra = ''
        if name == 'aosp-lts':
            phrase = 'Merge of %s %s' % (DISPLAY[name], r['version'])
            extra = ', now Linux %s' % r['version']
            readme = sub_once(readme, r'^(# .* kernel - Linux )\d+\.\d+\.\d+$',
                              lambda x: x.group(1) + r['version'], 'README title')
            readme = sub_once(readme, r'^(\| Kernel \| Linux )\d+\.\d+\.\d+(, )',
                              lambda x: x.group(1) + r['version'] + x.group(2), 'README status')
        elif name == 'aosp-security':
            phrase = '%s update' % DISPLAY[name]
        elif name == 'nomount':
            pv = re.search(r'^#define NOMOUNT_BASE_VERSION "(\d+)"$',
                           (ws / 'fs/nomount/nomount.h').read_text(), re.M)
            if not pv:
                die('NOMOUNT_BASE_VERSION not found in fs/nomount/nomount.h')
            nomount = (pv.group(1), metamodule_code(new))
            extra = ', now NoMount protocol %s (metamodule versionCode %d)' % nomount
            readme = sub_once(readme, r'^(- NoMount on the upstream track .*, protocol )\d+$',
                              lambda x: x.group(1) + nomount[0], 'README NoMount protocol')
        elif name == 'susfs':
            sv = re.search(r'^#define SUSFS_VERSION "(v[^"]+)"$',
                           (ws / 'include/linux/susfs.h').read_text(), re.M)
            if not sv:
                die('SUSFS_VERSION not found in include/linux/susfs.h')
            phrase += ' (%s)' % sv.group(1)
            extra = ', now SUSFS %s' % sv.group(1)
            readme = sub_once(readme, r'^(- BakaSU .*, SUSFS )`[0-9a-f]{8}` \(v[^)`\n]+\)$',
                              lambda x: x.group(1) + '`%s` (%s)' % (new[:8], sv.group(1)),
                              'README SUSFS pin')
        phrases.append(phrase)
        detail = ('; ' + r['detail']) if r.get('detail') else ''
        bullets.append('- `%s` (`%s`): `%s`..`%s`, %d upstream commit%s%s%s.' % (
            name, c['ref'], old[:8], new[:8], r['count'], '' if r['count'] == 1 else 's',
            extra, detail))
    # An LTS merge landed by hand on main (layout-preserving port) is not an
    # applied component here, so name the Linux version change explicitly.
    if prev and not any(r['name'] == 'aosp-lts' and r['status'] == 'applied'
                        for r in cand['components']):
        pm = git('show', prev + ':Makefile', cwd=ws, check=False)
        if pm.returncode == 0:
            old_version = '.'.join(makefile_field(pm.stdout, k)
                                   for k in ('VERSION', 'PATCHLEVEL', 'SUBLEVEL'))
            if old_version != version:
                phrases.insert(0, 'Linux %s (from %s)' % (version, old_version))
                bullets.insert(0, '- Linux %s to %s, merged on main before this job '
                                  '(see Other changes).' % (old_version, version))
    # The installer is stock AnyKernel3 at its pin: a pin bump landed by hand
    # changes the ZIP, though it touches no shipped path (see other_changes).
    ak3 = m['components'].get('anykernel3')
    old_ak3 = pin_at(ws, prev, 'anykernel3') if prev and ak3 else None
    if old_ak3 and old_ak3 != ak3['pin']:
        phrases.append('AnyKernel3 `%s`' % ak3['pin'][:8])
        bullets.append('- `anykernel3` (`%s`): `%s`..`%s`, the stock installer in the ZIP, '
                       'updated on main before this job.' % (ak3['ref'], old_ak3[:8], ak3['pin'][:8]))
    if not bullets:
        die('no applied component to describe')
    if config_changed:
        phrases.append('config refresh')
        bullets.append('- `production.config` refreshed with `olddefconfig` for the new upstream '
                       'code: only new symbols were added, no existing option changed.')
    others = other_changes(ws, prev, cand['base'])
    if others:
        bullets.append('- Other changes on main since the previous release:\n' +
                       '\n'.join('  - ' + x for x in others))
    summary = 'Upstream update: ' + ', '.join(phrases)
    rows = list(re.finditer(r'^\| `rmx3997-v(\d+)` \|.*\n', readme, re.M))
    if not rows or 'rmx3997-v%d' % tag_number_after(int(rows[-1].group(1))) != tag:
        die('README History does not end with the release before %s' % tag)
    end = rows[-1].end()
    readme = readme[:end] + '| `%s` | %s | %s |\n' % (tag, version, summary) + readme[end:]
    notes_path = ws / 'rmx3997/ci/release-notes.md'
    text = '\n'.join(bullets).replace('{', '{{').replace('}', '}}')
    notes, n = re.subn(r'(^## Changes in this release\n\n).*?(?=^## )',
                       lambda x: x.group(1) + text + '\n\n', notes_path.read_text(),
                       flags=re.M | re.S)
    if n != 1:
        die('release-notes.md: "## Changes in this release" section not found exactly once')
    if nomount:
        # The status rows name the metamodule build to install with the kernel.
        rep = lambda x: x.group(1) + nomount[0] + x.group(2) + str(nomount[1]) + x.group(3)
        readme = sub_once(readme, NOMOUNT_ROWS[0][1], rep, 'README metamodule row')
        notes = sub_once(notes, NOMOUNT_ROWS[1][1], rep, 'release-notes metamodule row')
    notes.format(kernel='k', version='v', commit='c', zip_sha256='s')
    (ws / 'README.md').write_text(readme)
    notes_path.write_text(notes)
    git('add', 'README.md', 'rmx3997/ci/release-notes.md', cwd=ws)
    commit(ws, 'README and release notes: %s upstream update\n\n%s' % (tag, summary))
    git(*IDENT, 'tag', '-a', '-m', '%s\n\n%s\n\nReleased by the weekly upstream job.' % (tag, summary),
        tag, 'HEAD', cwd=ws)
    head = out('rev-parse', 'HEAD', cwd=ws)
    cand['release'] = {'tag': tag, 'commit': head, 'summary': summary}
    save_candidate(stage, cand)
    env = os.environ.get('FORGEJO_ENV') or os.environ.get('GITHUB_ENV')
    if env:
        with open(env, 'a') as f:
            f.write('RMX_TAG=%s\n' % tag)
    print('%s on %s: %s' % (tag, head[:12], summary))


def cmd_promote(a):
    """Fast-forward main and push the tag atomically; bounded retry, ls-remote verified."""
    stage = Path(a.stage)
    cand = json.loads((stage / 'candidate.json').read_text())
    rel = cand.get('release') or die('no planned release')
    tag, base = rel['tag'], cand['base']
    ws = stage / 'src'
    head = out('rev-parse', 'HEAD', cwd=ws)
    if head != rel['commit'] or out('rev-parse', tag + '^{commit}', cwd=ws) != head:
        die('candidate HEAD or tag differs from the planned release commit')
    if not (stage / 'b/acceptance.json').exists() or not (stage / 'b/dist.env').exists():
        die('build, acceptance or packaging did not complete')
    if git('merge-base', '--is-ancestor', base, head, cwd=ws, check=False).returncode:
        die('candidate is not a fast-forward of main')
    tag_obj = out('rev-parse', 'refs/tags/' + tag, cwd=ws)
    token = os.environ.get('TOKEN', '')
    pushes = 0
    while True:
        refs = remote_refs(a.repo_url, token, 'refs/heads/main', 'refs/tags/' + tag)
        main, srv_tag = refs.get('refs/heads/main'), refs.get('refs/tags/' + tag)
        if main == head and srv_tag == tag_obj:
            break
        if main != base:
            die('main moved: server main is %s, the candidate is on %s; nothing pushed by this step'
                % ((main or 'missing')[:12], base[:12]))
        if srv_tag is not None:
            die('%s already exists on the server' % tag)
        if pushes == TRIES:
            die('main and %s not on the server after %d push attempts' % (tag, TRIES))
        if pushes:
            time.sleep(5 * pushes)
        pushes += 1
        r = git('push', '-q', '--atomic', '--force-with-lease=refs/heads/main:' + base,
                '--force-with-lease=refs/tags/%s:' % tag, a.repo_url, 'HEAD:refs/heads/main',
                'refs/tags/%s:refs/tags/%s' % (tag, tag), cwd=ws, check=False, env=auth(token),
                timeout=GIT_TRANSFER_TIMEOUT)
        if r.returncode:
            print('push attempt %d failed: %s' % (pushes, r.stderr.strip()[-300:]), flush=True)
    (stage / 'promote.ok').write_text(head + '\n')
    print('main fast-forwarded %s..%s, %s pushed (verified by ls-remote)' % (base[:12], head[:12], tag))


def outcome(stage):
    b = stage / 'b'
    if not (stage / 'candidate.json').exists():
        return 'FAIL: candidate could not be prepared (see run log)'
    cand = json.loads((stage / 'candidate.json').read_text())
    if cand.get('blocked'):
        return 'FAIL: not at live upstream, nothing was built: ' + '; '.join(cand['blocked'])
    if not cand['changed']:
        return 'no automatic update applied; nothing was built'
    if not (stage / 'config-refresh.ok').exists():
        # build.sh runs its source checks, toolchain and host capacity checks
        # before olddefconfig in this step.
        return ('FAIL: config refresh (source checks, toolchain, host capacity, or olddefconfig '
                'changed an existing option; see run log)')
    if not cand.get('release'):
        return 'FAIL: release planning (next tag, README and release notes; see run log)'
    tag = cand['release']['tag']
    ex = b / 'build-execution.json'
    if not ex.exists():
        return 'FAIL: build did not start (host inputs, AnyKernel3 fetch, host capacity or config gate; see run log)'
    if json.loads(ex.read_text()).get('exit_code') != 0:
        return 'FAIL: build'
    if not (b / 'acceptance.json').exists():
        return ('FAIL: acceptance gates (Image contract, config lines, host paths, dynamic manager, fork manager '
                'signature, required symbols, '
                'OEM CRC or struct layout; see run log)')
    if not (b / 'dist.env').exists():
        return 'FAIL: packaging'
    if not (stage / 'promote.ok').exists():
        return 'FAIL: fast-forward of main and push of %s (see run log)' % tag
    if not (stage / 'release.ok').exists():
        return 'FAIL: Forgejo release of %s (main and the tag are pushed; see run log)' % tag
    if not (stage / 'github.ok').exists():
        return 'FAIL: GitHub release copy of %s (the Forgejo release is published)' % tag
    return 'PASS: built, all acceptance gates passed, released %s' % tag


# The job token posts as this user. The tracking issue is one it opened:
# anyone with an account can open an issue with the same title in a public
# repository, and the report must not go there.
ACTIONS_USER = 'forgejo-actions'


def open_issues_titled(apiurl, repo, token, title):
    """Open issues with this title that the job itself opened, over every page
    (the server caps a page at 50)."""
    found, page = [], 1
    while True:
        st, issues = api('GET', '%s/repos/%s/issues?state=open&type=issues&limit=50&page=%d'
                         % (apiurl, repo, page), token)
        if st != 200:
            die('listing issues returned HTTP %d' % st)
        if not issues:
            return found
        found += [i for i in issues if i['title'] == title
                  and (i.get('user') or {}).get('login') == ACTIONS_USER]
        page += 1


def inert(text, cell=False):
    """text as one Markdown code span: upstream commit subjects and conflict
    details are third-party text, and in the public issue they must not render
    as mentions, links, images or HTML. The fence is longer than any backtick
    run inside; in a table cell | is escaped so the row keeps its columns."""
    text = ' '.join(str(text).split())
    fence = '`' * (max((len(r) for r in re.findall(r'`+', text)), default=0) + 1)
    pad = ' ' if text.startswith('`') or text.endswith('`') else ''
    span = '%s%s%s%s%s' % (fence, pad, text, pad, fence)
    return span.replace('|', '\\|') if cell else span


def compare_url(c, pin, tip):
    """Web link to the upstream diff pin..tip, for the review of a moved
    component the run did not apply. Built from the tracked manifest url and
    full commit ids only: a kernel.org LLVM tip is a version number."""
    if not c or not all(re.fullmatch(r'[0-9a-f]{40}', x or '') for x in (pin, tip)):
        return None
    u = urllib.parse.urlsplit(c.get('url') or '')
    if u.scheme != 'https' or not u.hostname:
        return None
    base = 'https://%s%s' % (u.hostname, re.sub(r'\.git$', '', u.path.rstrip('/')))
    if u.hostname.endswith('.googlesource.com'):
        return '%s/+log/%s..%s' % (base, pin, tip)
    if u.hostname == 'gitlab.com':
        return '%s/-/compare/%s...%s' % (base, pin, tip)
    return '%s/compare/%s...%s' % (base, pin, tip)


def cmd_report(a):
    stage = Path(a.stage)
    token = os.environ['TOKEN']
    res = outcome(stage)
    lines = ['Upstream check %s, run %s' % (datetime.date.today().isoformat(), a.run_url), '']
    cand = json.loads((stage / 'candidate.json').read_text()) if (stage / 'candidate.json').exists() else None
    rows = cand['components'] if cand else json.loads((stage / 'check.json').read_text())
    lines += ['| Component | Pinned | Upstream | Result |', '| --- | --- | --- | --- |']
    components = load()['components']
    for r in rows:
        st = r.get('status', 'new' if r.get('new') else 'current')
        detail = (' - ' + inert(r['detail'], cell=True)) if r.get('detail') else ''
        link = compare_url(components.get(r['name']), r['pin'], r['tip']) \
            if st not in ('current', 'applied') and r['pin'] != r['tip'] else None
        detail += (' - ' + link) if link else ''
        # tip of a kernel-org-llvm component is read from a downloaded list: third-party text too
        lines.append('| %s | %s | %s | %s%s |' % (r['name'], inert(r['pin'][:12], cell=True),
                                                  inert(r['tip'][:12], cell=True), st, detail))
    lines += ['', '**Result:** ' + inert(res)]
    rel = cand.get('release') if cand else None
    if res.startswith('PASS'):
        lines.append('Released `%s`: %s/releases/tag/%s (main fast-forwarded `%s`..`%s`).' % (
            rel['tag'], re.sub(r'\.git$', '', a.repo_url), rel['tag'], cand['base'][:12],
            rel['commit'][:12]))
    elif not (stage / 'promote.ok').exists():
        lines.append('Nothing was pushed; main and the tags are unchanged.')
    if cand:
        for c in rows:
            if c.get('commits'):
                lines += ['', '<details><summary>%s commits</summary>' % c['name'], ''] + [
                    '- ' + inert(x[2:] if x.startswith('- ') else x) for x in c['commits']] + ['', '</details>']
    body = '\n'.join(lines)
    print(body)
    apiurl, repo = a.api.rstrip('/'), a.repo
    mine = open_issues_titled(apiurl, repo, token, ISSUE_TITLE)
    if mine:
        st, _ = api('POST', '%s/repos/%s/issues/%d/comments' % (apiurl, repo, mine[0]['number']), token, {'body': body})
    else:
        st, _ = api('POST', '%s/repos/%s/issues' % (apiurl, repo), token, {'title': ISSUE_TITLE, 'body': body})
    if st != 201:
        die('posting the report returned HTTP %d' % st)
    print('report posted')
    if res.startswith('FAIL'):
        raise SystemExit(1)


# ------------------------------------------------------------------ verify
def cmd_verify(a):
    m = load()
    bad = 0
    for name, c in m['components'].items():
        # every component with vendored paths, report ones included (the
        # third-party subtrees are reviewed by hand but still vendored)
        if not c.get('paths'):
            continue
        d = cache(name, c['url'], [c['ref']])
        bad_before = bad
        for up, local in c['paths'].items():
            entries = [l.split(None, 3) for l in out('-C', str(d), 'ls-tree', '-r', c['pin'], '--', up or '.').splitlines()]
            files = [e[3] for e in entries if e[0] != '120000' and
                     (not c.get('files') or any(e[3].startswith(f) for f in c['files']))]
            for p in files:
                lp = local + p[len(up):]
                want = out('-C', str(d), 'rev-parse', '%s:%s' % (c['pin'], p))
                have = out('hash-object', str(REPO / lp)) if (REPO / lp).exists() else 'missing'
                if have != want and lp not in c.get('local_modified', []):
                    bad += 1
                    print('%s: %s differs from %s@%s' % (name, lp, p, c['pin'][:12]))
        if bad == bad_before:
            print('%s: pin %s verified' % (name, c['pin'][:12]))
        else:
            print('%s: pin %s NOT verified, %d file(s) differ' % (name, c['pin'][:12], bad - bad_before))
    if bad:
        die('%d vendored files differ from their pins' % bad)


# ----------------------------------------------------------------- preview
def cmd_preview(a):
    """What porting each moved subtree or report component would touch, before
    any stage exists. Writes nothing but the fetch caches; fresh and candidate
    are unchanged. The AOSP merge and backports are not previewed: their
    conflicts show only in a trial merge (candidate)."""
    m = load()
    for name, c in m['components'].items():
        if c['mode'] not in ('subtree', 'report'):
            continue
        d = cache(name, c['url'], [c['ref']])
        tip = tip_of(d, c['ref'])
        for p in c.get('carried', []):
            if git('-C', str(d), 'cat-file', '-e', '%s:%s' % (c['pin'], p), check=False).returncode:
                print('%-15s carried file not at pin %s: %s' % (name, c['pin'][:12], p), flush=True)
        if tip == c['pin']:
            print('%-15s current %s' % (name, tip[:12]), flush=True)
            continue
        rng = '%s..%s' % (c['pin'], tip)
        count = int(out('-C', str(d), 'rev-list', '--count', '--no-merges', rng))
        print('%-15s %d commit(s) %s..%s (%s)' % (name, count, c['pin'][:12], tip[:12], c['mode']), flush=True)
        # --no-renames: a moved file is named at its old path too, so a renamed
        # carried or local_modified file is reported, not taken as unchanged
        touched = out('-C', str(d), 'diff', '--no-renames', '--name-only', c['pin'], tip).splitlines()
        paths = c.get('paths', {})
        vendored, local_mod, outside = [], [], 0
        for p in touched:
            up = next((u for u in paths if p.startswith(u)), None)
            if up is None or (c.get('files') and not any(p.startswith(f) for f in c['files'])):
                outside += 1
                continue
            lp = paths[up] + p[len(up):]
            (local_mod if lp in c.get('local_modified', []) else vendored).append(lp)
        manual = [p for p in touched if any(p.startswith(x) for x in c.get('manual_paths', []))]
        if paths:
            print('  vendored files changed: %d (%d local_modified); outside the vendored paths: %d' % (
                len(vendored) + len(local_mod), len(local_mod), outside))
            for lp in local_mod:
                print('  local_modified, port by hand: ' + lp)
            for p in manual:
                print('  manual_paths, port by hand: ' + p)
        else:
            print('  upstream files changed: %d' % len(touched))
        if c.get('carried'):
            changed = [p for p in c['carried'] if p in touched]
            print('  carried files ' + ('changed: ' + ', '.join(changed) if changed else
                                        'unchanged %s..%s' % (c['pin'][:12], tip[:12])))
        if name == 'bakasu':
            tags = out('-C', str(d), 'tag', '--points-at', tip).split()
            last = git('-C', str(d), 'describe', '--tags', '--abbrev=0', tip, check=False).stdout.strip()
            print('  tag at tip: ' + (', '.join(tags) if tags else 'none (KSU_TAG_NAME would be %s)' %
                                     (last or 'none: no tag reaches the tip')))
        if name == 'nomount':
            try:
                print('  metamodule: versionCode %d released for this tip' % metamodule_code(tip))
            except SystemExit:
                print('  metamodule: no release for this tip yet (see FAIL above)')
        if c.get('note') and c['mode'] == 'report':
            print('  note: ' + c['note'])


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='cmd', required=True)
    c = sub.add_parser('check')
    c.add_argument('--stage', required=True)
    c = sub.add_parser('fresh')
    c.add_argument('--manifest', help='check this copy of upstreams.json instead of the tree\'s')
    c = sub.add_parser('candidate')
    for f in ('--stage', '--repo-url', '--expect-main'):
        c.add_argument(f, required=True)
    c = sub.add_parser('refresh-commit')
    c.add_argument('--src', required=True)
    for name in ('plan-release', 'promote'):
        c = sub.add_parser(name)
        for f in ('--stage', '--repo-url'):
            c.add_argument(f, required=True)
    c = sub.add_parser('report')
    for f in ('--stage', '--api', '--repo', '--repo-url', '--run-url'):
        c.add_argument(f, required=True)
    sub.add_parser('verify')
    sub.add_parser('preview')
    a = p.parse_args()
    {'check': cmd_check, 'fresh': cmd_fresh, 'candidate': cmd_candidate, 'refresh-commit': cmd_refresh_commit,
     'plan-release': cmd_plan_release, 'promote': cmd_promote, 'report': cmd_report,
     'verify': cmd_verify, 'preview': cmd_preview}[a.cmd](a)


if __name__ == '__main__':
    sys.stdout, sys.stderr = common.Scrub(sys.stdout), common.Scrub(sys.stderr)
    main()

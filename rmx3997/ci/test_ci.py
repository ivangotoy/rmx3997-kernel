#!/usr/bin/env python3
"""Offline unit tests for rmx3997/ci/rmx_ci.py and upstream.py.

Run: python3 -I rmx3997/ci/test_ci.py (temporary files go to $TMPDIR)
No network, no host inputs: every HTTP call is stubbed.
"""
import http.client
import importlib.util
import io
import hashlib
import json
import os
import re
import shutil
from pathlib import Path
import struct
import subprocess
import tempfile
import unittest
import urllib.error
import urllib.parse
import urllib.request
from unittest import mock
import zipfile

CI = Path(__file__).resolve().parent


def load(name, file):
    spec = importlib.util.spec_from_file_location(name, CI / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


rmx_ci = load('rmx_ci', 'rmx_ci.py')
upstream = load('upstream', 'upstream.py')


def made_up_signing_key(d):
    """A made-up ed25519 key and its allowed-signers file in d (never the
    real release key)."""
    key = Path(d, 'made-up-signing-key')
    subprocess.run(['ssh-keygen', '-q', '-t', 'ed25519', '-N', '', '-C', 'made-up', '-f', str(key)],
                   check=True, capture_output=True)
    pub = Path(str(key) + '.pub').read_text().split()
    signers = Path(d, 'made-up-release-signers')
    signers.write_text('rmx3997-release namespaces="rmx3997-release" %s %s\n' % (pub[0], pub[1]))
    return key, signers


class SharedHelpers(unittest.TestCase):
    """rmx_ci.py and upstream.py take die, GIT_ENV, kill_marked, the HTTP
    retry and the log scrubber from one ci_common module object."""

    def test_both_modules_use_the_same_helper_objects(self):
        self.assertIs(rmx_ci.common, upstream.common)
        for name in ('die', 'GIT_ENV', 'kill_marked', 'close_response', 'open_url'):
            self.assertIs(getattr(rmx_ci, name), getattr(upstream, name), name)
            self.assertIs(getattr(rmx_ci, name), getattr(rmx_ci.common, name), name)

    def test_api_calls_the_shared_retry(self):
        calls = []
        record = lambda req, timeout=300: calls.append((req.get_method(), timeout)) or (404, b'made-up')
        with mock.patch.object(upstream, 'open_url', record):
            self.assertEqual(upstream.api('GET', 'https://forge.example.invalid/api/v1/x', 'made-up-token'),
                             (404, None))
        self.assertEqual(calls, [('GET', 120)])


class ReportIssueLookup(unittest.TestCase):
    """The tracking issue must be found even when it is not on the first page."""

    def run_report(self, pages):
        calls = []

        def api(method, url, token, data=None):
            calls.append((method, url))
            if method == 'GET':
                page = int(url.rsplit('page=', 1)[1]) if 'page=' in url else 1
                return 200, pages[page - 1] if page <= len(pages) else []
            return 201, {}

        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            (stage / 'check.json').write_text(json.dumps(
                [{'name': 'x', 'pin': 'a' * 40, 'tip': 'a' * 40, 'new': False}]))
            args = mock.Mock(stage=str(stage), api='https://forge.example/api/v1',
                             repo='owner/repo', repo_url='https://forge.example/owner/repo.git',
                             run_url='https://forge.example/run/1')
            with mock.patch.object(upstream, 'api', api), \
                    mock.patch.dict('os.environ', {'TOKEN': 't'}), \
                    mock.patch('builtins.print'):
                try:
                    upstream.cmd_report(args)
                except SystemExit:
                    pass
        return [c for c in calls if c[0] == 'POST']

    def test_issue_on_second_page_gets_a_comment(self):
        first = [{'number': n, 'title': 'other %d' % n} for n in range(1, 51)]
        second = [{'number': 77, 'title': upstream.ISSUE_TITLE, 'user': {'login': 'forgejo-actions'}}]
        posts = self.run_report([first, second])
        self.assertEqual(posts, [('POST', 'https://forge.example/api/v1/repos/owner/repo/issues/77/comments')])

    def test_no_issue_creates_one(self):
        posts = self.run_report([[{'number': 1, 'title': 'other'}]])
        self.assertEqual(posts, [('POST', 'https://forge.example/api/v1/repos/owner/repo/issues')])

    def test_a_newer_issue_from_another_account_is_not_used(self):
        # the issue list is newest first; anyone can open an issue with the title
        posts = self.run_report([[{'number': 90, 'title': upstream.ISSUE_TITLE, 'user': {'login': 'someone-else'}},
                                  {'number': 1, 'title': upstream.ISSUE_TITLE, 'user': {'login': 'forgejo-actions'}}]])
        self.assertEqual(posts, [('POST', 'https://forge.example/api/v1/repos/owner/repo/issues/1/comments')])

    def test_only_an_issue_from_another_account_means_a_new_one(self):
        posts = self.run_report([[{'number': 90, 'title': upstream.ISSUE_TITLE, 'user': {'login': 'someone-else'}}]])
        self.assertEqual(posts, [('POST', 'https://forge.example/api/v1/repos/owner/repo/issues')])


class ReportTextIsInert(unittest.TestCase):
    """Upstream commit subjects and conflict details are third-party text: in
    the public tracking issue they must not render as mentions, links, images
    or HTML, and must not break the report table."""

    HOSTILE = '@victim [x](https://example.invalid) ![p](https://example.invalid/p.png) </details> `a``b`'

    def posted_body(self):
        posts = []

        def api(method, url, token, data=None):
            if method == 'GET':
                return 200, []
            posts.append(data['body'])
            return 201, {}

        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            (stage / 'candidate.json').write_text(json.dumps({
                'base': 'b' * 40, 'changed': False,
                'blocked': ['susfs: conflicts: fs/x.c | ' + self.HOSTILE],
                'components': [{'name': 'susfs', 'mode': 'subtree', 'pin': 'a' * 40, 'tip': 'c' * 40,
                                'status': 'conflict', 'detail': 'conflicts: fs/x.c | ' + self.HOSTILE,
                                'commits': ['- 1234567 ' + self.HOSTILE]},
                               {'name': 'llvm', 'mode': 'kernel-org-llvm', 'pin': '18.1.8',
                                'tip': '`|@victim`|x', 'status': 'report', 'detail': 'manual'}]}))
            args = mock.Mock(stage=str(stage), api='https://forge.example/api/v1',
                             repo='owner/repo', repo_url='https://forge.example/owner/repo.git',
                             run_url='https://forge.example/run/1')
            with mock.patch.object(upstream, 'api', api), \
                    mock.patch.dict('os.environ', {'TOKEN': 't'}), \
                    mock.patch('builtins.print'), self.assertRaises(SystemExit):
                upstream.cmd_report(args)
        self.assertEqual(len(posts), 1)
        return posts[0]

    @staticmethod
    def outside_code(text):
        """text with every Markdown code span removed (CommonMark: a run of n
        backticks closes only at the next run of exactly n)."""
        out, i = [], 0
        while i < len(text):
            if text[i] != '`':
                out.append(text[i])
                i += 1
                continue
            n = len(text[i:]) - len(text[i:].lstrip('`'))
            m = re.compile(r'(?<!`)%s(?!`)' % ('`' * n)).search(text, i + n)
            if not m:
                out.append(text[i:i + n])
                i += n
                continue
            i = m.end()
        return ''.join(out)

    def test_upstream_text_is_not_markup(self):
        body = self.posted_body()
        plain = self.outside_code(body)
        self.assertNotIn('@victim', plain)
        self.assertNotIn('](', plain)
        self.assertEqual(plain.count('</details>'), 1)  # only the report's own block end
        self.assertIn('@victim', body)  # the text itself is still reported

    def test_table_rows_keep_four_cells(self):
        body = self.posted_body()
        for name in ('susfs', 'llvm'):
            row = [l for l in body.splitlines() if l.startswith('| %s |' % name)]
            self.assertEqual(len(row), 1)
            cells = re.split(r'(?<!\\)\|', self.outside_code(row[0].replace('\\|', '')))[1:-1]
            self.assertEqual(len(cells), 4, row[0])

    def test_moved_rows_not_applied_link_their_upstream_diff(self):
        pin, tip = '1' * 40, '2' * 40
        manifest = {'components': {
            'gh': {'mode': 'report', 'url': 'https://github.com/made-up/donor', 'ref': 'main'},
            'gl': {'mode': 'report', 'url': 'https://gitlab.com/made-up/donor.git', 'ref': 'main'},
            'aosp': {'mode': 'lts-merge', 'url': 'https://android.googlesource.com/kernel/common', 'ref': 'x'},
            'forge': {'mode': 'subtree', 'url': 'https://forge.example/owner/fork', 'ref': 'main'},
            'done': {'mode': 'subtree', 'url': 'https://forge.example/owner/done', 'ref': 'main'},
            'tool': {'mode': 'kernel-org-llvm', 'url': 'https://cdn.example.invalid/llvm/sha256sums.asc',
                     'series': '18'}}}
        rows = [dict(name='gh', status='report', detail='by hand'), dict(name='gl', status='report'),
                dict(name='aosp', status='conflict', detail='conflicts: Makefile'),
                dict(name='forge', status='skipped', detail='branch moved during the run'),
                dict(name='done', status='applied', commits=['- 1234567 made-up'])]
        rows = [dict(r, mode=manifest['components'][r['name']]['mode'], pin=pin, tip=tip) for r in rows]
        rows.append({'name': 'tool', 'mode': 'kernel-org-llvm', 'pin': '18.1.8', 'tip': '`|@victim`|x',
                     'status': 'report'})
        posts = []

        def api(method, url, token, data=None):
            if method == 'GET':
                return 200, []
            posts.append(data['body'])
            return 201, {}

        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            (stage / 'candidate.json').write_text(json.dumps({
                'base': 'b' * 40, 'changed': False, 'blocked': ['made-up'], 'components': rows}))
            args = mock.Mock(stage=str(stage), api='https://forge.example/api/v1', repo='owner/repo',
                             repo_url='https://forge.example/owner/repo.git', run_url='https://forge.example/run/1')
            with mock.patch.object(upstream, 'api', api), mock.patch.object(upstream, 'load', return_value=manifest), \
                    mock.patch.dict('os.environ', {'TOKEN': 't'}), \
                    mock.patch('builtins.print'), self.assertRaises(SystemExit):
                upstream.cmd_report(args)
        body = posts[0]
        row = {l.split(' | ')[0][2:]: l for l in body.splitlines() if l.startswith('| ') and ' | ' in l}
        self.assertIn('https://github.com/made-up/donor/compare/%s...%s' % (pin, tip), row['gh'])
        self.assertIn('https://gitlab.com/made-up/donor/-/compare/%s...%s' % (pin, tip), row['gl'])
        self.assertIn('https://android.googlesource.com/kernel/common/+log/%s..%s' % (pin, tip), row['aosp'])
        self.assertIn('https://forge.example/owner/fork/compare/%s...%s' % (pin, tip), row['forge'])
        self.assertNotIn('https://', row['done'])
        self.assertNotIn('https://', row['tool'])
        self.assertNotIn('](', self.outside_code(body))
        for name in row:
            if name in manifest['components']:
                cells = re.split(r'(?<!\\)\|', self.outside_code(row[name].replace('\\|', '')))[1:-1]
                self.assertEqual(len(cells), 4, row[name])

    def test_no_link_without_https_url_and_full_commit_ids(self):
        pin, tip = '1' * 40, '2' * 40
        manifest = {'components': {
            'plain': {'mode': 'report', 'url': 'http://forge.example/owner/plain', 'ref': 'main'},
            'short': {'mode': 'subtree', 'url': 'https://forge.example/owner/short', 'ref': 'main'},
            'ok': {'mode': 'report', 'url': 'https://forge.example/owner/ok', 'ref': 'main'}}}
        rows = [dict(name='plain', mode='report', pin=pin, tip=tip, status='report'),
                dict(name='short', mode='subtree', pin=pin, tip='v1.2-made-up', status='skipped'),
                dict(name='ok', mode='report', pin=pin, tip=tip, status='report')]
        posts = []

        def api(method, url, token, data=None):
            if method == 'GET':
                return 200, []
            posts.append(data['body'])
            return 201, {}

        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            (stage / 'candidate.json').write_text(json.dumps({
                'base': 'b' * 40, 'changed': False, 'blocked': ['made-up'], 'components': rows}))
            args = mock.Mock(stage=str(stage), api='https://forge.example/api/v1', repo='owner/repo',
                             repo_url='https://forge.example/owner/repo.git', run_url='https://forge.example/run/1')
            with mock.patch.object(upstream, 'api', api), mock.patch.object(upstream, 'load', return_value=manifest), \
                    mock.patch.dict('os.environ', {'TOKEN': 't'}), \
                    mock.patch('builtins.print'), self.assertRaises(SystemExit):
                upstream.cmd_report(args)
        row = {l.split(' | ')[0][2:]: l for l in posts[0].splitlines() if l.startswith('| ') and ' | ' in l}
        self.assertNotIn('://', row['plain'])
        self.assertNotIn('://', row['short'])
        self.assertIn('https://forge.example/owner/ok/compare/%s...%s' % (pin, tip), row['ok'])


class AvbInfoFields(unittest.TestCase):
    """Missing avbtool fields fail with a FAIL line, not an AttributeError."""

    def test_missing_field_dies_cleanly(self):
        with mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
            rmx_ci.avb_field(r'Salt:\s+([0-9a-f]+)', 'Algorithm: NONE\n', 'salt')
        self.assertEqual(e.exception.code, 1)
        self.assertIn('salt', p.call_args[0][0])

    def test_present_field(self):
        self.assertEqual(rmx_ci.avb_field(r'Salt:\s+([0-9a-f]+)', '    Salt: abc1\n', 'salt'), 'abc1')


class BuildSandbox(unittest.TestCase):
    """build.sh runs both make calls through sandbox.sh, and sandbox.sh hands
    bubblewrap a cleared environment, no home or /run, and the named paths
    only (a stub bwrap records its argv)."""

    def test_every_make_call_in_build_sh_is_sandboxed(self):
        lines = [l for l in (CI / 'build.sh').read_text().splitlines()
                 if re.search(r'\bmake "\$\{MAKEVARS\[@\]\}"', l)]
        self.assertEqual(len(lines), 2, lines)
        for l in lines:
            self.assertIn('"${SANDBOX[@]}" make "${MAKEVARS[@]}"', l)
        text = (CI / 'build.sh').read_text()
        decl = text[text.index('SANDBOX=('):text.index('--)', text.index('SANDBOX=(')) + 3]
        self.assertNotIn('$HOME', decl)
        self.assertNotIn('--rw "$STAGE"', decl)

    def test_wrapper_argv(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d).resolve()
            stub = d / 'bin'
            stub.mkdir()
            (stub / 'bwrap').write_text('#!/bin/sh\nfor a in "$@"; do printf \'%s\\n\' "$a"; done > "$ARGV_OUT"\n')
            (stub / 'bwrap').chmod(0o755)
            (d / 'src').mkdir()
            (d / 'src/out').mkdir()
            env = {'PATH': '%s:/usr/bin:/bin' % stub, 'ARGV_OUT': str(d / 'argv'), 'HOME': str(d),
                   'RELEASE_TOKEN': 'made-up-token', 'KCFLAGS': ' -Dmade_up', 'TMPDIR': str(d)}
            r = subprocess.run(['bash', str(CI / 'sandbox.sh'), '--rw', str(d / 'src/out'), '--ro', str(d / 'src'),
                                '--', 'make', '-C', 'x'], cwd=d / 'src', env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            argv = (d / 'argv').read_text().splitlines()
            bad = subprocess.run(['bash', str(CI / 'sandbox.sh'), '--ro', str(d / 'missing'), '--', 'true'],
                                 env=env, capture_output=True, text=True)
            # a read-only git work tree gets its object alternates read-only
            (d / 'repo/.git/objects/info').mkdir(parents=True)
            (d / 'alt-objects').mkdir()
            (d / 'repo/.git/objects/info/alternates').write_text(str(d / 'alt-objects') + '\n')
            r = subprocess.run(['bash', str(CI / 'sandbox.sh'), '--ro', str(d / 'repo'), '--', 'true'],
                               cwd=d / 'repo', env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            alt = (d / 'argv').read_text().splitlines()
            alt_binds = [(alt[i], alt[i + 1]) for i, a in enumerate(alt) if a in ('--bind', '--ro-bind')]
        for flag in ('--unshare-all', '--clearenv', '--die-with-parent', '--new-session'):
            self.assertIn(flag, argv)
        self.assertEqual(argv[-4:], ['--', 'make', '-C', 'x'])
        joined = '\n'.join(argv)
        self.assertNotIn('made-up-token', joined)
        self.assertIn('--setenv\nKCFLAGS\n -Dmade_up', joined)
        self.assertIn('--setenv\nHOME\n/nonexistent-home', joined)
        binds = [(argv[i], argv[i + 1]) for i, a in enumerate(argv) if a in ('--bind', '--ro-bind')]
        # the named paths, shorter first, and outside them only /usr and /etc
        self.assertEqual(binds, [('--ro-bind', '/usr'), ('--ro-bind', '/etc'),
                                 ('--ro-bind', str(d / 'src')), ('--bind', str(d / 'src/out'))])
        self.assertEqual(alt_binds, [('--ro-bind', '/usr'), ('--ro-bind', '/etc'),
                                     ('--ro-bind', str(d / 'repo')), ('--ro-bind', str(d / 'alt-objects'))])
        self.assertEqual(bad.returncode, 71)


class BuildSummary(unittest.TestCase):
    """build.sh keeps the build exit code and log tail when no execution record exists."""

    def test_missing_execution_record(self):
        text = (CI / 'build.sh').read_text()
        start = text.index('# --- build summary')
        end = text.index('# --- end build summary')
        snippet = text[start:end]
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'build.log').write_text('compiler said no\n')
            script = 'set -Eeuo pipefail\nSTAGE=%s\nSRC=/nonexistent\nrc=7\n%s' % (d, snippet)
            r = subprocess.run(['bash', '-c', script], capture_output=True, text=True)
        self.assertEqual(r.returncode, 7, r.stdout + r.stderr)
        self.assertIn('no execution record', r.stdout)
        self.assertIn('compiler said no', r.stdout)


class ReleaseConfigMglru(unittest.TestCase):
    """MGLRU is on by default in the release config, as in the GKI kernels,
    and no host-input rule forbids it."""

    def test_lru_gen_enabled(self):
        lines = (CI.parent / 'config/production.config').read_text().splitlines()
        self.assertIn('CONFIG_LRU_GEN=y', lines)
        self.assertIn('CONFIG_LRU_GEN_ENABLED=y', lines)
        pins = json.loads((CI / 'host-inputs.json').read_text())
        self.assertNotIn('CONFIG_LRU_GEN_ENABLED=y', pins['forbidden_config'])


class ReleaseConfigUsb(unittest.TestCase):
    """USB serial, the USB drive gadget and ISO images are built in. CDROM
    stays off: it puts a member into struct gendisk, and the big-image flag
    of the CD-ROM gadget is computed, so struct fsg_lun is the stock one."""

    def test_usb_and_iso_options(self):
        lines = (CI.parent / 'config/production.config').read_text().splitlines()
        for name in ('USB_ACM', 'USB_SERIAL', 'USB_SERIAL_FTDI_SIO', 'USB_SERIAL_CP210X', 'USB_SERIAL_CH341',
                     'USB_CONFIGFS_MASS_STORAGE', 'ISO9660_FS', 'JOLIET', 'UDF_FS'):
            self.assertIn('CONFIG_%s=y' % name, lines)
        self.assertNotIn('CONFIG_CDROM=y', lines)

    def test_big_image_is_a_dvd_without_a_new_struct_member(self):
        src = CI.parents[1] / 'drivers/usb/gadget/function'
        head = (src / 'storage_common.h').read_text()
        body = head[head.index('struct fsg_lun {'):]
        self.assertNotIn('dvd', body[:body.index('\n};')])
        self.assertIn('curlun->num_sectors >= CD_MAX_MSF_SECTORS', head)
        self.assertNotIn('file too big', (src / 'storage_common.c').read_text())


class Bbr3SourceChecks(unittest.TestCase):
    """build.sh stops before any build when the BBRv3 loss hook is not the
    flag-dispatched one of the GKI builds."""
    GOOD_TCP_H = '#define TCP_CONG_HAS_LOSS_HOOK\t0x8\n'
    GOOD_INPUT = 'if (ca_ops && (ca_ops->flags & TCP_CONG_HAS_LOSS_HOOK)) {\n'

    def run_checks(self, tcp_h, tcp_input):
        text = (CI / 'build.sh').read_text()
        snippet = text[text.index('# --- bbr3 source checks'):text.index('# --- end bbr3 source checks')]
        with tempfile.TemporaryDirectory() as d:
            Path(d, 'include/net').mkdir(parents=True)
            Path(d, 'net/ipv4').mkdir(parents=True)
            Path(d, 'include/net/tcp.h').write_text(tcp_h)
            Path(d, 'net/ipv4/tcp_input.c').write_text(tcp_input)
            return subprocess.run(['bash', '-c', 'set -Eeuo pipefail\n' + snippet], cwd=d,
                                  capture_output=True, text=True)

    def test_flag_dispatch_passes(self):
        self.assertEqual(self.run_checks(self.GOOD_TCP_H, self.GOOD_INPUT).returncode, 0)

    def test_missing_flag_fails(self):
        r = self.run_checks('#define TCP_CONG_NEEDS_ECN\t0x2\n', self.GOOD_INPUT)
        self.assertEqual(r.returncode, 1)
        self.assertIn('loss-hook flag is absent', r.stdout)

    def test_name_compare_fails(self):
        r = self.run_checks(self.GOOD_TCP_H, '\tif(ca_ops && strncmp(ca_ops->name, "bbr3", 4) == 0)\n')
        self.assertEqual(r.returncode, 1)
        self.assertIn('name-compare loss hook remains', r.stdout)


class MakefileVersion(unittest.TestCase):
    def test_fields(self):
        mk = 'VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 199\nEXTRAVERSION =\n'
        self.assertEqual([upstream.makefile_field(mk, k) for k in ('VERSION', 'PATCHLEVEL', 'SUBLEVEL')],
                         ['5', '15', '199'])

    def test_missing_field_dies_cleanly(self):
        with mock.patch('builtins.print'), self.assertRaises(SystemExit) as e:
            upstream.makefile_field('VERSION = 5\n', 'SUBLEVEL')
        self.assertEqual(e.exception.code, 1)


class AtomicWrite(unittest.TestCase):
    """Tracked-file rewrites (record-pins, layout --approve, refresh-config)."""

    def test_replaces_and_keeps_mode(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, 'f.json')
            p.write_text('old\n')
            p.chmod(0o644)
            rmx_ci.write_atomic(p, 'new\n')
            self.assertEqual(p.read_text(), 'new\n')
            self.assertEqual(p.stat().st_mode & 0o777, 0o644)
            self.assertEqual(sorted(x.name for x in Path(d).iterdir()), ['f.json'])

    def test_failed_write_keeps_old_file_and_no_temp(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d, 'f.json')
            p.write_text('old\n')
            with mock.patch.object(rmx_ci.os, 'replace', side_effect=OSError('disk full')), \
                    self.assertRaises(OSError):
                rmx_ci.write_atomic(p, 'new\n')
            self.assertEqual(p.read_text(), 'old\n')
            self.assertEqual(sorted(x.name for x in Path(d).iterdir()), ['f.json'])

    def test_refresh_config_uses_it(self):
        src = (CI / 'rmx_ci.py').read_text()
        body = src[src.index('def cmd_refresh_config'):src.index('# --------------------------------------------------------------- boot image')]
        self.assertIn('write_atomic(path,', body)
        self.assertNotIn('.write_text(', body)


class GitTokenNotInArgv(unittest.TestCase):
    """The job token reaches git through its environment, never its argv."""

    def test_remote_refs_keeps_token_out_of_argv(self):
        calls = []

        def run(argv, **kw):
            calls.append((argv, kw['env']))
            return subprocess.CompletedProcess(argv, 0, 'a' * 40 + '\trefs/heads/main\n', '')

        with mock.patch.object(upstream.subprocess, 'run', run):
            upstream.remote_refs('https://forge.example/o/r.git', 'made-up-token', 'refs/heads/main')
        argv, env = calls[0]
        secret = upstream.base64.b64encode(b'x-access-token:made-up-token').decode()
        self.assertFalse([x for x in argv if 'made-up-token' in x or secret in x], argv)
        self.assertEqual(env.get('GIT_CONFIG_VALUE_0'), 'Authorization: basic ' + secret)
        self.assertNotIn(secret, ' '.join(upstream.GIT_ENV.values()))


class GitNetworkTimeout(unittest.TestCase):
    """A hanging network git call fails on its own deadline, not the job timeout."""

    def run_with_hanging_git(self, fn):
        with tempfile.TemporaryDirectory() as d:
            stub = Path(d, 'git')
            stub.write_text('#!/bin/sh\nexec sleep 30\n')
            stub.chmod(0o755)
            env = dict(upstream.GIT_ENV, PATH=d + ':/usr/bin:/bin')
            with mock.patch.object(upstream, 'GIT_ENV', env), \
                    mock.patch.object(upstream, 'GIT_LS_REMOTE_TIMEOUT', 1, create=True), \
                    mock.patch.object(upstream, 'TRIES', 2), \
                    mock.patch.object(upstream.time, 'sleep'), \
                    mock.patch('builtins.print') as p:
                start = upstream.time.monotonic()
                with self.assertRaises(SystemExit) as e:
                    fn()
                took = upstream.time.monotonic() - start
        self.assertEqual(e.exception.code, 1)
        self.assertLess(took, 15)
        return ' '.join(str(c[0][0]) for c in p.call_args_list)

    def test_ls_remote_times_out(self):
        text = self.run_with_hanging_git(lambda: upstream.remote_head('https://forge.example/o/r.git', 'main'))
        self.assertIn('timed out after 1 s', text)

    def test_retried_ls_remote_times_out(self):
        text = self.run_with_hanging_git(
            lambda: upstream.remote_refs('https://forge.example/o/r.git', 'made-up-token', 'refs/heads/main'))
        self.assertIn('attempt 2 failed: timed out after 1 s', text)
        self.assertNotIn('made-up-token', text)


class RemoteHeadRetry(unittest.TestCase):
    """check/fresh ls-remote: a failed lookup is repeated, a timed-out one is not."""

    def lookup(self, answers):
        seen = []

        def run(argv, **kw):
            seen.append(argv[1])
            a = answers.pop(0)
            if isinstance(a, BaseException):
                raise a
            return subprocess.CompletedProcess(argv, a[0], a[1], a[2])

        with mock.patch.object(upstream.subprocess, 'run', run), \
                mock.patch.object(upstream.time, 'sleep'), mock.patch('builtins.print') as p:
            try:
                res = upstream.remote_head('https://git.example.invalid/o/r.git', 'main')
            except SystemExit as e:
                res = ('exit', e.code)
        return res, len(seen), '\n'.join(str(c[0][0]) for c in p.call_args_list)

    def test_reset_is_repeated(self):
        res, n, text = self.lookup([(128, '', 'fatal: made-up reset'),
                                    (0, 'a' * 40 + '\trefs/heads/main\n', '')])
        self.assertEqual((res, n), ('a' * 40, 2))
        self.assertIn('attempt 1 failed: fatal: made-up reset', text)

    def test_bounded(self):
        res, n, text = self.lookup([(128, '', 'fatal: made-up outage')] * upstream.LS_REMOTE_TRIES)
        self.assertEqual((res, n), (('exit', 1), upstream.LS_REMOTE_TRIES))
        self.assertIn('FAIL: git ls-remote https://git.example.invalid/o/r.git refs/heads/main: '
                      'fatal: made-up outage', text)

    def test_attempts_share_one_deadline(self):
        # A stall that git's low-speed abort ends after 60 s is repeated only
        # within what is left of the one GIT_LS_REMOTE_TIMEOUT budget.
        clock, seen = [1000.0], []

        def run(argv, **kw):
            seen.append(kw['timeout'])
            took = min(60, kw['timeout'])
            clock[0] += took
            if took == kw['timeout']:
                raise subprocess.TimeoutExpired(argv, kw['timeout'])
            return subprocess.CompletedProcess(argv, 128, '', 'fatal: made-up: Operation too slow')

        with mock.patch.object(upstream.subprocess, 'run', run), \
                mock.patch.object(upstream.time, 'monotonic', lambda: clock[0]), \
                mock.patch.object(upstream.time, 'sleep', lambda s: clock.__setitem__(0, clock[0] + s)), \
                mock.patch('builtins.print'), self.assertRaises(SystemExit):
            upstream.remote_head('https://git.example.invalid/o/r.git', 'main')
        self.assertEqual(seen, [upstream.GIT_LS_REMOTE_TIMEOUT, upstream.GIT_LS_REMOTE_TIMEOUT - 65])
        self.assertLessEqual(clock[0] - 1000.0, upstream.GIT_LS_REMOTE_TIMEOUT)

    def test_timeout_is_not_repeated(self):
        res, n, text = self.lookup([subprocess.TimeoutExpired(['git'], 120)])
        self.assertEqual((res, n), (('exit', 1), 1))
        self.assertIn('timed out after', text)


class GitTimeoutEndsHelpers(unittest.TestCase):
    """A timed-out git call also ends the processes git started (its remote
    helper), not only git itself."""

    def test_child_of_timed_out_git_is_killed(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d, 'child.pid')
            stub = Path(d, 'git')
            stub.write_text('#!/bin/sh\nsleep 60 &\necho $! > "$CHILD_PIDFILE"\nexec sleep 30\n')
            stub.chmod(0o755)
            env = dict(upstream.GIT_ENV, PATH=d + ':/usr/bin:/bin', CHILD_PIDFILE=str(pidfile))
            with mock.patch.object(upstream, 'GIT_ENV', env):
                r = upstream.git('ls-remote', 'https://forge.example.invalid/o/r.git', check=False, timeout=1)
            self.assertEqual(r.returncode, 124)
            child = int(pidfile.read_text())
            def state():
                try:
                    return Path('/proc/%d/stat' % child).read_text().rsplit(')', 1)[1].split()[0]
                except OSError:
                    return None

            try:
                for _ in range(50):
                    if state() in (None, 'Z'):
                        break
                    upstream.time.sleep(0.1)
                else:
                    self.fail('child of the timed-out git is still running')
            finally:
                try:
                    os.kill(child, 9)
                except OSError:
                    pass


class Reply:
    """What a stubbed urlopen returns: status and body, or read() raising."""

    def __init__(self, status=200, body=b'', exc=None):
        self.status, self.body, self.exc = status, body, exc

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def read(self):
        if self.exc:
            raise self.exc
        return self.body


def http_error(url, code):
    return urllib.error.HTTPError(url, code, 'x', {}, io.BytesIO(b''))


# A made-up kernel.org LLVM checksum list (the real one is a clearsigned sha256sums.asc).
LLVM_LIST = 'https://cdn.example.invalid/pub/tools/llvm/files/sha256sums.asc'
LLVM_SUMS = ('-----BEGIN PGP SIGNED MESSAGE-----\nHash: SHA256\n\n' + ''.join(
    '%s  llvm-%s\n' % (c * 64, n) for c, n in (
        ('1', '17.0.6-x86_64.tar.xz'), ('2', '18.1.8-x86_64.tar.xz'), ('3', '18.1.9-x86_64.tar.xz'),
        ('4', '18.1.10-x86_64.tar.xz'), ('5', '18.1.11-x86_64.tar.gz'), ('6', '18.1.12-aarch64.tar.xz'),
        ('7', '19.1.0-x86_64.tar.xz'), ('8', '180.0.0-x86_64.tar.xz'))) +
    '-----BEGIN PGP SIGNATURE-----\nmade-up\n-----END PGP SIGNATURE-----\n').encode()


class OpenUrlRetry(unittest.TestCase):
    """GETs survive transient network errors; other methods fail cleanly."""

    def run_open_url(self, method, answers):
        seen = []

        def urlopen(req, timeout):
            seen.append(req.get_method())
            a = answers.pop(0)
            if isinstance(a, BaseException):
                raise a
            return a

        req = urllib.request.Request('https://forge.example/api/v1/x?token=made-up', method=method)
        with mock.patch.object(rmx_ci.urllib.request, 'urlopen', urlopen), \
                mock.patch.object(rmx_ci.time, 'sleep'), mock.patch('builtins.print') as p:
            try:
                res = rmx_ci.open_url(req)
            except SystemExit as e:
                res = ('exit', e.code)
        text = ' '.join(str(c[0][0]) for c in p.call_args_list)
        self.assertNotIn('made-up', text)
        return res, len(seen), text

    def test_get_retries_connection_errors_and_timeouts(self):
        res, n, _ = self.run_open_url('GET', [
            urllib.error.URLError(ConnectionRefusedError('refused')),
            Reply(exc=TimeoutError('read timed out')),
            Reply(exc=http.client.IncompleteRead(b'')),
            http_error('u', 503),
            Reply(200, b'ok')])
        self.assertEqual((res, n), ((200, b'ok'), 5))

    def test_get_gives_up_after_bounded_tries(self):
        res, n, text = self.run_open_url('GET', [urllib.error.URLError('down')] * rmx_ci.TRIES)
        self.assertEqual((res, n), (('exit', 1), rmx_ci.TRIES))
        self.assertIn('FAIL: GET https://forge.example/api/v1/x failed: down', text)

    def test_post_is_not_repeated_after_a_network_error(self):
        res, n, text = self.run_open_url('POST', [urllib.error.URLError('reset')])
        self.assertEqual((res, n), (('exit', 1), 1))
        self.assertIn('FAIL: POST https://forge.example/api/v1/x failed: reset', text)

    def test_post_returns_a_5xx_without_repeating(self):
        res, n, _ = self.run_open_url('POST', [http_error('u', 502)])
        self.assertEqual((res, n), ((502, b''), 1))

    def test_truncated_error_body_keeps_the_status(self):
        class Truncated(io.BytesIO):
            def read(self, *a):
                raise http.client.IncompleteRead(b'')

        err = urllib.error.HTTPError('u', 404, 'x', {}, Truncated())
        res, n, _ = self.run_open_url('GET', [err])
        self.assertEqual((res, n), ((404, b''), 1))

    def test_post_repeats_429(self):
        res, n, _ = self.run_open_url('POST', [http_error('u', 429), Reply(201, b'{}')])
        self.assertEqual((res, n), ((201, b'{}'), 2))


class GitHubCallsRetry(unittest.TestCase):
    """GitHub API calls and anonymous downloads use the same retry policy."""

    def call(self, fn, answers):
        seen = []

        def urlopen(req, timeout):
            seen.append(req.get_method())
            a = answers.pop(0)
            if isinstance(a, BaseException):
                raise a
            return a

        with mock.patch.object(rmx_ci.urllib.request, 'urlopen', urlopen), \
                mock.patch.object(rmx_ci.time, 'sleep'), mock.patch('builtins.print'):
            return fn(), len(seen)

    def test_gh_get_survives_a_reset_and_429(self):
        res = self.call(lambda: rmx_ci.gh('GET', 'https://api.github.example/r', 'made-up'),
                        [urllib.error.URLError(ConnectionResetError('reset')),
                         http_error('u', 429), Reply(200, b'[]')])
        self.assertEqual(res, ((200, b'[]'), 3))

    def test_fetch_survives_a_timeout(self):
        res = self.call(lambda: rmx_ci.fetch('https://forge.example/f.zip'),
                        [Reply(exc=TimeoutError('timed out')), Reply(200, b'zip')])
        self.assertEqual(res, ((200, b'zip'), 2))


class FetchSchemes(unittest.TestCase):
    """fetch() downloads only http(s) URLs; any other scheme in an API answer is
    a FAIL line before anything is read."""

    def test_non_http_url_fails(self):
        with tempfile.TemporaryDirectory() as d:
            local = Path(d, 'made-up.txt')
            local.write_text('local')
            for url in (local.as_uri(), 'data:text/plain,made-up'):
                with mock.patch.object(rmx_ci.urllib.request, 'urlopen',
                                       side_effect=AssertionError('opened')), \
                        mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
                    rmx_ci.fetch(url)
                self.assertEqual(e.exception.code, 1)
                self.assertEqual(p.call_args[0][0], 'FAIL: download URL from the release API is not http(s)')


class FakeForgejo:
    """Forgejo release API and download route for cmd_release, in memory."""
    API = 'https://forge.example/api/v1'
    BASE = API + '/repos/o/r'

    def __init__(self, existing=None, fail=None):
        self.existing, self.fail = existing, fail
        self.requests, self.assets, self.draft = [], {}, None

    def urlopen(self, req, timeout):
        m, url = req.get_method(), req.full_url
        self.requests.append((m, url, req.has_header('Authorization')))
        if self.fail and self.fail(m, url):
            raise http_error(url, 500)
        js = lambda x, st=200: Reply(st, json.dumps(x).encode())
        if m == 'GET' and url == self.BASE + '/releases/tags/rmx3997-v99':
            if self.existing is None:
                raise http_error(url, 404)
            return js(self.existing)
        if m == 'POST' and url == self.BASE + '/releases':
            self.draft = True
            return js({'id': 5}, 201)
        if m == 'POST' and url.startswith(self.BASE + '/releases/5/assets?name='):
            name = url.rsplit('=', 1)[1]
            self.assets[name] = req.data
            return js({'id': len(self.assets), 'name': name}, 201)
        if m == 'GET' and url.startswith(self.BASE + '/releases/5/assets/'):
            n = int(url.rsplit('/', 1)[1])
            return js({'size': len(list(self.assets.values())[n - 1])})
        if m == 'GET' and url == self.BASE + '/releases/5/assets':
            return js([{'name': n} for n in self.assets])
        if m == 'PATCH' and url == self.BASE + '/releases/5':
            self.draft = False
            return js({'draft': False})
        if m == 'GET' and url.startswith('https://forge.example/o/r/releases/download/rmx3997-v99/'):
            return Reply(200, self.assets[url.rsplit('/', 1)[1]])
        raise AssertionError('unexpected request %s %s' % (m, url))


def run_release(server, sig=True):
    """cmd_release against FakeForgejo; returns (exit code or None, printed text)."""
    with tempfile.TemporaryDirectory() as d:
        stage = Path(d)
        dist = stage / 'dist'
        dist.mkdir()
        (dist / 'RMX3997-kernel-5.15.0-v99.zip').write_bytes(b'made-up zip')
        (dist / 'RMX3997-kernel-5.15.0-v99.zip.sha256').write_text('00  x\n')
        if sig:
            (dist / 'RMX3997-kernel-5.15.0-v99.zip.sig').write_text('made-up signature\n')
        (stage / 'acceptance.json').write_text(json.dumps({'identity': {'release': '5.15.0-made-up'}}))
        a = mock.Mock(api=FakeForgejo.API, repo='o/r', tag='rmx3997-v99', commit='c' * 40,
                      dist=str(dist), run_url='https://forge.example/run/1')
        with mock.patch.object(rmx_ci.urllib.request, 'urlopen', server.urlopen), \
                mock.patch.object(rmx_ci.time, 'sleep'), \
                mock.patch.dict('os.environ', {'RELEASE_TOKEN': 'made-up-token'}), \
                mock.patch('builtins.print') as p:
            try:
                rmx_ci.cmd_release(a)
                code = None
            except SystemExit as e:
                code = e.code
    return code, '\n'.join(str(c[0][0]) for c in p.call_args_list)


class ReleaseBodyNamesZipDigest(unittest.TestCase):
    """The release body names the SHA-256 of the ZIP it is published with."""

    def test_body_has_the_zip_sha256(self):
        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            dist = stage / 'dist'
            dist.mkdir()
            (dist / 'RMX3997-kernel-5.15.0-v99.zip').write_bytes(b'made-up zip')
            (dist / 'RMX3997-kernel-5.15.0-v99.zip.sha256').write_text('00  x\n')
            (stage / 'acceptance.json').write_text(json.dumps({'identity': {'release': '5.15.0-made-up'}}))
            body = rmx_ci.release_body('rmx3997-v99', 'c' * 40, dist)
        self.assertIn('ZIP SHA-256: `%s`' % hashlib.sha256(b'made-up zip').hexdigest(), body)


class ReadmeVerifyCommand(unittest.TestCase):
    """The README's download check, run as written on a ZIP signed the way
    package signs it (with a made-up key)."""

    def test_documented_commands_accept_a_signed_zip_only(self):
        readme = (CI.parents[1] / 'README.md').read_text()
        cmds = [l for l in readme.splitlines() if l.startswith(('sha256sum -c RMX3997', 'ssh-keygen -Y verify'))]
        self.assertEqual(len(cmds), 2, cmds)
        name = 'RMX3997-kernel-VERSION-vN.zip'
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            key, signers = made_up_signing_key(d)
            signers.rename(d / 'release-signers')
            (d / name).write_bytes(b'made-up zip')
            (d / (name + '.sha256')).write_text('%s  %s\n' % (hashlib.sha256(b'made-up zip').hexdigest(), name))
            (d / (name + '.sig')).write_bytes(rmx_ci.ssh_sign(key, b'made-up zip'))
            run = lambda: [subprocess.run(['bash', '-c', c], cwd=d, capture_output=True, text=True) for c in cmds]
            good = run()
            (d / name).write_bytes(b'made-up zip, changed')
            bad = run()
        self.assertEqual([r.returncode for r in good], [0, 0], [r.stderr for r in good])
        self.assertIn('Good "rmx3997-release" signature', good[1].stdout + good[1].stderr)
        self.assertEqual([r.returncode != 0 for r in bad], [True, True])


class ReleaseSigning(unittest.TestCase):
    """ssh_sign reports a key it cannot use as None (package then fails), and
    ssh_verify accepts only the key the signers file names."""

    def test_sign_and_verify(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            self.assertIsNone(rmx_ci.ssh_sign(d / 'no-key', b'made-up zip'))
            key, signers = made_up_signing_key(d)
            (d / 'other').mkdir()
            other, _ = made_up_signing_key(d / 'other')
            (d / 'good.sig').write_bytes(rmx_ci.ssh_sign(key, b'made-up zip'))
            (d / 'other.sig').write_bytes(rmx_ci.ssh_sign(other, b'made-up zip'))
            with mock.patch.object(rmx_ci, 'SIGNERS', signers):
                self.assertTrue(rmx_ci.ssh_verify(d / 'good.sig', b'made-up zip'))
                self.assertFalse(rmx_ci.ssh_verify(d / 'other.sig', b'made-up zip'))


class ReleaseDownloadIsAnonymous(unittest.TestCase):
    """The job token goes to the API only, never to the download route."""

    def test_round_trip_without_token(self):
        server = FakeForgejo()
        code, text = run_release(server)
        self.assertIsNone(code, text)
        downloads = [r for r in server.requests if '/releases/download/' in r[1]]
        self.assertEqual(len(downloads), 3)
        self.assertFalse([r for r in downloads if r[2]], downloads)
        self.assertTrue(all(r[2] for r in server.requests if r[1].startswith(FakeForgejo.API)))


class ReleaseLeftoverMessages(unittest.TestCase):
    """A failed release run says what it left on the server; it never deletes."""

    def check(self, server, want):
        code, text = run_release(server)
        self.assertEqual(code, 1, text)
        self.assertIn(want, text)
        self.assertFalse([r for r in server.requests if r[0] == 'DELETE'])
        return text

    def test_draft_found_on_rerun(self):
        self.check(FakeForgejo(existing={'id': 4, 'draft': True, 'tag_name': 'rmx3997-v99'}),
                   'unpublished draft release for rmx3997-v99 (id 4) exists')

    def test_draft_hidden_from_the_lookup(self):
        # The other server answer: the tag lookup is 404 although a draft
        # exists, and the create request is refused with 409.
        server = FakeForgejo()
        real = server.urlopen

        def urlopen(req, timeout):
            if req.get_method() == 'POST' and req.full_url == FakeForgejo.BASE + '/releases':
                server.requests.append(('POST', req.full_url, True))
                raise urllib.error.HTTPError(req.full_url, 409, 'x', {}, io.BytesIO(b'made-up reason'))
            return real(req, timeout)

        server.urlopen = urlopen
        text = self.check(server, 'a release or an unpublished draft for rmx3997-v99 may already exist')
        self.assertIn('made-up reason', text)
        self.assertEqual([r[0] for r in server.requests], ['GET', 'POST'])

    def test_refusal_reason_is_text(self):
        # The server's answer appears as text, not as a Python bytes repr.
        for code in (409, 422):
            server = FakeForgejo()
            real = server.urlopen

            def urlopen(req, timeout, code=code):
                if req.get_method() == 'POST' and req.full_url == FakeForgejo.BASE + '/releases':
                    raise urllib.error.HTTPError(req.full_url, code, 'x', {}, io.BytesIO(
                        '{"message":"made-up reason \u00e9"}'.encode()))
                return real(req, timeout)

            server.urlopen = urlopen
            text = self.check(server, 'returned HTTP %d' % code)
            self.assertIn('{"message":"made-up reason \u00e9"}', text)
            self.assertNotIn("b'", text)

    def test_failure_after_draft_creation_names_the_draft(self):
        server = FakeForgejo(fail=lambda m, url: m == 'POST' and '/assets?name=' in url)
        self.check(server, 'release rmx3997-v99 (id 5) is left on the server as an unpublished draft')
        self.assertTrue(server.draft)

    def test_failure_after_publishing_says_published(self):
        server = FakeForgejo(fail=lambda m, url: '/releases/download/' in url)
        text = self.check(server, 'release rmx3997-v99 (id 5) is already published')
        self.assertNotIn('draft', text)

    def test_clean_run_reports_no_leftover(self):
        code, text = run_release(FakeForgejo())
        self.assertIsNone(code, text)
        self.assertNotIn('FAIL', text)

    def test_unsigned_dist_is_refused_before_any_request(self):
        server = FakeForgejo()
        code, text = run_release(server, sig=False)
        self.assertEqual(code, 1)
        self.assertIn('dist must hold exactly the ZIP, its .sha256 and its .sig', text)
        self.assertEqual(server.requests, [])


class GitHubCopyNeedsPublishedRelease(unittest.TestCase):
    """github-release reads the Forgejo release anonymously; a draft, whether
    the server shows it (200, draft) or hides it (404), stops the copy before
    any GitHub request."""

    def copy(self, answer):
        seen = []

        def fetch(url):
            seen.append(url)
            return answer

        a = mock.Mock(forgejo_api='https://forge.example.invalid/api/v1', repo='o/r',
                      github_repo='o/r', tag='rmx3997-v99', wait_tag=0, dry_run=True)
        with mock.patch.object(rmx_ci, 'fetch', fetch), \
                mock.patch.object(rmx_ci, 'gh', side_effect=AssertionError('GitHub request')), \
                mock.patch.dict('os.environ', {}, clear=True), \
                mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
            rmx_ci.cmd_github_release(a)
        self.assertEqual(e.exception.code, 1)
        self.assertEqual(seen, ['https://forge.example.invalid/api/v1/repos/o/r/releases/tags/rmx3997-v99'])
        return p.call_args[0][0]

    def test_visible_draft(self):
        text = self.copy((200, json.dumps({'draft': True, 'tag_name': 'rmx3997-v99'}).encode()))
        self.assertIn('is not a published release of that tag', text)

    def test_hidden_draft(self):
        self.assertIn('Forgejo release lookup returned HTTP 404', self.copy((404, b'')))


class GitHubCopyRecovery(unittest.TestCase):
    """github-release against in-memory Forgejo and GitHub: a GitHub release that
    lacks the checksum gets only that file; a complete copy changes nothing."""
    TAG, COMMIT, ZIP = 'rmx3997-v99', 'c' * 40, 'RMX3997-kernel-5.15.0-v99.zip'
    F = 'https://forge.example.invalid/api/v1/repos/o/r'
    G = 'https://api.github.com/repos/o/r'

    def run_copy(self, have, sig=True):
        data = {self.ZIP: b'made-up zip'}
        data[self.ZIP + '.sha256'] = ('%s  %s\n' % (hashlib.sha256(data[self.ZIP]).hexdigest(),
                                                    self.ZIP)).encode()
        if sig:
            data[self.ZIP + '.sig'] = b'made-up signature\n'
        dl = lambda host, n: 'https://%s.example.invalid/dl/%s' % (host, n)
        gh_assets = {n: {'name': n, 'size': len(data[n]), 'state': 'uploaded',
                         'browser_download_url': dl('gh', n)} for n in have}
        rel = lambda: {'id': 7, 'draft': False, 'tag_name': self.TAG, 'assets': list(gh_assets.values()),
                       'upload_url': 'https://uploads.github.com/repos/o/r/releases/7/assets{?name,label}'}
        writes = []

        def fetch(url):
            js = lambda x: (200, json.dumps(x).encode())
            if url == self.F + '/releases/tags/' + self.TAG:
                return js({'draft': False, 'tag_name': self.TAG, 'assets': [
                    {'name': n, 'size': len(d), 'browser_download_url': dl('forge', n)} for n, d in data.items()]})
            if url == self.F + '/releases/latest':
                return js({'tag_name': self.TAG})
            if url == self.F + '/tags/' + self.TAG:
                return js({'commit': {'sha': self.COMMIT}})
            for host in ('forge', 'gh'):
                for n in data:
                    if url == dl(host, n):
                        return 200, data[n]
            raise AssertionError(url)

        def gh(method, url, token, payload=None, raw=None, ctype=None):
            js = lambda x, st=200: (st, json.dumps(x).encode())
            if method == 'GET' and url == self.G + '/git/ref/tags/' + self.TAG:
                return js({'ref': 'refs/tags/' + self.TAG, 'object': {'type': 'commit', 'sha': self.COMMIT}})
            if method == 'GET' and url.startswith(self.G + '/releases?per_page=100'):
                return js([rel()])
            if method == 'GET' and url == self.G + '/releases/7':
                return js(rel())
            if method == 'POST' and url.startswith('https://uploads.github.com/repos/o/r/releases/7/assets?name='):
                n = urllib.parse.unquote(url.rsplit('=', 1)[1])
                writes.append(n)
                gh_assets[n] = {'name': n, 'size': len(raw), 'state': 'uploaded',
                                'browser_download_url': dl('gh', n)}
                return js(gh_assets[n], 201)
            raise AssertionError((method, url))

        a = mock.Mock(forgejo_api='https://forge.example.invalid/api/v1', repo='o/r', github_repo='o/r',
                      tag=self.TAG, wait_tag=0, dry_run=False)
        with mock.patch.object(rmx_ci, 'fetch', fetch), mock.patch.object(rmx_ci, 'gh', gh), \
                mock.patch.dict('os.environ', {'GH_RELEASE_TOKEN': 'made-up-token'}), \
                mock.patch('builtins.print') as p:
            rmx_ci.cmd_github_release(a)
        return writes, p.call_args[0][0]

    def test_missing_checksum_and_signature_are_uploaded(self):
        writes, text = self.run_copy([self.ZIP])
        self.assertEqual(writes, [self.ZIP + '.sha256', self.ZIP + '.sig'])
        self.assertIn('3 assets byte-equal to Forgejo, uploaded: %s.sha256, %s.sig' % (self.ZIP, self.ZIP), text)

    def test_complete_copy_changes_nothing(self):
        writes, text = self.run_copy([self.ZIP, self.ZIP + '.sha256', self.ZIP + '.sig'])
        self.assertEqual(writes, [])
        self.assertIn('uploaded: none', text)

    def test_unsigned_forgejo_release_is_refused(self):
        with self.assertRaises(SystemExit):
            self.run_copy([self.ZIP, self.ZIP + '.sha256'], sig=False)


class UpstreamApiRetry(unittest.TestCase):
    """upstream.py api() follows the same policy as rmx_ci.open_url()."""

    def call(self, method, answers):
        seen = []

        def urlopen(req, timeout):
            seen.append(req.get_method())
            a = answers.pop(0)
            if isinstance(a, BaseException):
                raise a
            return a

        with mock.patch.object(upstream.urllib.request, 'urlopen', urlopen), \
                mock.patch.object(upstream.time, 'sleep'), mock.patch('builtins.print') as p:
            try:
                res = upstream.api(method, 'https://forge.example/api/v1/x?page=1', 'made-up-token',
                                   None if method == 'GET' else {'body': 'b'})
            except SystemExit as e:
                res = ('exit', e.code)
        text = ' '.join(str(c[0][0]) for c in p.call_args_list)
        self.assertNotIn('made-up-token', text)
        return res, len(seen), text

    def test_get_survives_reset_timeout_and_503(self):
        res, n, _ = self.call('GET', [urllib.error.URLError(ConnectionResetError('reset')),
                                      Reply(exc=TimeoutError('timed out')), http_error('u', 503),
                                      Reply(200, b'[]')])
        self.assertEqual((res, n), ((200, []), 4))

    def test_post_without_answer_fails_cleanly_once(self):
        res, n, text = self.call('POST', [urllib.error.URLError('reset')])
        self.assertEqual((res, n), (('exit', 1), 1))
        self.assertIn('FAIL: POST https://forge.example/api/v1/x failed: reset', text)


class CheckLookupFailure(unittest.TestCase):
    """A failed upstream lookup in "check" is a FAIL line naming the component."""

    def test_rate_limited_llvm_lookup(self):
        manifest = {'components': {'llvm': {'mode': 'kernel-org-llvm', 'url': LLVM_LIST, 'series': '18',
                                            'pin': '18.1.8'}}}
        err = urllib.error.HTTPError('u', 403, 'rate limit exceeded', {}, io.BytesIO(b''))
        self.addCleanup(err.close)
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(upstream, 'load', return_value=manifest), \
                mock.patch.object(upstream, 'latest_llvm', side_effect=err), \
                mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
            upstream.cmd_check(mock.Mock(stage=d))
        self.assertEqual(e.exception.code, 1)
        self.assertIn('FAIL: llvm lookup: HTTP Error 403: rate limit exceeded', p.call_args[0][0])


class CheckUpdateCounts(unittest.TestCase):
    """check sees only live heads, so its summary does not call a moved component
    auto-applicable: a manual_paths change or a conflict shows in candidate."""

    def test_summary_counts_by_mode(self):
        manifest = {'components': {
            'made-up-sub': {'mode': 'subtree', 'url': 'https://git.example.invalid/o/s.git', 'ref': 'main',
                            'pin': 'a' * 40, 'manual_paths': ['patches/']},
            'made-up-report': {'mode': 'report', 'url': 'https://git.example.invalid/o/r.git', 'ref': 'main',
                               'pin': 'a' * 40},
            'made-up-current': {'mode': 'subtree', 'url': 'https://git.example.invalid/o/c.git', 'ref': 'main',
                                'pin': 'c' * 40}}}
        heads = {'https://git.example.invalid/o/s.git': 'b' * 40, 'https://git.example.invalid/o/r.git': 'b' * 40,
                 'https://git.example.invalid/o/c.git': 'c' * 40}
        env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(upstream, 'load', return_value=manifest), \
                mock.patch.object(upstream, 'remote_head', lambda url, ref: heads[url]), \
                mock.patch.dict('os.environ', env, clear=True), \
                mock.patch('builtins.print') as p:
            upstream.cmd_check(mock.Mock(stage=d))
        text = p.call_args[0][0]
        self.assertNotIn('auto-applicable', text)
        self.assertTrue(text.startswith('updates: 2 (1 to apply in the candidate step, 1 report-only; '), text)
        self.assertIn('manual-port files show only there', text)


class VerifyComponentLine(unittest.TestCase):
    """verify prints "verified" only for a component whose vendored files all
    equal the pin; a component with a differing file says so."""

    def test_differing_component_is_not_called_verified(self):
        git = lambda *a, cwd=None: subprocess.run(['git', *a], cwd=cwd, env=upstream.GIT_ENV, check=True,
                                                   capture_output=True, text=True).stdout.strip()
        with tempfile.TemporaryDirectory() as d:
            up, tree = Path(d, 'up'), Path(d, 'tree')
            git('init', '-q', str(up))
            for name in ('src/same.c', 'src/differs.c', 'src/edited.c', 'clean/a.c'):
                Path(up, name).parent.mkdir(parents=True, exist_ok=True)
                Path(up, name).write_text('upstream %s\n' % name)
            git('add', '-A', cwd=up)
            git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'made up', cwd=up)
            pin = git('rev-parse', 'HEAD', cwd=up)
            for name, text in (('one/same.c', 'upstream src/same.c\n'), ('one/differs.c', 'local\n'),
                               ('one/edited.c', 'local\n'), ('two/a.c', 'upstream clean/a.c\n')):
                Path(tree, name).parent.mkdir(parents=True, exist_ok=True)
                Path(tree, name).write_text(text)
            manifest = {'components': {
                'made-up-one': {'mode': 'subtree', 'url': 'u1', 'ref': 'main', 'pin': pin,
                                'paths': {'src/': 'one/'}, 'local_modified': ['one/edited.c']},
                'made-up-two': {'mode': 'subtree', 'url': 'u2', 'ref': 'main', 'pin': pin,
                                'paths': {'clean/': 'two/'}}}}
            with mock.patch.object(upstream, 'load', return_value=manifest), \
                    mock.patch.object(upstream, 'cache', return_value=up), \
                    mock.patch.object(upstream, 'REPO', tree), \
                    mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
                upstream.cmd_verify(mock.Mock())
        lines = [str(c[0][0]) for c in p.call_args_list]
        self.assertEqual(e.exception.code, 1)
        self.assertIn('made-up-one: one/differs.c differs from src/differs.c@%s' % pin[:12], lines)
        self.assertIn('made-up-one: pin %s NOT verified, 1 file(s) differ' % pin[:12], lines)
        self.assertNotIn('made-up-one: pin %s verified' % pin[:12], lines)
        self.assertIn('made-up-two: pin %s verified' % pin[:12], lines)
        self.assertEqual(lines[-1], 'FAIL: 1 vendored files differ from their pins')


class CandidateSecurityCounts(unittest.TestCase):
    """candidate on local repositories: security-branch commits that the LTS
    branch already carries are named in the detail, so the published counts
    add up to the upstream range."""
    ID = ['-c', 'user.name=Made Up', '-c', 'user.email=made-up@example.invalid']

    def git(self, *a, cwd=None):
        return subprocess.run(['git', *a], cwd=cwd, env=upstream.GIT_ENV, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, repo, name, text):
        Path(repo, name).parent.mkdir(parents=True, exist_ok=True)
        Path(repo, name).write_text(text)
        self.git('add', name, cwd=repo)
        self.git(*self.ID, 'commit', '-q', '-m', 'made-up ' + name, cwd=repo)
        return self.git('rev-parse', 'HEAD', cwd=repo)

    def test_lts_carried_commits_are_counted(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            aosp, rmx = d / 'aosp', d / 'rmx'
            self.git('init', '-q', '-b', 'sec', str(aosp))
            base = self.commit(aosp, 'base.c', 'base\n')
            self.commit(aosp, 'in-lts.c', 'picked by the LTS\n')
            self.git('branch', 'lts', cwd=aosp)
            tip = self.commit(aosp, 'new.c', 'security only\n')
            self.git('checkout', '-q', 'lts', cwd=aosp)
            lts = self.commit(aosp, 'lts.c', 'lts only\n')
            manifest = {'components': {
                'aosp-lts': {'mode': 'lts-merge', 'url': 'u', 'ref': 'lts', 'pin': lts, 'snapshot': lts},
                'aosp-security': {'mode': 'security-backports', 'url': 'u', 'ref': 'sec', 'pin': base}}}
            self.git('init', '-q', '-b', 'main', str(rmx))
            main = self.commit(rmx, upstream.MANIFEST, json.dumps(manifest))
            caches = {}
            for name, src in (('aosp', aosp), ('rmx', rmx)):
                caches[name] = d / (name + '.git')
                self.git('clone', '-q', '--bare', str(src), str(caches[name]))
            stage = d / 'stage'
            stage.mkdir()
            (stage / 'check.json').write_text(json.dumps([
                {'name': 'aosp-lts', 'pin': lts, 'tip': lts, 'new': False},
                {'name': 'aosp-security', 'pin': base, 'tip': tip, 'new': True}]))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'load', return_value=manifest), \
                    mock.patch.object(upstream, 'cache', lambda name, *a: caches[name]), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'):
                upstream.cmd_candidate(mock.Mock(stage=str(stage), repo_url='made-up', expect_main=main))
            row = {r['name']: r for r in json.loads((stage / 'candidate.json').read_text())['components']}
            self.assertTrue((stage / 'src/new.c').is_file())
        sec = row['aosp-security']
        self.assertEqual((sec['status'], sec['count']), ('applied', 2))
        self.assertEqual(sec['detail'], '1 applied, 0 already present, 1 carried by the LTS branch')


class ThirdPartySubtreesNeedReview(unittest.TestCase):
    """SUSFS and Baseband Guard are third-party upstreams: with the modes of
    the tracked upstreams.json, a move there is not applied, built or released
    by the weekly job; the candidate step stops and names them. Their vendored
    files are still checked by verify."""
    ID = ['-c', 'user.name=Made Up', '-c', 'user.email=made-up@example.invalid']
    NAMES = ('susfs', 'baseband-guard')

    def git(self, *a, cwd=None):
        return subprocess.run(['git', *a], cwd=cwd, env=upstream.GIT_ENV, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, repo, files):
        for name, text in files.items():
            Path(repo, name).parent.mkdir(parents=True, exist_ok=True)
            Path(repo, name).write_text(text)
            self.git('add', name, cwd=repo)
        self.git(*self.ID, 'commit', '-q', '-m', 'made-up', cwd=repo)
        return self.git('rev-parse', 'HEAD', cwd=repo)

    def setup_world(self, d):
        """Tracked manifest entries of the two components with local upstreams:
        pin has the vendored file, tip changes it."""
        tracked = upstream.load()['components']
        manifest, rows, caches, local = {'components': {}}, [], {}, {}
        # files that verify compares exactly (not in local_modified)
        files = {'susfs': ('kernel_patches/include/linux/susfs.h', 'include/linux/susfs.h'),
                 'baseband-guard': ('baseband_guard.c', 'security/baseband-guard/baseband_guard.c')}
        for name in self.NAMES:
            up = d / name
            self.git('init', '-q', '-b', 'main', str(up))
            src, dst = files[name]
            pin = self.commit(up, {src: 'obj-y += x.o\n'})
            tip = self.commit(up, {src: 'obj-y += x.o\n$(shell touch /made-up/pwned)\n'})
            c = dict(tracked[name], url=up.as_uri(), ref='main', pin=pin)
            manifest['components'][name] = c
            rows.append({'name': name, 'pin': pin, 'tip': tip, 'new': True})
            caches[name] = d / (name + '.git')
            self.git('clone', '-q', '--bare', str(up), str(caches[name]))
            local[dst] = 'obj-y += x.o\n'
        return manifest, rows, caches, local

    def test_moved_third_party_subtree_is_blocked_not_applied(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            manifest, rows, caches, local = self.setup_world(d)
            rmx = d / 'rmx'
            self.git('init', '-q', '-b', 'main', str(rmx))
            main = self.commit(rmx, dict(local, **{upstream.MANIFEST: json.dumps(manifest)}))
            caches['rmx'] = d / 'rmx.git'
            self.git('clone', '-q', '--bare', str(rmx), str(caches['rmx']))
            stage = d / 'stage'
            stage.mkdir()
            (stage / 'check.json').write_text(json.dumps(rows))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'load', return_value=manifest), \
                    mock.patch.object(upstream, 'cache', lambda name, *a, **k: caches[name]), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'), \
                    self.assertRaises(SystemExit) as e:
                upstream.cmd_candidate(mock.Mock(stage=str(stage), repo_url='made-up', expect_main=main))
            self.assertEqual(e.exception.code, 1)
            cand = json.loads((stage / 'candidate.json').read_text())
            status = {r['name']: r['status'] for r in cand['components']}
            self.assertEqual(status, {'susfs': 'report', 'baseband-guard': 'report'})
            self.assertFalse(cand['changed'])
            self.assertEqual(len(cand['blocked']), 2)
            for dst, text in local.items():
                self.assertEqual((stage / 'src' / dst).read_text(), text, dst)

    def test_verify_still_checks_their_vendored_files(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            manifest, rows, caches, local = self.setup_world(d)
            tree = d / 'tree'
            for dst, text in local.items():
                Path(tree, dst).parent.mkdir(parents=True, exist_ok=True)
                Path(tree, dst).write_text(text + 'locally changed\n')
            with mock.patch.object(upstream, 'load', return_value=manifest), \
                    mock.patch.object(upstream, 'cache', lambda name, *a, **k: caches[name]), \
                    mock.patch.object(upstream, 'REPO', tree), \
                    mock.patch('builtins.print') as p, self.assertRaises(SystemExit):
                upstream.cmd_verify(mock.Mock())
            said = '\n'.join(str(c.args[0]) for c in p.call_args_list)
            for name in self.NAMES:
                self.assertIn('%s: pin %s NOT verified' % (name, manifest['components'][name]['pin'][:12]), said)


class SubtreeManualPathRenamed(unittest.TestCase):
    """A subtree file under manual_paths that upstream renames to a path
    outside them still needs a manual port: the candidate step names it by
    its old path instead of applying the rename."""
    ID = ['-c', 'user.name=Made Up', '-c', 'user.email=made-up@example.invalid']

    def git(self, *a, cwd=None):
        return subprocess.run(['git', *a], cwd=cwd, env=upstream.GIT_ENV, check=True,
                              capture_output=True, text=True).stdout.strip()

    def test_renamed_manual_path_file_is_not_applied(self):
        build = 'obj-y += made_up.o\nccflags-y += -DMADE_UP=1\n' * 8
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            up = d / 'up'
            self.git('init', '-q', '-b', 'main', str(up))
            (up / 'src').mkdir()
            (up / 'src/Kbuild').write_text(build)
            (up / 'src/made_up.c').write_text('int made_up;\n')
            self.git('add', '.', cwd=up)
            self.git(*self.ID, 'commit', '-q', '-m', 'made-up', cwd=up)
            pin = self.git('rev-parse', 'HEAD', cwd=up)
            self.git('mv', 'src/Kbuild', 'src/build.mk', cwd=up)
            self.git(*self.ID, 'commit', '-q', '-m', 'made-up rename', cwd=up)
            tip = self.git('rev-parse', 'HEAD', cwd=up)
            manifest = {'components': {'forkmod': {
                'mode': 'subtree', 'url': up.as_uri(), 'ref': 'main', 'pin': pin,
                'paths': {'src/': 'drivers/forkmod/'}, 'manual_paths': ['src/Kbuild']}}}
            caches = {'forkmod': d / 'up.git', 'rmx': d / 'rmx.git'}
            self.git('clone', '-q', '--bare', str(up), str(caches['forkmod']))
            rmx = d / 'rmx'
            self.git('init', '-q', '-b', 'main', str(rmx))
            (rmx / 'drivers/forkmod').mkdir(parents=True)
            (rmx / 'drivers/forkmod/Kbuild').write_text(build)
            (rmx / 'drivers/forkmod/made_up.c').write_text('int made_up;\n')
            Path(rmx, upstream.MANIFEST).parent.mkdir(parents=True)
            Path(rmx, upstream.MANIFEST).write_text(json.dumps(manifest))
            self.git('add', '.', cwd=rmx)
            self.git(*self.ID, 'commit', '-q', '-m', 'made-up', cwd=rmx)
            main = self.git('rev-parse', 'HEAD', cwd=rmx)
            self.git('clone', '-q', '--bare', str(rmx), str(caches['rmx']))
            stage = d / 'stage'
            stage.mkdir()
            (stage / 'check.json').write_text(json.dumps([{'name': 'forkmod', 'pin': pin, 'tip': tip,
                                                            'new': True}]))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'load', return_value=manifest), \
                    mock.patch.object(upstream, 'cache', lambda name, *a, **k: caches[name]), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'):
                try:
                    upstream.cmd_candidate(mock.Mock(stage=str(stage), repo_url='made-up', expect_main=main))
                except SystemExit:
                    pass
            cand = json.loads((stage / 'candidate.json').read_text())
            row = cand['components'][0]
            self.assertEqual(row['status'], 'manual', row)
            self.assertIn('src/Kbuild', row['detail'])
            self.assertFalse(cand['changed'])
            self.assertTrue((stage / 'src/drivers/forkmod/Kbuild').is_file())


class CandidateReportCarried(unittest.TestCase):
    """A moved report donor with carried files (BBRv3, DroidSpaces) still stops
    the weekly run, and the candidate and the posted report say whether the
    move touched those files: unchanged means only a reviewed pin update."""
    ID = ['-c', 'user.name=Made Up', '-c', 'user.email=made-up@example.invalid']

    def git(self, *a, cwd=None):
        return subprocess.run(['git', *a], cwd=cwd, env=upstream.GIT_ENV, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, repo, files):
        for name, text in files.items():
            Path(repo, name).parent.mkdir(parents=True, exist_ok=True)
            Path(repo, name).write_text(text)
            self.git('add', name, cwd=repo)
        self.git(*self.ID, 'commit', '-q', '-m', 'made-up', cwd=repo)
        return self.git('rev-parse', 'HEAD', cwd=repo)

    def candidate(self, d, tips, broken=(), carried=('common/kept.patch',), moves=None):
        """Donor 'same' moves outside its carried file, 'kept' moves it; a
        donor in broken has a cache that cannot be fetched; moves renames
        files (old: new) in the tip commit."""
        manifest, rows, caches = {'components': {}}, [], {}
        for name, files in tips.items():
            up = d / name
            self.git('init', '-q', '-b', 'main', str(up))
            pin = self.commit(up, {'common/kept.patch': 'carried patch line\n' * 8, 'common/other.patch': '1\n'})
            for old, new in (moves or {}).items():
                self.git('mv', old, new, cwd=up)
            tip = self.commit(up, files)
            manifest['components'][name] = {'mode': 'report', 'url': up.as_uri(), 'ref': 'main', 'pin': pin,
                                            'carried': list(carried), 'note': 'by hand'}
            rows.append({'name': name, 'pin': pin, 'tip': tip, 'new': True})
            caches[name] = d / (name + '.git')
            self.git('clone', '-q', '--bare', str(up), str(caches[name]))
        rmx = d / 'rmx'
        self.git('init', '-q', '-b', 'main', str(rmx))
        main = self.commit(rmx, {upstream.MANIFEST: json.dumps(manifest)})
        caches['rmx'] = d / 'rmx.git'
        self.git('clone', '-q', '--bare', str(rmx), str(caches['rmx']))
        stage = d / 'stage'
        stage.mkdir()
        (stage / 'check.json').write_text(json.dumps(rows))

        def cache(name, *a, **k):
            if name in broken:
                upstream.die('git fetch: made-up network failure')
            return caches[name]

        env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
        with mock.patch.object(upstream, 'load', return_value=manifest), \
                mock.patch.object(upstream, 'cache', cache), \
                mock.patch.object(upstream, 'IDENT', self.ID), \
                mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'), \
                self.assertRaises(SystemExit) as e:
            upstream.cmd_candidate(mock.Mock(stage=str(stage), repo_url='made-up', expect_main=main))
        self.assertEqual(e.exception.code, 1)
        cand = json.loads((stage / 'candidate.json').read_text())
        rows = {r['name']: r for r in rows}
        return stage, cand, rows

    def report(self, stage):
        posts = []

        def api(method, url, token, data=None):
            if method == 'GET':
                return 200, []
            posts.append(data['body'])
            return 201, {}

        args = mock.Mock(stage=str(stage), api='https://forge.example/api/v1', repo='owner/repo',
                         repo_url='https://forge.example/owner/repo.git', run_url='https://forge.example/run/1')
        with mock.patch.object(upstream, 'api', api), mock.patch.dict('os.environ', {'TOKEN': 't'}), \
                mock.patch('builtins.print'), self.assertRaises(SystemExit):
            upstream.cmd_report(args)
        self.assertEqual(len(posts), 1)
        return posts[0]

    def test_unchanged_carried_files_mean_a_pin_update(self):
        with tempfile.TemporaryDirectory() as d:
            stage, cand, rows = self.candidate(Path(d), {'same': {'common/other.patch': '2\n'}})
            body = self.report(stage)
        pin, tip = rows['same']['pin'], rows['same']['tip']
        row = cand['components'][0]
        self.assertEqual(row['status'], 'report')
        self.assertIn('carried files unchanged %s..%s' % (pin[:12], tip[:12]), row['detail'])
        self.assertEqual(cand['blocked'], ['same: needs a reviewed pin update; by hand; carried files '
                                           'unchanged %s..%s' % (pin[:12], tip[:12])])
        self.assertNotIn('manual port', body)
        self.assertIn('carried files unchanged %s..%s' % (pin[:12], tip[:12]), body)

    def test_changed_carried_file_needs_a_port(self):
        with tempfile.TemporaryDirectory() as d:
            stage, cand, _ = self.candidate(Path(d), {'kept': {'common/kept.patch': '2\n'}})
            body = self.report(stage)
        self.assertIn('carried files changed: common/kept.patch', cand['components'][0]['detail'])
        self.assertTrue(cand['blocked'][0].startswith('kept: needs a manual port and pin update; '))
        self.assertIn('carried files changed: common/kept.patch', body)

    def test_failed_carried_check_is_reported_and_changes_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            stage, cand, _ = self.candidate(Path(d), {'same': {'common/other.patch': '2\n'},
                                                      'gone': {'common/other.patch': '2\n'}},
                                            broken=('gone',))
            body = self.report(stage)
        detail = {r['name']: r['detail'] for r in cand['components']}
        self.assertEqual(detail['gone'], 'by hand; carried check failed (see run log)')
        self.assertIn('carried files unchanged', detail['same'])
        self.assertEqual(len(cand['blocked']), 2)
        self.assertTrue(cand['blocked'][1].startswith('gone: needs a manual port and pin update; '))
        self.assertFalse(cand['changed'])
        self.assertIn('carried check failed', body)

    def test_carried_file_missing_at_the_pin_fails_the_check(self):
        with tempfile.TemporaryDirectory() as d:
            _, cand, _ = self.candidate(Path(d), {'same': {'common/other.patch': '2\n'}},
                                        carried=('common/kept.patch', 'common/absent.patch'))
        detail = cand['components'][0]['detail']
        self.assertIn('carried check failed: not at pin', detail)
        self.assertIn('common/absent.patch', detail)
        self.assertNotIn('unchanged', detail)
        self.assertTrue(cand['blocked'][0].startswith('same: needs a manual port and pin update; '))

    def test_renamed_carried_file_counts_as_changed(self):
        with tempfile.TemporaryDirectory() as d:
            _, cand, _ = self.candidate(Path(d), {'same': {'common/other.patch': '2\n'}},
                                        moves={'common/kept.patch': 'common/moved.patch'})
        detail = cand['components'][0]['detail']
        self.assertIn('carried files changed: common/kept.patch', detail)
        self.assertTrue(cand['blocked'][0].startswith('same: needs a manual port and pin update; '))


class LatestLlvmLookup(unittest.TestCase):
    """The kernel.org LLVM lookup (llvm, check and fresh) reads the newest release
    of the pinned major series from the checksum list; it repeats a transient
    failure, and a rate limit or a list without that series fails at once."""

    def call(self, answers, fn=lambda: upstream.latest_llvm(LLVM_LIST, '18')):
        seen = []

        def urlopen(req, timeout):
            seen.append(req.full_url)
            a = answers.pop(0)
            if isinstance(a, BaseException):
                raise a
            return a

        with mock.patch.object(upstream.urllib.request, 'urlopen', urlopen), \
                mock.patch.object(upstream.time, 'sleep'), mock.patch('builtins.print') as p:
            try:
                res = fn()
            except BaseException as e:
                res = e
        return res, len(seen), '\n'.join(str(c[0][0]) for c in p.call_args_list)

    def test_transient_errors_are_repeated(self):
        res, n, _ = self.call([urllib.error.URLError(ConnectionResetError('reset')),
                               Reply(exc=TimeoutError('timed out')), Reply(exc=http.client.IncompleteRead(b'')),
                               http_error('u', 503), Reply(200, LLVM_SUMS)])
        self.assertEqual((res, n), ('18.1.10', 5))

    def test_newest_of_the_series_only(self):
        # numeric order (18.1.10 after 18.1.9), x86_64 .tar.xz only, other majors ignored
        for series, want in (('18', '18.1.10'), ('17', '17.0.6'), ('19', '19.1.0')):
            res, n, _ = self.call([Reply(200, LLVM_SUMS)], lambda: upstream.latest_llvm(LLVM_LIST, series))
            self.assertEqual((res, n), (want, 1))

    def test_list_without_the_series_fails(self):
        res, n, _ = self.call([Reply(200, LLVM_SUMS)], lambda: upstream.latest_llvm(LLVM_LIST, '1'))
        self.assertIsInstance(res, ValueError)
        self.assertEqual(n, 1)
        self.assertIn('names no llvm-1.x x86_64 release', str(res))

    def test_rate_limit_is_not_repeated(self):
        for code in (403, 429):
            res, n, _ = self.call([http_error('u', code)])
            self.assertIsInstance(res, urllib.error.HTTPError)
            self.assertEqual((res.code, n), (code, 1))

    def test_fresh_names_a_truncated_lookup(self):
        manifest = {'components': {'llvm': {'mode': 'kernel-org-llvm', 'url': LLVM_LIST, 'series': '18',
                                            'pin': '18.1.8'}}}
        with tempfile.TemporaryDirectory() as d:
            path = Path(d, 'upstreams.json')
            path.write_text(json.dumps(manifest))
            res, n, text = self.call([Reply(exc=http.client.IncompleteRead(b''))] * upstream.TRIES,
                                     lambda: upstream.cmd_fresh(mock.Mock(manifest=str(path))))
        self.assertIsInstance(res, SystemExit)
        self.assertEqual((res.code, n), (1, upstream.TRIES))
        self.assertIn('FAIL: llvm lookup: GET %s failed' % LLVM_LIST, text)
        self.assertIn('LOOKUP-FAILED', text)


class FreshGate(unittest.TestCase):
    """upstream.py fresh (the build's freshness gate) on a made-up manifest."""
    MANIFEST = {'components': {
        'tree': {'mode': 'subtree', 'url': 'https://git.example.invalid/o/tree.git', 'ref': 'main', 'pin': 'a' * 40},
        'clang': {'mode': 'kernel-org-llvm', 'url': LLVM_LIST, 'series': '18', 'pin': '18.1.8'}}}

    def run_fresh(self, heads, release):
        def remote_head(url, ref):
            r = heads[url]
            if isinstance(r, BaseException):
                raise r
            return r

        def latest_llvm(url, series):
            if isinstance(release, BaseException):
                raise release
            return release

        with tempfile.TemporaryDirectory() as d:
            path = Path(d, 'upstreams.json')
            path.write_text(json.dumps(self.MANIFEST))
            with mock.patch.object(upstream, 'remote_head', remote_head), \
                    mock.patch.object(upstream, 'latest_llvm', latest_llvm), \
                    mock.patch.object(upstream, 'load', side_effect=AssertionError('tree manifest read')), \
                    mock.patch('builtins.print') as p:
                try:
                    upstream.cmd_fresh(mock.Mock(manifest=str(path)))
                    code = None
                except SystemExit as e:
                    code = e.code
        return code, '\n'.join(str(c[0][0]) for c in p.call_args_list)

    def test_current(self):
        code, text = self.run_fresh({'https://git.example.invalid/o/tree.git': 'a' * 40}, '18.1.8')
        self.assertIsNone(code, text)
        self.assertIn('all 2 components are at their live upstream', text)

    def test_behind(self):
        code, text = self.run_fresh({'https://git.example.invalid/o/tree.git': 'b' * 40}, '18.1.8')
        self.assertEqual(code, 1)
        self.assertIn('tree            %s %s BEHIND' % ('a' * 40, 'b' * 40), text)
        self.assertIn('FAIL: stale tree: behind live upstream: tree; lookup failed: none', text)

    def test_lookup_failures(self):
        # remote_head reports its own FAIL line and exits; latest_llvm raises.
        code, text = self.run_fresh({'https://git.example.invalid/o/tree.git': SystemExit(1)},
                                    urllib.error.URLError('made-up outage'))
        self.assertEqual(code, 1)
        self.assertIn('clang           18.1.8 - LOOKUP-FAILED', text)
        self.assertIn('FAIL: clang lookup: <urlopen error made-up outage>', text)
        self.assertIn('FAIL: stale tree: behind live upstream: none; lookup failed: tree, clang', text)


class PackageOffline(unittest.TestCase):
    """rmx_ci.py anykernel + package with a made-up Image: the ZIP is the stock
    AnyKernel3 tree at its pin (a local git repository stands in for upstream),
    plus Image and the provenance record; no RMX installer files, no property
    check. Host inputs (boot template, avbtool, lz4) are stubbed."""

    STOCK = {
        'LICENSE': b'made-up license\n',
        'META-INF/com/google/android/update-binary': b'#!/sbin/sh\n# AnyKernel3 Backend\n',
        'META-INF/com/google/android/updater-script': b'#MAGISK\n',
        'anykernel.sh': b'properties() { \'\nkernel.string=stock\n\'; }\nblock=boot\n',
        'banner': b'made-up banner\n',
        'tools/ak3-core.sh': b'split_boot() { :; }\n',
        'tools/busybox': b'\x7fELF made-up busybox',
        'tools/magiskboot': b'\x7fELF made-up magiskboot',
    }

    URL = 'https://forge.example/o/AnyKernel3'

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd, env=dict(rmx_ci.GIT_ENV), check=True,
                              capture_output=True, text=True).stdout.strip()

    def stock_repo(self, d, files=None, extra=None):
        repo = Path(d, 'AnyKernel3')
        self.git('init', '-q', '-b', 'gki-2.0', str(repo))
        for name, data in {**(self.STOCK if files is None else files),
                           '.github/workflows/build.yml': b'on: push\n'}.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_bytes(data)
        if extra:
            extra(repo)
        self.git('add', '-A', cwd=repo)
        self.git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '-m', 'stock', cwd=repo)
        return repo, self.git('rev-parse', 'HEAD', cwd=repo)

    def test_package(self):
        ident = {'Image_sha256': 'a' * 64, 'vmlinux_sha256': 'b' * 64, 'config_sha256': 'c' * 64,
                 'release': '5.15.0-android13-8-gmadeup'}
        image_bytes = b'made-up kernel Image ' * 64
        packager = rmx_ci.load_packager()

        def boot(template, image, out_img, work):
            Path(out_img).write_bytes(b'made-up boot image')
            return {'kernel_lz4_bytes': 1}

        with tempfile.TemporaryDirectory() as d:
            repo, pin = self.stock_repo(d)
            stage = Path(d, 'stage')
            with mock.patch.object(rmx_ci, 'anykernel_pin', return_value=(repo.as_uri(), pin)), \
                    mock.patch('builtins.print'):
                rmx_ci.cmd_anykernel(mock.Mock(stage=str(stage)))
            (stage / 'out/arch/arm64/boot').mkdir(parents=True)
            (stage / 'out/arch/arm64/boot/Image').write_bytes(image_bytes)
            (stage / 'acceptance.json').write_text(json.dumps(
                {'identity': ident, 'oem_crc': {'status': 'PASS'}}))
            (stage / 'toolchain.txt').write_text('clang: made-up 18\n')
            a = mock.Mock(stage=str(stage), label='rmx3997-v99', commit='c' * 40,
                          run_url='https://forge.example/run/1', private_dir=str(Path(d, 'private')))
            key, signers = made_up_signing_key(d)
            pins = {'files': {'boot_b_layout_template': {'path': str(Path(d, 'no-template'))}},
                    'release_signing': {'key': str(key)}}
            with mock.patch.object(packager, 'inspect', return_value=ident), \
                    mock.patch.object(rmx_ci, 'SIGNERS', signers), \
                    mock.patch.object(rmx_ci, 'load_packager', return_value=packager), \
                    mock.patch.object(rmx_ci, 'load_pins', return_value=pins), \
                    mock.patch.object(rmx_ci, 'anykernel_pin', return_value=(self.URL, pin)), \
                    mock.patch.object(rmx_ci, 'build_boot_image', boot), \
                    mock.patch.object(rmx_ci, 'verify_boot_image', return_value={'avb_digest_verified': True}), \
                    mock.patch('builtins.print'):
                rmx_ci.cmd_package(a)
            base = 'RMX3997-kernel-5.15.0-v99'
            zpath = stage / 'dist' / (base + '.zip')
            self.assertEqual(sorted(x.name for x in (stage / 'dist').iterdir()),
                             [base + '.zip', base + '.zip.sha256', base + '.zip.sig'])
            with mock.patch.object(rmx_ci, 'SIGNERS', signers):
                self.assertTrue(rmx_ci.ssh_verify(stage / 'dist' / (base + '.zip.sig'), zpath.read_bytes()))
                self.assertFalse(rmx_ci.ssh_verify(stage / 'dist' / (base + '.zip.sig'), zpath.read_bytes() + b'x'))
            self.assertEqual((stage / 'dist' / (base + '.zip.sha256')).read_text(),
                             '%s  %s\n' % (hashlib.sha256(zpath.read_bytes()).hexdigest(), zpath.name))
            open_fds = [os.readlink('/proc/self/fd/' + f) for f in os.listdir('/proc/self/fd')
                        if os.path.islink('/proc/self/fd/' + f)]
            self.assertNotIn(str(zpath), open_fds)
            with zipfile.ZipFile(zpath) as z:
                self.assertIsNone(z.testzip())
                self.assertEqual(set(z.namelist()), set(self.STOCK) | {'Image', 'rmx3997-provenance.json'})
                data = {n: z.read(n) for n in z.namelist()}
                modes = {i.filename: (i.external_attr >> 16) & 0o777 for i in z.infolist()}
            for name, stock in self.STOCK.items():
                self.assertEqual(data[name], stock, name)
            self.assertEqual(data['Image'], image_bytes)
            self.assertEqual(modes['anykernel.sh'], 0o755)
            self.assertEqual(modes['tools/busybox'], 0o755)
            self.assertEqual(modes['META-INF/com/google/android/update-binary'], 0o755)
            self.assertEqual(modes['LICENSE'], 0o644)
            self.assertFalse(any(b'ro.boot.flash.locked' in v or b'avbroot' in v for v in data.values()))
            prov = json.loads(data['rmx3997-provenance.json'])
            self.assertEqual((prov['source_commit'], prov['release']), ('c' * 40, ident['release']))
            self.assertEqual(prov['AnyKernel3'], {'url': self.URL, 'commit': pin})
            self.assertEqual((stage / 'dist.env').read_text(),
                             'RMX_DIST=%s\nRMX_BASE=%s\n' % (stage / 'dist', base))
            self.assertTrue(Path(d, 'private', base, base + '.provenance.json').is_file())

    def test_signature_that_does_not_verify_is_refused(self):
        # the key signs, but release-signers names another key: no dist.env, no release
        ident = {'Image_sha256': 'a' * 64, 'vmlinux_sha256': 'b' * 64, 'config_sha256': 'c' * 64,
                 'release': '5.15.0-android13-8-gmadeup'}
        packager = rmx_ci.load_packager()

        def boot(template, image, out_img, work):
            Path(out_img).write_bytes(b'made-up boot image')
            return {'kernel_lz4_bytes': 1}

        with tempfile.TemporaryDirectory() as d:
            repo, pin = self.stock_repo(d)
            stage = Path(d, 'stage')
            with mock.patch.object(rmx_ci, 'anykernel_pin', return_value=(repo.as_uri(), pin)), \
                    mock.patch('builtins.print'):
                rmx_ci.cmd_anykernel(mock.Mock(stage=str(stage)))
            (stage / 'out/arch/arm64/boot').mkdir(parents=True)
            (stage / 'out/arch/arm64/boot/Image').write_bytes(b'made-up kernel Image')
            (stage / 'acceptance.json').write_text(json.dumps(
                {'identity': ident, 'oem_crc': {'status': 'PASS'}}))
            (stage / 'toolchain.txt').write_text('clang: made-up 18\n')
            key, _ = made_up_signing_key(d)
            Path(d, 'other').mkdir()
            _, other_signers = made_up_signing_key(Path(d, 'other'))
            pins = {'files': {'boot_b_layout_template': {'path': str(Path(d, 'no-template'))}},
                    'release_signing': {'key': str(key)}}
            a = mock.Mock(stage=str(stage), label='rmx3997-v99', commit='c' * 40,
                          run_url='https://forge.example/run/1', private_dir=str(Path(d, 'private')))
            with mock.patch.object(packager, 'inspect', return_value=ident), \
                    mock.patch.object(rmx_ci, 'SIGNERS', other_signers), \
                    mock.patch.object(rmx_ci, 'load_packager', return_value=packager), \
                    mock.patch.object(rmx_ci, 'load_pins', return_value=pins), \
                    mock.patch.object(rmx_ci, 'anykernel_pin', return_value=(self.URL, pin)), \
                    mock.patch.object(rmx_ci, 'build_boot_image', boot), \
                    mock.patch.object(rmx_ci, 'verify_boot_image', return_value={'avb_digest_verified': True}), \
                    mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
                rmx_ci.cmd_package(a)
            self.assertEqual(e.exception.code, 1)
            self.assertIn('the ZIP signature does not verify', p.call_args[0][0])
            self.assertFalse((stage / 'dist.env').exists())

    def test_modified_tree_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            repo, pin = self.stock_repo(d)
            stage = Path(d, 'stage')
            with mock.patch.object(rmx_ci, 'anykernel_pin', return_value=(repo.as_uri(), pin)), \
                    mock.patch('builtins.print'):
                rmx_ci.cmd_anykernel(mock.Mock(stage=str(stage)))
            ak3 = stage / rmx_ci.AK3_DIR
            (ak3 / 'anykernel.sh').write_bytes(b'getprop ro.boot.flash.locked\n')
            (stage / 'out/arch/arm64/boot').mkdir(parents=True)
            (stage / 'out/arch/arm64/boot/Image').write_bytes(b'x')
            with self.assertRaises(ValueError):
                rmx_ci.load_packager().package(stage / 'out/arch/arm64/boot/Image',
                                               Path(d, 'o.zip'), {}, ak3, repo.as_uri(), pin)


    def test_package_refusals(self):
        def symlink(repo):
            (repo / 'tools/link').symlink_to('busybox')
        missing = {k: v for k, v in self.STOCK.items() if k != 'tools/ak3-core.sh'}
        cases = {
            'not the pinned commit': (None, None, 'b' * 40),
            'not a regular file: tools/link': (None, symlink, None),
            'member missing: tools/ak3-core.sh': (missing, None, None),
            'already carries an Image': ({**self.STOCK, 'modules/Image.gz': b'x'}, None, None),
        }
        for want, (files, extra, other_pin) in cases.items():
            with self.subTest(want), tempfile.TemporaryDirectory() as d:
                repo, pin = self.stock_repo(d, files, extra)
                stage = Path(d, 'stage')
                with mock.patch.object(rmx_ci, 'anykernel_pin', return_value=(repo.as_uri(), pin)), \
                        mock.patch('builtins.print'):
                    rmx_ci.cmd_anykernel(mock.Mock(stage=str(stage)))
                Path(d, 'Image').write_bytes(b'x')
                with self.assertRaises(ValueError) as e:
                    rmx_ci.load_packager().package(Path(d, 'Image'), Path(d, 'o.zip'), {},
                                                   stage / rmx_ci.AK3_DIR, repo.as_uri(), other_pin or pin)
                self.assertIn(want, str(e.exception))
                self.assertFalse(Path(d, 'o.zip').exists())

    def test_anykernel_refusals(self):
        with tempfile.TemporaryDirectory() as d:
            repo, pin = self.stock_repo(d)
            stage = Path(d, 'stage')
            (stage / rmx_ci.AK3_DIR).mkdir(parents=True)
            for url, want in ((repo.as_uri(), 'FAIL: AnyKernel3 checkout exists: '),
                              (Path(d, 'absent').as_uri(), 'FAIL: git fetch: ')):
                with self.subTest(want), \
                        mock.patch.object(rmx_ci, 'anykernel_pin', return_value=(url, pin)), \
                        mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
                    rmx_ci.cmd_anykernel(mock.Mock(stage=str(stage)))
                self.assertEqual(e.exception.code, 1)
                self.assertTrue(p.call_args[0][0].startswith(want), p.call_args[0][0])
                if want.endswith('exists: '):
                    (stage / rmx_ci.AK3_DIR).rmdir()


class AnyKernelFetchTimeout(unittest.TestCase):
    """A stalled AnyKernel3 fetch fails with a FAIL line on its own deadline and
    also ends the processes git started (its remote helper)."""

    def test_fetch_times_out_and_ends_helpers(self):
        with tempfile.TemporaryDirectory() as d:
            pidfile = Path(d, 'child.pid')
            stub = Path(d, 'git')
            stub.write_text('#!/bin/sh\ncase "$3" in fetch)\n'
                            '  sleep 60 >/dev/null 2>&1 &\n  echo $! > "$CHILD_PIDFILE"\n'
                            '  exec sleep 20 ;;\nesac\nexit 0\n')
            stub.chmod(0o755)
            env = dict(rmx_ci.GIT_ENV, PATH=d + ':/usr/bin:/bin', CHILD_PIDFILE=str(pidfile))
            with mock.patch.object(rmx_ci, 'GIT_ENV', env), \
                    mock.patch.object(rmx_ci, 'AK3_FETCH_TIMEOUT', 1, create=True), \
                    mock.patch.object(rmx_ci, 'anykernel_pin',
                                      return_value=('https://forge.example.invalid/o/AnyKernel3', 'a' * 40)), \
                    mock.patch('builtins.print') as p:
                start = rmx_ci.time.monotonic()
                with self.assertRaises(SystemExit) as e:
                    rmx_ci.cmd_anykernel(mock.Mock(stage=str(Path(d, 'stage'))))
                took = rmx_ci.time.monotonic() - start
            child = int(pidfile.read_text())

            def state():
                try:
                    return Path('/proc/%d/stat' % child).read_text().rsplit(')', 1)[1].split()[0]
                except OSError:
                    return None

            try:
                for _ in range(50):
                    if state() in (None, 'Z'):
                        break
                    rmx_ci.time.sleep(0.1)
                alive = state() not in (None, 'Z')
            finally:
                try:
                    os.kill(child, 9)
                except OSError:
                    pass
        self.assertEqual(e.exception.code, 1)
        self.assertLess(took, 15)
        self.assertEqual(p.call_args[0][0], 'FAIL: git fetch: timed out after 1 s')
        self.assertFalse(alive, 'helper of the timed-out git fetch is still running')

    def test_timeout_is_a_fail_line(self):
        seen = []

        def run(argv, **kw):
            seen.append(kw['env'].get('RMX_GIT_CALL'))
            if 'fetch' in argv:
                raise subprocess.TimeoutExpired(argv, kw['timeout'])
            return subprocess.CompletedProcess(argv, 0, '', '')

        with tempfile.TemporaryDirectory() as d, \
                mock.patch.object(rmx_ci.subprocess, 'run', run), \
                mock.patch.object(rmx_ci, 'kill_marked', create=True) as killed, \
                mock.patch.object(rmx_ci, 'anykernel_pin',
                                  return_value=('https://forge.example.invalid/o/AnyKernel3', 'a' * 40)), \
                mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
            rmx_ci.cmd_anykernel(mock.Mock(stage=str(Path(d, 'stage'))))
        self.assertEqual(e.exception.code, 1)
        self.assertEqual(p.call_args[0][0], 'FAIL: git fetch: timed out after 600 s')
        self.assertEqual(len(seen), 2)
        self.assertTrue(seen[1])
        killed.assert_called_once_with(seen[1])


class AnyKernelFetchRealGit(unittest.TestCase):
    """The AnyKernel3 fetch with real git against a 127.0.0.1 server that accepts
    the connection and never answers: the step ends with a FAIL line on its
    deadline and no git process or remote helper of it stays behind."""
    TAG = 'RMX_TEST_REAL_GIT_STALL'

    def leftovers(self, tag):
        found = []
        for p in Path('/proc').iterdir():
            try:
                if p.name.isdigit() and tag.encode() in (p / 'environ').read_bytes().split(b'\0'):
                    stat = (p / 'stat').read_text().rsplit(')', 1)[1].split()[0]
                    if stat != 'Z':
                        found.append(int(p.name))
            except OSError:
                continue
        return found

    @unittest.skipUnless(Path(subprocess.run(['git', '--exec-path'], capture_output=True, text=True)
                              .stdout.strip(), 'git-remote-http').exists(), 'git has no http helper')
    def test_stalled_server(self):
        import socket
        import threading
        srv = socket.socket()
        srv.bind(('127.0.0.1', 0))
        srv.listen(8)
        held, tag = [], '%s=%s' % (self.TAG, os.urandom(6).hex())

        def accept():
            while True:
                try:
                    held.append(srv.accept()[0])
                except OSError:
                    return

        threading.Thread(target=accept, daemon=True).start()
        env = {k: v for k, v in rmx_ci.GIT_ENV.items() if 'proxy' not in k.lower()}
        env[self.TAG] = tag.split('=', 1)[1]
        real_run = subprocess.run

        def run(argv, **kw):
            kw['timeout'] = min(kw.get('timeout') or 3, 3)
            return real_run(argv, **kw)

        url = 'http://127.0.0.1:%d/o/AnyKernel3' % srv.getsockname()[1]
        try:
            with tempfile.TemporaryDirectory() as d, \
                    mock.patch.object(rmx_ci, 'GIT_ENV', env), \
                    mock.patch.object(rmx_ci.subprocess, 'run', run), \
                    mock.patch.object(rmx_ci, 'anykernel_pin', return_value=(url, 'a' * 40)), \
                    mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
                rmx_ci.cmd_anykernel(mock.Mock(stage=str(Path(d, 'stage'))))
            for _ in range(50):
                left = self.leftovers(tag)
                if not left:
                    break
                rmx_ci.time.sleep(0.1)
        finally:
            for pid in self.leftovers(tag):
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass
            srv.close()
            for c in held:
                c.close()
        self.assertEqual(e.exception.code, 1)
        self.assertTrue(p.call_args[0][0].startswith('FAIL: git fetch: timed out after '), p.call_args[0][0])
        self.assertTrue(held, 'git never connected to the made-up server')
        self.assertEqual(left, [], 'git processes of the timed-out fetch are still running')


class PromotePush(unittest.TestCase):
    """promote: one atomic push with both leases, token only in the environment,
    verified by ls-remote; a push that times out after landing still passes."""
    BASE, HEAD, TAGOBJ, TAG = 'b' * 40, 'h' * 40, 't' * 40, 'rmx3997-v99'

    def run_promote(self, push_times_out):
        calls, server = [], {'refs/heads/main': self.BASE}

        def run(argv, **kw):
            calls.append((argv, kw))
            a = argv[1:]
            if a[0] == 'rev-parse':
                return subprocess.CompletedProcess(argv, 0, self.TAGOBJ if a[1].startswith('refs/tags/')
                                                   else self.HEAD, '')
            if a[0] == 'merge-base':
                return subprocess.CompletedProcess(argv, 0, '', '')
            if a[0] == 'ls-remote':
                return subprocess.CompletedProcess(argv, 0, ''.join(
                    '%s\t%s\n' % (v, k) for k, v in server.items()), '')
            if a[0] == 'push':
                server.update({'refs/heads/main': self.HEAD, 'refs/tags/' + self.TAG: self.TAGOBJ})
                if push_times_out:
                    raise subprocess.TimeoutExpired(argv, kw['timeout'])
                return subprocess.CompletedProcess(argv, 0, '', '')
            raise AssertionError(argv)

        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            (stage / 'b').mkdir()
            (stage / 'src').mkdir()
            (stage / 'b/acceptance.json').write_text('{}')
            (stage / 'b/dist.env').write_text('')
            (stage / 'candidate.json').write_text(json.dumps(
                {'base': self.BASE, 'release': {'tag': self.TAG, 'commit': self.HEAD}}))
            with mock.patch.object(upstream.subprocess, 'run', run), \
                    mock.patch.object(upstream.time, 'sleep'), \
                    mock.patch.dict('os.environ', {'TOKEN': 'made-up-token'}), \
                    mock.patch('builtins.print'):
                upstream.cmd_promote(mock.Mock(stage=d, repo_url='https://forge.example/o/r.git'))
            ok = (stage / 'promote.ok').read_text()
        return calls, ok

    def check(self, push_times_out):
        calls, ok = self.run_promote(push_times_out)
        self.assertEqual(ok, self.HEAD + '\n')
        pushes = [(argv, kw) for argv, kw in calls if argv[1] == 'push']
        self.assertEqual(len(pushes), 1)
        argv, kw = pushes[0]
        self.assertIn('--force-with-lease=refs/heads/main:' + self.BASE, argv)
        self.assertIn('--force-with-lease=refs/tags/%s:' % self.TAG, argv)
        self.assertIn('--atomic', argv)
        self.assertFalse([x for x in argv if 'made-up-token' in x or 'basic' in x], argv)
        self.assertTrue(kw['env']['GIT_CONFIG_VALUE_0'].startswith('Authorization: basic '))
        self.assertEqual(kw['timeout'], upstream.GIT_TRANSFER_TIMEOUT)
        self.assertNotIn('GIT_HTTP_LOW_SPEED_LIMIT', kw['env'])
        self.assertNotIn('GIT_HTTP_LOW_SPEED_TIME', kw['env'])

    def test_push(self):
        self.check(False)

    def test_push_timeout_after_the_refs_landed(self):
        self.check(True)


class LsRemoteStallAbort(unittest.TestCase):
    """ls-remote carries git's low-speed abort; fetch and push do not."""
    LOW = {'GIT_HTTP_LOW_SPEED_LIMIT': '1000', 'GIT_HTTP_LOW_SPEED_TIME': '60'}

    def capture(self, fn):
        calls = []

        def run(argv, **kw):
            calls.append((argv, kw['env']))
            return subprocess.CompletedProcess(argv, 0, 'a' * 40 + '\trefs/heads/main\n', '')

        with mock.patch.object(upstream.subprocess, 'run', run), mock.patch('builtins.print'):
            fn()
        return calls

    def assert_low_speed(self, env, present):
        for k, v in self.LOW.items():
            self.assertEqual(env.get(k), v if present else None, k)

    def test_remote_head(self):
        (argv, env), = self.capture(lambda: upstream.remote_head('https://forge.example/o/r.git', 'main'))
        self.assertEqual(argv[1], 'ls-remote')
        self.assert_low_speed(env, True)

    def test_remote_refs_keeps_auth(self):
        (argv, env), = self.capture(lambda: upstream.remote_refs('https://forge.example/o/r.git', 't', 'refs/heads/main'))
        self.assert_low_speed(env, True)
        self.assertTrue(env['GIT_CONFIG_VALUE_0'].startswith('Authorization: basic '))

    def test_cache_fetch_has_no_low_speed_abort(self):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(upstream, 'CACHE', Path(d)):
            Path(d, 'made-up.git').mkdir()
            calls = self.capture(lambda: upstream.cache('made-up', 'https://forge.example/o/r.git', ['main']))
        fetches = [env for argv, env in calls if 'fetch' in argv]
        self.assertEqual(len(fetches), 1)
        self.assert_low_speed(fetches[0], False)


class CacheFetchDeadline(unittest.TestCase):
    """The upstream cache fetch runs under the transfer deadline and fails with
    a FAIL line when it expires."""

    def test_fetch_times_out(self):
        seen = []

        def run(argv, **kw):
            seen.append(kw.get('timeout'))
            raise subprocess.TimeoutExpired(argv, kw['timeout'])

        with tempfile.TemporaryDirectory() as d, mock.patch.object(upstream, 'CACHE', Path(d)), \
                mock.patch.object(upstream.subprocess, 'run', run), \
                mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
            Path(d, 'made-up.git').mkdir()
            upstream.cache('made-up', 'https://git.example.invalid/o/r.git', ['main'])
        self.assertEqual(e.exception.code, 1)
        self.assertEqual(seen, [upstream.GIT_TRANSFER_TIMEOUT])
        self.assertIn('fetch: timed out after %d s' % upstream.GIT_TRANSFER_TIMEOUT, p.call_args[0][0])


class BakasuCacheFollowsUrl(unittest.TestCase):
    """A cache reused after the bakasu url changes (upstream to a fork) keeps no
    tags of the old remote, so bakasu_identity() describes the tip exactly as
    a fresh cache of the new url does."""

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *args], cwd=cwd, env=upstream.GIT_ENV, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, repo, msg):
        self.git('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty',
                 '-m', msg, cwd=repo)
        return self.git('rev-parse', 'HEAD', cwd=repo)

    def test_old_remote_tags_are_dropped(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            old, fork = d / 'old', d / 'fork'
            self.git('init', '-q', '-b', 'main', str(old))
            self.commit(old, 'one')
            self.git('tag', 'v1', cwd=old)
            self.commit(old, 'two')
            self.git('tag', 'v1-upstream-only', cwd=old)
            self.git('clone', '-q', '-b', 'main', str(old), str(fork))
            for t in self.git('tag', '-l', cwd=fork).split():
                self.git('tag', '-d', t, cwd=fork)
            self.git('tag', 'v1', 'HEAD~1', cwd=fork)
            tip = self.commit(fork, 'three')
            with mock.patch.object(upstream, 'CACHE', d / 'reused'):
                upstream.cache('bakasu', old.as_uri(), ['main'])
                reused = upstream.cache('bakasu', fork.as_uri(), ['main'])
            with mock.patch.object(upstream, 'CACHE', d / 'fresh'):
                fresh = upstream.cache('bakasu', fork.as_uri(), ['main'])
            describe = lambda c: self.git('-C', str(c), 'describe', '--tags', '--abbrev=0', tip)
            self.assertEqual(describe(fresh), 'v1')
            self.assertEqual(describe(reused), describe(fresh))
            self.assertEqual(self.git('-C', str(reused), 'tag', '-l', 'v1-upstream-only'), '')


class BakasuTagFromThisRun(unittest.TestCase):
    """candidate writes KSU_TAG_NAME from the bakasu tags fetched in this run:
    a tag the fork added after the cache was filled names the new pin."""
    ID = ['-c', 'user.name=Made Up', '-c', 'user.email=made-up@example.invalid']

    def git(self, *a, cwd=None):
        return subprocess.run(['git', *a], cwd=cwd, env=upstream.GIT_ENV, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, repo, name, text):
        Path(repo, name).parent.mkdir(parents=True, exist_ok=True)
        Path(repo, name).write_text(text)
        self.git('add', name, cwd=repo)
        self.git(*self.ID, 'commit', '-q', '-m', 'made-up ' + name, cwd=repo)
        return self.git('rev-parse', 'HEAD', cwd=repo)

    def test_tag_added_after_the_cache_was_filled(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fork, rmx = d / 'fork', d / 'rmx'
            self.git('init', '-q', '-b', 'main', str(fork))
            pin = self.commit(fork, 'kernel/core.c', 'one\n')
            self.git('tag', 'v1', cwd=fork)
            tip = self.commit(fork, 'README.md', 'two\n')
            manifest = {'components': {'bakasu': {
                'mode': 'subtree', 'url': fork.as_uri(), 'ref': 'main', 'pin': pin,
                'paths': {'kernel/': 'drivers/kernelsu/'}}}}
            self.git('init', '-q', '-b', 'main', str(rmx))
            self.commit(rmx, upstream.MANIFEST, json.dumps(manifest))
            self.commit(rmx, 'drivers/kernelsu/UPSTREAM_COMMIT', pin + '\n')
            main = self.commit(rmx, 'drivers/kernelsu/Kbuild', (
                'ifneq ($(BAKASU_UPSTREAM),%s)\n# BakaSU %s.\nKSU_LOCAL_VERSION := 1\n'
                'KSU_VERSION := 30701\nKSU_TAG_NAME := v1\nKSU_COMMIT_SHA := %s\nendif\n')
                % (pin, pin, pin[:8]))
            stage = d / 'stage'
            stage.mkdir()
            (stage / 'check.json').write_text(json.dumps([
                {'name': 'bakasu', 'pin': pin, 'tip': tip, 'new': True}]))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'CACHE', d / 'cache'), \
                    mock.patch.object(upstream, 'load', return_value=manifest), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'):
                cached = upstream.cache('bakasu', fork.as_uri(), ['main'])
                self.assertEqual(self.git('-C', str(cached), 'describe', '--tags', '--abbrev=0', tip), 'v1')
                self.git('tag', 'v2', tip, cwd=fork)
                upstream.cmd_candidate(mock.Mock(stage=str(stage), repo_url=rmx.as_uri(), expect_main=main))
            row = json.loads((stage / 'candidate.json').read_text())['components'][0]
            kbuild = (stage / 'src/drivers/kernelsu/Kbuild').read_text()
        self.assertEqual(row['status'], 'applied')
        self.assertIn('KSU_TAG_NAME := v2\n', kbuild)
        self.assertIn('# BakaSU %s.\n' % tip, kbuild)


class PreviewTest(unittest.TestCase):
    """preview names what a port of each moved component would touch, from
    file:// fixture upstreams, and writes nothing but the fetch caches."""
    ID = ['-c', 'user.name=Made Up', '-c', 'user.email=made-up@example.invalid']

    def git(self, *a, cwd=None):
        return subprocess.run(['git', *a], cwd=cwd, env=upstream.GIT_ENV, check=True,
                              capture_output=True, text=True).stdout.strip()

    def commit(self, repo, files):
        for name, text in files.items():
            Path(repo, name).parent.mkdir(parents=True, exist_ok=True)
            Path(repo, name).write_text(text)
            self.git('add', name, cwd=repo)
        self.git(*self.ID, 'commit', '-q', '-m', 'made-up change', cwd=repo)
        return self.git('rev-parse', 'HEAD', cwd=repo)

    def preview(self, d, manifest):
        lines = []
        with mock.patch.object(upstream, 'CACHE', d / 'cache'), \
                mock.patch.object(upstream, 'load', return_value=manifest), \
                mock.patch('builtins.print', lambda *a, **k: lines.append(' '.join(map(str, a)))):
            upstream.cmd_preview(mock.Mock())
        return lines

    def test_names_local_modified_and_manual_files(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            sub, rep, same = d / 'sub', d / 'rep', d / 'same'
            for r in (sub, rep, same):
                self.git('init', '-q', '-b', 'main', str(r))
            pin = self.commit(sub, {'src/a.c': '1\n', 'src/b.c': '1\n', 'docs/x.md': '1\n'})
            self.commit(sub, {'src/a.c': '2\n', 'src/b.c': '2\n', 'docs/x.md': '2\n', 'patches/p.patch': '2\n'})
            rpin = self.commit(rep, {'common/one.patch': '1\n'})
            self.commit(rep, {'common/two.patch': '1\n'})
            spin = self.commit(same, {'f': '1\n'})
            before = sorted(p.relative_to(d) for p in d.rglob('*'))
            lines = self.preview(d, {'components': {
                'sub': {'mode': 'subtree', 'url': sub.as_uri(), 'ref': 'main', 'pin': pin,
                        'paths': {'src/': 'drivers/sub/'}, 'local_modified': ['drivers/sub/a.c'],
                        'manual_paths': ['patches/']},
                'rep': {'mode': 'report', 'url': rep.as_uri(), 'ref': 'main', 'pin': rpin, 'note': 'by hand'},
                'same': {'mode': 'report', 'url': same.as_uri(), 'ref': 'main', 'pin': spin},
                'lts': {'mode': 'lts-merge', 'url': 'file:///nonexistent', 'ref': 'x', 'pin': '0' * 40},
                'tool': {'mode': 'kernel-org-llvm', 'url': 'https://cdn.example.invalid/none', 'series': '18',
                         'pin': '18.1.8'}}})
            after = sorted(p.relative_to(d) for p in d.rglob('*') if 'cache' not in p.parts)
        self.assertEqual(after, before)
        text = '\n'.join(lines)
        self.assertRegex(text, r'sub +1 commit\(s\) %s\.\.' % pin[:12])
        self.assertIn('vendored files changed: 2 (1 local_modified); outside the vendored paths: 2', text)
        self.assertIn('local_modified, port by hand: drivers/sub/a.c', text)
        self.assertIn('manual_paths, port by hand: patches/p.patch', text)
        self.assertNotIn('drivers/sub/b.c', text)
        self.assertIn('upstream files changed: 1', text)
        self.assertIn('note: by hand', text)
        self.assertRegex(text, r'same +current %s' % spin[:12])
        self.assertNotIn('lts', text)
        self.assertNotIn('tool', text)

    def test_carried_donor_files(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            donor = d / 'donor'
            self.git('init', '-q', '-b', 'main', str(donor))
            pin = self.commit(donor, {'common/kept.patch': '1\n', 'common/other.patch': '1\n'})
            m = {'components': {'donor': {'mode': 'report', 'url': donor.as_uri(), 'ref': 'main', 'pin': pin,
                                          'carried': ['common/kept.patch']}}}
            tip = self.commit(donor, {'common/other.patch': '2\n'})
            other = '\n'.join(self.preview(d, m))
            self.commit(donor, {'common/kept.patch': '2\n'})
            kept = '\n'.join(self.preview(d, m))
            m['components']['donor']['carried'].append('common/typo.patch')
            typo = '\n'.join(self.preview(d, m))
            m['components']['donor']['pin'] = self.git('rev-parse', 'HEAD', cwd=donor)
            current = '\n'.join(self.preview(d, m))
        self.assertIn('carried files unchanged %s..%s' % (pin[:12], tip[:12]), other)
        self.assertIn('carried files changed: common/kept.patch', kept)
        self.assertNotIn('not at pin', kept)
        self.assertIn('carried file not at pin %s: common/typo.patch' % pin[:12], typo)
        self.assertIn('carried file not at pin', current)
        self.assertIn('current', current)

    def test_renamed_carried_file_is_changed(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            donor = d / 'donor'
            self.git('init', '-q', '-b', 'main', str(donor))
            pin = self.commit(donor, {'common/kept.patch': 'a\nb\nc\nd\n'})
            self.git('mv', 'common/kept.patch', 'common/moved.patch', cwd=donor)
            self.git(*self.ID, 'commit', '-q', '-m', 'made-up move', cwd=donor)
            text = '\n'.join(self.preview(d, {'components': {'donor': {
                'mode': 'report', 'url': donor.as_uri(), 'ref': 'main', 'pin': pin,
                'carried': ['common/kept.patch']}}}))
        self.assertIn('carried files changed: common/kept.patch', text)

    def test_bakasu_tip_tag(self):
        with tempfile.TemporaryDirectory() as d:
            d = Path(d)
            fork = d / 'fork'
            self.git('init', '-q', '-b', 'main', str(fork))
            pin = self.commit(fork, {'kernel/a.c': '1\n'})
            tip = self.commit(fork, {'kernel/a.c': '2\n'})
            m = {'components': {'bakasu': {'mode': 'subtree', 'url': fork.as_uri(), 'ref': 'main', 'pin': pin,
                                           'paths': {'kernel/': 'drivers/kernelsu/'}}}}
            untagged = '\n'.join(self.preview(d, m))
            self.git('tag', 'v1', pin, cwd=fork)
            behind = '\n'.join(self.preview(d, m))
            self.git('tag', 'v2', tip, cwd=fork)
            tagged = '\n'.join(self.preview(d, m))
        self.assertIn('tag at tip: none (KSU_TAG_NAME would be none: no tag reaches the tip)', untagged)
        self.assertIn('tag at tip: none (KSU_TAG_NAME would be v1)', behind)
        self.assertIn('tag at tip: v2', tagged)


class PruneStages(unittest.TestCase):
    """prune-stages removes only the build trees of old run-/upstream- stages."""

    def make(self, root, name, rels, age_days):
        stage = root / name
        stage.mkdir()
        for rel in rels:
            (stage / rel).mkdir(parents=True, exist_ok=True)
            (stage / rel / 'f').write_text('x')
        old = upstream.time.time() - age_days * 86400
        for p in sorted(stage.rglob('*'), reverse=True) + [stage]:
            os.utime(p, (old, old))
        return stage

    def run_prune(self, root, keep=None):
        a = mock.Mock(root=str(root), keep=str(keep) if keep else None, days=7)
        with mock.patch('builtins.print') as p:
            rmx_ci.cmd_prune_stages(a)
        return '\n'.join(str(c[0][0]) for c in p.call_args_list)

    def test_prune(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            run_old = self.make(root, 'run-5-1', ['out', 'work', 'tmp', 'pycache', 'dist'], 10)
            (run_old / 'build.log').write_text('log')
            (run_old / 'acceptance.json').write_text('{}')
            up_old = self.make(root, 'upstream-6-2', ['b/out', 'b/work', 'b/tmp', 'b/pycache', 'b/dist', 'cfg', 'src'], 10)
            (up_old / 'candidate.json').write_text('{}')
            for st in (run_old, up_old):
                os.utime(st, (upstream.time.time() - 10 * 86400,) * 2)
            fresh = self.make(root, 'run-7-1', ['out'], 1)
            current = self.make(root, 'run-8-1', ['out'], 10)
            other = self.make(root, 'local-n17', ['out'], 10)
            cache = self.make(root, 'upstream', ['aosp.git'], 10)
            odd = self.make(root, 'run-9-1x', ['out'], 10)
            outside = self.make(root, 'outside', ['keepme'], 10)
            linked = self.make(root, 'run-10-1', [], 10)
            (linked / 'out').symlink_to(outside / 'keepme')
            os.utime(linked, (upstream.time.time() - 10 * 86400,) * 2)
            text = self.run_prune(root, keep=current)
            self.assertEqual(sorted(x.name for x in run_old.iterdir()), ['acceptance.json', 'build.log', 'dist'])
            self.assertEqual(sorted(x.name for x in up_old.iterdir()), ['b', 'candidate.json'])
            self.assertEqual(sorted(x.name for x in (up_old / 'b').iterdir()), ['dist'])
            for kept in (fresh, current, other, odd):
                self.assertTrue((kept / 'out/f').is_file(), kept.name)
            self.assertTrue((cache / 'aosp.git/f').is_file())
            self.assertTrue((outside / 'keepme/f').is_file())
            self.assertIn('pruned run-5-1: out work tmp pycache', text)
            self.assertIn('pruned upstream-6-2: b/out b/work b/tmp b/pycache cfg src', text)
            self.assertIn('2 stage(s) older than 7 days pruned', text)

    def test_tree_below_a_linked_dir_is_kept(self):
        # upstream-*/b as a symlink: b/out and the other b/ trees resolve
        # outside the stage and stay
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            elsewhere = self.make(root, 'elsewhere', ['out', 'work'], 10)
            stage = self.make(root, 'upstream-11-1', [], 10)
            (stage / 'b').symlink_to(elsewhere)
            os.utime(stage, (upstream.time.time() - 10 * 86400,) * 2)
            text = self.run_prune(root)
            self.assertTrue((elsewhere / 'out/f').is_file())
            self.assertTrue((elsewhere / 'work/f').is_file())
            self.assertIn('0 stage(s) older than 7 days pruned', text)

    WORKFLOWS = {'run': CI.parents[1] / '.forgejo/workflows/build-rmx3997.yml',
                 'upstream': CI.parents[1] / '.forgejo/workflows/upstream-rmx3997.yml'}

    @unittest.skipUnless(WORKFLOWS['run'].exists(), 'workflows not in this tree')
    def test_trees_match_the_remove_steps(self):
        # build.sh writes out/, tmp/ and pycache/ (PYTHONPYCACHEPREFIX) into the
        # stage it builds in, the AnyKernel3 fetch writes work/; the workflows'
        # "Remove build tree" step and prune-stages remove exactly those.
        for kind, path in self.WORKFLOWS.items():
            text = path.read_text()
            step = text[text.index('- name: Remove build tree'):]
            removed = tuple(re.findall(r'"\$STAGE/([^"]+)"', step.split('run: ', 1)[1].splitlines()[0]))
            self.assertEqual(removed, rmx_ci.STAGE_TREES[kind], kind)
            build = 'b/' if kind == 'upstream' else ''
            for tree in ('out', 'work', 'tmp', 'pycache'):
                self.assertIn(build + tree, removed, kind)

    def test_error_is_a_warning(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.make(root, 'run-5-1', ['out'], 10)
            with mock.patch.object(rmx_ci.shutil, 'rmtree', side_effect=PermissionError('denied')):
                text = self.run_prune(root)
            self.assertIn('WARN: prune-stages: run-5-1: denied; the build continues', text)

    def test_unexpected_error_is_a_warning(self):
        with tempfile.TemporaryDirectory() as d:
            root = Path(d)
            self.make(root, 'run-5-1', ['out'], 10)
            with mock.patch.object(rmx_ci, 'prune_stage', side_effect=ValueError('odd')):
                text = self.run_prune(root)
            self.assertIn('WARN: prune-stages: run-5-1: odd; the build continues', text)

    def test_missing_root(self):
        with tempfile.TemporaryDirectory() as d:
            text = self.run_prune(Path(d, 'absent'))
        self.assertIn('0 stage(s)', text)

    def test_cli(self):
        with tempfile.TemporaryDirectory() as d:
            r = subprocess.run(['python3', '-I', str(CI / 'rmx_ci.py'), 'prune-stages', '--root', d],
                               capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


class OtherChanges(unittest.TestCase):
    """plan-release lists hand-landed commits between the previous tag and the base."""
    ID = ['-c', 'user.name=Made Up', '-c', 'user.email=made-up@example.invalid']

    def commit(self, ws, path, text, subject):
        Path(ws, path).parent.mkdir(parents=True, exist_ok=True)
        Path(ws, path).write_text(text)
        upstream.git('add', path, cwd=ws)
        upstream.git(*self.ID, 'commit', '-q', '-m', subject, cwd=ws)
        return upstream.out('rev-parse', 'HEAD', cwd=ws)

    def repo(self, d):
        ws = Path(d, 'src')
        ws.mkdir(parents=True)
        upstream.git('init', '-q', cwd=ws)
        return ws

    def test_lists_hand_landed_commits_only(self):
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(d)
            prev = self.commit(ws, 'a', '1', 'README and release notes: rmx3997-v1')
            self.commit(ws, 'b', '2', 'upstream: nomount 1111..2222')
            base = self.commit(ws, 'c', '3 {braces}', 'net: fix {a} thing')
            self.commit(ws, 'd', '4', 'upstream: record pins (nomount)')
            with mock.patch('builtins.print'):
                got = upstream.other_changes(ws, prev, base)
        self.assertEqual(got, ['net: fix {a} thing', 'upstream: nomount 1111..2222'])

    def test_lists_only_commits_that_change_shipped_files(self):
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(d)
            prev = self.commit(ws, 'a', '1', 'README and release notes: rmx3997-v1')
            self.commit(ws, 'rmx3997/ci/x.py', '2', 'ci: script fix')
            self.commit(ws, '.forgejo/workflows/w.yml', '3', 'workflow: tweak')
            self.commit(ws, 'README.md', '4', 'README: wording')
            self.commit(ws, 'rmx3997/development/tool.py', '5', 'development: tool')
            self.commit(ws, 'rmx3997/config/production.config', '7', 'config: option')
            base = self.commit(ws, 'net/x.c', '8', 'net: fix')
            with mock.patch('builtins.print'):
                got = upstream.other_changes(ws, prev, base)
        self.assertEqual(got, ['net: fix', 'config: option'])

    def test_missing_history_is_silent(self):
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(d)
            base = self.commit(ws, 'a', '1', 'x')
            other = self.repo(Path(d, 'o'))
            foreign = self.commit(other, 'z', '9', 'unrelated')
            for prev in (None, 'f' * 40, foreign):
                with mock.patch('builtins.print') as p:
                    self.assertEqual(upstream.other_changes(ws, prev, base), [])
                self.assertEqual(len(p.call_args_list), 1)
                self.assertIn('no "Other changes" list', p.call_args[0][0])

    def test_log_failure_is_silent(self):
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(d)
            prev = self.commit(ws, 'a', '1', 'x')
            base = self.commit(ws, 'b', '2', 'y')
            real = upstream.git

            def git(*a, **kw):
                if a[0] == 'log':
                    return subprocess.CompletedProcess(a, 128, '', 'fatal')
                return real(*a, **kw)

            with mock.patch.object(upstream, 'git', git), mock.patch('builtins.print') as p:
                self.assertEqual(upstream.other_changes(ws, prev, base), [])
        self.assertIn('no "Other changes" list', p.call_args[0][0])

    def test_plan_release_writes_the_list(self):
        notes = ('Kernel {kernel} at {commit}\n\n## Changes in this release\n\n- old\n\n'
                 '## Kernel features\n\nLinux {version}\n'
                 '| Module mounting | NoMount, protocol 1 (metamodule versionCode 10) |\n')
        readme = ('# made-up kernel - Linux 5.15.1\n\n| Kernel | Linux 5.15.1, GKI |\n'
                  '| Metamodule support | NoMount protocol 1 (metamodule versionCode 10) |\n\n'
                  '- NoMount on the upstream track (example `dev`), protocol 1\n\n'
                  '| Release | Kernel | Change |\n| --- | --- | --- |\n| `rmx3997-v1` | 5.15.1 | first |\n')
        manifest = {'components': {'nomount': {'mode': 'subtree', 'ref': 'dev', 'pin': '2' * 40}}}
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(Path(d, 'stage'))
            stage = ws.parent
            self.commit(ws, 'Makefile', 'VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 1\n', 'init')
            self.commit(ws, 'fs/nomount/nomount.h', '#define NOMOUNT_BASE_VERSION "2"\n', 'nomount')
            self.commit(ws, 'README.md', readme, 'readme')
            self.commit(ws, 'rmx3997/ci/release-notes.md', notes, 'notes')
            prev = self.commit(ws, upstream.MANIFEST, json.dumps(manifest), 'README and release notes: rmx3997-v1')
            self.commit(ws, 'fs/y.c', 'int y;\n', 'upstream: nomount 1111..2222')
            base = self.commit(ws, 'fs/x.c', 'int x;\n', 'fs: hand-landed fix {1}')
            self.commit(ws, 'fs/z.c', 'int z;\n', 'upstream: record pins (nomount)')
            cand = {'base': base, 'changed': True, 'components': [
                {'name': 'nomount', 'status': 'applied', 'pin': '1' * 40, 'tip': '2' * 40, 'count': 1}]}
            (stage / 'candidate.json').write_text(json.dumps(cand))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'next_tag', return_value=('rmx3997-v2', prev)), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'), \
                    mock.patch.object(upstream, 'metamodule_code', return_value=42) as mc:
                upstream.cmd_plan_release(mock.Mock(stage=str(stage), repo_url='https://forge.example/o/r.git'))
            text = (ws / 'rmx3997/ci/release-notes.md').read_text()
            new_readme = (ws / 'README.md').read_text()
        mc.assert_called_once_with('2' * 40)
        self.assertIn('| Metamodule support | NoMount protocol 2 (metamodule versionCode 42) |', new_readme)
        self.assertIn('(example `dev`), protocol 2\n', new_readme)
        self.assertIn('| Module mounting | NoMount, protocol 2 (metamodule versionCode 42) |', text)
        self.assertIn('- Other changes on main since the previous release:\n'
                      '  - fs: hand-landed fix {{1}}\n  - upstream: nomount 1111..2222\n\n## Kernel', text)
        self.assertNotIn('record pins', text)
        self.assertIn('fs: hand-landed fix {1}', text.format(kernel='k', version='v', commit='c', zip_sha256='s'))

    def test_plan_release_lists_a_shipped_file_moved_out_of_the_tree(self):
        notes = ('Kernel {kernel} at {commit}\n\n## Changes in this release\n\n- old\n\n'
                 '## Kernel features\n\nLinux {version}\n')
        readme = ('# made-up kernel - Linux 5.15.1\n\n| Kernel | Linux 5.15.1, GKI |\n\n'
                  '| Release | Kernel | Change |\n| --- | --- | --- |\n| `rmx3997-v1` | 5.15.1 | first |\n')
        manifest = {'components': {'bakasu': {'mode': 'subtree', 'ref': 'main', 'pin': '2' * 40}}}
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(Path(d, 'stage'))
            stage = ws.parent
            self.commit(ws, 'Makefile', 'VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 1\n', 'init')
            self.commit(ws, 'drivers/made_up/helper.c', 'int made_up_helper_line;\n' * 20, 'helper')
            self.commit(ws, 'README.md', readme, 'readme')
            self.commit(ws, 'rmx3997/ci/release-notes.md', notes, 'notes')
            prev = self.commit(ws, upstream.MANIFEST, json.dumps(manifest), 'README and release notes: rmx3997-v1')
            (ws / 'rmx3997/development').mkdir()
            upstream.git('mv', 'drivers/made_up/helper.c', 'rmx3997/development/helper.c', cwd=ws)
            upstream.git(*self.ID, 'commit', '-q', '-m', 'drivers: move the made-up helper out of the build', cwd=ws)
            base = upstream.out('rev-parse', 'HEAD', cwd=ws)
            self.commit(ws, 'drivers/kernelsu/x.c', 'int x;\n', 'upstream: bakasu 1111..2222')
            cand = {'base': base, 'changed': True, 'components': [
                {'name': 'bakasu', 'status': 'applied', 'pin': '1' * 40, 'tip': '2' * 40, 'count': 1}]}
            (stage / 'candidate.json').write_text(json.dumps(cand))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'next_tag', return_value=('rmx3997-v2', prev)), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'):
                upstream.cmd_plan_release(mock.Mock(stage=str(stage), repo_url='https://forge.example/o/r.git'))
            text = (ws / 'rmx3997/ci/release-notes.md').read_text()
        self.assertIn('- Other changes on main since the previous release:\n'
                      '  - drivers: move the made-up helper out of the build\n\n## Kernel', text)

    def test_plan_release_updates_the_susfs_feature_line_only(self):
        notes = 'Kernel {kernel}\n\n## Changes in this release\n\n- old\n\n## Kernel features\n'
        row = '| `rmx3997-v1` | 5.15.1 | Upstream update: SUSFS `aaaaaaaa` (v2.4.0) |\n'
        readme = ('# made-up kernel - Linux 5.15.1\n\n| Kernel | Linux 5.15.1, GKI |\n\n'
                  '- BakaSU (example fork) built in, SUSFS `aaaaaaaa` (v2.4.0)\n\n'
                  '| Release | Kernel | Change |\n| --- | --- | --- |\n' + row)
        manifest = {'components': {'susfs': {'mode': 'subtree', 'ref': 'example', 'pin': 'b' * 40}}}
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(Path(d, 'stage'))
            stage = ws.parent
            self.commit(ws, 'Makefile', 'VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 1\n', 'init')
            self.commit(ws, 'include/linux/susfs.h', '#define SUSFS_VERSION "v2.5.0"\n', 'susfs')
            self.commit(ws, 'README.md', readme, 'readme')
            self.commit(ws, 'rmx3997/ci/release-notes.md', notes, 'notes')
            prev = self.commit(ws, upstream.MANIFEST, json.dumps(manifest), 'README and release notes: rmx3997-v1')
            cand = {'base': prev, 'changed': True, 'components': [
                {'name': 'susfs', 'status': 'applied', 'pin': 'a' * 40, 'tip': 'b' * 40, 'count': 1}]}
            (stage / 'candidate.json').write_text(json.dumps(cand))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'next_tag', return_value=('rmx3997-v2', prev)), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'):
                upstream.cmd_plan_release(mock.Mock(stage=str(stage), repo_url='https://forge.example/o/r.git'))
            new_readme = (ws / 'README.md').read_text()
        self.assertIn('\n- BakaSU (example fork) built in, SUSFS `bbbbbbbb` (v2.5.0)\n', new_readme)
        self.assertIn(row + '| `rmx3997-v2` | 5.15.1 | Upstream update: SUSFS `bbbbbbbb` (v2.5.0) |\n',
                      new_readme)

    DOCS = CI.parents[1] / 'README.md'

    @unittest.skipUnless(DOCS.exists(), 'README.md not in this tree')
    def test_plan_release_twice_on_the_tracked_docs(self):
        # Two weekly releases in a row over the README and release notes of this
        # tree, every automatically applied component moving in both: each row
        # plan-release rewrites must still match exactly once in round two, when
        # the History row of round one carries the same phrases.
        readme = self.DOCS.read_text()
        last = int(re.findall(r'^\| `rmx3997-v(\d+)` \|', readme, re.M)[-1])
        manifest = json.loads((CI / 'upstreams.json').read_text())
        auto = [n for n, c in manifest['components'].items()
                if c['mode'] in ('lts-merge', 'security-backports', 'subtree')]
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(Path(d, 'stage'))
            stage = ws.parent
            self.commit(ws, 'README.md', readme, 'readme')
            self.commit(ws, 'rmx3997/ci/release-notes.md', (CI / 'release-notes.md').read_text(), 'notes')
            prev = self.commit(ws, upstream.MANIFEST, json.dumps(manifest), 'README and release notes')
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            tags = {}
            for rnd in (1, 2):
                sub = '90%d' % rnd
                old = {n: manifest['components'][n]['pin'] for n in auto}
                for n in auto:
                    manifest['components'][n]['pin'] = str(rnd) * 40
                self.commit(ws, 'Makefile', 'VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = %s\n' % sub, 'merge')
                self.commit(ws, 'include/linux/susfs.h', '#define SUSFS_VERSION "v9.%d.0"\n' % rnd, 'susfs')
                self.commit(ws, 'fs/nomount/nomount.h', '#define NOMOUNT_BASE_VERSION "9%d"\n' % rnd, 'nm')
                base = self.commit(ws, upstream.MANIFEST, json.dumps(manifest), 'upstream: record pins')
                rows = [{'name': n, 'status': 'applied', 'pin': old[n], 'tip': str(rnd) * 40, 'count': 2,
                         'detail': manifest['components'][n].get('note')} for n in auto]
                for r in rows:
                    if r['name'] == 'aosp-lts':
                        r['version'] = '5.15.' + sub
                    if r['name'] == 'aosp-security':
                        r['detail'] = '1 applied, 1 already present'
                (stage / 'candidate.json').write_text(json.dumps({'base': base, 'changed': True,
                                                                  'components': rows}))
                last = upstream.tag_number_after(last)
                tag = tags[rnd] = 'rmx3997-v%d' % last
                with mock.patch.object(upstream, 'next_tag', return_value=(tag, prev)), \
                        mock.patch.object(upstream, 'IDENT', self.ID), \
                        mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'), \
                        mock.patch.object(upstream, 'metamodule_code', return_value=900 + rnd):
                    upstream.cmd_plan_release(mock.Mock(stage=str(stage), repo_url='https://forge.example/o/r.git'))
                prev = upstream.out('rev-parse', 'HEAD', cwd=ws)
            new_readme = (ws / 'README.md').read_text()
            notes = (ws / 'rmx3997/ci/release-notes.md').read_text()
        self.assertIn(' kernel - Linux 5.15.902\n', new_readme)
        self.assertIn('| Kernel | Linux 5.15.902, ', new_readme)
        if 'susfs' in auto:
            self.assertIn(', SUSFS `22222222` (v9.2.0)\n', new_readme)
        else:
            # a reviewed (report) component: the job leaves its README line alone
            self.assertIn(', SUSFS `%s` (' % json.loads((CI / 'upstreams.json').read_text())
                          ['components']['susfs']['pin'][:8], new_readme)
        self.assertIn(', protocol 92\n', new_readme)
        self.assertIn('| Metamodule support | NoMount protocol 92 (metamodule versionCode 902) |', new_readme)
        self.assertIn('| Module mounting | NoMount, protocol 92 (metamodule versionCode 902) |', notes)
        for rnd in (1, 2):
            self.assertIn('| `%s` | 5.15.90%d | Upstream update: ' % (tags[rnd], rnd), new_readme)
        notes.format(kernel='k', version='v', commit='c', zip_sha256='s')


    def test_plan_release_names_a_hand_landed_linux_update(self):
        notes = 'Kernel {kernel}\n\n## Changes in this release\n\n- old\n\n## Kernel features\n'
        readme = ('# made-up kernel - Linux 5.15.2\n\n| Kernel | Linux 5.15.2, GKI |\n\n'
                  '| Release | Kernel | Change |\n| --- | --- | --- |\n| `rmx3997-v1` | 5.15.1 | first |\n')
        manifest = {'components': {'bakasu': {'mode': 'subtree', 'ref': 'main', 'pin': '2' * 40}}}
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(Path(d, 'stage'))
            stage = ws.parent
            self.commit(ws, 'Makefile', 'VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 1\n', 'init')
            self.commit(ws, 'rmx3997/ci/release-notes.md', notes, 'notes')
            prev = self.commit(ws, upstream.MANIFEST, json.dumps(manifest), 'README and release notes: rmx3997-v1')
            self.commit(ws, 'Makefile', 'VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 2\n', 'Merge LTS (5.15.2)')
            base = self.commit(ws, 'README.md', readme, 'README: Linux 5.15.2')
            cand = {'base': base, 'changed': True, 'components': [
                {'name': 'bakasu', 'status': 'applied', 'pin': '1' * 40, 'tip': '2' * 40, 'count': 1}]}
            (stage / 'candidate.json').write_text(json.dumps(cand))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'next_tag', return_value=('rmx3997-v2', prev)), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'):
                upstream.cmd_plan_release(mock.Mock(stage=str(stage), repo_url='https://forge.example/o/r.git'))
            text = (ws / 'rmx3997/ci/release-notes.md').read_text()
            new_readme = (ws / 'README.md').read_text()
        self.assertIn('| `rmx3997-v2` | 5.15.2 | Upstream update: Linux 5.15.2 (from 5.15.1), BakaSU `22222222` |',
                      new_readme)
        self.assertIn('- Linux 5.15.1 to 5.15.2, merged on main before this job (see Other changes).', text)

    def plan_with_anykernel(self, old_pin, new_pin):
        notes = 'Kernel {kernel}\n\n## Changes in this release\n\n- old\n\n## Kernel features\n'
        readme = ('# made-up kernel - Linux 5.15.1\n\n| Kernel | Linux 5.15.1, GKI |\n\n'
                  '| Release | Kernel | Change |\n| --- | --- | --- |\n| `rmx3997-v1` | 5.15.1 | first |\n')
        manifest = lambda ak3: json.dumps({'components': {
            'bakasu': {'mode': 'subtree', 'ref': 'main', 'pin': '2' * 40},
            'anykernel3': {'mode': 'report', 'ref': 'gki-2.0', 'pin': ak3}}})
        with tempfile.TemporaryDirectory() as d:
            ws = self.repo(Path(d, 'stage'))
            stage = ws.parent
            self.commit(ws, 'Makefile', 'VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 1\n', 'init')
            self.commit(ws, 'rmx3997/ci/release-notes.md', notes, 'notes')
            self.commit(ws, 'README.md', readme, 'readme')
            prev = self.commit(ws, upstream.MANIFEST, manifest(old_pin), 'README and release notes: rmx3997-v1')
            if new_pin != old_pin:
                self.commit(ws, upstream.MANIFEST, manifest(new_pin), 'upstreams: anykernel3 pin')
            base = self.commit(ws, 'fs/x.c', 'int x;\n', 'fs: hand-landed fix')
            cand = {'base': base, 'changed': True, 'components': [
                {'name': 'bakasu', 'status': 'applied', 'pin': '1' * 40, 'tip': '2' * 40, 'count': 1}]}
            (stage / 'candidate.json').write_text(json.dumps(cand))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'next_tag', return_value=('rmx3997-v2', prev)), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print'):
                upstream.cmd_plan_release(mock.Mock(stage=str(stage), repo_url='https://forge.example/o/r.git'))
            return (ws / 'rmx3997/ci/release-notes.md').read_text(), (ws / 'README.md').read_text()

    def test_plan_release_names_a_hand_landed_anykernel_pin(self):
        text, readme = self.plan_with_anykernel('3' * 40, '4' * 40)
        self.assertIn('| `rmx3997-v2` | 5.15.1 | Upstream update: BakaSU `22222222`, AnyKernel3 `44444444` |',
                      readme)
        self.assertIn('- `anykernel3` (`gki-2.0`): `33333333`..`44444444`, the stock installer in the ZIP, '
                      'updated on main before this job.', text)

    def test_plan_release_unchanged_anykernel_pin(self):
        text, readme = self.plan_with_anykernel('3' * 40, '3' * 40)
        self.assertIn('| `rmx3997-v2` | 5.15.1 | Upstream update: BakaSU `22222222` |', readme)
        self.assertNotIn('anykernel3', text)

class ReportOutcome(unittest.TestCase):
    """The issue report names every check that can stop the step it blames."""

    def outcome(self, files):
        with tempfile.TemporaryDirectory() as d:
            stage = Path(d)
            (stage / 'b').mkdir()
            (stage / 'candidate.json').write_text(json.dumps(
                {'changed': True, 'blocked': [], 'release': {'tag': 'rmx3997-v2'}}))
            for name, text in files.items():
                (stage / name).write_text(text)
            return upstream.outcome(stage)

    def test_config_refresh(self):
        # build.sh stops in the config refresh step before olddefconfig too
        res = self.outcome({})
        self.assertTrue(res.startswith('FAIL: config refresh ('), res)
        for step in ('source checks', 'toolchain', 'host capacity', 'olddefconfig'):
            self.assertIn(step, res)

    def test_build_not_started(self):
        res = self.outcome({'config-refresh.ok': ''})
        self.assertTrue(res.startswith('FAIL: build did not start ('), res)
        for step in ('host inputs', 'AnyKernel3 fetch', 'host capacity', 'config gate'):
            self.assertIn(step, res)

    def test_acceptance(self):
        res = self.outcome({'config-refresh.ok': '', 'b/build-execution.json': '{"exit_code": 0}'})
        self.assertTrue(res.startswith('FAIL: acceptance gates ('), res)
        for gate in ('Image contract', 'config lines', 'host paths', 'dynamic manager', 'fork manager signature',
                     'required symbols', 'OEM CRC',
                     'struct layout'):
            self.assertIn(gate, res)


class NextTagPrevious(unittest.TestCase):
    def test_peeled_commit_of_the_last_tag(self):
        refs = {'refs/tags/rmx3997-v1': '1' * 40, 'refs/tags/rmx3997-v2': 't' * 40,
                'refs/tags/rmx3997-v2^{}': 'c' * 40}
        with mock.patch.object(upstream, 'remote_refs', return_value=refs):
            self.assertEqual(upstream.next_tag('u', 't'), ('rmx3997-v3', 'c' * 40))

    def test_lightweight_tag(self):
        with mock.patch.object(upstream, 'remote_refs', return_value={'refs/tags/rmx3997-v1': 'a' * 40}):
            self.assertEqual(upstream.next_tag('u', 't'), ('rmx3997-v2', 'a' * 40))

    def test_retired_numbers_are_skipped(self):
        refs = {'refs/tags/rmx3997-v%d' % n: '%02d' % n * 20 for n in range(1, 28)}
        with mock.patch.object(upstream, 'remote_refs', return_value=refs):
            self.assertEqual(upstream.next_tag('u', 't'), ('rmx3997-v30', '27' * 20))
        refs['refs/tags/rmx3997-v30'] = '30' * 20
        with mock.patch.object(upstream, 'remote_refs', return_value=refs):
            self.assertEqual(upstream.next_tag('u', 't'), ('rmx3997-v31', '30' * 20))

    def test_a_retired_number_on_the_server_fails(self):
        refs = {'refs/tags/rmx3997-v%d' % n: 'a' * 40 for n in range(1, 29)}
        with mock.patch.object(upstream, 'remote_refs', return_value=refs), \
                mock.patch.object(upstream, 'die', side_effect=SystemExit) as die:
            with self.assertRaises(SystemExit):
                upstream.next_tag('u', 't')
        self.assertIn('without gaps', die.call_args[0][0])

    def test_number_after_skips_retired(self):
        self.assertEqual([upstream.tag_number_after(n) for n in (1, 26, 27, 30)], [2, 27, 30, 31])


def workflow_run(path, step):
    """The run: | block of one workflow step, de-indented as YAML does."""
    lines = path.read_text().splitlines()
    i = lines.index('      - name: ' + step)
    while lines[i].strip() != 'run: |':
        i += 1
    body = []
    for line in lines[i + 1:]:
        if line.strip() and not line.startswith(' ' * 10):
            break
        body.append(line[10:])
    return '\n'.join(body).rstrip('\n') + '\n'


class SkipReleasedTag(unittest.TestCase):
    """build workflow: a tag whose release is published is skipped; an
    unpublished draft or an unreadable answer fails the run instead."""
    WORKFLOW = CI.parents[1] / '.forgejo/workflows/build-rmx3997.yml'

    def run_step(self, code, body):
        script = workflow_run(self.WORKFLOW, 'Skip a tag that is already released')
        with tempfile.TemporaryDirectory() as d:
            stubs = Path(d, 'stubs')
            stubs.mkdir()
            Path(stubs, 'curl').write_text(
                '#!/bin/sh\nout=\nwhile [ $# -gt 0 ]; do [ "$1" = -o ] && { out=$2; shift; }; shift; done\n'
                '[ -n "$out" ] && printf %s "$STUB_BODY" > "$out"\nprintf %s "$STUB_CODE"\n')
            Path(stubs, 'curl').chmod(0o755)
            Path(d, '.git').mkdir()
            env_file = Path(d, 'forgejo.env')
            env_file.write_text('')
            r = subprocess.run(['bash', '-c', script], capture_output=True, text=True, cwd=d, env={
                'PATH': '%s:/usr/bin:/bin' % stubs, 'FORGEJO_API_URL': 'https://forge.example.invalid/api/v1',
                'FORGEJO_REPOSITORY': 'o/r', 'FORGEJO_REF_NAME': 'rmx3997-v99', 'FORGEJO_ENV': str(env_file),
                'STUB_CODE': code, 'STUB_BODY': body})
            return r.returncode, r.stdout + r.stderr, env_file.read_text()

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_published_release_is_skipped(self):
        rc, out, env = self.run_step('200', json.dumps({'draft': False, 'tag_name': 'rmx3997-v99'}))
        self.assertEqual((rc, env), (0, 'RMX_SKIP=1\n'), out)
        self.assertIn('SKIP: rmx3997-v99 already has a release', out)

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_no_release_builds(self):
        rc, out, env = self.run_step('404', '{"message": "made-up not found"}')
        self.assertEqual((rc, env), (0, ''), out)

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_draft_fails(self):
        rc, out, env = self.run_step('200', json.dumps({'draft': True, 'tag_name': 'rmx3997-v99'}))
        self.assertEqual((rc, env), (1, ''), out)
        self.assertIn('FAIL: rmx3997-v99 has an unpublished draft release', out)

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_unreadable_answer_fails(self):
        rc, out, env = self.run_step('200', 'made-up, not json')
        self.assertEqual((rc, env), (1, ''), out)
        self.assertIn('FAIL: release lookup answer has no draft state', out)
        self.assertNotIn('Traceback', out)

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_answer_without_draft_state_fails(self):
        for body in ('{}', '{"draft": null}', '{"draft": "false"}', '[]'):
            with self.subTest(body=body):
                rc, out, env = self.run_step('200', body)
                self.assertEqual((rc, env), (1, ''), out)
                self.assertIn('FAIL: release lookup answer has no draft state', out)
                self.assertNotIn('Traceback', out)


def workflow_step(path, step):
    """The lines of one workflow step, from its name to the next step."""
    lines = path.read_text().splitlines()
    i = lines.index('      - name: ' + step)
    end = next((j for j in range(i + 1, len(lines)) if lines[j].startswith('      - name: ')), len(lines))
    return lines[i:end]


class ReleaseTagRecovery(unittest.TestCase):
    """build workflow release_tag: an existing rmx3997-vN tag without a release
    is checked out and built with every gate but the freshness gate, then
    published like a tag run; any other state fails before the build."""
    WORKFLOW = CI.parents[1] / '.forgejo/workflows/build-rmx3997.yml'
    STEP = 'Check out an existing tag (release_tag input)'

    def run_step(self, tag, code='404', github_copy='', ref_type='branch', body='{}'):
        script = workflow_run(self.WORKFLOW, self.STEP)
        with tempfile.TemporaryDirectory() as d:
            stubs = Path(d, 'stubs')
            stubs.mkdir()
            Path(stubs, 'curl').write_text(
                '#!/bin/sh\necho "curl $*" >> "$CALLS"\nout=\n'
                'while [ $# -gt 0 ]; do [ "$1" = -o ] && { out=$2; shift; }; shift; done\n'
                '[ -n "$out" ] && printf %s "$STUB_BODY" > "$out"\nprintf %s "$STUB_CODE"\n')
            Path(stubs, 'git').write_text(
                '#!/bin/sh\necho "git $* auth=${GIT_CONFIG_VALUE_0:+set}" >> "$CALLS"\n'
                '[ "$1" = rev-parse ] && echo cccccccccccccccccccccccccccccccccccccccc\nexit 0\n')
            for s in ('curl', 'git'):
                Path(stubs, s).chmod(0o755)
            Path(d, '.git').mkdir()
            env_file, calls = Path(d, 'forgejo.env'), Path(d, 'calls')
            env_file.write_text('')
            calls.write_text('')
            r = subprocess.run(['bash', '-c', script], capture_output=True, text=True, cwd=d, env={
                'PATH': '%s:/usr/bin:/bin' % stubs, 'FORGEJO_API_URL': 'https://forge.example.invalid/api/v1',
                'FORGEJO_SERVER_URL': 'https://forge.example.invalid', 'FORGEJO_REPOSITORY': 'o/r',
                'FORGEJO_ENV': str(env_file), 'CALLS': str(calls), 'STUB_CODE': code, 'STUB_BODY': body,
                'TOKEN': 'made-up-token', 'RELEASE_TAG_INPUT': tag, 'GITHUB_COPY_INPUT': github_copy,
                'EVENT_REF_TYPE': ref_type})
            return r.returncode, r.stdout + r.stderr, env_file.read_text(), calls.read_text()

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_no_input_does_nothing(self):
        rc, out, env, calls = self.run_step('')
        self.assertEqual((rc, env, calls), (0, '', ''), out)

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_tag_without_release_is_checked_out(self):
        rc, out, env, calls = self.run_step('rmx3997-v99')
        self.assertEqual((rc, env), (0, 'RMX_RESCUE=1\n'), out)
        self.assertIn('git fetch -q --depth 1 --no-tags https://forge.example.invalid/o/r.git '
                      '+refs/tags/rmx3997-v99:refs/tags/rmx3997-v99 auth=set', calls)
        self.assertIn('git checkout -q --detach refs/tags/rmx3997-v99^{commit}', calls)
        self.assertIn('https://forge.example.invalid/api/v1/repos/o/r/releases/tags/rmx3997-v99', calls)
        self.assertNotIn('made-up-token', calls + out)

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_refusals_before_any_fetch(self):
        cases = {
            'release_tag must be an rmx3997-vN tag': dict(tag='rmx3997-v1;x'),
            'needs a dispatch on a branch and no github_release_tag': dict(tag='rmx3997-v99', github_copy='rmx3997-v99'),
            'needs a dispatch on a branch': dict(tag='rmx3997-v99', ref_type='tag'),
            'already has a release; nothing to recover': dict(tag='rmx3997-v99', code='200', body='{"draft": false}'),
            'has an unpublished draft release; publish or delete it': dict(tag='rmx3997-v99', code='200',
                                                                          body='{"draft": true}'),
            'release lookup returned HTTP 500': dict(tag='rmx3997-v99', code='500'),
        }
        for want, kw in cases.items():
            with self.subTest(want):
                rc, out, env, calls = self.run_step(**kw)
                self.assertEqual((rc, env), (1, ''), out)
                self.assertIn('FAIL: ', out)
                self.assertIn(want, out)
                self.assertNotIn('git fetch', calls)

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_runs_right_after_checkout(self):
        # before the GitHub copy steps, so release_tag with github_release_tag
        # fails before anything is copied
        names = [l for l in self.WORKFLOW.read_text().splitlines() if l.startswith('      - name: ')]
        self.assertEqual(names[:2], ['      - name: Checkout', '      - name: ' + self.STEP])

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_bind_step_takes_the_tag_commit(self):
        script = workflow_run(self.WORKFLOW, 'Bind to the exact commit')
        g = lambda *a, cwd: subprocess.run(['git', *a], cwd=cwd, env=dict(GIT_ENV_TEST), check=True,
                                           capture_output=True, text=True).stdout.strip()
        with tempfile.TemporaryDirectory() as d:
            g('init', '-q', d, cwd=d)
            g('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'one', cwd=d)
            g('-c', 'user.name=t', '-c', 'user.email=t@t', 'tag', '-a', '-m', 'v99', 'rmx3997-v99', cwd=d)
            one = g('rev-parse', 'HEAD', cwd=d)
            g('-c', 'user.name=t', '-c', 'user.email=t@t', 'commit', '-q', '--allow-empty', '-m', 'two', cwd=d)
            two = g('rev-parse', 'HEAD', cwd=d)
            run = lambda head, rescue: (g('checkout', '-q', '--detach', head, cwd=d), subprocess.run(
                ['bash', '-c', script], cwd=d, capture_output=True, text=True,
                env=dict(GIT_ENV_TEST, EVENT_SHA=two, EXPECTED_SHA='', RELEASE_TAG_INPUT='rmx3997-v99',
                         RMX_RESCUE=rescue)).returncode)[1]
            self.assertEqual(run(one, '1'), 0)
            self.assertNotEqual(run(two, '1'), 0)
            self.assertEqual(run(two, ''), 0)
            self.assertNotEqual(run(one, ''), 0)

    @unittest.skipUnless(WORKFLOW.exists(), 'workflows not in this tree')
    def test_only_the_freshness_gate_is_skipped_and_the_release_steps_run(self):
        text = self.WORKFLOW.read_text()
        self.assertIn("        if: env.RMX_SKIP != '1' && env.RMX_RESCUE != '1'",
                      workflow_step(self.WORKFLOW, 'Upstream freshness gate'))
        self.assertEqual(text.count("env.RMX_RESCUE != '1'"), 1)
        for step in ('Publish release (tag builds and release_tag only)',
                     'Copy release to GitHub (tag builds and release_tag only)'):
            lines = workflow_step(self.WORKFLOW, step)
            self.assertIn("        if: (forgejo.ref_type == 'tag' || env.RMX_RESCUE == '1') && env.RMX_SKIP != '1'",
                          lines, step)
            self.assertIn('          RELEASE_TAG: ${{ inputs.release_tag || forgejo.ref_name }}', lines, step)
            self.assertIn('--tag "$RELEASE_TAG"', '\n'.join(lines), step)
        self.assertIn("LABEL: ${{ inputs.release_tag || (forgejo.ref_type == 'tag' && forgejo.ref_name) || ",
                      '\n'.join(workflow_step(self.WORKFLOW, 'Package ZIP (boot_b image stays on the host)')))


GIT_ENV_TEST = dict(os.environ, GIT_CONFIG_GLOBAL='/dev/null', GIT_CONFIG_NOSYSTEM='1', GIT_TERMINAL_PROMPT='0')


class ErrorResponsesAreClosed(unittest.TestCase):
    """Every HTTP error answer the CI scripts catch is closed at once (its
    connection released), whether it is returned, repeated or raised."""

    def err(self, code, headers=None):
        fp = io.BytesIO(b'made-up error body')
        return urllib.error.HTTPError('https://forge.example.invalid/api/v1/x', code, 'x',
                                      headers or {}, fp), fp

    def test_open_url_returned_answer(self):
        e, fp = self.err(404)
        with mock.patch('urllib.request.urlopen', side_effect=e):
            st, body = rmx_ci.open_url(urllib.request.Request('https://forge.example.invalid/api/v1/x'))
        self.assertEqual((st, body), (404, b'made-up error body'))
        self.assertTrue(fp.closed)

    def test_open_url_repeated_answer(self):
        e, fp = self.err(503, {'Retry-After': '0'})
        with mock.patch('urllib.request.urlopen', side_effect=[e, Reply(200, b'ok')]), \
                mock.patch.object(rmx_ci.time, 'sleep'), mock.patch('builtins.print'):
            st, body = rmx_ci.open_url(urllib.request.Request('https://forge.example.invalid/api/v1/x'))
        self.assertEqual((st, body), (200, b'ok'))
        self.assertTrue(fp.closed)

    def test_latest_llvm_raised_answer(self):
        e, fp = self.err(404)
        with mock.patch('urllib.request.urlopen', side_effect=e), \
                self.assertRaises(urllib.error.HTTPError) as r:
            upstream.latest_llvm(LLVM_LIST, '18')
        self.assertEqual(r.exception.code, 404)
        self.assertTrue(fp.closed)

    def test_latest_llvm_repeated_answer(self):
        e, fp = self.err(502)
        with mock.patch('urllib.request.urlopen', side_effect=[e, Reply(200, LLVM_SUMS)]), \
                mock.patch.object(upstream.time, 'sleep'), mock.patch('builtins.print'):
            self.assertEqual(upstream.latest_llvm(LLVM_LIST, '18'), '18.1.10')
        self.assertTrue(fp.closed)

    def test_api_returned_and_repeated_answers(self):
        e1, fp1 = self.err(429, {'Retry-After': '0'})
        e2, fp2 = self.err(404)
        with mock.patch('urllib.request.urlopen', side_effect=[e1, e2]), \
                mock.patch.object(upstream.time, 'sleep'), mock.patch('builtins.print'):
            self.assertEqual(upstream.api('GET', 'https://forge.example.invalid/api/v1/x', 'made-up-token'),
                             (404, None))
        self.assertTrue(fp1.closed)
        self.assertTrue(fp2.closed)


class InitBootIsAnArgument(unittest.TestCase):
    """installer-ufs-run.py takes the stock init_boot image as an argument
    instead of a host path written into the public tool."""
    TOOL = CI.parent / 'development/installer-ufs-run.py'

    @unittest.skipUnless(TOOL.exists(), 'development tools not in this tree')
    def test_help_lists_init_boot(self):
        r = subprocess.run(['python3', '-I', '-B', str(self.TOOL), '--help'], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('--init-boot', r.stdout)
        self.assertNotIn("Path('/mnt/", self.TOOL.read_text())



class MetamoduleCodeFromUpdateJson(unittest.TestCase):
    """The metamodule versionCode comes from the fork's .forgejo/update.json at
    the pinned commit, not from a commit count; a missing or bad file stops."""

    def repo(self, d, content):
        g = Path(d, 'nomount.git')
        g.mkdir()
        run = lambda *a: subprocess.run(['git', '-c', 'user.name=t', '-c', 'user.email=t@t', *a],
                                        cwd=g, env=upstream.GIT_ENV, check=True, capture_output=True,
                                        text=True)
        run('init', '-q')
        for i in range(3):
            Path(g, 'f').write_text(str(i))
            run('add', 'f')
            run('commit', '-q', '-m', str(i))
        if content is not None:
            rel = run('rev-parse', 'HEAD').stdout.strip()
            Path(g, '.forgejo').mkdir()
            Path(g, '.forgejo/update.json').write_text(content.replace('@REL@', rel))
            run('add', '.forgejo/update.json')
            run('commit', '-q', '-m', 'update.json')
        return run('rev-parse', 'HEAD').stdout.strip()

    def code(self, content):
        with tempfile.TemporaryDirectory() as d, mock.patch.object(upstream, 'CACHE', Path(d)):
            return upstream.metamodule_code(self.repo(d, content))

    def test_reads_version_code(self):
        self.assertEqual(self.code('{"version": "v1", "versionCode": 951, "changelog": '
                                   '"https://example.invalid/o/nomount/raw/commit/@REL@/CHANGELOG.md"}\n'), 951)

    def fails(self, content, text):
        with mock.patch('builtins.print') as p, self.assertRaises(SystemExit) as e:
            self.code(content)
        self.assertEqual(e.exception.code, 1)
        self.assertIn(text, p.call_args[0][0])

    def test_missing_file_stops(self):
        self.fails(None, 'update.json not found')

    def test_bad_json_stops(self):
        self.fails('{', 'has no versionCode')

    def test_non_integer_stops(self):
        self.fails('{"versionCode": "951"}', 'is not a positive integer')

    def test_unknown_release_commit_stops(self):
        self.fails('{"versionCode": 951, "changelog": "https://example.invalid/o/nomount/raw/commit/%s/'
                   'CHANGELOG.md"}' % ('d' * 40), 'names no release commit')


class MetamoduleReleaseOfTip(unittest.TestCase):
    """plan-release names a metamodule release only when the fork built it from
    the pinned NoMount kernel source: kernel commits pushed after a release keep
    the previous update.json, so planning stops instead of naming that release."""
    ID = ['-c', 'user.name=Made Up', '-c', 'user.email=made-up@example.invalid']
    URL = 'https://example.invalid/o/nomount/raw/commit/%s/CHANGELOG.md'

    def fork(self, g):
        g.mkdir(parents=True)
        run = lambda *a: subprocess.run(['git', *self.ID, *a], cwd=g, env=upstream.GIT_ENV, check=True,
                                        capture_output=True, text=True).stdout.strip()

        def commit(path, text):
            Path(g, path).parent.mkdir(parents=True, exist_ok=True)
            Path(g, path).write_text(text)
            run('add', path)
            run('commit', '-q', '-m', path)
            return run('rev-parse', 'HEAD')
        run('init', '-q')
        rel = commit('kernel/src/nomount.c', 'int v1;\n')
        upd = commit('.forgejo/update.json', json.dumps({'versionCode': 7, 'changelog': self.URL % rel}))
        notes = commit('CHANGELOG.md', 'notes\n')
        unreleased = commit('kernel/src/nomount.c', 'int v2;\n')
        commit('.forgejo/update.json', json.dumps({'versionCode': 8}))
        bare = run('rev-parse', 'HEAD')
        return {'update': upd, 'notes': notes, 'unreleased': unreleased, 'no-changelog': bare}

    def plan(self, which):
        notes = ('Kernel {kernel}\n\n## Changes in this release\n\n- old\n\n## Kernel features\n\n'
                 '| Module mounting | NoMount, protocol 1 (metamodule versionCode 1) |\n')
        readme = ('# made-up kernel - Linux 5.15.1\n\n| Kernel | Linux 5.15.1, GKI |\n'
                  '| Metamodule support | NoMount protocol 1 (metamodule versionCode 1) |\n\n'
                  '- NoMount on the upstream track (example `main`), protocol 1\n\n'
                  '| Release | Kernel | Change |\n| --- | --- | --- |\n| `rmx3997-v1` | 5.15.1 | first |\n')
        with tempfile.TemporaryDirectory() as d:
            tips = self.fork(Path(d, 'cache', 'nomount.git'))
            tip = tips[which]
            manifest = {'components': {'nomount': {'mode': 'subtree', 'ref': 'main', 'pin': tip}}}
            ws = Path(d, 'stage', 'src')
            ws.mkdir(parents=True)
            stage = ws.parent
            upstream.git('init', '-q', cwd=ws)
            files = {'Makefile': 'VERSION = 5\nPATCHLEVEL = 15\nSUBLEVEL = 1\n',
                     'fs/nomount/nomount.h': '#define NOMOUNT_BASE_VERSION "1"\n', 'README.md': readme,
                     'rmx3997/ci/release-notes.md': notes, upstream.MANIFEST: json.dumps(manifest)}
            for path, text in files.items():
                Path(ws, path).parent.mkdir(parents=True, exist_ok=True)
                Path(ws, path).write_text(text)
            upstream.git('add', '.', cwd=ws)
            upstream.git(*self.ID, 'commit', '-q', '-m', 'base', cwd=ws)
            base = upstream.out('rev-parse', 'HEAD', cwd=ws)
            cand = {'base': base, 'changed': True, 'components': [
                {'name': 'nomount', 'status': 'applied', 'pin': '1' * 40, 'tip': tip, 'count': 1}]}
            (stage / 'candidate.json').write_text(json.dumps(cand))
            env = {k: v for k, v in os.environ.items() if k not in ('FORGEJO_ENV', 'GITHUB_ENV')}
            with mock.patch.object(upstream, 'next_tag', return_value=('rmx3997-v2', base)), \
                    mock.patch.object(upstream, 'IDENT', self.ID), \
                    mock.patch.object(upstream, 'CACHE', Path(d, 'cache')), \
                    mock.patch.dict('os.environ', env, clear=True), mock.patch('builtins.print') as p:
                try:
                    upstream.cmd_plan_release(mock.Mock(stage=str(stage), repo_url='https://example.invalid/o/r.git'))
                    code = 0
                except SystemExit as e:
                    code = e.code
            lines = [c[0][0] for c in p.call_args_list if c[0]]
            return code, lines, (ws / 'README.md').read_text(), upstream.out('rev-parse', 'HEAD', cwd=ws) != base

    def test_release_of_the_same_kernel_source(self):
        for which in ('update', 'notes'):
            code, _, readme, committed = self.plan(which)
            self.assertEqual(code, 0, which)
            self.assertTrue(committed, which)
            self.assertIn('| Metamodule support | NoMount protocol 1 (metamodule versionCode 7) |', readme)

    def test_unreleased_kernel_commit_stops(self):
        code, lines, readme, committed = self.plan('unreleased')
        self.assertEqual(code, 1)
        self.assertFalse(committed)
        self.assertIn('(metamodule versionCode 1) |', readme)
        self.assertTrue(any(l.startswith('FAIL: nomount ') and
                            'no metamodule release for this kernel source yet' in l for l in lines), lines)

    def test_update_json_without_release_commit_stops(self):
        code, lines, _, committed = self.plan('no-changelog')
        self.assertEqual(code, 1)
        self.assertFalse(committed)
        self.assertTrue(any(l.startswith('FAIL: nomount ') and 'names no release commit' in l
                            for l in lines), lines)


class ReleaseGatesOffline(unittest.TestCase):
    """The release gates (host-input pins, config byte gate, acceptance
    invariants, OEM CRC gate, struct layout gate, config refresh) run here on
    made-up inputs; bpftool, pyelftools reads and the host corpus are stubbed."""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)
        self.addCleanup(self.tmp.cleanup)
        p = mock.patch('builtins.print')
        self.printed = p.start()
        self.addCleanup(p.stop)

    def fails(self, fn, *args):
        with self.assertRaises(SystemExit) as e:
            fn(*args)
        self.assertEqual(e.exception.code, 1)

    # --- preflight
    def preflight_pins(self, count_delta=0, file_sha=None):
        f = self.d / 'tool'
        f.write_bytes(b'tool')
        oem = self.d / 'oem'
        (oem / 'a').mkdir(parents=True)
        (oem / 'a/m1.ko').write_bytes(b'one')
        (oem / 'm2.ko').write_bytes(b'two')
        (oem / 'notes.txt').write_text('not a module')
        rows = rmx_ci.oem_manifest([str(oem)])
        self.key, self.signers = made_up_signing_key(self.d)
        pins = {'files': {'tool': {'path': str(f), 'sha256': file_sha or rmx_ci.sha(f)}},
                'release_signing': {'key': str(self.key)},
                'oem_modules': {'dirs': [str(oem)], 'count': len(rows) + count_delta,
                                'manifest_sha256': rmx_ci.manifest_digest(rows)}}
        path = self.d / 'host-inputs.json'
        path.write_text(json.dumps(pins))
        return path

    def preflight(self, path, which=lambda t: '/usr/bin/' + t):
        with mock.patch.object(rmx_ci, 'PINS', path), mock.patch.object(rmx_ci.shutil, 'which', which), \
                mock.patch.object(rmx_ci, 'SIGNERS', self.signers), \
                mock.patch.object(rmx_ci, 'sandbox_problem', lambda pins: self.sandbox):
            rmx_ci.cmd_preflight(mock.Mock())

    sandbox = None

    def test_preflight_fails_when_the_build_sandbox_does_not_start(self):
        path = self.preflight_pins()
        self.sandbox = 'build sandbox: probe failed (exit 71)'
        self.fails(self.preflight, path)

    def test_preflight_fails_on_missing_signing_key(self):
        path = self.preflight_pins()
        self.key.unlink()
        self.fails(self.preflight, path)

    def test_preflight_fails_on_a_key_the_signers_file_does_not_name(self):
        path = self.preflight_pins()
        (self.d / 'other').mkdir()
        other, _ = made_up_signing_key(self.d / 'other')
        pins = json.loads(path.read_text())
        pins['release_signing']['key'] = str(other)
        path.write_text(json.dumps(pins))
        self.fails(self.preflight, path)

    def test_preflight_needs_a_release_signing_entry(self):
        path = self.preflight_pins()
        pins = json.loads(path.read_text())
        del pins['release_signing']
        path.write_text(json.dumps(pins))
        with self.assertRaises(KeyError):
            self.preflight(path)

    def test_preflight_passes_on_matching_inputs(self):
        self.preflight(self.preflight_pins())

    def test_preflight_fails_on_file_digest(self):
        self.fails(self.preflight, self.preflight_pins(file_sha='0' * 64))

    def test_preflight_fails_on_oem_count(self):
        self.fails(self.preflight, self.preflight_pins(count_delta=1))

    def test_preflight_fails_on_missing_tool(self):
        self.fails(self.preflight, self.preflight_pins(), lambda t: None if t == 'bpftool' else '/x')

    def test_preflight_names_missing_signing_and_sandbox_tools(self):
        path = self.preflight_pins()
        for tool, line in (('ssh-keygen', 'ssh-keygen: not installed (release signing)'),
                           ('bwrap', 'bwrap: not installed (build sandbox)')):
            with self.subTest(tool):
                self.printed.reset_mock()
                self.fails(self.preflight, path,
                           lambda t, tool=tool: None if t == tool else '/usr/bin/' + t)
                self.assertIn(line, self.printed.call_args[0][0])

    def test_sandbox_probe_runs_sandbox_sh_and_maps_its_exit(self):
        # a stub bwrap records the probe's argv and exits with STUB_RC
        stub = self.d / 'bin'
        stub.mkdir()
        (stub / 'bwrap').write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGV_OUT"\nexit "$STUB_RC"\n')
        (stub / 'bwrap').chmod(0o755)
        pins = {'release_signing': {'key': str(self.d / 'made-up-key')}}
        for rc, want in (('0', None), ('1', 'build sandbox: probe failed (exit 1)')):
            with self.subTest(rc), mock.patch.dict('os.environ', {
                    'PATH': '%s:/usr/bin:/bin' % stub, 'ARGV_OUT': str(self.d / 'argv'), 'STUB_RC': rc}):
                self.assertEqual(rmx_ci.sandbox_problem(pins), want)
            argv = (self.d / 'argv').read_text().splitlines()
            self.assertEqual(argv[-5:], ['--', '/usr/bin/test', '!', '-e', str(self.d / 'made-up-key')])
            self.assertIn('--unshare-all', argv)

    def test_tree_symlinks_are_recorded_not_followed(self):
        tree, outside = self.d / 'tree', self.d / 'outside.h'
        tree.mkdir()
        outside.write_bytes(b'one')
        (tree / 'ext.h').symlink_to(outside)
        self.assertEqual(rmx_ci.tree_manifest(tree), [['ext.h', 'l', str(outside)]])
        path = self.preflight_pins()
        pins = json.loads(path.read_text())
        pins['trees'] = {'tree': {'path': str(tree), 'files': 0, 'sha256': ''}}
        path.write_text(json.dumps(pins))
        with mock.patch.object(rmx_ci, 'PINS', path):
            rmx_ci.cmd_record_pins(mock.Mock())
        outside.write_bytes(b'two')
        self.preflight(path)

    def test_preflight_pins_toolchain_trees(self):
        tree = self.d / 'tree'
        (tree / 'bin').mkdir(parents=True)
        (tree / 'bin/cc').write_bytes(b'cc')
        (tree / 'bin/cc').chmod(0o755)
        (tree / 'lib').mkdir()
        (tree / 'lib/a.h').write_bytes(b'header')
        (tree / 'bin/cc-link').symlink_to('cc')
        (tree / 'include').symlink_to('lib')
        path = self.preflight_pins()
        pins = json.loads(path.read_text())
        pins['trees'] = {'tree': {'path': str(tree), 'files': 0, 'sha256': ''}}
        path.write_text(json.dumps(pins))
        with mock.patch.object(rmx_ci, 'PINS', path):
            rmx_ci.cmd_record_pins(mock.Mock())
        self.preflight(path)
        changes = [
            lambda: (tree / 'lib/a.h').write_bytes(b'Header'),
            lambda: (tree / 'bin/cc').chmod(0o644),
            lambda: ((tree / 'bin/cc-link').unlink(), (tree / 'bin/cc-link').symlink_to('../lib/a.h')),
            lambda: (tree / 'lib/new.h').write_bytes(b''),
            lambda: (tree / 'include').unlink(),
        ]
        saved = path.read_text()
        for change in changes:
            change()
            self.fails(self.preflight, path)
            with mock.patch.object(rmx_ci, 'PINS', path):
                rmx_ci.cmd_record_pins(mock.Mock())
            self.preflight(path)
            self.assertNotEqual(path.read_text(), saved)
            saved = path.read_text()
        tree.rename(self.d / 'moved')
        self.fails(self.preflight, path)

    def test_oem_manifest_lists_only_modules(self):
        self.preflight_pins()
        rows = rmx_ci.oem_manifest([str(self.d / 'oem')])
        self.assertEqual([r[0] for r in rows], [str(self.d / 'oem') + '/a/m1.ko', str(self.d / 'oem') + '/m2.ko'])

    # --- config byte gate and refresh
    def repo_with_config(self, text):
        (self.d / 'rmx3997/config').mkdir(parents=True)
        (self.d / 'rmx3997/config/production.config').write_text(text)
        (self.d / 'out').mkdir()

    def test_config_gate_is_byte_exact(self):
        self.repo_with_config('CONFIG_A=y\n')
        with mock.patch.object(rmx_ci, 'REPO', self.d):
            (self.d / 'out/.config').write_text('CONFIG_A=y\n')
            rmx_ci.cmd_config(mock.Mock(out=str(self.d / 'out')))
            (self.d / 'out/.config').write_text('CONFIG_A=y\n\n')
            self.fails(rmx_ci.cmd_config, mock.Mock(out=str(self.d / 'out')))
            (self.d / 'out/.config').write_text('CONFIG_A=m\n')
            self.fails(rmx_ci.cmd_config, mock.Mock(out=str(self.d / 'out')))

    def test_refresh_config_accepts_only_new_symbols(self):
        old = 'CONFIG_A=y\n# CONFIG_B is not set\n'
        self.repo_with_config(old)
        cfg = self.d / 'rmx3997/config/production.config'
        with mock.patch.object(rmx_ci, 'REPO', self.d):
            (self.d / 'out/.config').write_text('CONFIG_A=y\nCONFIG_B=y\n')
            self.fails(rmx_ci.cmd_refresh_config, mock.Mock(out=str(self.d / 'out')))
            self.assertEqual(cfg.read_text(), old)
            (self.d / 'out/.config').write_text('CONFIG_A=y\n')
            self.fails(rmx_ci.cmd_refresh_config, mock.Mock(out=str(self.d / 'out')))
            self.assertEqual(cfg.read_text(), old)
            (self.d / 'out/.config').write_text(old + 'CONFIG_C=m\n')
            rmx_ci.cmd_refresh_config(mock.Mock(out=str(self.d / 'out')))
            self.assertEqual(cfg.read_text(), old + 'CONFIG_C=m\n')

    # --- acceptance invariants
    def accept_stage(self, config='CONFIG_REQ=y\n',
                     image=b'kernel\0' + b'\0'.join(rmx_ci.DYNAMIC_MANAGER_MARKERS + (rmx_ci.FORK_MANAGER_HASH, b'')),
                     symbols=('needed',)):
        out = self.d / 'stage/out'
        (out / 'arch/arm64/boot').mkdir(parents=True, exist_ok=True)
        (out / '.config').write_text(config)
        (out / 'arch/arm64/boot/Image').write_bytes(image)
        (out / 'System.map').write_text(''.join('ffff000000000000 T %s\n' % s for s in symbols))
        return self.d / 'stage'

    def accept(self, stage, crc='PASS', layout='PASS'):
        pins = {'required_config': ['CONFIG_REQ=y'], 'forbidden_config': ['CONFIG_BAD=y'],
                'required_symbols': ['needed'], 'oem_modules': {}}
        packager = mock.Mock(inspect=mock.Mock(return_value={'release': '5.15.1-test'}))
        with mock.patch.object(rmx_ci, 'load_pins', return_value=pins), \
                mock.patch.object(rmx_ci, 'load_packager', return_value=packager), \
                mock.patch.object(rmx_ci, 'oem_crc_gate', return_value={'status': crc, 'crc_mismatches': []}), \
                mock.patch.object(rmx_ci, 'layout_gate', return_value={'status': layout, 'failures': []}), \
                mock.patch.object(rmx_ci, 'host_markers', return_value=[b'/home/builder/']):
            rmx_ci.cmd_accept(mock.Mock(stage=str(stage)))

    def test_accept_passes_and_records(self):
        stage = self.accept_stage()
        self.accept(stage)
        rec = json.loads((stage / 'acceptance.json').read_text())
        self.assertEqual((rec['config_invariants'], rec['host_paths_in_Image'], rec['dynamic_manager_in_Image'],
                          rec['fork_manager_in_Image']), ('PASS', 0, 'PASS', 'PASS'))

    def test_accept_fails_on_missing_required_config(self):
        self.fails(self.accept, self.accept_stage(config='CONFIG_OTHER=y\n'))

    def test_accept_fails_on_forbidden_config(self):
        self.fails(self.accept, self.accept_stage(config='CONFIG_REQ=y\nCONFIG_BAD=y\n'))

    def test_accept_fails_on_host_path_in_image(self):
        self.fails(self.accept, self.accept_stage(image=b'x/home/builder/src/y'))

    def test_accept_fails_without_the_dynamic_manager(self):
        # BakaSU once built feature/dynamic_manager.o only with multi-manager support
        for image in (b'kernel', b'kernel\0' + rmx_ci.DYNAMIC_MANAGER_MARKERS[0]):
            with self.subTest(image=image):
                self.fails(self.accept, self.accept_stage(image=image))
                self.assertFalse((self.d / 'stage/acceptance.json').exists())

    def test_accept_fails_without_the_fork_manager_signature(self):
        dm = b'kernel\0' + b'\0'.join(rmx_ci.DYNAMIC_MANAGER_MARKERS) + b'\0'
        for image in (dm, dm + rmx_ci.FORK_MANAGER_HASH + b'0\0', dm + rmx_ci.FORK_MANAGER_HASH[:40]):
            with self.subTest(image=image):
                self.fails(self.accept, self.accept_stage(image=image))
                self.assertFalse((self.d / 'stage/acceptance.json').exists())

    def test_accept_fails_on_missing_symbol(self):
        self.fails(self.accept, self.accept_stage(symbols=('other',)))

    def test_accept_fails_on_crc_or_layout_gate(self):
        self.fails(self.accept, self.accept_stage(), 'FAIL', 'PASS')
        self.fails(self.accept, self.accept_stage(), 'PASS', 'FAIL')
        self.assertFalse((self.d / 'stage/acceptance.json').exists())

    # --- OEM module CRC gate
    def crc_gate(self, versions, known=()):
        oem = self.d / 'oem'
        oem.mkdir()
        for name in versions:
            (oem / name).write_bytes(b'')
        out = self.d / 'out'
        out.mkdir()
        (out / 'Module.symvers').write_text(
            '0x00000011\tcore_sym\tvmlinux\tEXPORT_SYMBOL\t\n'
            '0x00000022\tmod_sym\tdrivers/gki_mod\tEXPORT_SYMBOL_GPL\t\n')
        pins = {'oem_modules': {'dirs': [str(oem)], 'known_unresolved': [list(k) for k in known]}}
        with mock.patch.object(rmx_ci, 'read_versions', lambda ko: versions[ko.name]):
            return rmx_ci.oem_crc_gate(out, pins)

    def test_crc_gate_passes_matching_imports(self):
        g = self.crc_gate({'a.ko': ({'core_sym': 0x11, 'mod_sym': 0x22, 'oem_sym': 0x99}, set()),
                           'b.ko': ({}, {'oem_sym'})})
        self.assertEqual((g['status'], g['imports_checked'], g['crc_mismatches']), ('PASS', 3, []))

    def test_crc_gate_fails_on_vmlinux_mismatch(self):
        g = self.crc_gate({'a.ko': ({'core_sym': 0x12}, set())})
        self.assertEqual((g['status'], g['crc_mismatches']), ('FAIL', [['a.ko', 'core_sym']]))

    def test_crc_gate_fails_on_module_mismatch(self):
        g = self.crc_gate({'a.ko': ({'mod_sym': 0x23}, set())})
        self.assertEqual(g['status'], 'FAIL')

    def test_crc_gate_unresolved_must_equal_known(self):
        versions = {'a.ko': ({'gone_sym': 1}, set())}
        root = self.d
        self.d = root / 'unknown'
        self.d.mkdir()
        self.assertEqual(self.crc_gate(versions)['status'], 'FAIL')
        self.d = root / 'known'
        self.d.mkdir()
        self.assertEqual(self.crc_gate(versions, [('a.ko', 'gone_sym')])['status'], 'PASS')

    # --- struct layout gate
    @staticmethod
    def task(*extra):
        members = [['android_kabi_reserved%d' % i, 512 + 64 * i, 0, 8, 'u64'] for i in range(1, 9)] + list(extra)
        return [{'size': 1200, 'members': members}]

    def test_guard_slots_are_reserved4_to_8(self):
        for slot in range(1, 9):
            hits = rmx_ci.guard_slot_overlaps(self.task(['sysvsem', 512 + 64 * slot, 0, 8, 'struct x']))
            self.assertEqual(bool(hits), slot >= 4, slot)
        self.assertEqual(rmx_ci.guard_slot_overlaps(self.task(['flag', 512 + 64 * 4 + 3, 1, 0, 'u8'])),
                         ['flag overlaps android_kabi_reserved4'])

    def test_member_changes_names_each_move(self):
        old = [{'size': 16, 'members': [['a', 0, 0, 8, 'long'], ['b', 64, 0, 8, 'long']]}]
        new = [{'size': 16, 'members': [['a', 0, 0, 8, 'long'], ['c', 64, 3, 0, 'u8']]}]
        # b and c share offset 8, so their relative order is not part of the contract.
        self.assertEqual(sorted(rmx_ci.member_changes(old, new)), ['b: @8+8 long -> absent', 'c: absent -> @8+3b u8'])

    def layout(self, stock, built, approved=None):
        path = self.d / 'layout-approved.json'
        path.write_text(json.dumps(approved or {'changed': {}, 'removed': []}))
        pins = {'files': {'stock_btf': {'path': str(self.d / 'stock.btf')}}}
        with mock.patch.object(rmx_ci, 'LAYOUT_APPROVED', path), \
                mock.patch.object(rmx_ci, 'built_btf', return_value=self.d / 'built.btf'), \
                mock.patch.object(rmx_ci, 'btf_layouts',
                                  lambda p: stock if Path(p).name == 'stock.btf' else built):
            return rmx_ci.layout_gate(self.d / 'Image', self.d, pins)

    def test_layout_gate_identical_passes(self):
        lay = {'task_struct': self.task(), 'x': [{'size': 8, 'members': [['a', 0, 0, 8, 'long']]}]}
        g = self.layout(lay, lay)
        self.assertEqual((g['status'], g['identical']), ('PASS', 2))

    def test_layout_gate_needs_exact_approval(self):
        stock = {'task_struct': self.task(), 'x': [{'size': 8, 'members': [['a', 0, 0, 8, 'long']]}]}
        built = dict(stock, x=[{'size': 16, 'members': [['a', 0, 0, 8, 'long'], ['b', 64, 0, 8, 'long']]}])
        g = self.layout(stock, built)
        self.assertEqual(g['status'], 'FAIL')
        self.assertIn('x: unapproved layout change: b: absent -> @8+8 long', g['failures'])
        ok = {'changed': {'x': {'sha256': rmx_ci.layout_digest(built['x'])}}, 'removed': []}
        self.assertEqual(self.layout(stock, built, ok)['status'], 'PASS')
        stale = {'changed': {'x': {'sha256': '0' * 64}}, 'removed': []}
        self.assertEqual(self.layout(stock, built, stale)['status'], 'FAIL')

    def test_layout_gate_removed_struct_needs_approval(self):
        stock = {'task_struct': self.task(), 'gone': [{'size': 8, 'members': []}]}
        built = {'task_struct': self.task()}
        self.assertEqual(self.layout(stock, built)['status'], 'FAIL')
        self.assertEqual(self.layout(stock, built, {'changed': {}, 'removed': ['gone']})['status'], 'PASS')

    def test_layout_gate_fails_on_guard_slot_overlap(self):
        stock = {'task_struct': self.task()}
        built = {'task_struct': self.task(['ipc', 512 + 64 * 6, 0, 8, 'struct x'])}
        ok = {'changed': {'task_struct': {'sha256': rmx_ci.layout_digest(built['task_struct'])}}, 'removed': []}
        g = self.layout(stock, built, ok)
        self.assertEqual((g['status'], g['guard_slot_overlaps']),
                         ('FAIL', ['ipc overlaps android_kabi_reserved6']))

    def test_btf_from_image_finds_the_blob(self):
        types, strings = b'T' * 64, b'\0' + b's' * 1000064
        header = struct.pack('<HBBIIIII', 0xeb9f, 1, 0, 24, 0, len(types), len(types), len(strings))
        blob = header + types + strings
        # A decoy header with a too small string section is skipped.
        decoy = struct.pack('<HBBIIIII', 0xeb9f, 1, 0, 24, 0, 8, 8, 16)
        image = b'\0' * 100 + decoy + b'\0' * 50 + blob + b'tail'
        self.assertEqual(rmx_ci.btf_from_image(image), blob)
        self.fails(rmx_ci.btf_from_image, b'\0' * 4096)


class KallsymsSymbolHide(unittest.TestCase):
    """scripts/kallsyms.c --ksu-susfs-symbol-hide drops the KernelSU and SUSFS names on its
    lists from the table it writes and keeps every other symbol. The host-built tool is run
    on a symbol list that holds the root-manager names next to stock look-alikes, and the
    table it writes is decoded."""
    SRC = CI.parents[1] / 'scripts/kallsyms.c'

    # the range symbols kallsyms needs: first and last of the text and the inittext range
    RANGES = (('T', '_stext'), ('T', '_etext'), ('T', '_sinittext'), ('T', '_einittext'))
    # BakaSU names the lists did not carry, with the compiler variants a linked image shows
    ROOT_MANAGER = (
        ('T', '__initstub__kmod_kernelsu__758_352_kernelsu_init6'),
        ('t', '__initstub__kmod_kernelsu__758_352_kernelsu_init6.cfi'),
        ('d', '__param_string_block_modules'),
        ('b', 'access_write'),
        ('d', 'cached_zygote_next_sid'),
        ('d', 'cfi_suffix'),
        ('b', 'context_struct_compute_av_fn'),
        ('t', 'crown_manager'),
        ('t', 'detect_conflict_thread'),
        ('t', 'detect_conflict_thread.cfi_jt'),
        ('t', 'do_dynamic_manager'),
        ('t', 'do_dynamic_manager.cfi_jt'),
        ('t', 'do_get_full_version'),
        ('t', 'do_get_full_version.cfi_jt'),
        ('t', 'do_get_hook_type'),
        ('t', 'do_get_hook_type.cfi_jt'),
        ('t', 'do_get_kernel_patch_implement'),
        ('t', 'do_get_kernel_patch_implement.cfi_jt'),
        ('t', 'do_get_managers'),
        ('t', 'do_get_managers.cfi_jt'),
        ('T', 'do_ksu_load_allow_list'),
        ('t', 'do_ksu_load_allow_list.cfi_jt'),
        ('T', 'do_track_throne'),
        ('t', 'do_track_throne.cfi_jt'),
        ('d', 'dynamic_manager'),
        ('T', 'get_pkg_from_apk_path'),
        ('t', 'has_v1_signature_file'),
        ('B', 'init_session_keyring'),
        ('t', 'is_ksud_exists'),
        ('T', 'is_manager'),
        ('b', 'kallsyms_on_each_symbol_fn'),
        ('B', 'kernel_patch_type'),
        ('b', 'ksuflags_override'),
        ('b', 'ksuver_override'),
        ('t', 'manage_try_umount'),
        ('t', 'manage_try_umount.cfi_jt'),
        ('t', 'my_write_access'),
        ('t', 'my_write_access.cfi_jt'),
        ('b', 'orig_access_write'),
        ('T', 'phys_from_virt'),
        ('t', 'release_perm_data'),
        ('t', 'release_perm_data.cfi_jt'),
        ('T', 'scan_call_to'),
        ('t', 'security_compute_av_user_with_policy'),
        ('t', 'security_context_to_sid_with_policy'),
        ('b', 'security_dump_masked_av_fn'),
        ('t', 'security_sid_to_context_with_policy'),
        ('b', 'selinux_write_op'),
        ('T', 'setup_ksu_cred_selinux'),
        ('T', 'setup_ksu_cred_session_keyring'),
        ('t', 'stop_init_rc_hook'),
        ('b', 'symbol_region'),
        # added by BakaSU 1f6ce6e5
        ('b', 'audit_log_n_untrustedstring_fn'),
        ('b', 'cap_capable_fn'),
        ('t', 'default_uid_policy_umount'),
        ('t', 'free_tp_probes'),
        ('t', 'init_tp_probes'),
        ('t', 'is_volumeup_enough'),
        ('b', 'pending_changes'),
        ('t', 'remove_tp_probes'),
        ('b', 'security_validate_transition_fn'),
        ('t', 'set_syscall_tracepoint'),
        ('t', 'start_tp_tracking'),
        ('b', 'sys_enter_registered'),
        ('t', 'tp_change_begin'),
        ('t', 'tp_change_begin.cfi_jt'),
        ('t', 'tp_change_end'),
        ('t', 'tp_change_end.cfi_jt'),
        ('b', 'tp_probes'),
        ('b', 'tracking.llvm.4242'),
        ('t', 'uid_policy_allow_su'),
        ('t', 'uid_policy_equal'),
        ('t', 'uid_policy_reader_ready'),
        ('t', 'uid_policy_should_umount'),
        ('t', 'update_marker_mode_locked'),
        # added by BakaSU 5afa8127
        ('T', '__escape_with_root_profile'),
        ('t', '__escape_with_root_profile.cfi_jt'),
        ('b', 'dynamic_manager_changed_scan'),
        ('t', 'run_in_init'),
        ('b', 'scan_count'),
        # older, missed until then
        ('r', 'kAdbd'),
    )
    # names the lists already carried
    ALREADY = (
        ('T', 'ksu_handle_execveat'),
        ('T', 'susfs_init'),
        ('T', '__initcall__kmod_kernelsu__355_187_kernelsu_init6'),
        ('T', 'is_manager_apk'),
        ('T', 'is_ksu_domain'),
        ('T', 'setup_ksu_cred'),
        ('d', 'throne_tracker_mutex'),
        ('T', 'try_umount'),
        ('T', 'is_zygote'),
    )
    # stock symbols a broader rule would drop; the first ones are resolved by name at run time
    STOCK = (
        ('T', 'kallsyms_on_each_symbol'),
        ('d', 'write_op'),
        ('t', 'context_struct_compute_av'),
        ('T', 'security_compute_av_user'),
        ('T', 'security_context_to_sid'),
        ('T', 'security_sid_to_context'),
        ('t', 'sel_write_access'),
        ('T', 'install_session_keyring_to_cred'),
        ('d', '__param_string_nfs4_unique_id'),
        ('T', '__initstub__kmod_kallsyms__540_864_kallsyms_init6'),
        ('t', '__initstub__kmod_kallsyms__540_864_kallsyms_init6.cfi'),
        ('T', '__initstub__kmod_binder__593_7287_binder_init6'),
        ('T', 'setup_arch'),
        ('T', 'setup_per_cpu_areas'),
        ('T', 'do_exit'),
        ('t', 'do_sys_poll'),
        ('t', 'count'),
        ('T', 'strchrnul'),
        ('t', '_copy_from_user'),
        ('t', 'uaccess_ttbr0_enable'),
        ('t', 'uaccess_ttbr0_disable'),
        ('T', 'start_kernel'),
    )

    def symbols(self):
        return self.RANGES[:1] + self.ROOT_MANAGER + self.ALREADY + self.STOCK + self.RANGES[1:]

    def table_names(self, tool, args, symbols):
        """Run the built tool on the symbol list; return the names of the table it writes."""
        text = ''.join('%016x %s %s\n' % (0x100000 + 0x100 * i, t, n) for i, (t, n) in enumerate(symbols))
        r = subprocess.run([str(tool)] + args, input=text, capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        lines = r.stdout.splitlines()
        i = lines.index('kallsyms_token_table:')
        tokens = [l[l.index('"') + 1:l.rindex('"')] for l in lines[i + 1:i + 257]]
        count = int(lines[lines.index('kallsyms_num_syms:') + 1].split()[1])
        names = []
        for l in lines[lines.index('kallsyms_names:') + 1:]:
            if not l.startswith('\t.byte'):
                break
            b = [int(x.strip(','), 16) for x in l.split()[1:]]
            names.append(''.join(tokens[x] for x in b[1:1 + b[0]])[1:])
        self.assertEqual(len(names), count)
        return names

    def build(self, d):
        cc = shutil.which('cc') or shutil.which('gcc') or shutil.which('clang')
        if not cc:
            self.skipTest('no host C compiler')
        tool = Path(d, 'kallsyms')
        r = subprocess.run([cc, '-O2', '-o', str(tool), str(self.SRC)], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)
        return tool

    @unittest.skipUnless(SRC.exists(), 'kernel tree not in this tree')
    def test_root_manager_names_are_dropped_and_stock_names_stay(self):
        self.maxDiff = None
        symbols = self.symbols()
        with tempfile.TemporaryDirectory() as d:
            names = self.table_names(self.build(d), ['--ksu-susfs-symbol-hide'], symbols)
        expected = [n for t, n in symbols if (t, n) in self.RANGES + self.STOCK]
        self.assertEqual(sorted(set(names) - set(expected)), [], 'root-manager names kept in the table')
        self.assertEqual(sorted(set(expected) - set(names)), [], 'stock names dropped from the table')
        self.assertEqual(names, expected)

    @unittest.skipUnless(SRC.exists(), 'kernel tree not in this tree')
    def test_without_the_flag_every_symbol_stays(self):
        symbols = self.symbols()
        with tempfile.TemporaryDirectory() as d:
            names = self.table_names(self.build(d), [], symbols)
        self.assertEqual(names, [n for t, n in symbols])


if __name__ == '__main__':
    unittest.main()

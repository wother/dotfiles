"""Shared helpers for the dotfiles tests. Stdlib only, fully isolated.

Every sandbox lives under $TMPDIR (required), with its own HOME, XDG dirs,
chezmoi source copy/config/cache/state, and fake package-manager commands.
Nothing here touches the real home or runs real sudo/apt.
"""
import errno
import os
import pty
import re
import select
import shutil
import signal
import stat
import subprocess
import tempfile
import time
import unittest

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _find(env_var, name):
    """Explicit override first, then PATH lookup resolved to an absolute path.
    Returns '' when not found (tests then skip)."""
    found = os.environ.get(env_var) or shutil.which(name)
    return os.path.abspath(found) if found else ''


CHEZMOI = _find('CHEZMOI', 'chezmoi')
BASH = _find('TEST_BASH', 'bash')
ZSH = _find('TEST_ZSH', 'zsh')
VIM = _find('TEST_VIM', 'vim')
TMUX = _find('TEST_TMUX', 'tmux')
GIT = _find('TEST_GIT', 'git')


def slurp(path, binary=False):
    with open(path, 'rb' if binary else 'r') as fh:
        return fh.read()
SYSTEM_PATH = '/usr/local/bin:/usr/bin:/bin'

# Prompt texts must match .chezmoi.toml.tmpl exactly (used as --prompt* keys).
P_ROLE = 'Machine preset (personal/work/server)'
P_EDITOR = 'Default editor (nano/vim)'
P_NAME = 'Git commit name'
P_EMAIL = 'Git commit email'
P_PKG = 'Offer optional package install (Debian/Ubuntu apt)'
P_FAV = 'Group favorites: tmux vim nano curl ncdu bat tealdeer'
P_ZSH = 'Group zsh: zsh autosuggestions syntax-highlighting fzf'
P_SEARCH = 'Group search: ripgrep fd fzf jq tree'
P_TROUBLE = 'Group troubleshooting: htop lsof strace dig mtr tcpdump'
P_LINT = 'Group lint/format: shellcheck shfmt yamllint'
P_URL = 'Deployment repo HTTPS URL (blank to skip)'
P_USER = 'HTTP username for that repo (see README)'

SENTINEL = 'SYNTHETIC-SENTINEL-not-a-real-token-7f3a91'


def tmp_root():
    base = os.environ.get('TMPDIR')
    if not base or not os.path.isdir(base):
        raise RuntimeError('TMPDIR must be set to an existing directory for these tests')
    return base


def need(*paths):
    missing = [p for p in paths if not os.path.exists(p)]
    return unittest.skipIf(bool(missing), 'missing: ' + ', '.join(missing))


class Sandbox:
    """Isolated HOME/XDG/chezmoi dirs plus a copy of the repo as chezmoi source."""

    def __init__(self):
        self.root = tempfile.mkdtemp(prefix='dft-', dir=tmp_root())
        os.chmod(self.root, 0o700)
        self.home = self._mk('home')
        self.config = self._mk('config')
        self.cache = self._mk('cache')
        self.state_dir = self._mk('xdgstate')
        self.fakebin = self._mk('fakebin')
        self.logs = self._mk('logs')
        self.src = os.path.join(self.root, 'src')
        shutil.copytree(REPO, self.src, ignore=shutil.ignore_patterns(
            '.git', '__pycache__', 'tests'))
        self.cfg = os.path.join(self.config, 'chezmoi.toml')
        self.persist = os.path.join(self.state_dir, 'chezmoistate.boltdb')

    def _mk(self, name):
        p = os.path.join(self.root, name)
        os.makedirs(p)
        return p

    def cleanup(self):
        shutil.rmtree(self.root, ignore_errors=True)

    def env(self, extra_path=True, **more):
        path = SYSTEM_PATH
        if extra_path:
            path = self.fakebin + ':' + path
        env = {
            'PATH': path, 'HOME': self.home, 'TMPDIR': tmp_root(),
            'XDG_CONFIG_HOME': os.path.join(self.home, '.config'),
            'XDG_CACHE_HOME': os.path.join(self.home, '.cache'),
            'XDG_STATE_HOME': os.path.join(self.home, '.local', 'state'),
            'XDG_DATA_HOME': os.path.join(self.home, '.local', 'share'),
            'TERM': 'xterm-256color', 'LANG': 'C.UTF-8',
            'GIT_CONFIG_NOSYSTEM': '1', 'GIT_TERMINAL_PROMPT': '0',
            'DOTFILES_OS_RELEASE': os.path.join(self.root, 'os-release'),
        }
        env.update(more)
        return env

    def chezmoi(self, *args, answers=None, **envmore):
        argv = [CHEZMOI, '--source', self.src, '--destination', self.home,
                '--config', self.cfg, '--cache', self.cache,
                '--persistent-state', self.persist, '--no-tty', '--no-pager']
        if args and args[0] == 'init':
            argv += ['init', '--config-path', self.cfg, '--promptDefaults']
            for key, value in (answers or {}).items():
                flag = '--promptBool' if isinstance(value, bool) else (
                    '--promptChoice' if key in (P_ROLE, P_EDITOR) else '--promptString')
                pair = '%s=%s' % (key, str(value).lower() if isinstance(value, bool) else value)
                if any(c in pair for c in '",\n'):      # flag values are parsed as CSV
                    pair = '"' + pair.replace('"', '""') + '"'
                argv += [flag, pair]
            argv += list(args[1:])
        else:
            argv += list(args)
        return subprocess.run(argv, env=self.env(**envmore), stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                              text=True, timeout=120, start_new_session=True)

    def init(self, role, **extra):
        answers = {P_ROLE: role, P_EDITOR: extra.pop('editor', 'vim'), P_PKG: extra.pop('pkg', False)}
        answers.update(extra)
        r = self.chezmoi('init', answers=answers)
        if r.returncode != 0:
            raise AssertionError('chezmoi init failed:\n%s\n%s' % (r.stdout, r.stderr))
        return r

    def write_fake(self, name, body):
        path = os.path.join(self.fakebin, name)
        with open(path, 'w') as fh:
            fh.write('#!/usr/bin/env bash\n' + body)
        os.chmod(path, 0o755)

    def fake_apt(self, installed=(), unavailable=(), os_id='debian', refuse_removal=False):
        """Fake sudo/apt-get/apt-cache/dpkg-query that only log; nothing is installed."""
        log = os.path.join(self.logs, 'cmds.log')
        with open(os.path.join(self.root, 'os-release'), 'w') as fh:
            fh.write('ID=%s\nVERSION_ID="13"\n' % os_id)
        inst = ' '.join(installed)
        unav = ' '.join(unavailable)
        # refuse_removal: emulate apt exit 100 when --no-remove is given (conflict needs removal)
        rc = ('case " $* " in *" --no-remove "*) echo "Packages need to be removed but remove is disabled." >&2; exit 100;; esac\n'
              if refuse_removal else '')
        self.write_fake('sudo', 'echo "sudo $*" >> %s\n%sexit 0\n' % (log, rc))
        self.write_fake('apt-get', 'echo "apt-get $*" >> %s\nexit 0\n' % log)
        self.write_fake('apt-cache',
                        'for u in %s; do [ "$2" = "$u" ] && { echo "  Candidate: (none)"; exit 0; }; done\n'
                        'echo "  Candidate: 1.0"\n' % unav)
        self.write_fake('dpkg-query',
                        'for i in %s; do [ "${@: -1}" = "$i" ] && { printf installed; exit 0; }; done\nexit 1\n' % inst)
        return log

    def read(self, rel):
        with open(os.path.join(self.home, rel)) as fh:
            return fh.read()

    def exists(self, rel):
        return os.path.lexists(os.path.join(self.home, rel))


class SandboxCase(unittest.TestCase):
    def setUp(self):
        self.sb = Sandbox()
        self.addCleanup(self.sb.cleanup)


def run_pty(argv, env, script, timeout=30, cwd=None):
    """Run argv on a real pty. script: list of (regex, bytes); wait for the regex in
    NEW output, pause briefly, then send the bytes. Returns (output, exit_code)."""
    pid, fd = pty.fork()
    if pid == 0:
        if cwd:
            os.chdir(cwd)
        os.execve(argv[0], argv, env)
    out = bytearray()
    pending = bytearray()
    steps = list(script)
    start = time.monotonic()
    try:
        while time.monotonic() - start < timeout:
            if not select.select([fd], [], [], 0.1)[0]:
                continue
            try:
                data = os.read(fd, 65536)
            except OSError as e:
                if e.errno == errno.EIO:
                    break
                raise
            if not data:
                break
            out.extend(data)
            pending.extend(data)
            if steps and re.search(steps[0][0].encode(), bytes(pending)):
                time.sleep(0.3)
                os.write(fd, steps.pop(0)[1])
                pending.clear()
    finally:
        try:
            os.close(fd)
        except OSError:
            pass
    status = None
    for _ in range(100):
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            break
        time.sleep(0.1)
    else:
        os.kill(pid, signal.SIGKILL)
        _, status = os.waitpid(pid, 0)
    return bytes(out), os.waitstatus_to_exitcode(status)


BASE_DATA = {'role': 'server', 'identity': 'none', 'desktop': False, 'editor': 'vim',
             'git_name': '', 'git_email': '', 'pkg_manage': False, 'pkg_favorites': False,
             'pkg_zsh': False, 'pkg_search': False, 'pkg_trouble': False, 'pkg_lint': False,
             'server_repo_url': '', 'server_repo_user': ''}


def _toml_str(s):
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"').replace('\n', '\\n') + '"'


def write_config(path, **over):
    """Hand-written chezmoi config (simulates cached/edited init data)."""
    data = dict(BASE_DATA, **over)
    lines = ['[data]']
    for k, v in data.items():
        lines.append('%s = %s' % (k, str(v).lower() if isinstance(v, bool) else _toml_str(v)))
    with open(path, 'w') as fh:
        fh.write('\n'.join(lines) + '\n')


def mode(path):
    return stat.S_IMODE(os.lstat(path).st_mode)

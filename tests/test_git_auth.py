import os
import subprocess
import unittest

from support import (BASH, CHEZMOI, GIT, P_ROLE, P_URL, P_USER, REPO, SENTINEL, SandboxCase, mode,
                     need, run_pty, slurp, write_config)

HELPER = os.path.join(REPO, 'dot_local', 'bin', 'executable_dotfiles-git-auth')
URL = 'https://git.example.test:8443/org/repo.git'
USER = 'deploy-user'
PROMPT = r'input hidden'
GLOBAL_PW = 'SYNTHETIC-GLOBAL-CONFLICT-pw'
GLOBAL_OTHER_PW = 'SYNTHETIC-GLOBAL-OTHER-pw'


@need(BASH, GIT)
class HelperTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.local = os.path.join(self.sb.home, '.local')
        self.state = os.path.join(self.local, 'state/dotfiles')
        self.cred = os.path.join(self.state, 'git-credentials')
        self.conf = os.path.join(self.state, 'git-auth.gitconfig')
        self.argvlog = os.path.join(self.sb.logs, 'argv.log')
        for tool in ('git', 'stty', 'mktemp', 'mv', 'chmod', 'mkdir'):
            self.sb.write_fake(tool, 'printf "%%s\\n" "%s $*" >> %s\nexec /usr/bin/%s "$@"\n'
                               % (tool, self.argvlog, tool))
        # Simulates the managed ~/.gitconfig plus a pre-existing global helper that
        # already knows a DIFFERENT password for the same URL and user.
        self.other = os.path.join(self.sb.home, 'other-store')
        with open(self.other, 'w') as fh:
            fh.write('https://%s:%s@git.example.test:8443/org/repo.git\n' % (USER, GLOBAL_PW))
            fh.write('https://other-user:%s@other.example.test/some/repo.git\n' % GLOBAL_OTHER_PW)
        self.gitconfig = os.path.join(self.sb.home, '.gitconfig')
        with open(self.gitconfig, 'w') as fh:
            fh.write('[credential]\n\thelper = store --file=%s\n[include]\n\tpath = %s\n'
                     % (self.other, self.conf))

    def run_tty(self, url=URL, user=USER, secret=SENTINEL, flags=(), **envmore):
        argv = [BASH, HELPER] + list(flags) + [url, user]
        return run_pty(argv, self.sb.env(**envmore), [(PROMPT, secret.encode() + b'\n')])

    def run_notty(self, url=URL, user=USER, flags=()):
        return subprocess.run([BASH, HELPER] + list(flags) + [url, user], env=self.sb.env(),
                              stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              timeout=30, start_new_session=True)

    def fill(self, url_parts):
        stdin = ''.join('%s=%s\n' % kv for kv in url_parts) + '\n'
        return subprocess.run([GIT, 'credential', 'fill'], input=stdin, env=self.sb.env(),
                              capture_output=True, text=True, timeout=30)

    def target(self):
        return [('protocol', 'https'), ('host', 'git.example.test:8443'), ('path', 'org/repo.git')]

    def test_hidden_input_permissions_and_no_leak(self):
        out, rc = self.run_tty()
        text = out.decode(errors='replace')
        self.assertEqual(rc, 0, text)
        self.assertNotIn(SENTINEL, text)            # not echoed, not printed
        self.assertEqual(mode(self.state), 0o700)
        self.assertEqual(mode(self.cred), 0o600)
        self.assertEqual(slurp(self.cred),
                         'https://%s:%s@git.example.test:8443/org/repo.git\n' % (USER, SENTINEL))
        self.assertNotIn(SENTINEL, slurp(self.argvlog))
        self.assertNotIn(SENTINEL, slurp(self.conf))

    def test_inherited_xtrace_does_not_leak_secret(self):
        out, rc = self.run_tty(SHELLOPTS='xtrace')
        text = out.decode(errors='replace')
        self.assertEqual(rc, 0, text)
        self.assertNotIn(SENTINEL, text)             # terminal output incl. stderr trace
        self.assertNotIn(SENTINEL, slurp(self.argvlog))
        ok = self.fill(self.target())
        self.assertIn('password=' + SENTINEL, ok.stdout)

    def test_scoping_exact_scheme_host_port_path(self):
        self.run_tty()
        ok = self.fill(self.target())
        self.assertEqual(ok.returncode, 0, ok.stderr)
        self.assertIn('password=' + SENTINEL, ok.stdout)
        for parts in (
            [('protocol', 'https'), ('host', 'git.example.test:8443'), ('path', 'org/other.git')],
            [('protocol', 'https'), ('host', 'git.example.test'), ('path', 'org/repo.git')],
            [('protocol', 'https'), ('host', 'git.example.test:9443'), ('path', 'org/repo.git')],
            [('protocol', 'https'), ('host', 'evil.example.test:8443'), ('path', 'org/repo.git')],
            [('protocol', 'http'), ('host', 'git.example.test:8443'), ('path', 'org/repo.git')],
        ):
            bad = self.fill(parts)
            self.assertNotIn(SENTINEL, bad.stdout)

    def test_global_helper_cannot_override_repository_credential(self):
        before = slurp(self.gitconfig)
        before_other = slurp(self.other)
        out, rc = self.run_tty()
        self.assertEqual(rc, 0, out)
        ok = self.fill(self.target())
        self.assertIn('password=' + SENTINEL, ok.stdout)
        self.assertNotIn(GLOBAL_PW, ok.stdout)
        # Global config and store are untouched, and other repos still use the global helper.
        self.assertEqual(slurp(self.gitconfig), before)
        self.assertEqual(slurp(self.other), before_other)
        r = subprocess.run([GIT, 'config', '--global', '--get-all', 'credential.helper'],
                           env=self.sb.env(), capture_output=True, text=True)
        self.assertIn('store --file=' + self.other, r.stdout)
        unrelated = self.fill([('protocol', 'https'), ('host', 'other.example.test'),
                               ('path', 'some/repo.git')])
        self.assertIn('password=' + GLOBAL_OTHER_PW, unrelated.stdout)
        conf = slurp(self.conf)
        self.assertIn('[credential "%s"]' % URL, conf)
        self.assertIn('useHttpPath = true', conf)
        self.assertNotIn('\n[credential]\n', conf)   # no unscoped section

    def test_rejected_inputs_create_nothing(self):
        bad_urls = [
            'https://user:pw@git.example.test/org/repo.git', 'https://user@git.example.test/org/repo.git',
            URL + '?x=1', URL + '#frag', 'http://git.example.test/org/repo.git',
            'ssh://git@git.example.test/org/repo.git', 'git@git.example.test:org/repo.git',
            'ftp://git.example.test/org/repo.git', 'https://git.example.test/org/repo\n.git',
            'https://git.example.test/org/re po.git', 'https://Git.Example.test/org/repo.git',
            'https://git.example.test/org/repo.git/', 'https://git.example.test/org/../repo.git',
            'https://git.example.test:0/org/repo.git', 'https://git.example.test:70000/org/repo.git',
            'https://git.example.test', 'https://git.example.test/', 'https://[::1]/org/repo.git',
            'https://git.example.test//org/repo.git', 'https://git.example.test/org/repo\\x.git', '',
        ]
        for url in bad_urls:
            r = self.run_notty(url=url)
            self.assertEqual(r.returncode, 1, (url, r.stdout, r.stderr))
        for user in ('', 'has space', '-flag', 'x' * 129):
            self.assertEqual(self.run_notty(user=user).returncode, 1, user)
        self.assertFalse(os.path.exists(self.local))

    def test_no_tty_skips_cleanly(self):
        r = self.run_notty()
        self.assertEqual(r.returncode, 75, r.stderr)
        self.assertFalse(os.path.exists(self.cred))

    def test_final_dir_and_file_symlink_defenses(self):
        target = os.path.join(self.sb.root, 'elsewhere')
        os.makedirs(target)
        os.makedirs(os.path.dirname(self.state))
        os.symlink(target, self.state)
        out, rc = self.run_tty()
        self.assertEqual(rc, 1, out)
        self.assertEqual(os.listdir(target), [])
        os.remove(self.state)
        os.makedirs(self.state, mode=0o700)
        victim = os.path.join(self.sb.root, 'victim')
        with open(victim, 'w') as fh:
            fh.write('keep')
        os.symlink(victim, self.cred)
        out, rc = self.run_tty()
        self.assertEqual(rc, 1, out)
        self.assertEqual(slurp(victim), 'keep')

    def test_symlinked_parent_directories_cannot_redirect_writes(self):
        escape = os.path.join(self.sb.root, 'escape')
        os.makedirs(escape)
        os.symlink(escape, self.local)                       # HOME/.local -> escape
        r = self.run_notty()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('symlink', r.stderr)
        out, rc = self.run_tty()
        self.assertEqual(rc, 1, out)
        self.assertEqual(os.listdir(escape), [])
        os.remove(self.local)
        os.makedirs(self.local, mode=0o755)                  # HOME/.local/state -> escape
        os.symlink(escape, os.path.join(self.local, 'state'))
        out, rc = self.run_tty()
        self.assertEqual(rc, 1, out)
        self.assertEqual(os.listdir(escape), [])

    def test_unsafe_parent_writable_is_refused_not_chmodded(self):
        os.makedirs(os.path.join(self.local, 'state'), mode=0o755)
        os.chmod(self.local, 0o777)
        r = self.run_notty()
        self.assertEqual(r.returncode, 1, r.stderr)
        self.assertIn('writable', r.stderr)
        self.assertEqual(mode(self.local), 0o777)            # untouched
        self.assertFalse(os.path.exists(self.state))

    def test_group_writable_own_group_parent_is_accepted(self):
        # chezmoi/mkdir under umask 002 (Debian user-private groups) makes 0775 dirs.
        os.makedirs(os.path.join(self.local, 'state'), mode=0o755)
        os.chmod(self.local, 0o775)
        out, rc = self.run_tty()
        self.assertEqual(rc, 0, out)
        self.assertEqual(mode(self.local), 0o775)            # still untouched

    def test_existing_parents_keep_their_modes(self):
        os.makedirs(os.path.join(self.local, 'state'), mode=0o755)
        os.chmod(self.local, 0o755)
        os.chmod(os.path.join(self.local, 'state'), 0o755)
        out, rc = self.run_tty()
        self.assertEqual(rc, 0, out)
        self.assertEqual(mode(self.local), 0o755)
        self.assertEqual(mode(os.path.join(self.local, 'state')), 0o755)
        self.assertEqual(mode(self.state), 0o700)

    def test_idempotent_and_replacement(self):
        self.run_tty()
        r = self.run_notty(flags=['--if-missing'])       # no terminal needed: already configured
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertIn('already configured', r.stdout)
        new = SENTINEL + '-second'
        out, rc = self.run_tty(secret=new)               # replace without --if-missing
        self.assertEqual(rc, 0, out)
        lines = slurp(self.cred).splitlines()
        self.assertEqual(len(lines), 1)
        self.assertIn(new, lines[0])
        self.assertNotIn(SENTINEL + '@', lines[0])
        self.assertEqual(mode(self.cred), 0o600)
        r = subprocess.run([GIT, 'config', '--file', self.conf, '--get-all', 'credential.%s.helper' % URL],
                           capture_output=True, text=True)
        self.assertEqual(r.stdout.count('store --file='), 1)   # replaced, not accumulated
        # A different repo URL is not "already configured" and replaces the scope.
        other = 'https://git.example.test/org/second.git'
        self.assertEqual(self.run_notty(url=other, flags=['--if-missing']).returncode, 75)

    def test_special_characters_and_spaces_roundtrip_via_git(self):
        for secret in ('p@ss:w/rd%20#?x', 'pass phrase  with spaces ', ' lead'):
            out, rc = self.run_tty(user='me@example.test', secret=secret)
            self.assertEqual(rc, 0, out)
            ok = self.fill(self.target())
            self.assertIn('password=' + secret + '\n', ok.stdout)
            self.assertIn('username=me@example.test\n', ok.stdout)

    def test_control_characters_in_secret_rejected(self):
        out, rc = run_pty([BASH, HELPER, URL, USER], self.sb.env(),
                          [(PROMPT, b'abc\x16\x09def\n')])      # Ctrl-V TAB: literal tab
        self.assertEqual(rc, 1, out)
        self.assertFalse(os.path.exists(self.cred))

    def test_empty_input_cancels(self):
        out, rc = run_pty([BASH, HELPER, URL, USER], self.sb.env(), [(PROMPT, b'\n')])
        self.assertEqual(rc, 75, out)
        self.assertFalse(os.path.exists(self.cred))


@need(BASH, CHEZMOI, GIT)
class ChezmoiIntegration(SandboxCase):
    def argv(self):
        sb = self.sb
        return [CHEZMOI, '--source', sb.src, '--destination', sb.home, '--config', sb.cfg,
                '--cache', sb.cache, '--persistent-state', sb.persist, '--no-tty',
                '--no-pager', 'apply', '--force']

    def test_server_apply_prompts_once_and_leaks_nothing(self):
        self.sb.init('server', **{P_URL: URL, P_USER: USER})
        out, rc = run_pty(self.argv(), self.sb.env(), [(PROMPT, SENTINEL.encode() + b'\n')])
        text = out.decode(errors='replace')
        self.assertEqual(rc, 0, text)
        self.assertNotIn(SENTINEL, text)
        cred = os.path.join(self.sb.home, '.local/state/dotfiles/git-credentials')
        self.assertEqual(mode(cred), 0o600)
        # The secret exists in exactly one file under the sandbox: the credential file.
        hits = []
        for d, _, files in os.walk(self.sb.root):
            for f in files:
                p = os.path.join(d, f)
                if not os.path.islink(p) and SENTINEL.encode() in slurp(p, binary=True):
                    hits.append(p)
        self.assertEqual(hits, [cred])
        # Second apply does not prompt again.
        out2, rc2 = run_pty(self.argv(), self.sb.env(), [])
        self.assertEqual(rc2, 0)
        self.assertNotIn('input hidden', out2.decode(errors='replace'))

    def test_server_apply_without_terminal_still_succeeds(self):
        self.sb.init('server', **{P_URL: URL, P_USER: USER})
        r = self.sb.chezmoi('apply', '--force')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('skipped', r.stdout + r.stderr)
        self.assertTrue(self.sb.exists('.bashrc'))

    def test_server_without_url_runs_no_auth_script(self):
        self.sb.init('server')
        r = self.sb.chezmoi('apply', '--force')
        self.assertEqual(r.returncode, 0)
        self.assertNotIn('git-auth', r.stdout + r.stderr)

    def test_init_rejects_newlines_in_repo_settings(self):
        evil = 'https://git.example.test/org/repo.git\n__DOTFILES_URL__\ntouch pwned'
        r = self.sb.chezmoi('init', answers={P_ROLE: 'server', P_URL: evil, P_USER: USER})
        self.assertNotEqual(r.returncode, 0)
        r = self.sb.chezmoi('init', answers={P_ROLE: 'server', P_URL: URL, P_USER: 'a\nb'})
        self.assertNotEqual(r.returncode, 0)
        # Control: the same call with clean values succeeds.
        r = self.sb.chezmoi('init', answers={P_ROLE: 'server', P_URL: URL, P_USER: USER})
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_rendered_script_cannot_execute_hostile_values(self):
        marker = os.path.join(self.sb.root, 'pwned')
        hostile = [
            ('https://git.example.test/$(touch %s)' % marker, 'u'),
            ('https://git.example.test/`touch %s`' % marker, 'u'),
            # Cached values with newlines + heredoc delimiters, as if hand-edited.
            ('https://git.example.test/a\n__DOTFILES_URL__\ntouch %s\n' % marker, 'u'),
            (URL, 'u\n__DOTFILES_USER__\ntouch %s' % marker),
            (URL, "u'; touch %s; '" % marker),
        ]
        for url, user in hostile:
            write_config(self.sb.cfg, role='server', server_repo_url=url, server_repo_user=user)
            r = self.sb.chezmoi('apply', '--force')
            self.assertEqual(r.returncode, 0, (url, user, r.stdout, r.stderr))
            self.assertFalse(os.path.exists(marker), (url, user))
            self.assertFalse(os.path.exists(os.path.join(self.sb.home, '.local/state/dotfiles/git-credentials')))
            # each value renders a different script, so run_onchange re-runs every time


if __name__ == '__main__':
    unittest.main()

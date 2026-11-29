import json
import os
import subprocess
import unittest

from support import (BASH, CHEZMOI, GIT, TMUX, ZSH, P_EMAIL, P_NAME, P_URL, P_USER, P_ROLE,
                     SandboxCase, need, P_FAV, slurp, write_config)


def walk(root):
    out = []
    for d, _, files in os.walk(root):
        for f in files:
            out.append(os.path.relpath(os.path.join(d, f), root))
    return out


@need(CHEZMOI)
class RenderTests(SandboxCase):
    def apply(self):
        r = self.sb.chezmoi('apply', '--force')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)

    def test_personal_defaults_preserved(self):
        self.sb.init('personal')
        self.apply()
        ident = self.sb.read('.config/git/identity')
        self.assertIn('wother@pm.me', ident)
        self.assertIn('wother ronin', ident)
        self.assertTrue(self.sb.exists('.zshrc'))
        self.assertTrue(self.sb.exists('.zshenv'))
        self.assertFalse(self.sb.exists('.local/bin/dotfiles-git-auth'))
        self.assertIn('[include]', self.sb.read('.gitconfig'))
        self.assertNotIn('name =', self.sb.read('.gitconfig'))
        self.assertNotIn('email =', self.sb.read('.gitconfig'))

    def test_prompt_defaults_with_real_chezmoi(self):
        r = subprocess.run([CHEZMOI, '--source', self.sb.src, '--destination', self.sb.home,
                            '--config', self.sb.cfg, '--cache', self.sb.cache,
                            '--persistent-state', self.sb.persist, '--no-tty', 'init',
                            '--config-path', self.sb.cfg, '--promptDefaults'],
                           env=self.sb.env(), stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        cfg = slurp(self.sb.cfg)
        self.assertIn('role = "personal"', cfg)
        self.assertIn('editor = "vim"', cfg)

    def test_work_prompts_for_identity(self):
        self.sb.init('work', **{P_NAME: 'Work Person', P_EMAIL: 'work.person@example.test'})
        self.apply()
        ident = self.sb.read('.config/git/identity')
        self.assertIn('work.person@example.test', ident)
        self.assertNotIn('wother', ident)
        self.assertTrue(self.sb.exists('.zshrc'))

    def test_server_has_no_identity_no_zsh_and_gets_helper(self):
        self.sb.init('server')
        self.apply()
        self.assertFalse(self.sb.exists('.config/git/identity'))
        self.assertNotIn('wother', ''.join(self.sb.read(f) for f in
                                           ('.gitconfig', '.bashrc', '.vimrc', '.tmux.conf')))
        self.assertFalse(self.sb.exists('.zshrc'))
        self.assertFalse(self.sb.exists('.zshenv'))
        helper = os.path.join(self.sb.home, '.local/bin/dotfiles-git-auth')
        self.assertTrue(os.access(helper, os.X_OK))

    def test_server_rerun_removes_stale_identity(self):
        self.sb.init('personal')
        self.apply()
        self.assertTrue(self.sb.exists('.config/git/identity'))
        os.remove(self.sb.cfg)
        self.sb.init('server')
        self.apply()
        self.assertFalse(self.sb.exists('.config/git/identity'))

    def test_selected_editor(self):
        self.sb.init('personal', editor='nano')
        self.apply()
        self.assertIn('for _dotfiles_e in nano vim nano vi', self.sb.read('.config/shell/common.sh'))

    def test_docs_tests_and_obsolete_files_not_deployed(self):
        for role in ('personal', 'server'):
            self.setUp()
            self.sb.init(role)
            self.apply()
            files = walk(self.sb.home)
            for bad in ('README.md', 'tmp.conf', '.vim/.netrwhist', '.vim/plugged/.keep'):
                self.assertNotIn(bad, files)
            self.assertFalse([f for f in files if f.startswith('tests')], files)

    def test_no_z4h_or_hidden_tmux_or_network(self):
        self.sb.init('personal')
        self.apply()
        for rel in ('.zshrc', '.zshenv', '.bashrc', '.config/shell/common.sh'):
            text = self.sb.read(rel)
            for needle in ('z4h', 'zsh4humans', 'start-tmux', 'git clone', 'curl ', 'wget ',
                           'SSH_AUTH_SOCK', 'gvm', 'opencode'):
                self.assertNotIn(needle, text, '%s in %s' % (needle, rel))
        self.assertNotIn('tmux new', self.sb.read('.zshrc'))

    def test_no_secret_fields_in_config(self):
        self.sb.init('server', **{P_URL: 'https://git.example.test/org/repo.git', P_USER: 'deploy'})
        cfg = slurp(self.sb.cfg)
        self.assertIn('server_repo_url = "https://git.example.test/org/repo.git"', cfg)
        for word in ('password', 'token', 'secret'):
            self.assertNotIn(word, cfg.lower())

    def test_package_optionality_in_data(self):
        self.sb.init('personal', pkg=False)
        self.assertIn('pkg_manage = false', slurp(self.sb.cfg))
        self.setUp()
        self.sb.init('personal', pkg=True, **{P_FAV: True})
        self.assertIn('pkg_favorites = true', slurp(self.sb.cfg))

    def check_identity_roundtrip(self, name, email):
        self.apply()
        ident = os.path.join(self.sb.home, '.config/git/identity')
        for key, want in (('user.name', name), ('user.email', email)):
            r = subprocess.run([GIT, 'config', '--file', ident, '--get', key],
                               capture_output=True, text=True)
            self.assertEqual(r.stdout.rstrip('\n'), want, r.stderr)
        r = subprocess.run([GIT, 'config', '--file', ident, '--list'], capture_output=True, text=True)
        self.assertEqual(len(r.stdout.splitlines()), 2, r.stdout)

    def test_identity_with_hash_backslash_and_single_quote_via_prompts(self):
        name = "A 'B' #c \\ d; e"
        email = 'a#b+c@example.test'
        self.sb.init('work', **{P_NAME: name, P_EMAIL: email})
        self.check_identity_roundtrip(name, email)

    def test_identity_with_double_quotes_from_cached_data(self):
        name = 'A "B" #c \\ d \\" e'
        email = 'q"x@example.test'
        write_config(self.sb.cfg, role='work', identity='work', desktop=True,
                     git_name=name, git_email=email)
        self.check_identity_roundtrip(name, email)

    def test_newline_injection_in_identity_is_rejected(self):
        evil = 'x\n[core]\n\tsshCommand = touch pwned'
        r = self.sb.chezmoi('init', answers={P_ROLE: 'work', P_NAME: evil, P_EMAIL: 'a@example.test'})
        self.assertNotEqual(r.returncode, 0)
        # Cached/hand-edited values are rejected at render time too.
        write_config(self.sb.cfg, role='work', identity='work', desktop=True,
                     git_name=evil, git_email='a@example.test')
        r = self.sb.chezmoi('apply', '--force')
        self.assertNotEqual(r.returncode, 0)
        self.assertFalse(self.sb.exists('.config/git/identity'))
        self.assertFalse(os.path.exists('pwned'))

    def test_cached_invalid_role_or_editor_rejected_at_init(self):
        for over in ({'role': 'bogus'}, {'editor': 'emacs'}):
            write_config(self.sb.cfg, **over)
            r = subprocess.run([CHEZMOI, '--source', self.sb.src, '--destination', self.sb.home,
                                '--config', self.sb.cfg, '--cache', self.sb.cache,
                                '--persistent-state', self.sb.persist, '--no-tty', 'init',
                                '--config-path', self.sb.cfg, '--promptDefaults'],
                               env=self.sb.env(), stdin=subprocess.DEVNULL, capture_output=True,
                               text=True, timeout=60)
            self.assertNotEqual(r.returncode, 0, over)

    def test_server_does_not_synthesize_identity(self):
        self.sb.init('server')
        self.apply()
        self.assertEqual(subprocess.run([GIT, 'config', '--global', '--get', 'user.useConfigOnly'],
                                        env=self.sb.env(), capture_output=True, text=True).stdout.strip(),
                         'true')
        r = subprocess.run([GIT, 'var', 'GIT_AUTHOR_IDENT'], env=self.sb.env(),
                           capture_output=True, text=True)
        self.assertNotEqual(r.returncode, 0, r.stdout)

    def test_zsh_group_default_includes_fzf_prompt(self):
        self.assertIn('syntax-highlighting fzf', slurp(os.path.join(self.sb.src, '.chezmoi.toml.tmpl')))


@need(BASH, ZSH, CHEZMOI)
class StartupTests(SandboxCase):
    def setUp(self):
        super().setUp()
        self.sb.init('personal')
        r = self.sb.chezmoi('apply', '--force')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.net = os.path.join(self.sb.logs, 'net.log')
        for name in ('curl', 'wget', 'git', 'ssh', 'tmux', 'sudo', 'apt-get', 'nc'):
            self.sb.write_fake(name, 'echo "%s $*" >> %s\n' % (name, self.net))

    def test_syntax(self):
        h = self.sb.home
        for sh, files in ((BASH, ['.bashrc', '.config/shell/common.sh']),
                          (ZSH, ['.zshrc', '.zshenv', '.config/shell/common.sh'])):
            for f in files:
                r = subprocess.run([sh, '-n', os.path.join(h, f)], capture_output=True, text=True)
                self.assertEqual(r.returncode, 0, f + r.stderr)

    def _start(self, argv, **env):
        r = subprocess.run(argv, env=self.sb.env(**env), stdin=subprocess.DEVNULL,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertFalse(os.path.exists(self.net), 'startup ran network/tmux/sudo command: ' +
                         (slurp(self.net) if os.path.exists(self.net) else ''))
        return r

    def test_bash_startup_is_quiet_and_local(self):
        r = self._start([BASH, '--noprofile', '--rcfile', os.path.join(self.sb.home, '.bashrc'),
                         '-i', '-c', 'echo "EDITOR=$EDITOR"; alias ta; echo "$PS1"'])
        self.assertIn('EDITOR=vim', r.stdout)
        self.assertIn('tmux new-session -A -s main', r.stdout)
        self.assertIn('\\u@\\h', r.stdout)

    def test_zsh_startup_is_quiet_and_local(self):
        r = self._start([ZSH, '-i', '-c', 'print -r -- "EDITOR=$EDITOR"; print -r -- "$PROMPT"'],
                        ZDOTDIR=self.sb.home)
        self.assertIn('EDITOR=vim', r.stdout)
        self.assertIn('%n@%m', r.stdout)

    def test_zsh_missing_optional_plugins_is_fine(self):
        r = self._start([ZSH, '-i', '-c', 'true'], ZDOTDIR=self.sb.home)
        self.assertNotIn('no such file', (r.stdout + r.stderr).lower())

    def test_server_bashrc_without_optional_tools(self):
        r = self._start([BASH, '--noprofile', '--rcfile', os.path.join(self.sb.home, '.bashrc'),
                         '-i', '-c', 'true'], PATH='/usr/bin:/bin')
        self.assertEqual(r.stderr.count('command not found'), 0)


@need(TMUX, CHEZMOI)
class TmuxTests(SandboxCase):
    def test_config_parses_and_has_no_plugins(self):
        self.sb.init('personal')
        self.assertEqual(self.sb.chezmoi('apply', '--force').returncode, 0)
        conf = os.path.join(self.sb.home, '.tmux.conf')
        text = slurp(conf)
        for bad in ('@plugin', 'tpm', 'powerline', 'resurrect', 'continuum', 'run '):
            self.assertNotIn(bad, text)
        sock = os.path.join(self.sb.root, 't.sock')
        env = self.sb.env(TMUX_TMPDIR=self.sb.root)
        env.pop('TMUX', None)
        base = [TMUX, '-S', sock]
        try:
            r = subprocess.run(base + ['-f', '/dev/null', 'new-session', '-d', '-s', 't', 'sleep 60'],
                               env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual(r.returncode, 0, r.stderr)
            r = subprocess.run(base + ['source-file', conf], env=env, capture_output=True,
                               text=True, timeout=20)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            r = subprocess.run(base + ['show-options', '-g', 'history-limit'], env=env,
                               capture_output=True, text=True, timeout=20)
            self.assertIn('50000', r.stdout)
            r = subprocess.run(base + ['show-options', '-sg', 'escape-time'], env=env,
                               capture_output=True, text=True, timeout=20)
            self.assertIn('10', r.stdout)
        finally:
            subprocess.run(base + ['kill-server'], env=env, capture_output=True, timeout=10)


if __name__ == '__main__':
    unittest.main()

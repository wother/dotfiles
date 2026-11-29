import os
import subprocess
import unittest

from support import CHEZMOI, P_FAV, P_SEARCH, P_TROUBLE, SandboxCase, need, run_pty, slurp


@need(CHEZMOI)
class PackageTests(SandboxCase):
    def argv(self):
        sb = self.sb
        return [CHEZMOI, '--source', sb.src, '--destination', sb.home, '--config', sb.cfg,
                '--cache', sb.cache, '--persistent-state', sb.persist, '--no-tty',
                '--no-pager', 'apply', '--force']

    def setup_role(self, **kw):
        self.sb.init('personal', pkg=True, **{P_FAV: True}, **kw)

    def log(self, path):
        return slurp(path) if os.path.exists(path) else ''

    def test_approve_runs_fake_sudo_with_plan(self):
        log = self.sb.fake_apt(installed=['nano', 'curl'], unavailable=['tealdeer'])
        self.setup_role()
        out, rc = run_pty(self.argv(), self.sb.env(), [(r'install these with sudo\? \[y/N\]', b'y\n')])
        text = out.decode(errors='replace')
        self.assertEqual(rc, 0, text)
        self.assertIn('already installed: nano curl', text)
        self.assertIn('unavailable on this release (skipped): tealdeer', text)
        logged = self.log(log)
        self.assertIn('sudo apt-get install -y --no-remove tmux vim ncdu bat zsh zsh-autosuggestions '
                      'zsh-syntax-highlighting fzf', logged)
        self.assertIn('plan: sudo apt-get install -y --no-remove tmux', text)
        self.assertNotIn('tealdeer', logged)
        self.assertTrue(self.sb.exists('.zshrc'), 'dotfiles apply even when packages run')

    def test_fzf_deduplicated_when_search_group_also_selected(self):
        log = self.sb.fake_apt()
        self.setup_role(**{P_SEARCH: True})
        out, rc = run_pty(self.argv(), self.sb.env(), [(r'\[y/N\]', b'y\n')])
        self.assertEqual(rc, 0, out.decode(errors='replace'))
        logged = self.log(log)
        self.assertEqual(logged.split().count('fzf'), 1, logged)
        self.assertIn('ripgrep', logged)

    def test_installed_full_mtr_is_preserved(self):
        log = self.sb.fake_apt(installed=['mtr'])
        self.setup_role(**{P_TROUBLE: True})
        out, rc = run_pty(self.argv(), self.sb.env(), [(r'\[y/N\]', b'y\n')])
        text = out.decode(errors='replace')
        self.assertEqual(rc, 0, text)
        self.assertIn('already installed: mtr', text)
        logged = self.log(log)
        self.assertNotIn('mtr-tiny', logged)
        self.assertNotIn('mtr-tiny', text)
        self.assertIn('htop', logged)

    def test_mtr_tiny_requested_when_full_mtr_absent(self):
        log = self.sb.fake_apt()
        self.setup_role(**{P_TROUBLE: True})
        out, rc = run_pty(self.argv(), self.sb.env(), [(r'\[y/N\]', b'y\n')])
        self.assertEqual(rc, 0, out.decode(errors='replace'))
        self.assertIn('mtr-tiny', self.log(log))

    def test_removal_required_is_refused_and_apply_succeeds(self):
        log = self.sb.fake_apt(refuse_removal=True)
        self.setup_role()
        out, rc = run_pty(self.argv(), self.sb.env(), [(r'\[y/N\]', b'y\n')])
        text = out.decode(errors='replace')
        self.assertEqual(rc, 0, text)
        self.assertIn('--no-remove', self.log(log))
        self.assertIn('apt-get failed', text)
        self.assertIn('never auto-resolved', text)
        self.assertTrue(self.sb.exists('.zshrc'), 'dotfiles still apply')

    def test_decline_installs_nothing_and_apply_succeeds(self):
        log = self.sb.fake_apt()
        self.setup_role()
        out, rc = run_pty(self.argv(), self.sb.env(), [(r'\[y/N\]', b'n\n')])
        self.assertEqual(rc, 0, out.decode(errors='replace'))
        self.assertIn('declined', out.decode(errors='replace'))
        self.assertEqual(self.log(log), '')
        self.assertTrue(self.sb.exists('.bashrc'))

    def test_no_terminal_skips_cleanly(self):
        log = self.sb.fake_apt()
        self.setup_role()
        r = self.sb.chezmoi('apply', '--force')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('no terminal available', r.stdout + r.stderr)
        self.assertEqual(self.log(log), '')

    def test_unsupported_distro_declines_without_commands(self):
        log = self.sb.fake_apt(os_id='fedora')
        self.setup_role()
        r = self.sb.chezmoi('apply', '--force')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('only supported on Debian/Ubuntu', r.stdout + r.stderr)
        self.assertEqual(self.log(log), '')

    def test_everything_installed_is_idempotent_no_prompt(self):
        log = self.sb.fake_apt(installed='tmux vim nano curl ncdu bat tealdeer zsh '
                               'zsh-autosuggestions zsh-syntax-highlighting fzf'.split())
        self.setup_role()
        r = self.sb.chezmoi('apply', '--force')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertIn('nothing to install', r.stdout + r.stderr)
        self.assertEqual(self.log(log), '')

    def test_declined_packages_do_not_run_script(self):
        log = self.sb.fake_apt()
        self.sb.init('personal', pkg=False)
        r = self.sb.chezmoi('apply', '--force')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.assertNotIn('packages:', r.stdout + r.stderr)
        self.assertEqual(self.log(log), '')

    def test_reapply_does_not_reprompt(self):
        log = self.sb.fake_apt()
        self.setup_role()
        run_pty(self.argv(), self.sb.env(), [(r'\[y/N\]', b'n\n')])
        out, rc = run_pty(self.argv(), self.sb.env(), [])
        self.assertNotIn('[y/N]', out.decode(errors='replace'))


if __name__ == '__main__':
    unittest.main()

import errno
import fcntl
import os
import re
import select
import shlex
import shutil
import signal
import struct
import subprocess
import termios
import time
import unittest
import pty

from support import CHEZMOI, TMUX, VIM, SandboxCase, need, slurp

JSON_IN = '{"a":1,"b":[1,2],"c":{"d":null}}\n'
YAML_IN = 'services:\n  example:\n    enabled: true\n    note: "preserve spaces"'


@need(VIM, CHEZMOI)
class VimBase(SandboxCase):
    def setUp(self):
        super().setUp()
        self.sb.init('personal')
        r = self.sb.chezmoi('apply', '--force')
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        self.vimrc = os.path.join(self.sb.home, '.vimrc')
        self.work = os.path.join(self.sb.root, 'work')
        os.makedirs(self.work)
        self.tooldir = os.path.join(self.sb.root, 'tools')
        os.makedirs(self.tooldir)

    def tool(self, name, body):
        p = os.path.join(self.tooldir, name)
        with open(p, 'w') as fh:
            fh.write('#!/bin/sh\n' + body)
        os.chmod(p, 0o755)

    def path(self, with_tools=True):
        return (self.tooldir + ':' if with_tools else '') + '/usr/bin:/bin'

    def vim_batch(self, filename, content, commands, path=None, ft=None):
        """Edit a file in batch Ex mode; returns (file_bytes, result_lines)."""
        target = os.path.join(self.work, filename)
        with open(target, 'w') as fh:
            fh.write(content)
        result = os.path.join(self.work, 'result.txt')
        script = os.path.join(self.work, 'script.vim')
        lines = ['edit ' + fnameescape(target)]
        if ft:
            lines.append('setfiletype ' + ft)
        lines += commands
        lines += ['if exists("g:dotfmt_last")',
                  '  call writefile([g:dotfmt_last.result, g:dotfmt_last.message], %s)' % q(result),
                  'endif', 'qa!']
        with open(script, 'w') as fh:
            fh.write('\n'.join(lines) + '\n')
        env = self.sb.env(extra_path=False, PATH=path or self.path())
        r = subprocess.run([VIM, '-N', '-u', self.vimrc, '-i', 'NONE', '-n', '-es', '-S', script],
                           env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
        with open(target) as fh:
            data = fh.read()
        res = slurp(result).splitlines() if os.path.exists(result) else []
        return data, res


def q(s):
    return "'" + s.replace("'", "''") + "'"


def fnameescape(s):
    return re.sub(r'([ \\|"#%$\[\]{}*?<>()&;`\'])', r'\\\1', s)


class FormatTests(VimBase):
    def test_json_with_real_jq(self):
        if not shutil.which('jq', path='/usr/bin:/bin'):
            self.skipTest('jq not installed')
        data, res = self.vim_batch('a.json', JSON_IN, ['FormatDocument', 'write'], path='/usr/bin:/bin')
        self.assertEqual(res[0], 'formatted', res)
        self.assertIn('  "a": 1,', data)
        self.assertIn('    "d": null', data)

    def test_json_invalid_leaves_buffer_unchanged(self):
        if not shutil.which('jq', path='/usr/bin:/bin'):
            self.skipTest('jq not installed')
        bad = '{"a": 1,,}\n'
        data, res = self.vim_batch('bad.json', bad, ['FormatDocument', 'write'], path='/usr/bin:/bin')
        self.assertEqual(res[0], 'error', res)
        self.assertEqual(data, bad)
        self.assertIn('buffer unchanged', res[1])

    def test_missing_tool_message_and_unchanged(self):
        if shutil.which('yamlfmt', path='/usr/bin:/bin:/usr/local/bin'):
            self.skipTest('yamlfmt really installed')
        data, res = self.vim_batch('a.yaml', YAML_IN + '\n', ['FormatDocument', 'write'],
                                   path='/usr/bin:/bin')
        self.assertEqual(res[0], 'missing', res)
        self.assertIn('yamlfmt not found', res[1])
        self.assertIn('github.com/google/yamlfmt', res[1])
        self.assertEqual(data, YAML_IN + '\n')

    def test_yaml_with_stub_and_no_format_on_save(self):
        self.tool('yamlfmt', 'echo "# formatted"; cat\n')
        data, res = self.vim_batch('a.yaml', 'a: 1\n', ['write'])
        self.assertEqual(data, 'a: 1\n')             # plain save never formats
        data, res = self.vim_batch('a.yaml', 'a: 1\n', ['FormatDocument', 'write'])
        self.assertEqual(res[0], 'formatted', res)
        self.assertEqual(data, '# formatted\na: 1\n')

    def test_tool_error_reports_stderr_and_keeps_buffer(self):
        self.tool('yamlfmt', 'echo boom-on-stderr >&2; echo partial-stdout; exit 3\n')
        data, res = self.vim_batch('a.yaml', 'a: 1\n', ['FormatDocument', 'write'])
        self.assertEqual(res[0], 'error', res)
        self.assertIn('boom-on-stderr', res[1])
        self.assertEqual(data, 'a: 1\n')

    def test_shfmt_args_and_hostile_filename(self):
        argfile = os.path.join(self.sb.root, 'shfmt.args')
        self.tool('shfmt', 'echo "$@" > %s; echo "# shfmt"; cat\n' % shlex.quote(argfile))
        name = 'my file $(touch pwned); `id` \'q\'.sh'
        data, res = self.vim_batch(name, '#!/bin/bash\necho hi\n', ['FormatDocument', 'write'])
        self.assertEqual(res[0], 'formatted', res)
        self.assertTrue(data.startswith('# shfmt\n'))
        self.assertEqual(slurp(argfile).strip(), '-i 4')
        self.assertFalse(os.path.exists(os.path.join(self.work, 'pwned')))
        self.assertFalse(os.path.exists('pwned'))

    def test_undo_restores_original(self):
        self.tool('yamlfmt', 'echo "# formatted"; cat\n')
        data, res = self.vim_batch('a.yaml', 'a: 1\n', ['FormatDocument', 'undo', 'write'])
        self.assertEqual(res[0], 'formatted', res)
        self.assertEqual(data, 'a: 1\n')

    def test_zsh_and_other_filetypes_untouched(self):
        self.tool('shfmt', 'echo "# shfmt"; cat\n')
        data, res = self.vim_batch('z.zsh', 'print hi\n', ['FormatDocument', 'write'], ft='zsh')
        self.assertEqual(res[0], 'unsupported')
        self.assertIn('zsh', res[1])
        self.assertEqual(data, 'print hi\n')
        data, res = self.vim_batch('x.conf', 'a  =  1\n', ['FormatDocument', 'write'], ft='conf')
        self.assertEqual(res[0], 'unsupported')
        self.assertEqual(data, 'a  =  1\n')

    def test_filetype_indentation(self):
        out = os.path.join(self.work, 'opts.txt')
        cmds = ['call writefile([&sw . "," . &et . "," . &ts], %s)' % q(out)]
        for name, ft, want in (('a.yaml', 'yaml', '2,1,2'), ('a.json', 'json', '2,1,2'),
                               ('a.sh', 'sh', '4,1,4'), ('a.txt', 'text', '4,1,4')):
            self.vim_batch(name, 'x\n', cmds, ft=ft)
            self.assertEqual(slurp(out).strip(), want, name)

    def test_no_dependence_on_user_vimrc_or_system_vimrc(self):
        # The explicit -u file is the only vimrc loaded; ~/.vimrc.local is optional.
        data, res = self.vim_batch('a.yaml', 'a: 1\n', ['write'])
        self.assertEqual(data, 'a: 1\n')


@need(VIM, CHEZMOI)
class PasteTests(VimBase):
    def paste(self, term, in_tmux=False):
        target = os.path.join(self.work, 'paste.yaml')
        with open(target, 'wb'):
            pass
        vim = [VIM, '-N', '-u', self.vimrc, '-i', 'NONE', '-n', target]
        env = self.sb.env(extra_path=False, TERM=term, TMUX_TMPDIR=self.sb.root)
        env.pop('TMUX', None)
        cmd = vim
        sock = os.path.join(self.sb.root, 'tm.sock')
        if in_tmux:
            cmd = [TMUX, '-S', sock, '-f', '/dev/null', 'new-session', '-s', 'p', shlex.join(vim)]
            env['TERM'] = 'xterm-256color'
        pid, fd = pty.fork()
        if pid == 0:
            os.execve(cmd[0], cmd, env)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack('HHHH', 30, 100, 0, 0))
        payload = YAML_IN.encode()
        start, sent = time.monotonic(), False
        try:
            while time.monotonic() - start < 10:
                if not sent and time.monotonic() - start > 1.5:
                    os.write(fd, b'i')
                    time.sleep(0.2)
                    os.write(fd, b'\x1b[200~' + payload + b'\x1b[201~')
                    time.sleep(0.3)
                    os.write(fd, b'\x1b:wq\r')
                    sent = True
                if select.select([fd], [], [], 0.1)[0]:
                    try:
                        data = os.read(fd, 65536)
                    except OSError as e:
                        if e.errno == errno.EIO:
                            break
                        raise
                    if not data:
                        break
                    if re.search(rb'\x1b\[>(?:0)?c', data):
                        os.write(fd, b'\x1b[>0;370;0c')
                    if b'\x1b[6n' in data:
                        os.write(fd, b'\x1b[1;1R')
                done, _ = os.waitpid(pid, os.WNOHANG)
                if done:
                    pid = None
                    break
        finally:
            if in_tmux:
                subprocess.run([TMUX, '-S', sock, 'kill-server'], env=env,
                               capture_output=True, timeout=5)
            if pid:
                try:
                    os.killpg(pid, signal.SIGHUP)
                except (ProcessLookupError, PermissionError):
                    pass
                try:
                    os.waitpid(pid, 0)
                except ChildProcessError:
                    pass
            os.close(fd)
        return slurp(target, binary=True)

    def test_xterm_paste_preserved(self):
        self.assertEqual(self.paste('xterm-256color'), YAML_IN.encode() + b'\n')

    def test_tmux_terminal_paste_preserved(self):
        infocmp = shutil.which('infocmp')
        if not infocmp or subprocess.run([infocmp, 'tmux-256color'], capture_output=True).returncode:
            self.skipTest('no tmux-256color terminfo')
        self.assertEqual(self.paste('tmux-256color'), YAML_IN.encode() + b'\n')

    @need(TMUX)
    def test_inside_bare_system_tmux_paste_preserved(self):
        self.assertEqual(self.paste('xterm-256color', in_tmux=True), YAML_IN.encode() + b'\n')


if __name__ == '__main__':
    unittest.main()

# dotfiles

Small chezmoi-managed sysadmin dotfiles: bash everywhere, zsh on desktops,
plain vim/nano/tmux. No frameworks, no plugin managers, no network or install
logic at shell or editor startup.

## Bootstrap

    chezmoi init --apply https://github.com/wother/dotfiles.git

`init` asks (non-secret answers only, stored in `~/.config/chezmoi/chezmoi.toml`):

- **Preset**: `personal` (existing git identity kept), `work` (asks name/email),
  or `server` (no commit identity, bash only, no zsh files).
- **Editor**: nano or vim (falls back to whatever is installed).
- **Packages**: optional groups (below), then a plan and an approval prompt.
- **Server only**: deployment repo HTTPS URL and HTTP username (both optional).

Reconfigure: `chezmoi init --prompt` re-asks everything. Changing package
answers re-runs the package step on the next `chezmoi apply`.

## Profiles

| | personal | work | server |
|---|---|---|---|
| git identity | wother ronin | prompted | none (set `~/.gitconfig.local`) |
| zsh files | yes | yes | no |
| login shell | unchanged; run `chsh` yourself if wanted | same | same |

## Packages (Debian/Ubuntu apt only)

Groups: favorites (tmux vim nano curl ncdu bat tealdeer), zsh (zsh,
autosuggestions, syntax-highlighting, fzf; desktops; fzf is deduplicated if
the search group is also chosen), search (ripgrep fd-find fzf
jq tree), troubleshooting (htop lsof strace bind9-dnsutils mtr-tiny tcpdump),
lint (shellcheck shfmt yamllint).

The script lists what is missing, asks `[y/N]` on the terminal, then runs
`sudo apt-get install -y --no-remove ...` (sudo asks for the password itself).
Conflicts that would require removing an installed package are refused, not
automatically resolved (an installed full `mtr` is kept; `mtr-tiny` is only
requested when it is absent). A failed apt run is reported, the apply still
succeeds. Declined,
no terminal, or non-Debian/Ubuntu systems: nothing runs, the apply still
succeeds, and the plan is printed so you can run it by hand. All configs work
without any of these packages. To retry after declining, change an answer with
`chezmoi init --prompt` or run the printed command.

`yamlfmt` is **not provisioned**: it is not in Debian apt and no pinned,
checksum-verified release is bundled. Install it yourself from
<https://github.com/google/yamlfmt/releases> (verify the checksum) and put it in
`PATH`; until then `:FormatDocument` on YAML says exactly that.

## Server deployment credential

If you give a repository URL and username, `chezmoi apply` runs
`~/.local/bin/dotfiles-git-auth`, which asks for the token with hidden input on
`/dev/tty` (skipped cleanly without a terminal). Choice made explicitly: the
token is kept as a **plaintext file, mode 0600**, in
`~/.local/state/dotfiles/` (mode 0700), outside chezmoi and git. It is
never in remote URLs, init data, scripts, argv or logs. The one exception is
the private credential file itself: Git's credential-store format necessarily
holds an encoded credential URL (`https://user:token@host/...`), and it exists
only in that explicitly approved 0600 file.

- Git is told, via an included file, to use it only for that exact URL
  (`credential.<url>.helper`, `useHttpPath`, `username`). Scheme, host, port and
  path must match: use the same URL form as your remote (e.g. with or
  without `.git`). Inside that URL's section only, an empty `helper` resets the
  list so a global helper cannot answer first; global config is never edited
  and other repositories keep using the global helper.
- Secrets may contain ordinary spaces; control characters (CR/LF/tab) are
  rejected. The helper disables shell tracing so `bash -x` cannot print it.
- `.local`, `.local/state` and the private directory must be real directories
  you own (symlinks are refused; never chmodded). Existing `.local` and
  `.local/state` parents that are world-writable or writable by a foreign group
  are refused. Parents writable by your own primary group are accepted (normal
  with user-private groups and umask 002), so you are trusting every member of
  your primary group: do not use this on a host where that group has untrusted
  members. Git also gets `user.useConfigOnly`, so servers without an identity
  never synthesize one.
- URL rules: `https://` only, lowercase host, optional `:port`, plain path, no
  embedded credentials, query, fragment, spaces or `..`.
- Username examples: GitHub any non-empty name (e.g. `x-access-token`), GitLab
  the deploy/access token's username (or `oauth2`), Gitea your username.
- Re-run to replace: `dotfiles-git-auth <url> <user>`. Applies do not
  re-prompt once configured. Remove: `rm -r ~/.local/state/dotfiles`.
- Then clone explicitly yourself: `git clone <url> <dest>`. Nothing is cloned
  or run automatically.

## Vim

`:FormatDocument` (or `\f`) formats the buffer for YAML (`yamlfmt`), JSON
(`jq`) and sh/bash (`shfmt`). Never on save. Missing tool or tool error leaves
the buffer untouched with a message; one undo step reverts a format. zsh is
unsupported (shfmt/ShellCheck do not handle it). Indent: yaml/json 2, others 4,
spaces. Bracketed paste is enabled natively for screen/tmux terminals.

## tmux

Native config only (no plugins/TPM/restore). `ta` attaches or creates session
`main`. Prefix `|` and `-` split in the current directory; `prefix h/j/k/l` or
Alt-arrows move; status shows `[host:session]`.

## Local overrides (unmanaged, ignored by chezmoi and git)

`~/.config/shell/local.sh`, `~/.bashrc.local`, `~/.zshrc.local`,
`~/.vimrc.local`, `~/.tmux.conf.local`, `~/.gitconfig.local`. Put personal
integrations (SSH_AUTH_SOCK, gvm, opencode, tokens) there, never in this repo.

## Migrating an existing desktop

1. Back up `~/.zshrc`, `~/.zshenv`, `~/.env.zsh` first (do not commit them).
2. Move anything personal (credentials, SSH agent socket, gvm, opencode, the
   removed `py/pip/tf/cs/h` aliases) into `~/.config/shell/local.sh`, mode 0600.
3. `chezmoi init --apply`. The managed `.zshenv` replaces the zsh4humans
   bootstrap; `~/.zsh_history` is kept. Old `~/.cache/zsh4humans` can be deleted.
4. Servers keep their old zsh files untouched (now ignored); they just stop
   being managed.

Rollback: restore the backups and `chezmoi forget` the targets, or
`git checkout` the previous commit of this repo and apply.

## Tests

Stdlib only; real chezmoi, bash, zsh, vim and tmux in isolated sandboxes under
`$TMPDIR` with fake sudo/apt (nothing is installed, the real home is untouched):

    TMPDIR=/path/to/scratch python3 -m unittest discover -s tests -t tests -v

## Obsolete files

The old `tmp.conf`, `dot_vim/dot_netrwhist` and the vim-plug `.keep`
scaffolding are no longer tracked. If copies linger in an existing source
checkout they are listed in both `.gitignore` and `.chezmoiignore`, so they are
never committed or deployed; delete them at leisure.

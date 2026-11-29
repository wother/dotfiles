" Explicit buffer formatter dispatch. Tools: jq (JSON), shfmt (sh), yamlfmt (YAML).
" The buffer is replaced only after a tool succeeds; any failure leaves it untouched.
" The buffer goes to the tool on stdin, so file names never reach a shell.

function! s:Report(result, message) abort
  let g:dotfmt_last = {'result': a:result, 'message': a:message}
  let l:msg = 'FormatDocument: ' . substitute(a:message, '\n', ' ', 'g')
  if a:result ==# 'formatted' || a:result ==# 'unchanged'
    echomsg l:msg
  else
    echohl ErrorMsg | echomsg l:msg | echohl None
  endif
  return a:result
endfunction

function! s:Tool(ft) abort
  let l:sw = max([1, shiftwidth()])
  if a:ft ==# 'json'
    return {'exe': 'jq', 'args': ['--indent', string(min([l:sw, 7])), '.'],
          \ 'hint': 'install jq (Debian/Ubuntu: apt install jq)'}
  elseif a:ft ==# 'sh'
    return {'exe': 'shfmt', 'args': ['-i', string(l:sw)],
          \ 'hint': 'install shfmt (Debian/Ubuntu: apt install shfmt)'}
  elseif a:ft ==# 'yaml'
    return {'exe': 'yamlfmt', 'args': ['-in'],
          \ 'hint': 'install yamlfmt from https://github.com/google/yamlfmt/releases (not in Debian apt) and put it in PATH'}
  endif
  return {}
endfunction

function! dotfmt#Format() abort
  let l:ft = &filetype
  if l:ft ==# 'zsh'
    return s:Report('unsupported', 'zsh is not supported by shfmt or ShellCheck; buffer unchanged')
  endif
  let l:spec = s:Tool(l:ft)
  if empty(l:spec)
    return s:Report('unsupported', 'no formatter for filetype "' . l:ft . '" (supported: json, sh, yaml); buffer unchanged')
  endif
  if !&modifiable
    return s:Report('error', 'buffer is not modifiable')
  endif
  let l:exe = exepath(l:spec.exe)
  if empty(l:exe)
    return s:Report('missing', l:spec.exe . ' not found in PATH: ' . l:spec.hint . '; buffer unchanged')
  endif

  let l:err = tempname()
  let l:argv = map([l:exe] + l:spec.args, 'shellescape(v:val)')
  " $0 is the stderr file, "$@" the exact argv; stderr stays out of the output.
  let l:cmd = 'sh -c ' . shellescape('exec "$@" 2>"$0"') . ' ' . shellescape(l:err) . ' ' . join(l:argv)
  let l:old = getline(1, '$')
  let l:new = systemlist(l:cmd, l:old)
  let l:status = v:shell_error
  let l:errlines = filereadable(l:err) ? readfile(l:err) : []
  call delete(l:err)

  if l:status != 0
    let l:detail = empty(l:errlines) ? join(l:new[0:1], ' ') : join(l:errlines[0:1], ' ')
    return s:Report('error', l:spec.exe . ' failed (exit ' . l:status . '): ' . l:detail . '; buffer unchanged')
  endif
  if empty(l:new) && join(l:old, '') =~# '\S'
    return s:Report('error', l:spec.exe . ' produced no output; buffer unchanged')
  endif
  if l:new ==# l:old
    return s:Report('unchanged', 'already formatted')
  endif

  let l:view = winsaveview()
  if empty(l:new)
    silent keepjumps lockmarks %delete _
  else
    silent keepjumps lockmarks call setline(1, l:new)
    if len(l:new) < line('$')
      silent keepjumps lockmarks execute (len(l:new) + 1) . ',$delete _'
    endif
  endif
  call winrestview(l:view)
  return s:Report('formatted', 'formatted with ' . l:spec.exe)
endfunction

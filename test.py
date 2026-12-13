import json
import os
import subprocess as sp
import tempfile
from pathlib import Path

source = Path(__file__).resolve().parent / 'Sources/engine.py'
tmp = tempfile.TemporaryDirectory()
home = Path(tmp.name).resolve() / 'Test Home'
home.mkdir()
os.chdir(home)
env = {
    'HOME': str(home),
    'PATH': '/usr/bin:/bin',
    'GIT_TERMINAL_PROMPT': '0',
    'GIT_CONFIG_NOSYSTEM': '1',
}
fake = home / 'gh'
fake.write_text('#!/bin/sh\nif [ "$1" = auth ]; then echo dummy; else echo alice; fi\n')
fake.chmod(0o700)
script = home / 'engine.py'
script.write_text(
    source.read_text().replace(
        "git = '/usr/bin/git'", 'gh=' + repr(str(fake)) + "\ngit = '/usr/bin/git'"
    )
)


def run(*args, cwd=home, data='', ok=True, **kw):
    p = sp.run(
        args,
        check=False,
        env={**env, **kw},
        cwd=cwd,
        input=data,
        text=True,
        capture_output=True,
    )
    assert (p.returncode == 0) == ok, (args, p.returncode, p.stderr)
    return p.stdout.strip()


def app(*args, **kw):
    return json.loads(
        run('/usr/bin/python3', '-I', '-B', script, *args, **kw) or 'null'
    )


def git(*args, **kw):
    return run('/usr/bin/git', *args, **kw)


base = home / 'Work space'
base.mkdir()
root = base / 'repo'
outside = home / 'other'
for path in (root, outside):
    git('init', '-q', path)
git('config', '--global', 'user.name', 'Original')
git('config', '--global', 'user.email', 'original@example.org')
git('config', '--global', 'credential.helper', 'store')
git('config', '--global', 'credential.https://github.com.helper', '!false')
initial = (home / '.gitconfig').read_bytes()
local = (root / '.git/config').read_bytes()


def make(title):
    return app(
        'save',
        data=json.dumps(
            {
                'title': title,
                'name': title,
                'login': 'alice',
                'email': title + '@example.org',
                'color': 'x',
                'key': '',
                'owners': 'org,alice',
                'isolated': False,
            }
        ),
    )['id']


a = make('Work')
b = make('Private')
assert (home / '.gitconfig').read_bytes() == initial
app('bind', a, base, '0')


def conf(k, path=root):
    return git('config', k, cwd=path)


assert conf('user.name') == 'Work' and conf('user.name', outside) == 'Original'
assert (root / '.git/config').read_bytes() == local
future = base / 'future'
git('init', '-q', future)
assert conf('user.name', future) == 'Work'
app('bind', b, root, '0')
assert conf('user.name') == 'Private'
app('bind', a, root, '1')
assert conf('user.name') == 'Work'
app('bind', b, root, '1')
assert conf('user.name') == 'Private'
app('unbind', root, '1')
assert (root / '.git/config').read_bytes() == local
app('unbind', root, '0')
assert conf('user.name') == 'Work'
print('PASS folder, nested, future, local, outside, original config')
h = root / '.git/hooks/pre-commit'
h.write_text('#!/bin/sh\ntouch old-hook-ran\n')
h.chmod(0o700)
git('commit', '--allow-empty', '-m', 'ok', cwd=root)
assert (root / 'old-hook-ran').exists()
git(
    'commit',
    '--allow-empty',
    '-m',
    'wrong',
    cwd=root,
    GIT_AUTHOR_EMAIL='other@example.org',
    ok=False,
)
git(
    'commit',
    '--allow-empty',
    '-m',
    'wrong',
    cwd=root,
    GIT_COMMITTER_EMAIL='other@example.org',
    ok=False,
)
print('PASS author, committer, old hook')
args = ['credential', 'fill']
assert 'password=dummy' in git(
    *args, cwd=root, data='url=https://github.com/org/repo.git\n\n'
)
git(*args, cwd=root, data='url=https://github.com/wrong/repo.git\n\n', ok=False)
pre = Path(conf('core.hooksPath')) / 'pre-push'
run(pre, 'origin', 'https://github.com/org/repo.git', cwd=root)
run(pre, 'origin', 'https://github.com/wrong/repo.git', cwd=root, ok=False)
run(pre, 'origin', 'git@github.com:org/repo.git', cwd=root, ok=False)
print('PASS HTTPS helper, blocked owner, push hook protocol')
app('unbind', base, '0')
assert (home / '.gitconfig').read_bytes() == initial
assert (root / '.git/config').read_bytes() == local
assert conf('user.name') == 'Original'
print('PASS byte-for-byte rollback')
linked = base / 'linked'
git('worktree', 'add', '-b', 'test-linked', linked, cwd=root)
app('bind', b, linked, '1')
assert conf('user.name', linked) == 'Private' and conf('user.name') == 'Original'
app('bind', a, root, '1')
assert conf('user.name', linked) == 'Private' and conf('user.name') == 'Work'
app('unbind', root, '1')
app('unbind', linked, '1')
assert (root / '.git/config').read_bytes() == local
print('PASS independent linked worktrees')
ssh = home / 'fake-ssh'
ssh.write_text('#!/bin/sh\necho "Hi alice!" >&2\nexit 1\n')
ssh.chmod(0o700)
script.write_text(script.read_text().replace("'/usr/bin/ssh'", repr(str(ssh))))
key = home / 'test-key'
key.touch()
sid = app(
    'save',
    data=json.dumps(
        {
            'title': 'SSH',
            'name': 'Alice',
            'login': 'alice',
            'email': 'a@example.org',
            'color': 'x',
            'key': str(key),
            'owners': 'org',
            'isolated': False,
        }
    ),
)['id']
git('remote', 'add', 'origin', 'https://github.com/org/demo.git', cwd=root)
app('bind', sid, root, '1')
assert git('remote', 'get-url', 'origin', cwd=root) == 'git@github.com:org/demo.git'
pre = Path(conf('core.hooksPath')) / 'pre-push'
run(pre, 'origin', 'git@github.com:org/demo.git', cwd=root)
run(pre, 'origin', 'git@github.com:other/demo.git', cwd=root, ok=False)
ssh.write_text('#!/bin/sh\necho "Hi someoneelse!" >&2\nexit 1\n')
run(pre, 'origin', 'git@github.com:org/demo.git', cwd=root, ok=False)
app('unbind', root, '1')
assert git('remote', 'get-url', 'origin', cwd=root) == 'https://github.com/org/demo.git'
print('PASS simulated SSH identity, owner and URL restoration')

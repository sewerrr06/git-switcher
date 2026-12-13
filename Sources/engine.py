"""Local Git Switcher configuration and Git entry points. No secrets in state."""

import fcntl
import json
import os
import re
import shlex
import shutil
import stat
import subprocess as sp
import sys
import uuid
from pathlib import Path

os.umask(0o077)
home = Path.home()
base = home / '.git-switcher'
state = base / 'profiles.json'
managed = base / 'folders.gitconfig'
runtime = base / 'engine.py'
globalcfg = home / '.gitconfig'
gh = (
    '/opt/homebrew/bin/gh'
    if Path('/opt/homebrew/bin/gh').exists()
    else '/usr/local/bin/gh'
)
git = '/usr/bin/git'
os.environ['PATH'] = '/usr/bin:/bin:/opt/homebrew/bin:/usr/local/bin:/usr/sbin'
for k in (
    'GH_TOKEN',
    'GITHUB_TOKEN',
    'GH_HOST',
    'GH_CONFIG_DIR',
    'GH_DEBUG',
    'GH_ENTERPRISE_TOKEN',
    'GITHUB_ENTERPRISE_TOKEN',
):
    os.environ.pop(k, None)
os.environ['GH_PROMPT_DISABLED'] = '1'
os.environ['GH_NO_UPDATE_NOTIFIER'] = '1'


def require(b, msg):
    if not b:
        raise ValueError(msg)


def run(*args, cwd=None, check=True, env=None, timeout=20):
    r = sp.run(
        list(map(str, args)),
        check=False,
        cwd=cwd,
        env=env,
        stdin=sp.DEVNULL,
        capture_output=True,
        timeout=timeout,
    )
    if check:
        require(
            not r.returncode,
            'Не вдалося виконати '
            + Path(args[0]).name
            + '. Перевірте доступ і налаштування.',
        )
    return r.stdout.decode(errors='replace').strip() if check else r


def write(path, data, backup=False, expected=None):
    if isinstance(data, str):
        data = data.encode()
    require(
        not path.is_symlink(), 'Символічне посилання на конфігурацію. Зміни скасовано.'
    )
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    lock = Path(str(path) + '.lock')
    with lock.open('xb') as out:
        try:
            if expected is not None:
                require(
                    (path.read_bytes() if path.exists() else b'') == expected,
                    'Конфігурацію змінено іншим процесом.',
                )
            if path.exists():
                if backup:
                    shutil.copyfile(
                        path, base / ('backup-' + path.name + '-' + uuid.uuid4().hex)
                    )
                os.fchmod(out.fileno(), stat.S_IMODE(path.stat().st_mode))
            out.write(data)
            out.flush()
            os.fsync(out.fileno())
            os.replace(lock, path)
        finally:
            if lock.exists():
                lock.unlink()


def quote(x):
    return '"' + str(x).replace('\\', '\\\\').replace('"', '\\"') + '"'


def shell(x):
    return shlex.quote(str(x))


def config(p):
    return base / (p['id'] + '.gitconfig')


def command(mode, p):
    return '/usr/bin/python3 -I -B ' + shell(runtime) + ' ' + mode + ' ' + p['id']


def render(p):
    hookdir = base / p['id']
    hookdir.mkdir(exist_ok=True)
    for h in [
        'applypatch-msg',
        'pre-applypatch',
        'post-applypatch',
        'pre-commit',
        'pre-merge-commit',
        'prepare-commit-msg',
        'commit-msg',
        'post-commit',
        'pre-rebase',
        'post-checkout',
        'post-merge',
        'pre-push',
        'pre-receive',
        'update',
        'proc-receive',
        'post-receive',
        'post-update',
        'reference-transaction',
        'push-to-checkout',
        'pre-auto-gc',
        'post-rewrite',
        'sendemail-validate',
        'fsmonitor-watchman',
        'p4-changelist',
        'p4-prepare-changelist',
        'p4-post-changelist',
        'p4-pre-submit',
        'post-index-change',
    ]:
        if h in ('fsmonitor-watchman', 'proc-receive', 'push-to-checkout'):
            continue
        if h in ('pre-commit', 'prepare-commit-msg', 'pre-push', 'pre-merge-commit'):
            script = 'exec ' + command('hook', p) + ' ' + h + ' "$@"'
        else:
            script = (
                'd=$(/usr/bin/git rev-parse --git-common-dir) || exit 1\nf="$d/hooks/'
                + h
                + '"\nif [ -x "$f" ]; then exec "$f" "$@"; fi\nexit 0'
            )
        write(hookdir / h, '#!/bin/sh\n' + script + '\n')
        (hookdir / h).chmod(0o700)
    data = f"""[user]
    name = {quote(p['name'])}
    email = {quote(p['email'])}
[gitSwitcher]
    profile = {p['id']}
[core]
    hooksPath = {quote(hookdir)}
    sshCommand = {quote(command('ssh', p))}
[credential "https://github.com"]
    helper =
    helper = {quote('!' + command('credential', p))}
    username = {p['login']}
    useHttpPath = true
"""
    if p['key']:
        data += '[url "git@github.com:"]\n    insteadOf = https://github.com/\n'
    else:
        data += '[url "https://github.com/"]\n    insteadOf = git@github.com:\n    insteadOf = ssh://git@github.com/\n'
    write(config(p), data, True)


def include(file, path, add, target=None, previous=None):
    section = (
        '[includeIf ' + quote('gitdir:' + str(target)) + ']' if target else '[include]'
    )
    label = 'Git Switcher ' + (str(target) if target else 'folders')

    def block(which):
        return (
            '# '
            + label
            + '\n'
            + section
            + '\n    path = '
            + quote(which)
            + '\n# End '
            + label
            + '\n'
        ).encode()

    old = file.read_bytes() if file.exists() else b''
    if previous or not add:
        before = block(previous or path)
        require(
            old.count(before) == 1,
            'Конфігурацію змінено вручну. Автоматичне видалення скасовано.',
        )
        new = old.replace(before, block(path) if add else b'')
    else:
        if block(path) in old:
            return
        require(
            ('# ' + label + '\n').encode() not in old, 'Є інша прив’язка Git Switcher.'
        )
        require(
            not old or old.endswith(b'\n'),
            'Конфігурація не завершується переносом рядка.',
        )
        new = old + block(path)
    write(file, new, True, old)


def location(path):
    common = Path(
        run(git, 'rev-parse', '--path-format=absolute', '--git-common-dir', cwd=path)
    ).resolve()
    target = Path(run(git, 'rev-parse', '--absolute-git-dir', cwd=path)).resolve()
    require(
        common.name == '.git'
        and common.parent != home
        and (common / 'config').is_file()
        and (target == common or target.parent == common / 'worktrees')
        and not re.search(r'[?*\[\]\\\n\r]', str(target)),
        'Ця структура Git не підтримується.',
    )
    return common / 'config', target


def folders():
    lines = ''
    for b in sorted(db['bindings'], key=lambda b: len(b['path'])):
        if not b['local']:
            # A worktree's gitdir can be inside the folder while its checkout
            # is outside. Only include linked checkouts physically in scope.
            root = Path(b['path'])
            patterns = [b['path'] + '/**/.git']
            for directory, children, files in os.walk(root):
                children[:] = [
                    child
                    for child in children
                    if child
                    not in (
                        '.git',
                        'node_modules',
                        '.venv',
                        '.cargo',
                        'venv',
                        '__pycache__',
                    )
                ]
                if '.git' not in files:
                    continue
                try:
                    common, target = location(Path(directory))
                except (OSError, ValueError):
                    continue
                if (
                    target.parent == common.parent / 'worktrees'
                    and common.is_relative_to(root)
                ):
                    patterns.append(str(target))
            for pattern in sorted(set(patterns)):
                lines += (
                    '[includeIf '
                    + quote('gitdir:' + pattern)
                    + ']\n    path = '
                    + quote(config(profile(b['id'])))
                    + '\n'
                )
    old = managed.read_bytes() if managed.exists() else b''
    write(managed, lines, True)
    try:
        if lines or managed.name.encode() in (
            globalcfg.read_bytes() if globalcfg.exists() else b''
        ):
            include(globalcfg, managed, bool(lines))
    except Exception:
        write(managed, old)
        raise


def profile(i):
    for p in db['profiles']:
        if p['id'] == i:
            return p
    raise ValueError('Профіль відсутній.')


def repo(path):
    return Path(run(git, 'rev-parse', '--show-toplevel', cwd=path)).resolve()


def effective(path):
    return (
        run(git, 'config', '--get', 'gitSwitcher.profile', cwd=path, check=False)
        .stdout.decode()
        .strip()
    )


def remote(url):
    m = re.fullmatch(
        r'(?:https://github\.com/|git@github\.com:|ssh://git@github\.com/)([\w.-]+)/([\w.-]+)/?',
        url,
        re.ASCII,
    )
    require(
        m and m[1] not in ('.', '..') and m[2] not in ('.', '..'),
        'Дозволено лише стандартні адреси github.com без вбудованих паролів.',
    )
    return m[1].lower(), m[2].removesuffix('.git')


def ownercheck(p, url):
    owner, name = remote(url)
    require(
        owner in p['owners'],
        f'Заблоковано. @{owner} відсутній у дозволених власниках профілю ' + p['title'],
    )
    return owner + '/' + name


def token(p):
    env = os.environ.copy()
    if p.get('isolated'):
        env['GH_CONFIG_DIR'] = str(base / 'login' / '.config/gh')
    t = run(gh, 'auth', 'token', '-h', 'github.com', '-u', p['login'], env=env)
    require(t and not any(c.isspace() for c in t), 'Недійсний токен.')
    env['GH_TOKEN'] = t
    who = run(gh, 'api', '--hostname', 'github.com', 'user', '--jq', '.login', env=env)
    require(who.lower() == p['login'].lower(), 'GitHub повернув інший акаунт.')
    return t


def sshargs(p):
    return [
        '/usr/bin/ssh',
        '-F',
        '/dev/null',
        '-o',
        'IdentitiesOnly=yes',
        '-o',
        'BatchMode=yes',
        '-o',
        'ConnectTimeout=8',
        '-o',
        'StrictHostKeyChecking=yes',
        '-i',
        p['key'],
    ]


def verify(p):
    if p['key']:
        r = run(*sshargs(p), '-T', 'git@github.com', check=False)
        require(
            ('Hi ' + p['login'] + '!').lower()
            in r.stderr.decode(errors='replace').lower(),
            'SSH не підтвердив акаунт. Перевірте ключ, ssh-agent і known_hosts.',
        )
    else:
        token(p)


def auth(p, operation):
    if operation != 'get':
        return
    try:
        fields = dict(
            line.rstrip('\n').split('=', 1) for line in sys.stdin if '=' in line
        )
        require(
            not p['key']
            and fields.get('host') == 'github.com'
            and fields.get('protocol') == 'https',
            'Неправильний протокол.',
        )
        ownercheck(p, 'https://github.com/' + fields.get('path', ''))
        require(
            fields.get('username', p['login']).lower() == p['login'].lower(),
            'Інший логін.',
        )
        print('username=' + p['login'] + '\npassword=' + token(p) + '\n')
    except Exception:
        print('quit=true\n')
        raise


def check_transport(p, url, path):
    ownercheck(p, url)
    require(
        bool(p['key']) == not_https(url),
        'Неправильний протокол. Перевірте вкладені прив’язки та URL.',
    )
    if p['key']:
        require(
            not os.getenv('GIT_SSH_COMMAND')
            and run(git, 'config', 'core.sshCommand', cwd=path) == command('ssh', p),
            'Підміна SSH.',
        )
    else:
        # Reject additional credential helpers after our URL-scoped reset.
        values = run(
            git, 'config', '--get-regexp', r'^credential(\..*)?\.helper$', cwd=path
        ).splitlines()
        relevant = [
            v
            for v in values
            if v.startswith('credential.helper') or 'github.com' in v.split(' ', 1)[0]
        ]
        require(
            relevant
            and relevant[-1]
            == 'credential.https://github.com.helper !' + command('credential', p),
            'Інший credential helper.',
        )


def hook(p, h, args):
    require(effective('.') == p['id'], 'Конфлікт прив’язок.')
    for role in ['GIT_AUTHOR_IDENT', 'GIT_COMMITTER_IDENT'] if h != 'pre-push' else []:
        if (
            role == 'GIT_AUTHOR_IDENT'
            and h == 'prepare-commit-msg'
            and len(args) > 1
            and args[1] == 'commit'
        ):
            continue
        ident = run(git, 'var', role)
        require(
            ident.startswith(p['name'] + ' <' + p['email'] + '> '),
            'Ім’я або email не відповідає профілю ' + p['title'],
        )
    if h == 'pre-push':
        check_transport(p, args[1], '.')
        require(
            run(git, 'var', 'GIT_COMMITTER_IDENT').startswith(
                p['name'] + ' <' + p['email'] + '> '
            ),
            'Ім’я або email не відповідає профілю.',
        )
        verify(p)
    old = Path(run(git, 'rev-parse', '--git-common-dir')) / 'hooks' / h
    if os.access(old, os.X_OK):
        os.execv(old, [str(old), *args])


def not_https(url):
    return not url.startswith('https://')


def save():
    write(state, json.dumps(db, ensure_ascii=False, indent=2), True)


def install():
    if not runtime.exists() or runtime.read_bytes() != Path(__file__).read_bytes():
        write(runtime, Path(__file__).read_bytes(), True)


def validate(p):
    for k in ['name', 'title', 'login', 'email', 'key', 'owners', 'color']:
        require(
            isinstance(p[k], str) and all(c.isprintable() for c in p[k]),
            'Некоректне поле ' + k,
        )
        p[k] = p[k].strip()
    require(
        p['name']
        and p['title']
        and not re.search('[<>]', p['name'])
        and re.fullmatch(r'[^<>\s@]+@[^<>\s@]+', p['email']),
        'Перевірте назву, ім’я та email.',
    )
    p['owners'] = sorted(set(p['owners'].lower().replace(',', ' ').split()))
    require(
        p['owners']
        and all(
            re.fullmatch('[A-Za-z0-9][A-Za-z0-9-]{0,38}', x)
            for x in [p['login'], *p['owners']]
        ),
        'Вкажіть GitHub-логін і дозволених власників через кому.',
    )
    if p['key']:
        key = Path(p['key']).expanduser().resolve()
        require(
            key.is_file() and not key.name.endswith('.pub'), 'Виберіть приватний ключ.'
        )
        p['key'] = str(key)
    verify(p)


def bind(p, path, local):
    require(
        path.is_dir()
        and path != home
        and len(path.parts) > 2
        and not re.search(r'[?*\[\]\\\n\r]', str(path)),
        'Виберіть окрему папку без спецсимволів.',
    )
    if local:
        require(
            repo(path) == path and (path / '.git').exists(),
            'Виберіть корінь звичайного репозиторію.',
        )
    require(not globalcfg.is_symlink(), 'Символічний ~/.gitconfig не підтримується.')
    hooks = (
        run(git, 'config', '--get', 'core.hooksPath', cwd=path, check=False)
        .stdout.decode()
        .strip()
    )
    require(
        not hooks or hooks in [str(base / x['id']) for x in db['profiles']],
        'Є власний core.hooksPath. Зміни скасовано.',
    )
    b = {'id': p['id'], 'path': str(path), 'local': local}
    old = next(
        (x for x in db['bindings'] if x['path'] == str(path) and x['local'] == local),
        None,
    )
    if old == b:
        if not local:
            folders()
        return
    if old:
        db['bindings'].remove(old)
    db['bindings'].append(b)
    if local:
        file, target = location(path)
        include(
            file, config(p), True, target, config(profile(old['id'])) if old else None
        )
    else:
        folders()
    save()


def accounts():
    result = []
    for isolated in [False, True]:
        env = os.environ.copy()
        if isolated:
            if not (base / 'login').exists():
                continue
            env['GH_CONFIG_DIR'] = str(base / 'login' / '.config/gh')
        r = run(gh, 'auth', 'status', '-h', 'github.com', check=False, env=env)
        for status, user in re.findall(
            r'(Logged in to|Failed to log in to) github.com account ([\w-]+)',
            (r.stdout + r.stderr).decode(errors='replace'),
        ):
            result.append(
                {
                    'login': user,
                    'valid': status.startswith('Logged'),
                    'isolated': isolated,
                }
            )
    return result


def main(mode, *args):
    if mode == 'list':
        return db
    if mode == 'accounts':
        return accounts()
    if mode == 'resolve':
        path = Path(args[0]).resolve()
        i = effective(path)
        try:
            root = str(repo(path))
        except ValueError:
            root = ''
        if root == str(home):
            root = ''
            i = ''
        if not root:
            matches = [
                b
                for b in db['bindings']
                if not b['local'] and (str(path) + '/').startswith(b['path'] + '/')
            ]
            if matches:
                i = max(matches, key=lambda b: len(b['path']))['id']
        return {'id': i, 'root': root}
    if mode == 'key':
        path = base / ('github-' + uuid.uuid4().hex)
        run(
            '/usr/bin/ssh-keygen',
            '-t',
            'ed25519',
            '-N',
            '',
            '-C',
            'Git Switcher',
            '-f',
            path,
        )
        return {'path': str(path), 'pub': Path(str(path) + '.pub').read_text()}
    if mode == 'login':
        folder = base / 'login'
        folder.mkdir(exist_ok=True)
        script = base / 'login.command'
        write(
            script,
            '#!/bin/sh\nunset GH_TOKEN GITHUB_TOKEN GH_HOST GH_CONFIG_DIR XDG_CONFIG_HOME GH_PROMPT_DISABLED\nexport HOME='
            + shell(folder)
            + '\nexport GH_CONFIG_DIR="$HOME/.config/gh" GIT_CONFIG_GLOBAL="$HOME/.gitconfig"\nexec '
            + shell(gh)
            + ' auth login -h github.com -w -p https --skip-ssh-key\n',
        )
        script.chmod(0o700)
        return str(script)
    if mode == 'save':
        p = json.load(sys.stdin)
        validate(p)
        if p.get('id'):
            old = profile(p['id'])
            db['profiles'][db['profiles'].index(old)] = p
        else:
            p['id'] = uuid.uuid4().hex
            db['profiles'].append(p)
        install()
        render(p)
        save()
        return p
    if mode == 'unbind':
        b = next(
            b
            for b in db['bindings']
            if b['path'] == args[0] and b['local'] == (args[1] == '1')
        )
        db['bindings'].remove(b)
        if b['local']:
            file, target = location(Path(b['path']))
            include(file, config(profile(b['id'])), False, target)
        else:
            folders()
        save()
        return
    p = profile(args[0])
    if mode == 'credential':
        auth(p, args[1])
        return
    if mode == 'hook':
        hook(p, args[1], args[2:])
        return
    if mode == 'ssh':
        require(p['key'], 'SSH для HTTPS-профілю заблоковано.')
        if '-G' in args:
            sys.exit(1)
        require(args[-2] == 'git@github.com', 'Дозволено лише git@github.com.')
        m = re.fullmatch(
            r"git-(upload|receive|upload-archive)-?pack '?([\w./-]+)'?", args[-1]
        )
        require(m, 'Невідома SSH-команда.')
        ownercheck(p, 'git@github.com:' + m[2].lstrip('/'))
        verify(p)
        cmd = sshargs(p) + args[-2:]
        os.execv(cmd[0], cmd)
    if mode == 'delete':
        require(
            not any(b['id'] == p['id'] for b in db['bindings']),
            'Спочатку зніміть прив’язки.',
        )
        db['profiles'].remove(p)
        save()
        return
    verify(p)
    if mode == 'bind':
        install()
        path = Path(args[1]).resolve()
        local = args[2] == '1'
        bind(p, path, local)
        issues = []
        candidates = [path]
        if not local:
            for depth in ['*/.git', '*/*/.git', '*/*/*/.git']:
                candidates.extend(x.parent for x in path.glob(depth))
        for d in candidates:
            if not (d / '.git').exists():
                continue
            # Inspect the local file directly, without evaluating repository hooks.
            try:
                file, target = location(d)
            except ValueError:
                continue
            keys = (
                run(git, 'config', '--file', file, '--name-only', '--list', check=False)
                .stdout.decode()
                .lower()
                .splitlines()
            )
            if (
                not local
                and not any(b['local'] and b['path'] == str(d) for b in db['bindings'])
                and any(
                    k.startswith(
                        (
                            'user.name',
                            'user.email',
                            'core.hookspath',
                            'core.sshcommand',
                            'credential.',
                        )
                    )
                    for k in keys
                )
            ):
                issues.append(d.name)
        return issues
    if mode == 'check':
        path = repo(args[1])
        require(effective(path) == p['id'], 'Інший профіль.')
        for key, value in [
            ('user.name', p['name']),
            ('user.email', p['email']),
            ('core.hooksPath', str(base / p['id'])),
        ]:
            require(run(git, 'config', key, cwd=path) == value, 'Конфлікт ' + key)
        url = run(git, 'remote', 'get-url', '--push', 'origin', cwd=path)
        name = ownercheck(p, url)
        check_transport(p, url, path)
        run(
            git,
            'ls-remote',
            url,
            'HEAD',
            cwd=path,
            env=dict(os.environ, GIT_TERMINAL_PROMPT='0'),
            timeout=45,
        )
        return name
    if mode == 'clone':
        name = ownercheck(p, args[1])
        dest = Path(args[2]).resolve() / name.split('/')[1]
        require(
            not dest.exists() and dest.name not in ('', '.', '..'),
            'Папка вже існує або назва некоректна.',
        )
        url = ('git@github.com:' if p['key'] else 'https://github.com/') + name + '.git'
        run(
            git,
            '-c',
            'include.path=' + str(config(p)),
            'clone',
            '--',
            url,
            dest,
            cwd=dest.parent,
            env=dict(os.environ, GIT_TERMINAL_PROMPT='0'),
            timeout=600,
        )
        bind(p, dest, True)
        return str(dest)


if __name__ == '__main__':
    try:
        mode = sys.argv[1]
        if mode in ('save', 'unbind', 'bind', 'delete', 'key', 'login', 'clone'):
            base.mkdir(mode=0o700, exist_ok=True)
            require(
                not base.is_symlink() and base.stat().st_uid == os.getuid(),
                'Небезпечний шлях налаштувань.',
            )
            base.chmod(0o700)
            if not (base / '.gitignore').exists():
                write(base / '.gitignore', '*\n')
            guard = (base / 'guard').open('a')
            fcntl.flock(guard, fcntl.LOCK_EX)
        db = (
            json.loads(state.read_text())
            if state.exists()
            else {'profiles': [], 'bindings': []}
        )
        result = main(*sys.argv[1:])
        if mode not in ('hook', 'credential', 'ssh'):
            print(json.dumps(result))
    except (
        OSError,
        ValueError,
        LookupError,
        TypeError,
        StopIteration,
        sp.SubprocessError,
    ) as e:
        msg = (
            str(e)
            if type(e) == ValueError
            else 'Операцію скасовано ('
            + type(e).__name__
            + '). Перевірте доступ, GitHub і конфігурацію.'
        )
        print('Git Switcher: ' + msg, file=sys.stderr)
        sys.exit(1)

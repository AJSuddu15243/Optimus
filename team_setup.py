"""Interactive team setup. Invitations describe a project, never grant access."""

import base64
import contextlib
import getpass
import io
import json
import os
import re
import sys
import tempfile
import uuid

from optimus import memo

PREFIX = 'optimus-team-v1:'


def _public_key(key):
    if re.fullmatch(r'sb_publishable_[A-Za-z0-9_-]+', key):
        return True
    # Older projects and local Supabase also issue JWT-format anon keys.
    if not re.fullmatch(r'[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+\.[A-Za-z0-9_-]+', key):
        return False
    try:
        claims = json.loads(base64.urlsafe_b64decode(key.split('.')[1] + '==='))
    except (ValueError, RecursionError):
        return False
    return isinstance(claims, dict) and claims.get('role') == 'anon'


def _project(url, key, team, dest):
    if not all(isinstance(v, str) and v.isascii() for v in (url, key, team, dest)):
        memo.die('Invalid team details.')
    local = re.fullmatch(r'http://127\.0\.0\.1:([1-9][0-9]{0,4})', url)
    if not (re.fullmatch(r'https://[a-z0-9-]+\.supabase\.co', url)
            or local and int(local[1]) <= 65535):
        memo.die('Use the exact https://<project>.supabase.co origin (or local Supabase).')
    if not _public_key(key):
        memo.die('Use only a Supabase publishable or anon key.')
    if not re.fullmatch(memo.UUID_RE, team):
        memo.die('Invalid team UUID.')
    memo.check_dest(dest)
    return {'url': url, 'key': key, 'team': team, 'dest': dest}


def _decode(text):
    try:
        if not text.startswith(PREFIX) or len(text) > 8192:
            raise ValueError
        data = json.loads(base64.b64decode(text[len(PREFIX):], altchars=b'-_', validate=True))
        if not isinstance(data, dict) or set(data) != {'url', 'key', 'team', 'dest'}:
            raise ValueError
    except (ValueError, RecursionError):
        memo.die('Invalid Optimus team invitation.')
    return _project(**data)


def _trust(project):
    print('Project: {url}\nTeam: {team}\nDestination: {dest}'.format(**project))
    if input('Verify these details with your admin. Trust this project and continue? [y/N] ').strip().lower() not in ('y', 'yes'):
        memo.die('Cancelled.')


def _email():
    email = input('Email address: ').strip()
    if memo.has_ctrl(email) or not re.fullmatch(r'[^@\s]+@[^@\s]+', email):
        memo.die('Invalid email address.')
    return email


def _check_unused(mirror):
    if os.path.lexists(mirror):
        memo.die('Destination already exists. Choose another destination.')


def _account(auth):
    if not os.path.lexists(auth):
        return None
    saved = memo.read_auth(auth) if os.path.isfile(auth) and not os.path.islink(auth) else None
    if not saved or not isinstance(saved.get('email'), str) or not saved['email']:
        memo.die('Cannot reuse existing credentials. They were not changed.')
    return saved['email'].lower()


def _login(project, email, admin):
    # Only invited emails can create users (Supabase before-user-created hook).
    status, _ = memo.api(project, 'POST', '/auth/v1/otp',
                         {'email': email, 'create_user': not admin})
    if status != 200:
        memo.die('Sign-in refused. Check your email address and invitation.')
    prompt = getpass.getpass if sys.stdin.isatty() else input
    code = prompt('Code from your email: ').strip()
    status, session = memo.api(project, 'POST', '/auth/v1/verify',
                               {'type': 'email', 'email': email, 'token': code})
    if status != 200 or not isinstance(session, dict) or not session.get('access_token'):
        memo.die('The sign-in code was refused.')
    return session


def _stage(root, project, email, session):
    # memo.sync_add uses OPTMEM_ROOT and prints instructions for manual login.
    # Isolate only this synchronous local operation, never the interactive prompts.
    old = os.environ.get('OPTMEM_ROOT')
    try:
        os.environ['OPTMEM_ROOT'] = root
        # Device labels are public to the team; don't publish the machine's hostname.
        device = 'device-' + uuid.uuid4().hex[:8]
        with contextlib.redirect_stdout(io.StringIO()):
            memo.sync_add([project['dest'], project['url'], project['key'], project['team'], device])
        auth = memo.auth_file(project)
        if session:
            memo.save_auth(auth, session, email)
        return memo.team_dir('out', project['dest']), auth
    finally:
        if old is None:
            del os.environ['OPTMEM_ROOT']
        else:
            os.environ['OPTMEM_ROOT'] = old


def _setup(project, admin):
    dest = project['dest']
    mirror, auth = memo.team_dir('out', dest), memo.auth_file(project)
    _check_unused(mirror)
    account = _account(auth)
    _trust(project)
    if account:
        print('Enter the email of your existing project account to reuse its session.')
    email = _email()
    if account and account != email.lower():
        memo.die('A different account is already signed in to this project.')
    request = (project, 'POST', '/rest/v1/rpc/optimus_join', {'p_team_id': project['team']})
    session = None
    try:
        if account:
            status, role = memo.call(*request)
        else:
            session = _login(project, email, admin)
            status, role = memo.api(*request, session['access_token'])
    except memo.NeedsLogin:
        memo.die('Your project session expired. Sign in again on the existing destination.')
    except memo.Offline:
        memo.die('Could not reach Supabase. Check the project and try again.')
    if status != 200 or role not in ('admin', 'member'):
        memo.die('Could not join this team. Check your invitation with the admin.')
    if admin and role != 'admin':
        memo.die('This account is not an admin of that team.')

    os.makedirs(memo.home(), mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=memo.home()) as root:
        staged, credentials = _stage(root, project, email, session)
        os.makedirs(os.path.dirname(auth), mode=0o700, exist_ok=True)
        os.makedirs(os.path.dirname(mirror), exist_ok=True)
        with memo.locked(os.path.dirname(auth), '.auth'):
            _check_unused(mirror)
            if _account(auth) != account:
                memo.die('The signed-in account changed during setup. Try again.')
            if session:
                os.link(credentials, auth)  # exclusive even if another login raced us
            try:
                os.rename(staged, mirror)
            except OSError:
                if session:
                    os.unlink(auth)
                raise
    print(f'Set up {dest} as {role}. Use /optimus to {dest} on the first prompt to share notes.')
    return dest


def create():
    print('First configure Supabase: apply the migrations, restrict signups to invited users, '
          'and add your first admin via SQL.')
    project = _project(input('Project URL: ').strip().rstrip('/'),
                       input('Publishable key: ').strip(), input('Team UUID: ').strip().lower(),
                       input('Destination name: ').strip())
    return _setup(project, admin=True)


def invite(dest):
    _, remote = memo.remote_of(dest)
    project = _project(remote['url'], remote['key'], remote['team'], dest)
    _trust(project)
    email = _email()
    try:
        status, result = memo.call(remote, 'POST', '/rest/v1/rpc/optimus_invite',
                                   {'p_team_id': project['team'], 'p_email': email})
    except memo.NeedsLogin:
        memo.die(f'Sign in first: memo sync login {dest} <email>')
    except memo.Offline:
        memo.die('Could not reach Supabase. Try again.')
    if status not in (200, 204) or result is not None:
        memo.die('Invitation refused. Check your admin access and the email address.')
    print('Send this invitation to the teammate. They must use the invited email address:')
    print(PREFIX + base64.urlsafe_b64encode(json.dumps(project, separators=(',', ':')).encode()).decode())
    return dest


def join():
    return _setup(_decode(input('Team invitation: ').strip()), admin=False)

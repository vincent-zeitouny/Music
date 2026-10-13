"""Still: account-owned music, accepted friendships, and private playlist sharing."""
import hashlib
import os
import re
import secrets
import sqlite3
import time
import io
import warnings
from contextlib import closing
from pathlib import Path
from flask import Flask, abort, g, jsonify, request, send_file, redirect
from werkzeug.exceptions import HTTPException
from werkzeug.security import check_password_hash, generate_password_hash
from PIL import Image, ImageOps, UnidentifiedImageError

ROOT = Path(__file__).resolve().parent
THEMES = ('orchid', 'ocean', 'mint', 'sunset', 'rose', 'black', 'white')
MAX_FILE = 50 * 1024 * 1024
MAX_MIX = 250 * 1024 * 1024
QUOTA = 500 * 1024 * 1024
SCHEMA = '''
CREATE TABLE IF NOT EXISTS users(id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, password TEXT NOT NULL, theme TEXT NOT NULL DEFAULT 'orchid');
CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY, user_id TEXT REFERENCES users(id) ON DELETE CASCADE, expires INTEGER);
CREATE TABLE IF NOT EXISTS attempts(key TEXT PRIMARY KEY, count INTEGER NOT NULL, expires INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS tracks(id TEXT PRIMARY KEY, owner TEXT REFERENCES users(id) ON DELETE CASCADE, title TEXT NOT NULL, mime TEXT NOT NULL, size INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS playlists(id TEXT PRIMARY KEY, owner TEXT REFERENCES users(id) ON DELETE CASCADE, name TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS playlist_tracks(playlist TEXT REFERENCES playlists(id) ON DELETE CASCADE, track TEXT REFERENCES tracks(id) ON DELETE CASCADE, position INTEGER, PRIMARY KEY(playlist,track));
CREATE TABLE IF NOT EXISTS friends(sender TEXT REFERENCES users(id), recipient TEXT REFERENCES users(id), accepted INTEGER NOT NULL DEFAULT 0, PRIMARY KEY(sender,recipient));
CREATE TABLE IF NOT EXISTS shares(playlist TEXT REFERENCES playlists(id) ON DELETE CASCADE, recipient TEXT REFERENCES users(id), PRIMARY KEY(playlist,recipient));
'''

def create_app(data_dir=None):
    app = Flask(__name__, static_folder=None)
    data = Path(data_dir or os.environ.get('STILL_DATA_DIR', Path.home() / '.still-music')).resolve()
    data.mkdir(parents=True, exist_ok=True)
    uploads = data / 'uploads'
    uploads.mkdir(exist_ok=True)
    avatars = data / 'avatars'
    avatars.mkdir(exist_ok=True)
    app.config.update(MAX_CONTENT_LENGTH=MAX_MIX + 1024 * 1024,
                      MAX_FORM_PARTS=10, MAX_FORM_MEMORY_SIZE=1024 * 1024)
    with closing(sqlite3.connect(data / 'still.db')) as conn:
        conn.executescript(SCHEMA)
        # Additive migrations keep existing accounts, libraries, and sessions intact.
        user_columns = {row[1] for row in conn.execute('PRAGMA table_info(users)')}
        for name, definition in [('blocked','INTEGER NOT NULL DEFAULT 0'),('is_admin','INTEGER NOT NULL DEFAULT 0'),('email','TEXT'),('profile_complete','INTEGER NOT NULL DEFAULT 1'),('avatar',"TEXT NOT NULL DEFAULT 'vinyl'")]:
            if name not in user_columns: conn.execute(f'ALTER TABLE users ADD COLUMN {name} {definition}')
        conn.execute('CREATE UNIQUE INDEX IF NOT EXISTS users_email ON users(email) WHERE email IS NOT NULL')
        track_columns = {row[1] for row in conn.execute('PRAGMA table_info(tracks)')}
        for name, definition in [('category',"TEXT NOT NULL DEFAULT 'song'"),('genre',"TEXT NOT NULL DEFAULT ''")]:
            if name not in track_columns: conn.execute(f'ALTER TABLE tracks ADD COLUMN {name} {definition}')
        conn.commit()
        conn.execute('PRAGMA journal_mode=WAL')

    def db():
        if 'db' not in g:
            g.db = sqlite3.connect(data / 'still.db', timeout=20)
            g.db.row_factory = sqlite3.Row
            g.db.execute('PRAGMA foreign_keys=ON')
        return g.db

    @app.teardown_appcontext
    def close_db(_error):
        if 'db' in g:
            g.db.close()

    def rows(sql, params=()):
        return [dict(r) for r in db().execute(sql, params).fetchall()]

    def body():
        if request.content_length and request.content_length > 16384:
            abort(413, 'This request is too large.')
        value = request.get_json(silent=True)
        if not isinstance(value, dict):
            abort(400, 'Expected a JSON object.')
        return value

    def text(value, maximum=100):
        if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
            abort(400, 'Please enter a valid name.')
        return value.strip()

    def uid():
        if not g.user:
            abort(401, 'Please sign in.')
        return g.user['id']

    def friendship(a, b):
        return db().execute('SELECT 1 FROM friends WHERE accepted=1 AND ((sender=? AND recipient=?) OR (sender=? AND recipient=?))', (a,b,b,a)).fetchone()

    def owned_playlist(pid):
        row = db().execute('SELECT * FROM playlists WHERE id=? AND owner=?', (pid,uid())).fetchone()
        if not row:
            abort(404, 'Playlist not found.')
        return row

    @app.before_request
    def protect():
        if not request.path.startswith('/api/'):
            return
        # Same-origin JSON/form requests only. No credentialed CORS.
        oauth_callback = re.fullmatch(r'/api/oauth/(google|apple)/callback', request.path)
        if request.method not in ('GET','HEAD','OPTIONS') and not oauth_callback:
            allowed = os.environ.get('STILL_ORIGIN') or request.host_url.rstrip('/')
            if request.headers.get('Origin') != allowed:
                abort(403, 'This request must come from the app.')
            if request.headers.get('Sec-Fetch-Site') == 'cross-site':
                abort(403)
        token = request.cookies.get('still_session', '')
        digest = hashlib.sha256(token.encode()).hexdigest()
        g.user = db().execute('SELECT u.id,u.username,u.theme,u.email,u.profile_complete,u.avatar,u.is_admin,u.blocked FROM users u JOIN sessions s ON u.id=s.user_id WHERE s.token=? AND s.expires>?', (digest,int(time.time()))).fetchone()

        if g.user and g.user['blocked']:
            abort(403, 'This account is blocked. Contact the site administrator.')

    @app.after_request
    def headers(response):
        response.headers['X-Content-Type-Options'] = 'nosniff'
        response.headers['Referrer-Policy'] = 'same-origin'
        response.headers['X-Frame-Options'] = 'DENY'
        response.headers['Content-Security-Policy'] = "default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data:; media-src 'self' blob:; connect-src 'self'; worker-src 'self'; frame-ancestors 'none'; base-uri 'self'; form-action 'self'"
        response.headers['Cache-Control'] = 'no-store' if request.path.startswith('/api/') else 'no-cache'
        return response

    @app.errorhandler(HTTPException)
    def http_error(error):
        return jsonify(error=error.description), error.code

    def issue_session(user_id, destination=None):
        account = db().execute('SELECT blocked FROM users WHERE id=?',(user_id,)).fetchone()
        if not account or account['blocked']: abort(403, 'This account is blocked. Contact the site administrator.')
        token = secrets.token_urlsafe(32)
        with db():
            db().execute('DELETE FROM sessions WHERE expires<=?', (int(time.time()),))
            db().execute('INSERT INTO sessions VALUES(?,?,?)', (hashlib.sha256(token.encode()).hexdigest(), user_id, int(time.time())+30*86400))
        response = redirect(destination, code=303) if destination else jsonify(ok=True)
        response.set_cookie('still_session', token, max_age=30*86400, httponly=True,
                            secure=os.environ.get('STILL_HTTPS') == '1', samesite='Strict', path='/')
        return response

    def throttle(username):
        # Persistent rate limits also apply to nonexistent usernames.
        now = int(time.time())
        keys = [(f'ip:{request.remote_addr}', 40), (f'name:{username}', 12)]
        db().execute('BEGIN IMMEDIATE')
        db().execute('DELETE FROM attempts WHERE expires<=?', (now,))
        for key, limit in keys:
            row = db().execute('SELECT count FROM attempts WHERE key=?', (key,)).fetchone()
            if row and row['count'] >= limit:
                db().rollback()
                abort(429, 'Too many attempts. Please try again in 15 minutes.')
            db().execute('INSERT INTO attempts VALUES(?,1,?) ON CONFLICT(key) DO UPDATE SET count=count+1', (key,now+900))
        db().commit()

    @app.post('/api/register')
    @app.post('/api/login')
    def login():
        value = body()
        identifier = text(value.get('email') or value.get('username'),254).lower()
        password = value.get('password')
        if not isinstance(password,str) or not 10 <= len(password) <= 128:
            abort(400, 'Use a password of 10–128 characters.')
        throttle(hashlib.sha256(identifier.encode()).hexdigest())
        row = db().execute('SELECT * FROM users WHERE email=?',(identifier,)).fetchone()
        if not row and '@' not in identifier:
            row = db().execute('SELECT * FROM users WHERE username=? AND email IS NULL',(identifier,)).fetchone()
        if request.path.endswith('register'):
            if not re.fullmatch(r"[a-z0-9.!#$%&'*+/=?^_`{|}~-]+@[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)+",identifier) or len(identifier.split('@')[0])>64:
                abort(400, 'Enter a valid email address, such as yourname@gmail.com.')
            if row:
                abort(409, 'An account with this email already exists. Please sign in.')
            user_id = secrets.token_hex(16)
            username = 'listener_' + secrets.token_hex(6)
            try:
                with db():
                    db().execute('INSERT INTO users(id,username,password,email,profile_complete) VALUES(?,?,?,?,0)',(user_id,username,generate_password_hash(password,method='scrypt'),identifier))
            except sqlite3.IntegrityError:
                abort(409, 'An account with this email already exists. Please sign in.')
        else:
            # Perform a password hash check even for nonexistent accounts.
            stored = row['password'] if row else dummy_hash
            if not check_password_hash(stored,password) or not row:
                abort(401, 'Incorrect email or password.')
            user_id = row['id']
        return issue_session(user_id)

    dummy_hash = generate_password_hash(secrets.token_urlsafe(24),method='scrypt')

    @app.post('/api/logout')
    def logout():
        token = request.cookies.get('still_session','')
        with db():
            db().execute('DELETE FROM sessions WHERE token=?',(hashlib.sha256(token.encode()).hexdigest(),))
        response = jsonify(ok=True)
        response.delete_cookie('still_session',path='/')
        return response

    @app.get('/api/state')
    def state():
        user = uid()
        tracks = rows('SELECT id,title,size,category,genre FROM tracks WHERE owner=? ORDER BY rowid DESC',(user,))
        playlists = rows('SELECT id,name FROM playlists WHERE owner=? ORDER BY rowid',(user,))
        for p in playlists:
            p['tracks'] = rows('SELECT t.id,t.title,t.size,t.category,t.genre FROM tracks t JOIN playlist_tracks pt ON t.id=pt.track WHERE pt.playlist=? ORDER BY pt.position',(p['id'],))
            p['shared_with'] = [r['recipient'] for r in rows('SELECT recipient FROM shares WHERE playlist=?',(p['id'],))]
        friends = rows('SELECT u.id,u.username,u.avatar,f.accepted,f.sender,f.recipient FROM friends f JOIN users u ON u.id=CASE WHEN f.sender=? THEN f.recipient ELSE f.sender END WHERE f.sender=? OR f.recipient=?',(user,user,user))
        shared = rows('SELECT p.id,p.name,p.owner,u.username FROM shares s JOIN playlists p ON p.id=s.playlist JOIN users u ON u.id=p.owner WHERE s.recipient=?',(user,))
        shared = [p for p in shared if friendship(user,p['owner'])]
        for p in shared:
            p['tracks'] = rows('SELECT t.id,t.title,t.size,t.category,t.genre FROM tracks t JOIN playlist_tracks pt ON t.id=pt.track WHERE pt.playlist=? ORDER BY pt.position',(p['id'],))
        return jsonify(user=dict(g.user),tracks=tracks,playlists=playlists,friends=friends,shared=shared,quota=QUOTA)

    def require_admin():
        uid()
        if not g.user['is_admin']: abort(403, 'Administrator access required.')

    @app.get('/api/admin/overview')
    def admin_overview():
        require_admin()
        counts = {name: db().execute('SELECT COUNT(*) FROM '+name).fetchone()[0]
                  for name in ('users','tracks','playlists','shares')}
        counts['mixes'] = db().execute("SELECT COUNT(*) FROM tracks WHERE category='mix'").fetchone()[0]
        counts['bytes'] = db().execute('SELECT COALESCE(SUM(size),0) FROM tracks').fetchone()[0]
        counts['friendships'] = db().execute('SELECT COUNT(*) FROM friends WHERE accepted=1').fetchone()[0]
        return jsonify(counts)

    @app.get('/api/admin/users')
    def admin_users():
        require_admin()
        query = request.args.get('q','').strip()[:254]
        try: page = max(1, int(request.args.get('page','1')))
        except ValueError: abort(400, 'Invalid page.')
        page = min(page, 1000000)
        where = " WHERE instr(lower(u.username),lower(?))>0 OR instr(lower(COALESCE(u.email,'')),lower(?))>0"
        params = (query,query)
        total = db().execute('SELECT COUNT(*) FROM users u'+where,params).fetchone()[0]
        users = rows("""SELECT u.id,u.username,u.email,u.theme,u.profile_complete,u.is_admin,u.blocked,
            (SELECT COUNT(*) FROM tracks WHERE owner=u.id) AS tracks,
            (SELECT COUNT(*) FROM tracks WHERE owner=u.id AND category='mix') AS mixes,
            (SELECT COALESCE(SUM(size),0) FROM tracks WHERE owner=u.id) AS bytes,
            (SELECT COUNT(*) FROM playlists WHERE owner=u.id) AS playlists
            FROM users u"""+where+' ORDER BY u.username LIMIT 25 OFFSET ?',(*params,(page-1)*25))
        return jsonify(users=users,total=total,page=page,page_size=25,current_user=uid())

    @app.get('/api/admin/users/<user_id>')
    def admin_user(user_id):
        require_admin()
        user = db().execute('SELECT id,username,email,theme,profile_complete,is_admin,blocked FROM users WHERE id=?',(user_id,)).fetchone()
        if not user: abort(404, 'User not found.')
        tracks = rows('SELECT title,category,genre,size FROM tracks WHERE owner=? ORDER BY rowid DESC LIMIT 100',(user_id,))
        playlists = rows('SELECT p.name,(SELECT COUNT(*) FROM playlist_tracks WHERE playlist=p.id) AS tracks FROM playlists p WHERE owner=? ORDER BY rowid DESC LIMIT 100',(user_id,))
        return jsonify(user=dict(user),tracks=tracks,playlists=playlists)

    @app.post('/api/admin/users/<user_id>/block')
    def admin_block(user_id):
        require_admin()
        value = body()
        if type(value.get('blocked')) is not bool: abort(400, 'Choose block or unblock.')
        if user_id == uid(): abort(409, 'You cannot block your own account.')
        with db():
            cursor = db().execute('UPDATE users SET blocked=? WHERE id=?',(int(value['blocked']),user_id))
            if not cursor.rowcount: abort(404, 'User not found.')
            if value['blocked']: db().execute('DELETE FROM sessions WHERE user_id=?',(user_id,))
        return jsonify(ok=True)

    @app.delete('/api/admin/users/<user_id>')
    def admin_delete(user_id):
        require_admin()
        if user_id == uid(): abort(409, 'You cannot delete your own account.')
        value = body()
        db().execute('BEGIN IMMEDIATE')
        target = db().execute('SELECT username,avatar FROM users WHERE id=?',(user_id,)).fetchone()
        if not target: abort(404, 'User not found.')
        if value.get('username') != target['username']: abort(400, 'Type the exact username to confirm deletion.')
        files = [uploads/r['id'] for r in rows('SELECT id FROM tracks WHERE owner=?',(user_id,))]
        if re.fullmatch(r'[a-f0-9]{32}\.png',target['avatar']): files.append(avatars/target['avatar'])
        with db():
            db().execute('DELETE FROM friends WHERE sender=? OR recipient=?',(user_id,user_id))
            db().execute('DELETE FROM shares WHERE recipient=?',(user_id,))
            db().execute('DELETE FROM users WHERE id=?',(user_id,))
        for path in files:
            try: path.unlink(missing_ok=True)
            except OSError: app.logger.warning('Could not remove an inaccessible file after account deletion.')
        return jsonify(ok=True)

    @app.post('/api/profile')
    def profile():
        user = uid(); value = body()
        username = text(value.get('username'),24).lower()
        if not re.fullmatch(r'[a-z0-9_]{3,24}',username):
            abort(400,'Username must be 3–24 letters, numbers, or underscores. No spaces.')
        avatar = value.get('avatar',g.user['avatar'])
        if avatar != g.user['avatar'] and avatar not in ('vinyl','headphones','sun','cat'):
            abort(400,'Choose a default picture or upload a photo.')
        old_avatar = g.user['avatar']
        try:
            with db(): db().execute('UPDATE users SET username=?,avatar=?,profile_complete=1 WHERE id=?',(username,avatar,user))
        except sqlite3.IntegrityError:
            abort(409,'That username is already taken. Try another one.')
        if old_avatar != avatar and re.fullmatch(r'[a-f0-9]{32}\.png',old_avatar):
            (avatars / old_avatar).unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.post('/api/profile/avatar')
    def upload_avatar():
        user = uid()
        if request.content_length and request.content_length > 6*1024*1024: abort(413,'Profile photos must be 5 MB or smaller.')
        file = request.files.get('file')
        if not file: abort(400,'Choose a photo.')
        content = file.stream.read(5*1024*1024+1)
        if len(content)>5*1024*1024: abort(413,'Profile photos must be 5 MB or smaller.')
        try:
            with warnings.catch_warnings():
                warnings.simplefilter('error',Image.DecompressionBombWarning)
                with Image.open(io.BytesIO(content)) as source:
                    if source.format not in ('JPEG','PNG','WEBP'): abort(415,'Use a JPEG, PNG, or WebP photo.')
                    if source.width*source.height>20_000_000: abort(413,'Photo dimensions are too large. Choose an image under 20 megapixels.')
                    # Decode and re-encode pixels, discarding embedded metadata and executable content.
                    source.load()
                    picture = ImageOps.fit(ImageOps.exif_transpose(source).convert('RGB'),(256,256))
        except (UnidentifiedImageError,OSError,ValueError,Image.DecompressionBombWarning,Image.DecompressionBombError):
            abort(415,'This photo could not be read. Use a valid JPEG, PNG, or WebP image.')
        name = secrets.token_hex(16)+'.png'; path=avatars/name
        try:
            picture.save(path,'PNG')
            with db(): db().execute('UPDATE users SET avatar=? WHERE id=?',(name,user))
        except Exception:
            path.unlink(missing_ok=True); raise
        old=g.user['avatar']
        if re.fullmatch(r'[a-f0-9]{32}\.png',old): (avatars/old).unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.get('/api/profiles/<user_id>/avatar')
    def avatar_image(user_id):
        user=uid()
        if user != user_id and not db().execute('SELECT 1 FROM friends WHERE (sender=? AND recipient=?) OR (sender=? AND recipient=?)',(user,user_id,user_id,user)).fetchone(): abort(404)
        target=db().execute('SELECT avatar FROM users WHERE id=?',(user_id,)).fetchone()
        if not target or not re.fullmatch(r'[a-f0-9]{32}\.png',target['avatar']): abort(404)
        return send_file(avatars/target['avatar'],mimetype='image/png',etag=False)

    @app.get('/api/health')
    def health():
        return jsonify(ok=True)

    @app.post('/api/theme')
    def theme():
        user = uid(); theme = body().get('theme')
        if theme not in THEMES:
            abort(400, 'Unknown theme.')
        with db(): db().execute('UPDATE users SET theme=? WHERE id=?',(theme,user))
        return jsonify(ok=True)

    @app.post('/api/tracks')
    def upload():
        user = uid()
        category=request.form.get('category','song')
        if category not in ('song','mix'): abort(400,'Choose Music or DJ Mixes.')
        genre=request.form.get('genre','').strip()
        if len(genre)>40: abort(400,'Genre must be 40 characters or fewer.')
        limit=MAX_MIX if category=='mix' else MAX_FILE
        file = request.files.get('file')
        if not file or not file.filename:
            abort(400, 'Choose an audio file.')
        title = Path(file.filename.replace('\\','/')).stem[:160] or 'Untitled track'
        head = file.stream.read(16); file.stream.seek(0)
        mime = None
        if head.startswith(b'RIFF') and head[8:12] == b'WAVE': mime = 'audio/wav'
        elif head.startswith(b'ID3') or (len(head)>1 and head[0]==255 and head[1]&224==224): mime = 'audio/mpeg'
        elif head.startswith(b'OggS'): mime = 'audio/ogg'
        elif head.startswith(b'fLaC'): mime = 'audio/flac'
        elif head[4:8] == b'ftyp': mime = 'audio/mp4'
        if not mime: abort(415, 'Choose an MP3, WAV, OGG, FLAC, or M4A audio file.')
        track_id = secrets.token_hex(16); path = uploads / track_id
        try:
            size = 0
            with path.open('xb') as output:
                while chunk := file.stream.read(64*1024):
                    size += len(chunk)
                    if size > limit: abort(413, f'Each {category} must be {limit//1048576} MB or smaller.')
                    output.write(chunk)
            db().execute('BEGIN IMMEDIATE')
            used = db().execute('SELECT COALESCE(SUM(size),0) FROM tracks WHERE owner=?',(user,)).fetchone()[0]
            if used+size > QUOTA: abort(413, 'Your 500 MB library is full. Remove a track first.')
            db().execute('INSERT INTO tracks(id,owner,title,mime,size,category,genre) VALUES(?,?,?,?,?,?,?)',(track_id,user,title,mime,size,category,genre)); db().commit()
        except Exception:
            db().rollback(); path.unlink(missing_ok=True); raise
        return jsonify(id=track_id,title=title,size=size,category=category,genre=genre),201

    @app.get('/api/tracks/<track_id>/audio')
    def stream(track_id):
        user = uid()
        track = db().execute('SELECT * FROM tracks WHERE id=?',(track_id,)).fetchone()
        if not track: abort(404)
        allowed = track['owner'] == user
        if not allowed and friendship(user,track['owner']):
            allowed = db().execute('SELECT 1 FROM playlist_tracks pt JOIN shares s ON s.playlist=pt.playlist WHERE pt.track=? AND s.recipient=?',(track_id,user)).fetchone()
        if not allowed: abort(404, 'Track not found.')
        return send_file(uploads / track_id,mimetype=track['mime'],conditional=True,etag=False)

    @app.delete('/api/tracks/<track_id>')
    def delete_track(track_id):
        user = uid()
        with db():
            cursor = db().execute('DELETE FROM tracks WHERE id=? AND owner=?',(track_id,user))
            if not cursor.rowcount: abort(404)
        (uploads / track_id).unlink(missing_ok=True)
        return jsonify(ok=True)

    @app.post('/api/playlists')
    def playlist():
        user = uid(); name = text(body().get('name'),80); pid = secrets.token_hex(16)
        if db().execute('SELECT COUNT(*) FROM playlists WHERE owner=?',(user,)).fetchone()[0] >= 100: abort(400,'Playlist limit reached.')
        with db(): db().execute('INSERT INTO playlists VALUES(?,?,?)',(pid,user,name))
        return jsonify(id=pid),201

    @app.delete('/api/playlists/<pid>')
    def delete_playlist(pid):
        owned_playlist(pid)
        with db(): db().execute('DELETE FROM playlists WHERE id=?',(pid,))
        return jsonify(ok=True)

    @app.post('/api/playlists/<pid>/tracks')
    def add_to_playlist(pid):
        owned_playlist(pid); tid = text(body().get('track_id'),32)
        if not db().execute('SELECT 1 FROM tracks WHERE id=? AND owner=?',(tid,uid())).fetchone(): abort(404)
        with db(): db().execute('INSERT OR IGNORE INTO playlist_tracks VALUES(?,?,(SELECT COALESCE(MAX(position),0)+1 FROM playlist_tracks WHERE playlist=?))',(pid,tid,pid))
        return jsonify(ok=True)

    @app.delete('/api/playlists/<pid>/tracks/<tid>')
    def remove_from_playlist(pid,tid):
        owned_playlist(pid)
        with db(): db().execute('DELETE FROM playlist_tracks WHERE playlist=? AND track=?',(pid,tid))
        return jsonify(ok=True)

    @app.post('/api/playlists/<pid>/share')
    def share(pid):
        owned_playlist(pid); friend = text(body().get('friend_id'),32)
        if not friendship(uid(),friend): abort(403,'Accept a friend request before sharing.')
        with db(): db().execute('INSERT OR IGNORE INTO shares VALUES(?,?)',(pid,friend))
        return jsonify(ok=True)

    @app.delete('/api/playlists/<pid>/share/<friend>')
    def unshare(pid,friend):
        owned_playlist(pid)
        with db(): db().execute('DELETE FROM shares WHERE playlist=? AND recipient=?',(pid,friend))
        return jsonify(ok=True)

    @app.post('/api/friends')
    def request_friend():
        user = uid(); username = text(body().get('username'),24).lower()
        friend = db().execute('SELECT id FROM users WHERE username=?',(username,)).fetchone()
        if not friend: abort(404,'No account has that username.')
        other = friend['id']
        if other == user: abort(400,'Choose another user.')
        db().execute('BEGIN IMMEDIATE')
        if db().execute('SELECT 1 FROM friends WHERE (sender=? AND recipient=?) OR (sender=? AND recipient=?)',(user,other,other,user)).fetchone():
            db().rollback(); abort(409,'A friendship or request already exists.')
        db().execute('INSERT INTO friends VALUES(?,?,0)',(user,other)); db().commit()
        return jsonify(ok=True),201

    @app.post('/api/friends/<friend>/accept')
    def accept(friend):
        user = uid()
        with db():
            cursor = db().execute('UPDATE friends SET accepted=1 WHERE sender=? AND recipient=? AND accepted=0',(friend,user))
            if not cursor.rowcount: abort(404,'Request not found.')
        return jsonify(ok=True)

    @app.delete('/api/friends/<friend>')
    def remove_friend(friend):
        user = uid()
        with db():
            db().execute('DELETE FROM friends WHERE (sender=? AND recipient=?) OR (sender=? AND recipient=?)',(user,friend,friend,user))
            db().execute('DELETE FROM shares WHERE (recipient=? AND playlist IN (SELECT id FROM playlists WHERE owner=?)) OR (recipient=? AND playlist IN (SELECT id FROM playlists WHERE owner=?))',(user,friend,friend,user))
        return jsonify(ok=True)

    @app.get('/')
    @app.get('/<name>')
    def static_file(name='index.html'):
        if name not in {'index.html','script.js','style.css','sw.js','manifest.webmanifest','icon.svg','admin.html','admin.js'}: abort(404)
        return send_file(ROOT / "public" / name)

    from social_auth import register_social_auth
    register_social_auth(app, db, issue_session)

    return app

if __name__ == '__main__':
    create_app().run(host='127.0.0.1', port=int(os.environ.get('PORT',8766)), debug=False)

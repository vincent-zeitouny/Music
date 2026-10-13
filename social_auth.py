"""Server-side Google / Apple OpenID Connect. No provider tokens reach browser JS."""
import base64
import hashlib
import os
import re
import secrets
import time
from urllib.parse import urlencode
import jwt
import requests
from flask import abort, jsonify, redirect, request
from werkzeug.security import generate_password_hash

PROVIDERS = {
    'google': {
        'authorization':'https://accounts.google.com/o/oauth2/v2/auth',
        'token':'https://oauth2.googleapis.com/token',
        'keys':'https://www.googleapis.com/oauth2/v3/certs',
        'issuer':['https://accounts.google.com','accounts.google.com'],
    },
    'apple': {
        'authorization':'https://appleid.apple.com/auth/authorize',
        'token':'https://appleid.apple.com/auth/token',
        'keys':'https://appleid.apple.com/auth/keys',
        'issuer':'https://appleid.apple.com',
    },
}

def configured(provider):
    if provider == 'google':
        return bool(os.environ.get('GOOGLE_CLIENT_ID') and os.environ.get('GOOGLE_CLIENT_SECRET'))
    return all(os.environ.get(key) for key in ('APPLE_CLIENT_ID','APPLE_TEAM_ID','APPLE_KEY_ID','APPLE_PRIVATE_KEY')) and os.environ.get('STILL_ORIGIN','').startswith('https://') and os.environ.get('STILL_HTTPS') == '1'

def client_secret(provider):
    if provider == 'google': return os.environ['GOOGLE_CLIENT_SECRET']
    now = int(time.time())
    return jwt.encode({'iss':os.environ['APPLE_TEAM_ID'],'iat':now,'exp':now+300,
                       'aud':'https://appleid.apple.com','sub':os.environ['APPLE_CLIENT_ID']},
                      os.environ['APPLE_PRIVATE_KEY'].replace('\\n','\n'),algorithm='ES256',headers={'kid':os.environ['APPLE_KEY_ID']})

def register_social_auth(app, db, issue_session):
    with app.app_context():
        db().executescript('''
        CREATE TABLE IF NOT EXISTS identities(provider TEXT, subject TEXT, user_id TEXT REFERENCES users(id) ON DELETE CASCADE, PRIMARY KEY(provider,subject));
        CREATE TABLE IF NOT EXISTS oauth_states(state TEXT PRIMARY KEY, provider TEXT, binding TEXT, nonce TEXT, verifier TEXT, expires INTEGER);
        ''')
        db().commit()
    keys = {provider:jwt.PyJWKClient(config['keys'],timeout=10) for provider,config in PROVIDERS.items()}

    def callback_url(provider):
        origin = os.environ.get('STILL_ORIGIN') or request.host_url.rstrip('/')
        return origin + '/api/oauth/' + provider + '/callback'

    @app.get('/api/auth/providers')
    def providers():
        return jsonify(google=configured('google'),apple=configured('apple'))

    @app.get('/api/oauth/<provider>/start')
    def start(provider):
        if provider not in PROVIDERS: abort(404)
        if not configured(provider): return redirect('/?auth_error=not_configured',code=303)
        state=secrets.token_urlsafe(32); binding=secrets.token_urlsafe(32)
        nonce=secrets.token_urlsafe(32); verifier=secrets.token_urlsafe(48)
        with db():
            db().execute('DELETE FROM oauth_states WHERE expires<=?',(int(time.time()),))
            db().execute('INSERT INTO oauth_states VALUES(?,?,?,?,?,?)',(state,provider,hashlib.sha256(binding.encode()).hexdigest(),nonce,verifier,int(time.time())+600))
        params={'client_id':os.environ[provider.upper()+'_CLIENT_ID'],'redirect_uri':callback_url(provider),
                'response_type':'code','scope':'openid email profile' if provider=='google' else 'name email',
                'state':state,'nonce':nonce}
        if provider=='google':
            params.update(code_challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('='),code_challenge_method='S256')
        else: params['response_mode']='form_post'
        response=redirect(PROVIDERS[provider]['authorization']+'?'+urlencode(params))
        secure=os.environ.get('STILL_HTTPS')=='1'
        response.set_cookie('still_oauth',binding,max_age=600,httponly=True,secure=secure,samesite='None' if provider=='apple' else 'Lax',path='/api/oauth/')
        return response

    @app.route('/api/oauth/<provider>/callback',methods=['GET','POST'])
    def callback(provider):
        if provider not in PROVIDERS: abort(404)
        if request.content_length and request.content_length>16384: abort(413)
        values=request.form if request.method=='POST' else request.args
        state=values.get('state','')
        if len(state)>128: abort(400)
        db().execute('BEGIN IMMEDIATE')
        record=db().execute('SELECT * FROM oauth_states WHERE state=? AND provider=?',(state,provider)).fetchone()
        binding=hashlib.sha256(request.cookies.get('still_oauth','').encode()).hexdigest()
        if not record or record['expires']<=int(time.time()) or not secrets.compare_digest(binding,record['binding']):
            db().rollback(); return redirect('/?auth_error=expired',code=303)
        db().execute('DELETE FROM oauth_states WHERE state=?',(state,));db().commit()
        if values.get('error') or not configured(provider): return redirect('/?auth_error=cancelled',code=303)
        code=values.get('code','')
        if not code or len(code)>4096: return redirect('/?auth_error=failed',code=303)
        try:
            payload={'client_id':os.environ[provider.upper()+'_CLIENT_ID'],'client_secret':client_secret(provider),
                     'code':code,'grant_type':'authorization_code','redirect_uri':callback_url(provider)}
            if provider=='google':payload['code_verifier']=record['verifier']
            exchange=requests.post(PROVIDERS[provider]['token'],data=payload,timeout=12)
            exchange.raise_for_status(); token=exchange.json()['id_token']
            key=keys[provider].get_signing_key_from_jwt(token)
            claims=jwt.decode(token,key.key,algorithms=['RS256'],audience=payload['client_id'],issuer=PROVIDERS[provider]['issuer'],options={'require':['exp','iat','iss','aud','sub','nonce']})
            if not isinstance(claims['nonce'],str) or not secrets.compare_digest(claims['nonce'],record['nonce']): raise ValueError('Invalid nonce')
            subject=claims['sub']
            if not isinstance(subject,str) or not subject or len(subject)>255: raise ValueError('Invalid subject')
        except Exception:
            # Never expose tokens, private keys, or upstream error bodies.
            return redirect('/?auth_error=failed',code=303)
        db().execute('BEGIN IMMEDIATE')
        identity=db().execute('SELECT user_id FROM identities WHERE provider=? AND subject=?',(provider,subject)).fetchone()
        if identity:user_id=identity['user_id']
        else:
            user_id=secrets.token_hex(16)
            base=re.sub(r'[^a-z0-9_]','',str(claims.get('given_name','listener')).lower())[:12] or 'listener'
            username=base+'_'+secrets.token_hex(4)
            # Provider identities are never linked by email to existing accounts.
            db().execute('INSERT INTO users(id,username,password,profile_complete) VALUES(?,?,?,0)',(user_id,username,generate_password_hash(secrets.token_urlsafe(64),method='scrypt')))
            db().execute('INSERT INTO identities VALUES(?,?,?)',(provider,subject,user_id))
        db().commit()
        response=issue_session(user_id,'/')
        response.delete_cookie('still_oauth',path='/api/oauth/')
        return response

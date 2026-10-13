import io
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch
from PIL import Image
from werkzeug.security import generate_password_hash
from server import create_app, SCHEMA
from test_server import sample, ORIGIN

class ProfilesAndMixes(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.app=create_app(self.temp.name);self.app.testing=True
        self.client=self.app.test_client()

    def tearDown(self): self.temp.cleanup()

    def register(self,client=None,email='person@gmail.com'):
        return (client or self.client).post('/api/register',json={'email':email,'password':'testing-password-123'},headers=ORIGIN)

    def profile(self,name='test_dj',avatar='vinyl',client=None):
        return (client or self.client).post('/api/profile',json={'username':name,'avatar':avatar},headers=ORIGIN)

    def test_email_signup_normalization_duplicate_and_onboarding(self):
        self.assertEqual(self.register(email=' Person@Gmail.com ').status_code,200)
        user=self.client.get('/api/state').json['user']
        self.assertEqual(user['email'],'person@gmail.com');self.assertEqual(user['profile_complete'],0)
        self.assertEqual(self.register(self.app.test_client(),email='PERSON@GMAIL.COM').status_code,409)
        self.assertEqual(self.profile('My_DJ').status_code,200)
        user=self.client.get('/api/state').json['user']
        self.assertEqual(user['username'],'my_dj');self.assertEqual(user['profile_complete'],1)

    def test_invalid_email_and_username_errors(self):
        for email in ['not-an-email','person@','<script>@gmail.com','person@-bad.com']:
            self.assertEqual(self.register(email=email).status_code,400)
        self.assertEqual(self.register().status_code,200)
        for username in ['a','has spaces','<script>','x'*25]: self.assertEqual(self.profile(username).status_code,400)
        self.assertEqual(self.profile(avatar='../../secret').status_code,400)

    def test_username_conflict_and_email_login_after_rename(self):
        self.register();self.profile()
        other=self.app.test_client();self.register(other,'second@gmail.com')
        self.assertEqual(self.profile('TEST_DJ',client=other).status_code,409)
        self.assertEqual(self.profile('renamed_dj').status_code,200)
        self.client.post('/api/logout',json={},headers=ORIGIN)
        result=self.client.post('/api/login',json={'email':'PERSON@GMAIL.COM','password':'testing-password-123'},headers=ORIGIN)
        self.assertEqual(result.status_code,200)
        self.assertEqual(self.client.get('/api/state').json['user']['username'],'renamed_dj')

    def test_avatar_decode_resize_access_and_default_reset(self):
        self.register();self.profile()
        content=io.BytesIO();Image.new('RGB',(800,500),'purple').save(content,'PNG')
        result=self.client.post('/api/profile/avatar',data={'file':(io.BytesIO(content.getvalue()),'photo.png')},headers=ORIGIN)
        self.assertEqual(result.status_code,200)
        user=self.client.get('/api/state').json['user'];url='/api/profiles/'+user['id']+'/avatar'
        response=self.client.get(url);self.assertEqual(response.status_code,200)
        with Image.open(io.BytesIO(response.data)) as image:self.assertEqual(image.size,(256,256))
        response.close()
        stranger=self.app.test_client();self.register(stranger,'friend@gmail.com');self.profile('friend',client=stranger)
        self.assertEqual(stranger.get(url).status_code,404)
        self.client.post('/api/friends',json={'username':'friend'},headers=ORIGIN)
        response=stranger.get(url);self.assertEqual(response.status_code,200);response.close()
        self.assertEqual(self.profile(avatar='cat').status_code,200)
        self.assertEqual(self.client.get(url).status_code,404)
        self.assertFalse((Path(self.temp.name)/'avatars'/user['avatar']).exists())
        self.assertNotIn('email',stranger.get('/api/state').json['friends'][0])

    def test_invalid_and_oversized_avatar(self):
        self.register()
        for content,expected in [(b'<svg><script>alert(1)</script></svg>',415),(b'x'*(5*1024*1024+1),413)]:
            response=self.client.post('/api/profile/avatar',data={'file':(io.BytesIO(content),'photo.png')},headers=ORIGIN)
            self.assertEqual(response.status_code,expected)
        self.assertEqual(self.client.get('/api/state').json['user']['avatar'],'vinyl')

    def test_dj_category_metadata_and_distinct_size_limits(self):
        self.register();self.profile()
        with patch('server.MAX_FILE',100),patch('server.MAX_MIX',100000):
            song=self.client.post('/api/tracks',data={'category':'song','file':(io.BytesIO(sample()),'set.wav')},headers=ORIGIN)
            self.assertEqual(song.status_code,413)
            mix=self.client.post('/api/tracks',data={'category':'mix','genre':'Deep house','file':(io.BytesIO(sample()),'Night session.wav')},headers=ORIGIN)
            self.assertEqual(mix.status_code,201)
            self.assertEqual(mix.json['category'],'mix');self.assertEqual(mix.json['genre'],'Deep house')
        playlist=self.client.post('/api/playlists',json={'name':'My sets'},headers=ORIGIN).json['id']
        self.client.post(f'/api/playlists/{playlist}/tracks',json={'track_id':mix.json['id']},headers=ORIGIN)
        state=self.client.get('/api/state').json
        self.assertEqual(state['playlists'][0]['tracks'][0]['category'],'mix')
        self.assertEqual(state['tracks'][0]['title'],'Night session')
        bad=self.client.post('/api/tracks',data={'category':'public','file':(io.BytesIO(sample()),'x.wav')},headers=ORIGIN)
        self.assertEqual(bad.status_code,400)

    def test_legacy_schema_migration_preserves_account(self):
        with tempfile.TemporaryDirectory() as path:
            with closing(sqlite3.connect(Path(path)/'still.db')) as conn:
                conn.executescript(SCHEMA)
                conn.execute('INSERT INTO users(id,username,password) VALUES(?,?,?)',('legacy-id','old_user',generate_password_hash('testing-password-123')))
                conn.commit()
            app=create_app(path);client=app.test_client()
            result=client.post('/api/login',json={'email':'old_user','password':'testing-password-123'},headers=ORIGIN)
            self.assertEqual(result.status_code,200)
            user=client.get('/api/state').json['user']
            self.assertEqual(user['id'],'legacy-id');self.assertEqual(user['profile_complete'],1)
            self.assertEqual(user['avatar'],'vinyl')

if __name__=='__main__':unittest.main()

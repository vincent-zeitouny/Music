import io
import sqlite3
import tempfile
import unittest
import wave
from contextlib import closing
from pathlib import Path
from server import create_app

ORIGIN = {'Origin':'http://localhost'}

def sample():
    buffer = io.BytesIO()
    with wave.open(buffer,'wb') as wav:
        wav.setparams((1,2,8000,0,'NONE','not compressed'))
        wav.writeframes(b'\x00\x00'*8000)
    return buffer.getvalue()

class AccountsAndSharing(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.app = create_app(self.temp.name)
        self.app.testing = True
        self.alice = self.app.test_client(); self.bob = self.app.test_client(); self.eve = self.app.test_client()
        for name,client in [('alice',self.alice),('bob',self.bob),('eve',self.eve)]:
            result = self.post(client,'/register',{'email':name+'@example.com','password':'test-password-123'})
            self.assertEqual(result.status_code,200)
            self.assertEqual(self.post(client,'/profile',{'username':name}).status_code,200)
        self.a = self.alice.get('/api/state').json['user']['id']
        self.b = self.bob.get('/api/state').json['user']['id']

    def tearDown(self):
        self.temp.cleanup()

    def post(self,client,path,body):
        return client.post('/api'+path,json=body,headers=ORIGIN)

    def upload(self):
        response = self.alice.post('/api/tracks',data={'file':(io.BytesIO(sample()),'soft.wav')},headers=ORIGIN)
        self.assertEqual(response.status_code,201)
        return response.json['id']

    def test_account_isolation_passwords_and_logout(self):
        tid=self.upload()
        self.assertEqual(self.bob.get('/api/state').json['tracks'],[])
        self.assertEqual(self.bob.get('/api/tracks/'+tid+'/audio').status_code,404)
        self.assertEqual(self.app.test_client().get('/api/tracks/'+tid+'/audio').status_code,401)
        with closing(sqlite3.connect(Path(self.temp.name)/'still.db')) as db:
            password=db.execute("SELECT password FROM users WHERE username='alice'").fetchone()[0]
            self.assertTrue(password.startswith('scrypt:')); self.assertNotIn('test-password',password)
        self.assertEqual(self.post(self.alice,'/logout',{}).status_code,200)
        self.assertEqual(self.alice.get('/api/state').status_code,401)
        self.assertEqual(self.post(self.alice,'/login',{'email':'alice@example.com','password':'wrong-password'}).status_code,401)
        self.assertEqual(self.post(self.alice,'/login',{'email':'alice@example.com','password':'test-password-123'}).status_code,200)

    def test_friend_consent_sharing_and_revocation(self):
        tid=self.upload(); pid=self.post(self.alice,'/playlists',{'name':'Morning'}).json['id']
        self.assertEqual(self.post(self.alice,f'/playlists/{pid}/tracks',{'track_id':tid}).status_code,200)
        self.assertEqual(self.post(self.alice,f'/playlists/{pid}/share',{'friend_id':self.b}).status_code,403)
        self.assertEqual(self.post(self.alice,'/friends',{'username':'bob'}).status_code,201)
        self.assertEqual(self.post(self.alice,f'/friends/{self.b}/accept',{}).status_code,404)
        self.assertEqual(self.post(self.bob,f'/friends/{self.a}/accept',{}).status_code,200)
        self.assertEqual(self.post(self.alice,f'/playlists/{pid}/share',{'friend_id':self.b}).status_code,200)
        self.assertEqual(self.bob.get('/api/state').json['shared'][0]['tracks'][0]['id'],tid)
        response=self.bob.get(f'/api/tracks/{tid}/audio'); self.assertEqual(response.status_code,200); response.close()
        self.assertEqual(self.eve.get(f'/api/tracks/{tid}/audio').status_code,404)
        self.assertEqual(self.post(self.bob,f'/playlists/{pid}/tracks',{'track_id':tid}).status_code,404)
        self.assertEqual(self.bob.delete(f'/api/tracks/{tid}',headers=ORIGIN).status_code,404)
        self.alice.delete(f'/api/friends/{self.b}',headers=ORIGIN)
        self.assertEqual(self.bob.get('/api/state').json['shared'],[])
        self.assertEqual(self.bob.get(f'/api/tracks/{tid}/audio').status_code,404)

    def test_range_requests_delete_and_file_validation(self):
        bad=self.alice.post('/api/tracks',data={'file':(io.BytesIO(b'<script>bad</script>'),'evil.mp3')},headers=ORIGIN)
        self.assertEqual(bad.status_code,415)
        tid=self.upload()
        response=self.alice.get(f'/api/tracks/{tid}/audio',headers={'Range':'bytes=0-9'})
        self.assertEqual(response.status_code,206); self.assertEqual(len(response.data),10); response.close()
        self.assertEqual(self.alice.delete(f'/api/tracks/{tid}',headers=ORIGIN).status_code,200)
        self.assertFalse((Path(self.temp.name)/'uploads'/tid).exists())
        self.assertEqual(self.alice.get(f'/api/tracks/{tid}/audio').status_code,404)

    def test_file_larger_than_multipart_parser_buffer(self):
        response=self.alice.post('/api/tracks',data={'file':(io.BytesIO(sample()+b'\x00'*400000),'large.wav')},headers=ORIGIN)
        self.assertEqual(response.status_code,201)

    def test_theme_persistence_and_csrf(self):
        self.assertEqual(self.post(self.alice,'/theme',{'theme':'ocean'}).status_code,200)
        self.assertEqual(self.alice.get('/api/state').json['user']['theme'],'ocean')
        self.assertEqual(self.bob.get('/api/state').json['user']['theme'],'orchid')
        for theme in ('black','white'):
            self.assertEqual(self.post(self.alice,'/theme',{'theme':theme}).status_code,200)
            self.assertEqual(self.alice.get('/api/state').json['user']['theme'],theme)
        self.assertEqual(self.post(self.alice,'/theme',{'theme':'bad'}).status_code,400)
        self.assertEqual(self.alice.post('/api/theme',json={'theme':'rose'},headers={'Origin':'https://evil.example'}).status_code,403)
        self.assertEqual(self.alice.post('/api/theme',json={'theme':'rose'}).status_code,403)
        for path in ['/server.py','/requirements.txt','/.env','/still.db','/uploads/test']:
            self.assertEqual(self.alice.get(path).status_code,404)

    def test_playlists_never_grant_access_to_foreign_tracks(self):
        tid=self.upload(); pid=self.post(self.bob,'/playlists',{'name':'Private'}).json['id']
        self.assertEqual(self.post(self.bob,f'/playlists/{pid}/tracks',{'track_id':tid}).status_code,404)
        self.assertEqual(self.alice.delete(f'/api/playlists/{pid}',headers=ORIGIN).status_code,404)
        self.assertEqual(self.post(self.alice,'/friends',{'username':'alice'}).status_code,400)
        self.post(self.alice,'/friends',{'username':'bob'})
        self.assertEqual(self.post(self.bob,'/friends',{'username':'alice'}).status_code,409)

    def test_login_rate_limit_and_cookie_flags(self):
        client=self.app.test_client()
        result=self.post(client,'/login',{'email':'alice@example.com','password':'test-password-123'})
        self.assertIn('HttpOnly',result.headers['Set-Cookie']); self.assertIn('SameSite=Strict',result.headers['Set-Cookie'])
        for _ in range(12): result=self.post(client,'/login',{'email':'alice@example.com','password':'wrong-password'})
        self.assertEqual(result.status_code,429)

if __name__ == '__main__': unittest.main()

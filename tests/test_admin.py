import io
import sqlite3
import tempfile
import unittest
from pathlib import Path
from server import create_app
from test_server import ORIGIN, sample

class AdminAccess(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.app=create_app(self.temp.name);self.app.testing=True
        self.client=self.app.test_client()
        self.client.post('/api/register',json={'email':'admin@example.com','password':'test-password-123'},headers=ORIGIN)
        self.user=self.client.get('/api/state').json['user']['id']
    def tearDown(self): self.temp.cleanup()
    def role(self,value):
        conn=sqlite3.connect(Path(self.temp.name)/'still.db')
        with conn: conn.execute('UPDATE users SET is_admin=? WHERE id=?',(value,self.user))
        conn.close()
    def test_admin_access_and_revocation(self):
        for path in ['/api/admin/overview','/api/admin/users','/api/admin/users/'+self.user]:
            self.assertEqual(self.app.test_client().get(path).status_code,401)
            self.assertEqual(self.client.get(path).status_code,403)
        self.role(1)
        self.assertEqual(self.client.get('/api/admin/overview').json['users'],1)
        data=self.client.get('/api/admin/users').json
        self.assertEqual(data['total'],1)
        self.assertNotIn('password',str(data));self.assertNotIn('token',str(data))
        self.assertEqual(self.client.get('/api/admin/users/'+self.user).status_code,200)
        self.role(0)
        self.assertEqual(self.client.get('/api/admin/users').status_code,403)
    def test_search_pagination_and_no_self_promotion(self):
        self.client.post('/api/profile',json={'username':'member','is_admin':1},headers=ORIGIN)
        self.assertEqual(self.client.get('/api/state').json['user']['is_admin'],0)
        self.role(1)
        self.assertEqual(self.client.get('/api/admin/users?q=ADMIN%40').json['total'],1)
        self.assertEqual(self.client.get('/api/admin/users?q=absent').json['total'],0)
        self.assertEqual(self.client.get('/api/admin/users?page=2').json['users'],[])
        self.assertEqual(self.client.get('/api/admin/users?page=bad').status_code,400)
        self.assertEqual(self.client.get('/api/admin/users/missing').status_code,404)
        self.assertEqual(self.client.get('/api/admin/users').headers['Cache-Control'],'no-store')

    def test_block_unblock_delete_and_self_protection(self):
        self.role(1)
        other=self.app.test_client()
        other.post('/api/register',json={'email':'member@example.com','password':'test-password-123'},headers=ORIGIN)
        user=other.get('/api/state').json['user']
        base='/api/admin/users/'+user['id']
        self.assertEqual(other.post(base+'/block',json={'blocked':True},headers=ORIGIN).status_code,403)
        self.assertEqual(self.client.post('/api/admin/users/'+self.user+'/block',json={'blocked':True},headers=ORIGIN).status_code,409)
        self.assertEqual(self.client.delete('/api/admin/users/'+self.user,json={'username':'anything'},headers=ORIGIN).status_code,409)
        self.assertEqual(self.client.post(base+'/block',json={'blocked':True},headers=ORIGIN).status_code,200)
        self.assertEqual(other.get('/api/state').status_code,401)
        self.assertEqual(other.post('/api/login',json={'email':'member@example.com','password':'test-password-123'},headers=ORIGIN).status_code,403)
        self.assertEqual(self.client.post(base+'/block',json={'blocked':False},headers=ORIGIN).status_code,200)
        self.assertEqual(other.post('/api/login',json={'email':'member@example.com','password':'test-password-123'},headers=ORIGIN).status_code,200)
        track=other.post('/api/tracks',data={'file':(io.BytesIO(sample()),'test.wav')},headers=ORIGIN).json
        file=Path(self.temp.name)/'uploads'/track['id']
        self.assertTrue(file.exists())
        other.post('/api/playlists',json={'name':'Temporary playlist'},headers=ORIGIN)
        self.assertEqual(self.client.delete(base,json={'username':'wrong'},headers=ORIGIN).status_code,400)
        self.assertEqual(self.client.delete(base,json={'username':user['username']},headers=ORIGIN).status_code,200)
        self.assertEqual(other.get('/api/state').status_code,401)
        self.assertEqual(self.client.get(base).status_code,404)
        self.assertFalse(file.exists())
        self.assertEqual(self.client.get('/api/admin/overview').json['playlists'],0)

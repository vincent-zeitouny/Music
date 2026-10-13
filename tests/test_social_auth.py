import os
import tempfile
import time
import unittest
from types import SimpleNamespace
from urllib.parse import urlparse, parse_qs
from unittest.mock import patch, Mock
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from server import create_app

class SocialAuth(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{'GOOGLE_CLIENT_ID':'test-client','GOOGLE_CLIENT_SECRET':'test-secret',
                                      'APPLE_CLIENT_ID':'','APPLE_TEAM_ID':'','APPLE_KEY_ID':'','APPLE_PRIVATE_KEY':'',
                                      'STILL_ORIGIN':'','STILL_HTTPS':'0'})
        self.env.start()
        self.app=create_app(self.temp.name);self.app.testing=True;self.client=self.app.test_client()
        self.key=rsa.generate_private_key(public_exponent=65537,key_size=2048)

    def tearDown(self):
        self.env.stop();self.temp.cleanup()

    def begin(self):
        result=self.client.get('/api/oauth/google/start')
        self.assertEqual(result.status_code,302)
        query=parse_qs(urlparse(result.location).query)
        self.assertEqual(query['code_challenge_method'],['S256'])
        return query

    def complete(self, query, nonce=None, audience='test-client'):
        token=jwt.encode({'iss':'https://accounts.google.com','aud':audience,'sub':'subject-123',
                          'iat':int(time.time()),'exp':int(time.time())+300,
                          'nonce':nonce or query['nonce'][0]},self.key,algorithm='RS256',headers={'kid':'test'})
        response=Mock();response.json.return_value={'id_token':token}
        with patch('social_auth.requests.post',return_value=response), patch('jwt.PyJWKClient.get_signing_key_from_jwt',return_value=SimpleNamespace(key=self.key.public_key())):
            return self.client.get('/api/oauth/google/callback',query_string={'state':query['state'][0],'code':'test-code'})

    def test_verified_identity_creates_session_and_reuses_account(self):
        query=self.begin();result=self.complete(query)
        self.assertEqual(result.location,'/')
        user=self.client.get('/api/state').json['user']
        self.assertTrue(user['username'].startswith('listener_'))
        replay=self.client.get('/api/oauth/google/callback',query_string={'state':query['state'][0],'code':'test-code'})
        self.assertIn('expired',replay.location)
        self.complete(self.begin())
        self.assertEqual(self.client.get('/api/state').json['user']['id'],user['id'])

    def test_wrong_nonce_wrong_audience_and_missing_binding_rejected(self):
        self.assertIn('failed',self.complete(self.begin(),nonce='wrong').location)
        self.assertEqual(self.client.get('/api/state').status_code,401)
        self.assertIn('failed',self.complete(self.begin(),audience='other-client').location)
        query=self.begin()
        attacker=self.app.test_client()
        result=attacker.get('/api/oauth/google/callback',query_string={'state':query['state'][0],'code':'test-code'})
        self.assertIn('expired',result.location)
        self.assertEqual(attacker.get('/api/state').status_code,401)

    def test_unconfigured_providers_and_forged_apple_callback(self):
        self.assertEqual(self.client.get('/api/auth/providers').json,{'google':True,'apple':False})
        self.assertIn('not_configured',self.client.get('/api/oauth/apple/start').location)
        result=self.client.post('/api/oauth/apple/callback',data={'state':'forged','code':'bad'})
        self.assertIn('expired',result.location)
        self.assertEqual(self.client.get('/api/state').status_code,401)

    def test_apple_form_post_with_signed_identity(self):
        with patch.dict(os.environ,{'APPLE_CLIENT_ID':'apple-service','APPLE_TEAM_ID':'team','APPLE_KEY_ID':'key',
                                   'APPLE_PRIVATE_KEY':'test-only','STILL_ORIGIN':'https://music.example','STILL_HTTPS':'1'}):
            start=self.client.get('/api/oauth/apple/start',base_url='https://music.example')
            query=parse_qs(urlparse(start.location).query)
            self.assertEqual(query['response_mode'],['form_post'])
            self.assertIn('SameSite=None',start.headers['Set-Cookie'])
            self.assertIn('Secure',start.headers['Set-Cookie'])
            token=jwt.encode({'iss':'https://appleid.apple.com','aud':'apple-service','sub':'apple-subject',
                              'iat':int(time.time()),'exp':int(time.time())+300,'nonce':query['nonce'][0]},self.key,algorithm='RS256')
            exchange=Mock();exchange.json.return_value={'id_token':token}
            with patch('social_auth.client_secret',return_value='mocked-client-secret'), patch('social_auth.requests.post',return_value=exchange), patch('jwt.PyJWKClient.get_signing_key_from_jwt',return_value=SimpleNamespace(key=self.key.public_key())):
                result=self.client.post('/api/oauth/apple/callback',base_url='https://music.example',data={'state':query['state'][0],'code':'test-code'},headers={'Origin':'https://appleid.apple.com'})
            self.assertEqual(result.location,'/')
            self.assertEqual(self.client.get('/api/state',base_url='https://music.example').status_code,200)

if __name__=='__main__':unittest.main()

"""Security response headers stay on every response without overwriting route headers."""
import os
import unittest
from unittest.mock import patch

from fastapi import FastAPI, Response
from fastapi.testclient import TestClient
from smart_cs.api.security_headers import APP_CSP, SecurityHeadersMiddleware


class SecurityHeaderTests(unittest.TestCase):
    def build(self):
        test_app = FastAPI()

        @test_app.get('/plain')
        def plain():
            return Response('ok', media_type='text/plain')

        @test_app.get('/sandbox')
        def sandbox():
            return Response('ok', headers={'Content-Security-Policy': 'sandbox'})

        test_app.add_middleware(SecurityHeadersMiddleware)
        return TestClient(test_app)

    def test_base_headers_keep_route_specific_csp(self):
        with patch.dict(os.environ, {'SECURITY_HSTS': '', 'AUTH_COOKIE_SECURE': 'false', 'APP_MODE': 'local_demo'}):
            client = self.build()
            plain = client.get('/plain')
            self.assertEqual(plain.headers['x-content-type-options'], 'nosniff')
            self.assertEqual(plain.headers['x-frame-options'], 'DENY')
            self.assertEqual(plain.headers['referrer-policy'], 'same-origin')
            self.assertIn('camera=()', plain.headers['permissions-policy'])
            self.assertEqual(plain.headers['content-security-policy'], APP_CSP)
            self.assertNotIn('strict-transport-security', plain.headers)
            sandbox = client.get('/sandbox')
            self.assertEqual(sandbox.headers['content-security-policy'], 'sandbox')
            self.assertEqual(sandbox.headers['x-frame-options'], 'DENY')

    def test_hsts_follows_secure_cookie_configuration_and_override(self):
        with patch.dict(os.environ, {'SECURITY_HSTS': '', 'AUTH_COOKIE_SECURE': 'true', 'APP_MODE': 'local_demo'}):
            self.assertEqual(self.build().get('/plain').headers['strict-transport-security'], 'max-age=31536000')
        with patch.dict(os.environ, {'SECURITY_HSTS': 'false', 'AUTH_COOKIE_SECURE': 'true', 'APP_MODE': 'local_demo'}):
            self.assertNotIn('strict-transport-security', self.build().get('/plain').headers)
        with patch.dict(os.environ, {'SECURITY_HSTS': 'true', 'AUTH_COOKIE_SECURE': 'false', 'APP_MODE': 'local_demo'}):
            self.assertEqual(self.build().get('/plain').headers['strict-transport-security'], 'max-age=31536000')


if __name__ == '__main__':
    unittest.main()

"""Baseline browser security headers and optional HTTPS enforcement."""
from __future__ import annotations

import os
from starlette.responses import PlainTextResponse, RedirectResponse

APP_CSP = "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
STATIC_HEADERS = [
    ('x-content-type-options', 'nosniff'),
    ('x-frame-options', 'DENY'),
    ('referrer-policy', 'same-origin'),
    ('permissions-policy', 'camera=(), microphone=(), geolocation=(), payment=(), usb=()'),
    ('content-security-policy', APP_CSP),
]


def https_required() -> bool:
    return os.getenv('FORCE_HTTPS', 'false').strip().lower() == 'true'


def hsts_enabled() -> bool:
    configured = os.getenv('SECURITY_HSTS')
    if configured is not None and configured.strip() != '':
        return configured.strip().lower() == 'true'
    return (https_required() or os.getenv('AUTH_COOKIE_SECURE', 'false').strip().lower() == 'true'
            or os.getenv('APP_MODE') == 'pilot')


class HttpsRedirectMiddleware:
    """When FORCE_HTTPS=true, redirect plaintext browser traffic to HTTPS.

    Reverse proxies may signal HTTPS through X-Forwarded-Proto. The container
    liveness endpoint stays on HTTP for the local Docker healthcheck.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get('type') != 'http' or not https_required():
            return await self.app(scope, receive, send)
        if scope.get('path') == '/health/live':
            return await self.app(scope, receive, send)
        headers = {name.lower(): value for name, value in scope.get('headers', [])}
        forwarded = headers.get(b'x-forwarded-proto', b'').decode('latin-1').split(',')[0].strip().lower()
        if scope.get('scheme') == 'https' or forwarded == 'https':
            return await self.app(scope, receive, send)
        host = headers.get(b'host', b'').decode('latin-1').strip()
        if not host:
            await PlainTextResponse('HTTPS is required.\n', status_code=400)(scope, receive, send)
            return
        query = scope.get('query_string', b'').decode('latin-1')
        target = 'https://' + host + scope.get('path', '/') + ('?' + query if query else '')
        await RedirectResponse(target, status_code=308)(scope, receive, send)


class SecurityHeadersMiddleware:
    """Pure ASGI middleware that preserves route-specific headers and SSE streaming."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope.get('type') != 'http':
            return await self.app(scope, receive, send)

        async def send_with_headers(message):
            if message['type'] == 'http.response.start':
                headers = list(message.get('headers', []))
                present = {name.lower() for name, _ in headers}

                def add(name, value):
                    key = name.lower().encode('latin-1')
                    if key not in present:
                        headers.append((key, value.encode('latin-1')))
                        present.add(key)

                for name, value in STATIC_HEADERS:
                    add(name, value)
                if scope.get('path', '').startswith('/assets/') and message.get('status', 200) < 400:
                    add('cache-control', 'public, max-age=31536000, immutable')
                if hsts_enabled():
                    add('strict-transport-security', 'max-age=31536000')
                message['headers'] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)

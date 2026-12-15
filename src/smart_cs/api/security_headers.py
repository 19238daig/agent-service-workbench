"""Baseline browser security headers applied to every HTTP response."""
from __future__ import annotations

import os

APP_CSP = "frame-ancestors 'none'; base-uri 'self'; form-action 'self'; object-src 'none'"
STATIC_HEADERS = [
    ('x-content-type-options', 'nosniff'),
    ('x-frame-options', 'DENY'),
    ('referrer-policy', 'same-origin'),
    ('permissions-policy', 'camera=(), microphone=(), geolocation=(), payment=(), usb=()'),
    ('content-security-policy', APP_CSP),
]


def hsts_enabled() -> bool:
    configured = os.getenv('SECURITY_HSTS')
    if configured is not None and configured.strip() != '':
        return configured.strip().lower() == 'true'
    return (os.getenv('AUTH_COOKIE_SECURE', 'false').strip().lower() == 'true'
            or os.getenv('APP_MODE') == 'pilot')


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
                if hsts_enabled():
                    add('strict-transport-security', 'max-age=31536000')
                message['headers'] = headers
            await send(message)

        await self.app(scope, receive, send_with_headers)

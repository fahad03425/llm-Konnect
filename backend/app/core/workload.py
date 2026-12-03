"""Bound expensive dashboard work before it enters Starlette's shared pool."""
from fastapi.responses import JSONResponse


class AnalyticsAdmissionMiddleware:
    def __init__(self, app, limit=12):
        self.app = app
        self.limit = limit
        self.active = 0

    async def __call__(self, scope, receive, send):
        if scope['type'] != 'http' or scope.get('method') == 'OPTIONS' or not scope['path'].startswith('/api/analytics/'):
            return await self.app(scope, receive, send)
        # No await between checking and reserving: atomic on the event loop.
        if self.active >= self.limit:
            response = JSONResponse(status_code=503, content={'detail': 'Dashboard calculations are busy. Please retry shortly.'}, headers={'Retry-After': '15'})
            return await response(scope, receive, send)
        self.active += 1
        try:
            await self.app(scope, receive, send)
        finally:
            self.active -= 1

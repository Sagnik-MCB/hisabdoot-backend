"""3rd break test 10 Dec 2026: a 20 MB body was read and parsed before any check.

Bodies over the limit get 413 without being read: by Content-Length when it is sent, and by
counting the bytes when it is not. A backup import may be bigger than any other request."""
import json

MAX_BODY = 2 * 1024 * 1024
MAX_IMPORT = 64 * 1024 * 1024
IMPORT_PATH = "/api/v1/backup/import"


class BodyLimitMiddleware:
    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        limit = MAX_IMPORT if scope.get("path") == IMPORT_PATH else MAX_BODY
        for k, v in scope.get("headers") or []:
            if k == b"content-length":
                try:
                    too_big = int(v) > limit
                except ValueError:
                    too_big = True
                if too_big:
                    return await _reject(send)
        seen = 0
        over = False
        rejected = False

        async def counted():
            # Past the limit the app is told the body has ended; whatever it answers is
            # replaced with 413 below.
            nonlocal seen, over
            if over:
                return {"type": "http.request", "body": b"", "more_body": False}
            msg = await receive()
            if msg["type"] == "http.request":
                seen += len(msg.get("body", b""))
                if seen > limit:
                    over = True
                    return {"type": "http.request", "body": b"", "more_body": False}
            return msg

        async def guarded_send(msg):
            nonlocal rejected
            if over:
                if not rejected:
                    rejected = True
                    await _reject(send)
                return
            await send(msg)

        await self.app(scope, counted, guarded_send)


async def _reject(send):
    body = json.dumps({"detail": "body_too_large"}).encode()
    await send({"type": "http.response.start", "status": 413,
                "headers": [(b"content-type", b"application/json"),
                            (b"content-length", str(len(body)).encode())]})
    await send({"type": "http.response.body", "body": body})

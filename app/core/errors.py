from typing import Any, Optional

from fastapi import Request
from fastapi.responses import JSONResponse


class ApiError(Exception):
    """Error rendered as {"detail": <code>, **extra} (contract error shape)."""

    def __init__(self, status_code: int, detail: str, headers: Optional[dict] = None, **extra: Any):
        self.status_code = status_code
        self.detail = detail
        self.headers = headers
        self.extra = extra


async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code,
                        content={"detail": exc.detail, **exc.extra},
                        headers=exc.headers)

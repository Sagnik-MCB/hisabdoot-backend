from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import DataError, IntegrityError

from app.api.v1.router import api_router
from app.core.body_limit import BodyLimitMiddleware
from app.core.config import settings
from app.core.database import engine
from app.core.errors import ApiError, api_error_handler

# Schema is managed by Alembic only (`alembic upgrade head` runs before the server starts).
# Per-user defaults are seeded on registration (app/services/seed.py).

app = FastAPI(
    title="Hisabdoot API",
    description="Personal finance tracker — Know your money. Stay in control.",
    version="0.2.0",
)

app.add_exception_handler(ApiError, api_error_handler)


# Break testing 09 Dec 2026: a database refusal is the caller's problem, not a server crash.
async def _integrity_error(_, __):   # e.g. two requests made the same row at once
    return JSONResponse(status_code=409, content={"detail": "conflict"})


async def _data_error(_, __):   # e.g. a number too big for its column
    return JSONResponse(status_code=422, content={"detail": "invalid_value"})


app.add_exception_handler(IntegrityError, _integrity_error)
app.add_exception_handler(DataError, _data_error)

app.add_middleware(BodyLimitMiddleware)   # inside CORS, so a 413 still carries CORS headers
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Total-Count"],
)

app.include_router(api_router, prefix="/api/v1")


@app.get("/")
def root():
    return {"app": "Hisabdoot", "version": "0.2.0", "status": "ok"}


@app.get("/health")
def health():
    try:
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
    except Exception:
        return JSONResponse(status_code=503, content={"status": "error", "db": "unreachable"})
    return {"status": "ok", "db": "ok"}

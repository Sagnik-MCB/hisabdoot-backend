# hisabdoot-backend
## Local setup
```
python -m venv .venv && .venv/Scripts/pip install -r requirements.txt
createdb -U postgres hisabdoot && createdb -U postgres hisabdoot_test
cp .env.example .env   # set DATABASE_URL (local Postgres) and SECRET_KEY
.venv/Scripts/alembic upgrade head
.venv/Scripts/uvicorn app.main:app --reload
.venv/Scripts/python -m pytest      # uses TEST_DATABASE_URL (default local hisabdoot_test)
```

## Migrations
`0001` baseline (= pre-Sprint-1 schema) → `0002` users / user_id / enc columns / account types.
`alembic/versions_later/0003_user_not_null.py` is intentionally outside `versions/`: move it into
`alembic/versions/` only after the first user registered on live and claimed the legacy rows.
The start command runs `alembic upgrade head` before uvicorn.

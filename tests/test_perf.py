"""HIS-97 (NF-02): saving and recalculation stay under 1 second with 20,000 entries.

The 20,000 entries are written straight to the database (a year of history plus this month),
then the app's real calls are timed: save an entry, reload the month plan, the first page of
entries and the accounts. Decision 06 Dec 2026: timed locally; the phone check is manual."""
import time

from app.core.security import new_id
from app.models.transaction import Transaction
from app.services.calc import add_days, today_str
from tests.conftest import auth, make_plan, register

API = "/api/v1"
N = 20_000
LIMIT_S = 1.0


def _seed(client, db):
    tok = register(client)
    h = auth(tok)
    items = [{"name": f"Item {i}", "E": 300_000, "type": "daily"} if i % 2 else
             {"name": f"Item {i}", "E": 300_000, "type": "occasional"} for i in range(12)]
    plan = make_plan(client, h, items=items, M=10_000_000)
    accs = [a["id"] for a in client.get(f"{API}/accounts", headers=h).json()]
    cats = [c["id"] for c in client.get(f"{API}/categories", headers=h).json() if c["kind"] == "expense"]
    td = today_str()
    item_ids = [it["id"] for it in plan["items"]]
    from app.models.user import User
    user_id = db.query(User.id).first()[0]
    rows = []
    for i in range(N):
        d = add_days(td, -(i % 365))
        this_month = d[:7] == td[:7]
        rows.append(dict(id=new_id(), user_id=user_id, type="expense", amt=100 + i % 5000, date=d,
                         time="13:00", acc=accs[i % len(accs)], cat=cats[i % len(cats)],
                         item_id=item_ids[i % len(item_ids)] if this_month else None,
                         note=f"entry {i}", tags=["t%d" % (i % 7)], pre_plan=False, hidden=False,
                         oneoff=False))
    db.bulk_insert_mappings(Transaction, rows)
    db.commit()
    return h, accs, cats, item_ids


def _timed(fn):
    t0 = time.perf_counter()
    r = fn()
    return r, time.perf_counter() - t0


def test_save_and_recalc_under_one_second_with_20000_entries(client, db):
    h, accs, cats, item_ids = _seed(client, db)
    mk = today_str()[:7]
    body = {"type": "expense", "amt": 12_345, "date": today_str(), "acc": accs[0], "cat": cats[0],
            "item_id": item_ids[1]}
    client.get(f"{API}/plans/{mk}", headers=h)   # warm up (first request imports/compiles)
    r, t_save = _timed(lambda: client.post(f"{API}/transactions", headers=h, json=body))
    assert r.status_code == 201, r.text
    r, t_plan = _timed(lambda: client.get(f"{API}/plans/{mk}", headers=h))
    assert r.status_code == 200
    r, t_page = _timed(lambda: client.get(f"{API}/transactions?limit=200", headers=h))
    assert r.status_code == 200 and r.headers["X-Total-Count"] == str(N + 1)
    r, t_acc = _timed(lambda: client.get(f"{API}/accounts", headers=h))
    assert r.status_code == 200
    print(f"\nsave {t_save:.3f}s plan {t_plan:.3f}s page {t_page:.3f}s accounts {t_acc:.3f}s")
    assert t_save + t_plan < LIMIT_S, (t_save, t_plan)
    assert t_page < LIMIT_S and t_acc < LIMIT_S

"""HIS-12: BRD acceptance tests on the integer-paise engine."""
from fractions import Fraction

import pytest

from app.core.security import new_id
from app.models import Account, MonthlyPlan, PlanItem, Transaction, User
from app.services import calc

MK = "2026-11"  # 30 days


@pytest.fixture
def uid(db):
    u = User(id=new_id(), email=f"{new_id()}@hisab.dev", password_hash="x", token_version=0)
    db.add(u); db.flush()
    db.add(Account(id=new_id(), user_id=u.id, name="Cash", type="cash", opening=0))
    db.commit()
    return u.id


def _acc(db, uid):
    return db.query(Account).filter(Account.user_id == uid).first().id


def _plan(db, uid, M, items):
    p = MonthlyPlan(id=new_id(), user_id=uid, month_key=MK, M=M, saved_at=f"{MK}-01")
    db.add(p); db.flush()
    out = {}
    for i, (name, E, typ) in enumerate(items):
        it = PlanItem(id=new_id(), user_id=uid, plan_id=p.id, name=name, E=E, plan_e=E, type=typ,
                      done=False, hidden=False, removed=False, sort_order=i, alerted={})
        db.add(it); out[name] = it
    db.commit()
    return p, out


def _spend(db, uid, item, amt, date, **kw):
    t = Transaction(id=new_id(), user_id=uid, type="expense", amt=amt, date=date, time="12:00",
                    acc=_acc(db, uid), item_id=item.id if item else None, note="", tags=[],
                    hidden=False, oneoff=False, pre_plan=False, **kw)
    db.add(t); db.commit()
    return t


def _assert_ints(d):
    for k in ("X", "remaining", "today_spent", "limit", "can", "F"):
        assert type(d[k]) is int, k


def test_round_half_up():
    assert calc.round_half_up(Fraction(5, 2)) == 3
    assert calc.round_half_up(Fraction(-5, 2)) == -3
    assert calc.round_half_up(Fraction(7, 3)) == 2


def test_at02_food_limit_forecast_status(db, uid):
    _, items = _plan(db, uid, 5000000, [("Food", 900000, "daily")])
    food = items["Food"]
    for d in range(1, 11):                      # ₹3,600 over 10 days
        _spent = _spend(db, uid, food, 36000, f"{MK}-{d:02d}")
    s = calc.item_stats(db, uid, MK, food, today=f"{MK}-11")
    _assert_ints(s)
    assert s["limit"] == 27000                  # ₹270
    assert s["can"] == 27000
    # decision 06 Dec 2026: front-loaded month (65% in the first 18 days). By day 10 the plan
    # expects ₹3,250; ₹3,600 is a pace of 1.108, so the ₹5,425 planned after today becomes ₹6,009.23
    assert s["F"] == 960923                     # ≈ ₹9,609.23
    assert round(s["F"] / 100) == 9609
    # 40% used but forecast above estimate -> separate "Overspend Risk" status (client decision, 04 Dec 2026)
    assert s["status"] == "Overspend Risk" and s["forecast_over"] is True
    assert type(calc.forecast_es(db, uid, MK, today=f"{MK}-11")) is int


def test_at03_es_changes_need_approval(db, uid):
    plan, it = _plan(db, uid, 5000000, [("Rent", 1500000, "fixed"), ("Shopping", 500000, "occasional"),
                                        ("Food", 900000, "daily"), ("Other", 1100000, "occasional")])
    assert calc.approved_es(plan) == 1000000                 # starts at ₹10,000
    _spend(db, uid, it["Rent"], 1500000, f"{MK}-02")
    it["Rent"].done = True
    _spend(db, uid, it["Shopping"], 420000, f"{MK}-05")
    it["Shopping"].done = True
    db.commit()
    pend = calc.pending_list(db, uid, MK, today=f"{MK}-06")
    assert [(p["key"], p["amt"]) for p in pend] == [(f"i:{it['Shopping'].id}", 80000)]
    assert calc.approved_es(plan) == 1000000                 # still pending
    calc.approve(db, uid, [p["key"] for p in pend], MK, today=f"{MK}-06")
    db.refresh(plan)
    assert calc.approved_es(plan) == 1080000                 # ₹10,800

    _spend(db, uid, it["Food"], 1000000, f"{MK}-07")
    pend = calc.pending_list(db, uid, MK, today=f"{MK}-07")
    assert [(p["amt"], p["cause"]) for p in pend] == [(-100000, "Spending beyond estimate")]
    calc.approve(db, uid, [p["key"] for p in pend], MK, today=f"{MK}-07")
    db.refresh(plan)
    assert calc.approved_es(plan) == 980000                  # ₹9,800
    assert calc.formula_es(db, uid, MK) == 980000            # BR-01
    assert [i.E for i in plan.items] == [1500000, 500000, 900000, 1100000]  # estimates unchanged


def test_at05_delete_overspend_entry(db, uid):
    plan, it = _plan(db, uid, 5000000, [("Food", 900000, "daily")])
    # pending change is withdrawn when the entry is deleted
    t = _spend(db, uid, it["Food"], 1000000, f"{MK}-05")
    assert len(calc.pending_list(db, uid, MK)) == 1
    db.delete(t); db.commit()
    assert calc.pending_list(db, uid, MK) == []
    # an approved change gets a reversal to approve
    t = _spend(db, uid, it["Food"], 1000000, f"{MK}-05")
    calc.approve(db, uid, [p["key"] for p in calc.pending_list(db, uid, MK)], MK)
    db.refresh(plan)
    assert calc.approved_es(plan) == 4000000
    db.delete(t); db.commit()
    pend = calc.pending_list(db, uid, MK)
    assert len(pend) == 1 and pend[0]["amt"] == 100000 and pend[0]["cause"].startswith("Reversal")
    calc.approve(db, uid, [pend[0]["key"]], MK)
    db.refresh(plan)
    assert calc.approved_es(plan) == 4100000


def test_status_thresholds_integer(db, uid):
    _, it = _plan(db, uid, 100, [("A", 1000, "occasional"), ("B", 1000, "occasional"),
                                 ("C", 1000, "occasional")])
    _spend(db, uid, it["A"], 749, f"{MK}-02")
    _spend(db, uid, it["B"], 750, f"{MK}-02")
    _spend(db, uid, it["C"], 900, f"{MK}-02")
    st = lambda n: calc.item_stats(db, uid, MK, it[n], today=f"{MK}-03")["status"]  # noqa: E731
    assert (st("A"), st("B"), st("C")) == ("Safe", "Watch", "Critical")


def test_unplanned_and_income(db, uid):
    plan, _ = _plan(db, uid, 1000, [])
    _spend(db, uid, None, 300, f"{MK}-02")
    db.add(Transaction(id=new_id(), user_id=uid, type="income", amt=500, date=f"{MK}-03", time="1",
                       acc=_acc(db, uid), note="", tags=[], hidden=False, oneoff=False, pre_plan=False))
    db.commit()
    assert calc.formula_es(db, uid, MK) == 1200
    causes = sorted(p["cause"] for p in calc.pending_list(db, uid, MK))
    assert causes == ["Money added", "Unplanned expense"]

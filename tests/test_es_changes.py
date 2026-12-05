"""Sprint 3 (HIS-30, HIS-33, HIS-34, HIS-36): every saving-change rule of ES-12, checked on
the engine, with the BR-01 invariant (approved + pending == formula) after every step."""
import pytest

from app.core.security import new_id
from app.models import Account, MonthlyPlan, PlanItem, Transaction, User
from app.services import calc

MK = "2026-11"  # 30 days, a closed past month for "today" in these tests
TD = f"{MK}-15"


@pytest.fixture
def uid(db):
    u = User(id=new_id(), email=f"{new_id()}@hisab.dev", password_hash="x", token_version=0)
    db.add(u); db.flush()
    db.add(Account(id=new_id(), user_id=u.id, name="Cash", type="cash", opening=0))
    db.add(Account(id=new_id(), user_id=u.id, name="Bank", type="bank", opening=0))
    db.commit()
    return u.id


def _accs(db, uid):
    return {a.name: a.id for a in db.query(Account).filter(Account.user_id == uid)}


def _plan(db, uid, M, items):
    p = MonthlyPlan(id=new_id(), user_id=uid, month_key=MK, M=M, M0=M, saved_at=f"{MK}-01")
    db.add(p); db.flush()
    out = {}
    for i, (name, E, typ) in enumerate(items):
        it = PlanItem(id=new_id(), user_id=uid, plan_id=p.id, name=name, E=E, plan_e=E, type=typ,
                      due=5 if typ == "fixed" else None, done=False, hidden=False, removed=False,
                      sort_order=i, alerted={})
        db.add(it); out[name] = it
    db.commit()
    return p, out


def _txn(db, uid, amt, item=None, typ="expense", date=f"{MK}-10", **kw):
    a = _accs(db, uid)
    t = Transaction(id=new_id(), user_id=uid, type=typ, amt=amt, date=date, time="12:00",
                    acc=a["Cash"], item_id=item.id if item else None, note="", tags=[],
                    hidden=False, oneoff=False, pre_plan=False, **kw)
    db.add(t); db.commit()
    return t


def pend(db, uid):
    return sorted((p["amt"], p["cause"]) for p in calc.pending_list(db, uid, MK, today=TD))


def br01(db, uid, plan):
    db.refresh(plan)
    total = sum(p["amt"] for p in calc.pending_list(db, uid, MK, today=TD))
    assert calc.approved_es(plan) + total == calc.formula_es(db, uid, MK)


def approve_all(db, uid, plan):
    calc.approve(db, uid, [p["key"] for p in calc.pending_list(db, uid, MK, today=TD)], MK, today=TD)
    db.refresh(plan)


# ── HIS-30 (ES-10) ───────────────────────────────────────────────────────────

def test_es10_start_without_approval(db, uid):
    plan, _ = _plan(db, uid, 5000000, [("Rent", 1500000, "fixed"), ("Food", 900000, "daily"),
                                       ("Shopping", 500000, "occasional"), ("Other", 1100000, "occasional")])
    assert calc.approved_es(plan) == calc.formula_es(db, uid, MK) == 1000000   # ₹50,000 − ₹40,000
    assert pend(db, uid) == []
    # BR-03: expected income does nothing until it is entered
    _txn(db, uid, 200000, typ="income")
    assert pend(db, uid) == [(200000, "Money added")]
    br01(db, uid, plan)


def test_money_in_hand_correction_is_a_pending_change(db, uid):
    plan, _ = _plan(db, uid, 1000000, [("Food", 400000, "daily")])
    plan.M = 1050000; db.commit()
    assert calc.approved_es(plan) == 600000                     # does not move by itself
    assert pend(db, uid) == [(50000, "Money in hand corrected")]
    br01(db, uid, plan)
    approve_all(db, uid, plan)
    assert calc.approved_es(plan) == 650000 and pend(db, uid) == []


# ── HIS-34 (ES-12) ───────────────────────────────────────────────────────────

def test_es12_spending_rules(db, uid):
    plan, it = _plan(db, uid, 5000000, [("Food", 900000, "daily"), ("Shopping", 500000, "occasional")])
    _txn(db, uid, 300000, it["Food"])                              # within estimate
    assert pend(db, uid) == []
    a = _accs(db, uid)
    _txn(db, uid, 100000, typ="transfer", to_acc=a["Bank"])        # transfer
    assert pend(db, uid) == []
    _txn(db, uid, 700000, it["Food"])                              # 1,00,000 beyond
    assert pend(db, uid) == [(-100000, "Spending beyond estimate")]
    br01(db, uid, plan)
    _txn(db, uid, 25000)                                           # unplanned
    _txn(db, uid, 40000, typ="income")                             # money added
    assert pend(db, uid) == [(-100000, "Spending beyond estimate"), (-25000, "Unplanned expense"),
                             (40000, "Money added")]
    br01(db, uid, plan)
    approve_all(db, uid, plan)
    assert calc.approved_es(plan) == 3600000 - 100000 - 25000 + 40000
    # HIS-36: more overspend after approval -> only the new excess is pending
    _txn(db, uid, 50000, it["Food"])
    assert pend(db, uid) == [(-50000, "Spending beyond estimate")]
    assert [i.E for i in plan.items] == [900000, 500000]           # BR-05: estimates unchanged
    br01(db, uid, plan)


def test_es12_complete_reopen_and_new_spending(db, uid):
    plan, it = _plan(db, uid, 2000000, [("Shopping", 500000, "occasional"), ("Rent", 800000, "fixed")])
    sh = it["Shopping"]
    _txn(db, uid, 420000, sh)
    sh.done = True; sh.done_date = TD; db.commit()                 # complete below estimate
    assert pend(db, uid) == [(80000, "Completed below estimate")]
    approve_all(db, uid, plan)
    _txn(db, uid, 30000, sh)                                       # new spending on a completed item
    assert pend(db, uid) == [(-30000, "New spending on a completed item")]
    br01(db, uid, plan)
    approve_all(db, uid, plan)
    sh.done = False; sh.done_date = None; db.commit()              # reopen: unspent restored
    assert pend(db, uid) == [(-50000, "Reversal: item reopened or entry corrected")]
    br01(db, uid, plan)
    # fixed item paid at its estimate ("Mark paid" = complete): no change
    _txn(db, uid, 800000, it["Rent"])
    it["Rent"].done = True; db.commit()
    assert (-50000, "Reversal: item reopened or entry corrected") in pend(db, uid) and len(pend(db, uid)) == 1
    # completing at or above the estimate causes no further change
    approve_all(db, uid, plan)
    _txn(db, uid, 50000, sh)                                       # 4,50,000 + 50,000 = estimate
    sh.done = True; db.commit()
    assert pend(db, uid) == []


def test_es12_item_added_and_removed(db, uid):
    plan, it = _plan(db, uid, 2000000, [("Gift", 300000, "occasional")])
    extra = PlanItem(id=new_id(), user_id=uid, plan_id=plan.id, name="Trip", E=200000, plan_e=None,
                     type="occasional", done=False, hidden=False, removed=False, sort_order=1, alerted={})
    db.add(extra); db.commit()
    assert pend(db, uid) == [(-200000, "Item added mid-month")]
    approve_all(db, uid, plan)
    it["Gift"].removed = True; db.commit()                         # unused item removed
    assert pend(db, uid) == [(300000, "Unused item removed")]
    br01(db, uid, plan)


def test_pending_does_not_block_entries(db, uid):
    plan, it = _plan(db, uid, 100000, [("Food", 1000, "daily")])
    _txn(db, uid, 5000, it["Food"])
    _txn(db, uid, 5000, it["Food"])
    assert pend(db, uid) == [(-9000, "Spending beyond estimate")]
    br01(db, uid, plan)


# ── HIS-33 (ES-02) ───────────────────────────────────────────────────────────

def test_es02_remaining_by_item_type(db, uid):
    _, it = _plan(db, uid, 5000000, [("Rent", 800000, "fixed"), ("Shopping", 500000, "occasional"),
                                     ("Food", 900000, "daily")])
    s = calc.item_stats(db, uid, MK, it["Rent"], today=TD)
    assert s["can"] == 800000 and s["remaining"] == 800000          # reserved until paid
    _txn(db, uid, 600000, it["Shopping"])
    assert calc.item_stats(db, uid, MK, it["Shopping"], today=TD)["can"] == 0   # never below zero
    it["Rent"].done = True; db.commit()
    s = calc.item_stats(db, uid, MK, it["Rent"], today=TD)
    assert (s["can"], s["limit"], s["status"]) == (0, 0, "Completed")
    # last day of the month: the whole balance is today's limit
    _txn(db, uid, 870000, it["Food"], date=f"{MK}-29")
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-30")
    assert s["limit"] == 30000 and s["can"] == 30000

"""Sprint 4 HIS-37 (ES-06): month-end forecast, on the integer-paise engine."""
from app.services import calc
from tests.test_calc import MK, _plan, _spend, uid  # noqa: F401  (uid is a fixture)


def test_no_days_yet_uses_the_estimate_rate(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-01")      # n = 0
    assert s["F"] == 900000 and s["status"] == "Safe"


def test_after_14_days_only_the_actual_rate_counts(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    for d in range(1, 15):                                             # ₹200 a day for 14 days
        _spend(db, uid, it["Food"], 20000, f"{MK}-{d:02d}")
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-15")     # n = 14, w = 1
    assert s["F"] == 280000 + 20000 * 16                               # X + rate × days left


def test_one_off_spending_is_left_out_of_the_rate(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    for d in range(1, 15):
        _spend(db, uid, it["Food"], 20000, f"{MK}-{d:02d}")
    party = _spend(db, uid, it["Food"], 100000, f"{MK}-03")            # a one-off party
    party.oneoff = True
    db.commit()
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-15")
    assert s["F"] == 380000 + 20000 * 16


def test_fixed_occasional_and_completed_items(db, uid):
    _, it = _plan(db, uid, 3000000, [("Rent", 1500000, "fixed"), ("Shop", 500000, "occasional"),
                                     ("Gift", 300000, "occasional")])
    _spend(db, uid, it["Shop"], 600000, f"{MK}-04")
    _spend(db, uid, it["Gift"], 100000, f"{MK}-04")
    it["Gift"].done = True
    db.commit()
    stats = {n: calc.item_stats(db, uid, MK, i, today=f"{MK}-10") for n, i in it.items()}
    assert stats["Rent"]["F"] == 1500000          # open fixed: F = E
    assert stats["Shop"]["F"] == 600000           # open occasional: larger of E and X
    assert stats["Gift"]["F"] == 100000           # completed: F = X


def test_forecast_saving_subtracts_only_forecast_above_spending(db, uid):
    _, it = _plan(db, uid, 5000000, [("Food", 900000, "daily"), ("Shop", 500000, "occasional")])
    for d in range(1, 11):                        # AT-02 food pattern
        _spend(db, uid, it["Food"], 36000, f"{MK}-{d:02d}")
    _spend(db, uid, it["Shop"], 600000, f"{MK}-05")
    es = calc.formula_es(db, uid, MK)
    fe = calc.forecast_es(db, uid, MK, today=f"{MK}-11")
    # Food: F 1045714 above max(E, X) = 900000; Shop: F = X, nothing more
    assert fe == es - (1045714 - 900000)
    assert type(fe) is int

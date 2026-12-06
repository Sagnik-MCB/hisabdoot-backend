"""Sprint 4 HIS-37 (ES-06): month-end forecast, on the integer-paise engine."""
from app.services import calc
from tests.test_calc import MK, _plan, _spend, uid  # noqa: F401  (uid is a fixture)


def test_no_days_yet_uses_the_estimate_rate(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-01")      # n = 0
    assert s["F"] == 30000 * 29 and s["status"] == "Safe"               # today not spent yet
    _spend(db, uid, it["Food"], 5000, f"{MK}-01")
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-01")
    assert s["F"] == 5000 + 30000 * 29                                  # today's entry counts at once


def test_weight_is_18_days(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    for d in range(1, 15):                                             # ₹200 a day for 14 days
        _spend(db, uid, it["Food"], 20000, f"{MK}-{d:02d}")
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-15")     # n = 14, w = 14/18
    assert s["F"] == 613333                                            # still partly the estimate rate
    for d in range(15, 19):
        _spend(db, uid, it["Food"], 20000, f"{MK}-{d:02d}")
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-19")     # n = 18, w = 1
    assert s["F"] == 360000 + 20000 * 11                               # X + actual rate × days after today


def test_every_entry_moves_the_forecast(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    for d in range(1, 11):
        _spend(db, uid, it["Food"], 30000, f"{MK}-{d:02d}")
    before = calc.forecast_es(db, uid, MK, today=f"{MK}-11")
    _spend(db, uid, it["Food"], 12345, f"{MK}-11")
    assert calc.forecast_es(db, uid, MK, today=f"{MK}-11") == before - 12345


def test_one_off_spending_is_left_out_of_the_rate(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    for d in range(1, 19):
        _spend(db, uid, it["Food"], 20000, f"{MK}-{d:02d}")
    party = _spend(db, uid, it["Food"], 100000, f"{MK}-03")            # a one-off party
    party.oneoff = True
    db.commit()
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-19")
    assert s["F"] == 460000 + 20000 * 11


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


def test_forecast_saving_moves_both_ways(db, uid):
    _, it = _plan(db, uid, 5000000, [("Food", 900000, "daily"), ("Shop", 500000, "occasional")])
    for d in range(1, 11):                        # AT-02 food pattern: heading above the estimate
        _spend(db, uid, it["Food"], 36000, f"{MK}-{d:02d}")
    _spend(db, uid, it["Shop"], 600000, f"{MK}-05")
    es = calc.formula_es(db, uid, MK)
    fe = calc.forecast_es(db, uid, MK, today=f"{MK}-11")
    # Food: F 993333 above E 900000 lowers it; Shop: F = X, already counted
    assert fe == es - (993333 - 900000)
    assert type(fe) is int


def test_spending_less_raises_the_forecast_saving(db, uid):
    _, it = _plan(db, uid, 5000000, [("Food", 900000, "daily")])
    for d in range(1, 19):                        # ₹200 a day against ₹300 planned
        _spend(db, uid, it["Food"], 20000, f"{MK}-{d:02d}")
    es = calc.formula_es(db, uid, MK)
    assert calc.forecast_es(db, uid, MK, today=f"{MK}-19") == es + (900000 - 580000)
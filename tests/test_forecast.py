"""Sprint 4 HIS-37 (ES-06): month-end forecast, on the integer-paise engine."""
from fractions import Fraction
from app.services import calc
from tests.test_calc import MK, _plan, _spend, uid  # noqa: F401  (uid is a fixture)


def test_month_profile_is_front_loaded():
    assert calc.profile_share(18, 30) == Fraction(65, 100)       # 65% in the first 18 days
    assert calc.profile_share(30, 30) == 1 and calc.profile_share(0, 31) == 0
    assert calc.profile_share(9, 28) == Fraction(65, 200)
    assert calc.profile_share(23, 28) == Fraction(65, 100) + Fraction(35, 100) * 5 / 10


def test_no_days_yet_uses_the_plan(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-01")      # n = 0
    assert s["F"] == 867500 and s["status"] == "Safe"                   # today's ₹325 not spent yet
    _spend(db, uid, it["Food"], 5000, f"{MK}-01")
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-01")
    assert s["F"] == 872500                                             # today's entry counts at once


def test_spending_on_plan_forecasts_the_estimate(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    for d in range(1, 11):                                              # ₹325 a day = the profile
        _spend(db, uid, it["Food"], 32500, f"{MK}-{d:02d}")
    _spend(db, uid, it["Food"], 32500, f"{MK}-11")                      # and today's share
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-11")
    assert s["F"] == 900000 and s["status"] == "Safe"


def test_even_spending_is_below_a_front_loaded_plan(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    for d in range(1, 11):                                              # ₹300 a day, less than ₹325
        _spend(db, uid, it["Food"], 30000, f"{MK}-{d:02d}")
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-11")
    assert s["F"] == 800769


def test_every_entry_moves_the_forecast(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    for d in range(1, 11):
        _spend(db, uid, it["Food"], 30000, f"{MK}-{d:02d}")
    before = calc.forecast_es(db, uid, MK, today=f"{MK}-11")
    _spend(db, uid, it["Food"], 12345, f"{MK}-11")
    assert calc.forecast_es(db, uid, MK, today=f"{MK}-11") == before - 12345


def test_one_off_spending_is_left_out_of_the_pace(db, uid):
    _, it = _plan(db, uid, 1000000, [("Food", 900000, "daily")])
    for d in range(1, 19):
        _spend(db, uid, it["Food"], 20000, f"{MK}-{d:02d}")
    party = _spend(db, uid, it["Food"], 100000, f"{MK}-03")            # a one-off party
    party.oneoff = True
    db.commit()
    s = calc.item_stats(db, uid, MK, it["Food"], today=f"{MK}-19")
    assert s["F"] == 637692                                            # = 537692 without the party + ₹1,000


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
    # Food: F 960923 above E 900000 lowers it; Shop: F = X, already counted
    assert fe == es - (960923 - 900000)
    assert type(fe) is int


def test_spending_less_raises_the_forecast_saving(db, uid):
    _, it = _plan(db, uid, 5000000, [("Food", 900000, "daily")])
    for d in range(1, 19):                        # ₹200 a day against ₹325 planned
        _spend(db, uid, it["Food"], 20000, f"{MK}-{d:02d}")
    es = calc.formula_es(db, uid, MK)
    assert calc.forecast_es(db, uid, MK, today=f"{MK}-19") == es + (900000 - 537692)

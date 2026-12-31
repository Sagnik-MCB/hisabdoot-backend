"""
Report data service — mirrors prototype reportData() and buildReport().
"""
from typing import List, Dict, Any, Optional
from datetime import date as _date
from app.core.errors import ApiError
from sqlalchemy.orm import Session

from app.models.transaction import Transaction
from app.models.plan import MonthlyPlan
from app.schemas.report import ReportPeriod, ReportData, ChartRow
from app.services.calc import (
    mk_of, today_str, days_in, add_days, add_month,
    REVEAL_KEY, shown, approved_es, get_plan, hidden_item_ids, round_half_up,
    MONTHS, d_label, m_label, spent,
)
from fractions import Fraction

MAX_REPORT_BYTES = 5_000_000 - 100_000   # HIS-96 (NF-07): under 5 MB, with a margin
NOTE_MAX = 120
SPENDS_PER_PAGE = 10   # 31 Dec 2026: All spends, in the app and the file
TX_SLOT = "\x00TX\x00"
SP_SLOT = "\x00SP\x00"

PAL = ["#08765D","#F4B740","#E45D50","#3B6FD4","#7BD3B1","#8B5CC4","#C2417A","#6B7C86"]


MAX_RANGE_DAYS = 3660


def _range(period: ReportPeriod):
    """Return (from_date, to_date, label)."""
    if period.kind == "day":
        d = period.date or today_str()
        return d, d, _d_full(d)
    elif period.kind == "week":
        d = period.date or today_str()
        from datetime import date
        dt = date.fromisoformat(d)
        a = add_days(d, -((dt.weekday() + 1) % 7))  # HIS-62 (decision 06 Dec 2026): Sunday-Saturday
        b = add_days(a, 6)
        return a, b, f"{d_label(a)} – {_d_full(b)}"
    elif period.kind == "month":
        d = period.date or today_str()
        mk = mk_of(d)
        return f"{mk}-01", f"{mk}-{days_in(mk):02d}", m_label(mk)
    elif period.kind == "fy":
        d = period.date or today_str()
        y, m = int(d[:4]), int(d[5:7])
        if m < 4:
            y -= 1
        return f"{y}-04-01", f"{y+1}-03-31", f"FY {y}–{str(y+1)[2:]}"
    else:
        a = period.from_date or today_str()
        b = period.to_date or today_str()
        if a > b:
            a, b = b, a
        # 3rd break test 10 Dec 2026: 2000-2100 took 40 s; a custom range is at most 10 years
        if (_date.fromisoformat(b) - _date.fromisoformat(a)).days > MAX_RANGE_DAYS:
            raise ApiError(422, "range_too_long", max_days=MAX_RANGE_DAYS)
        return a, b, f"{_d_full(a)} to {_d_full(b)}"


def _d_full(d: str) -> str:
    return f"{d_label(d)} {d[:4]}"


UNUSUAL_RATIO = Fraction(3, 2)     # decision 06 Dec 2026: 1.5x the previous 3 months' average
UNUSUAL_MIN = 50_000               # ... and at least ₹500 more
UNUSUAL_ENTRY_RATIO = 3            # one entry 3x the category's average entry
UNUSUAL_MIN_ENTRIES = 3            # an average needs a few entries behind it


def _year_back(d: str) -> str:
    y, m, dd = int(d[:4]) - 1, d[5:7], int(d[8:10])
    return f"{y}-{m}-{min(dd, days_in(f'{y}-{m}')):02d}"


def build_report_data(db: Session, user_id: str, period: ReportPeriod) -> ReportData:
    from datetime import date
    from app.models.account import Account
    from app.models.category import Category
    inc_hidden = period.inc_hidden
    if inc_hidden:   # decision 07 Dec 2026: figures as if nothing was ever hidden
        db.info[REVEAL_KEY] = True
    # HIS-71 (decision 06 Dec 2026): hidden names and notes are decrypted on the phone and sent
    # with this one request; used only to build the response, never stored.
    names = period.names if inc_hidden else {}
    notes = period.notes if inc_hidden else {}
    a, b, label = _range(period)
    td = today_str()

    cat_names = {c.id: c.name for c in db.query(Category).filter(Category.user_id == user_id).all()}
    acc_names = {x.id: x.name for x in db.query(Account).filter(Account.user_id == user_id).all()}
    hidden_items = hidden_item_ids(db, user_id)

    def _cat_name(cat_id: Optional[str]) -> str:
        return cat_names.get(cat_id, "Other") if cat_id else "Other"

    def _acc_name(acc_id: Optional[str]) -> str:
        return acc_names.get(acc_id, "—") if acc_id else "—"

    def is_hidden(t) -> bool:  # HD-05: hidden flag or linked to a hidden plan item
        return bool(t.hidden) or (t.item_id in hidden_items)

    # 31 Dec 2026: the estimates of the period's months. One name is one estimate across months
    # (like Budget vs actual); a hidden item is its own estimate, under its decrypted name.
    item_key: Dict[str, str] = {}        # item id -> estimate key
    key_label: Dict[str, str] = {}
    key_ids: Dict[str, List[str]] = {}
    mk_ = mk_of(a)
    while mk_ <= mk_of(b):
        p_ = get_plan(db, user_id, mk_)
        for it in (p_.items if p_ else []):
            if it.hidden and not (inc_hidden and shown(db, item_id=it.id)):
                continue
            k_ = ("h:" + it.id) if it.hidden else it.name
            item_key[it.id] = k_
            key_label.setdefault(k_, (names.get(it.id) or "Hidden item") if it.hidden else it.name)
            key_ids.setdefault(k_, []).append(it.id)
        mk_ = add_month(mk_, 1)

    def est_key(t) -> str:
        return item_key.get(t.item_id, "none") if t.item_id else "none"

    estimates = sorted(({"k": key_label[k_], "id": ",".join(ids)} for k_, ids in key_ids.items()),
                       key=lambda e: e["k"].lower()) + [{"k": "Unplanned", "id": "none"}]
    f_items = {x for x in (period.item or "").split(",") if x}

    # HIS-94 (RP-06): the filter applies to every figure, graph and table of the report
    f_tag = (period.tag or "").lower()

    def keep(t) -> bool:
        if is_hidden(t) and not (inc_hidden and shown(db, t.id, t.item_id)):
            return False   # 13 Dec 2026: only the hidden things the user picked
        if period.cat and t.cat != period.cat:
            return False
        if period.acc and t.acc != period.acc and t.to_acc != period.acc:
            return False
        if f_tag and not any(f_tag == (g or "").lower() for g in (t.tags or [])):
            return False
        if f_items:
            if t.type == "transfer":
                return False
            if not (t.item_id in f_items if t.item_id else "none" in f_items):
                return False
        return True

    item_label = " / ".join(dict.fromkeys(
        "Unplanned" if x == "none" else key_label.get(item_key.get(x, ""), "")
        for x in sorted(f_items, key=lambda x: x == "none"))) if f_items else ""
    filter_label = " · ".join(x for x in (
        _cat_name(period.cat) if period.cat else "",
        _acc_name(period.acc) if period.acc else "",
        f"#{period.tag}" if period.tag else "",
        item_label.strip(" /")) if x)

    def rows_between(x: str, y: str) -> List[Transaction]:
        return [t for t in db.query(Transaction).filter(
            Transaction.user_id == user_id, Transaction.date >= x, Transaction.date <= y
        ).order_by(Transaction.date, Transaction.time).all() if keep(t)]

    tx = rows_between(a, b)

    months_range = []
    mk = mk_of(a)
    while mk <= mk_of(b):
        months_range.append(mk)
        mk = add_month(mk, 1)

    inc = sum(t.amt for t in tx if t.type == "income")
    exp = sum(t.amt for t in tx if t.type == "expense")
    bal = inc - exp
    rate = round_half_up(Fraction((inc - exp) * 100, inc)) if inc else None
    # HIS-43/46: hidden entries count nowhere, so the balance and ES are shown as they are;
    # nothing in the report tells that something was left out.
    omitted = False

    ex_txns = [t for t in tx if t.type == "expense"]
    in_txns = [t for t in tx if t.type == "income"]

    def id_rows(lst, id_fn, name_fn) -> List[ChartRow]:
        o: Dict[Optional[str], int] = {}
        for t in lst:
            o[id_fn(t)] = o.get(id_fn(t), 0) + t.amt
        return sorted([ChartRow(k=name_fn(i), v=[v], id=i, a=a, b=b) for i, v in o.items()],
                      key=lambda r: r.v[0], reverse=True)

    cats = id_rows(ex_txns, lambda t: t.cat, _cat_name)
    sources = id_rows(in_txns, lambda t: t.cat, _cat_name)
    accts = id_rows(ex_txns, lambda t: t.acc, _acc_name)
    # 31 Dec 2026: spending per estimate; a tap opens that estimate's entries
    by_est: Dict[str, int] = {}
    for t in ex_txns:
        by_est[est_key(t)] = by_est.get(est_key(t), 0) + t.amt
    est_rows = sorted([ChartRow(k=key_label[k_], v=[v], id=",".join(key_ids[k_]), a=a, b=b)
                    for k_, v in by_est.items() if k_ != "none"], key=lambda r: r.v[0], reverse=True)
    if by_est.get("none"):
        est_rows.append(ChartRow(k="Unplanned", v=[by_est["none"]], id="none", a=a, b=b))

    # Income vs expense bars
    span = (date.fromisoformat(b) - date.fromisoformat(a)).days + 1
    ive: List[ChartRow] = []
    daily: List[ChartRow] = []
    if span <= 45:
        by_day: Dict[str, List[int]] = {}
        for t in tx:
            s = by_day.setdefault(t.date, [0, 0])
            if t.type == "income":
                s[0] += t.amt
            elif t.type == "expense":
                s[1] += t.amt
        d = a
        while d <= b and d <= td:
            i_, e_ = by_day.get(d, [0, 0])
            day_num = str(int(d[8:10]))
            ive.append(ChartRow(k=day_num, v=[i_, e_], a=d, b=d))
            daily.append(ChartRow(k=day_num, v=[e_], a=d, b=d))
            d = add_days(d, 1)
    else:
        for mk_ in months_range:
            m_in = sum(t.amt for t in in_txns if mk_of(t.date) == mk_)
            m_ex = sum(t.amt for t in ex_txns if mk_of(t.date) == mk_)
            ml = MONTHS[int(mk_[5:7]) - 1]
            ma, mb = max(a, f"{mk_}-01"), min(b, f"{mk_}-{days_in(mk_):02d}")
            ive.append(ChartRow(k=ml, v=[m_in, m_ex], a=ma, b=mb))
            daily.append(ChartRow(k=ml, v=[m_ex], a=ma, b=mb))

    # Monthly trend (last 7 months ending at close of period): one read of the 7 months
    end_mk = mk_of(b) if mk_of(b) <= mk_of(td) else mk_of(td)
    first_mk = add_month(end_mk, -6)
    tr_rows = rows_between(f"{first_mk}-01", f"{end_mk}-{days_in(end_mk):02d}")
    trend = []
    for i in range(6, -1, -1):
        tmk = add_month(end_mk, -i)
        v = sum(t.amt for t in tr_rows if t.type == "expense" and t.date.startswith(tmk))
        trend.append(ChartRow(k=MONTHS[int(tmk[5:7]) - 1], v=[v], a=f"{tmk}-01",
                              b=f"{tmk}-{days_in(tmk):02d}"))

    # Budget vs actual (one read of the whole months, not one query per item)
    budget: Dict[str, dict] = {}
    if months_range:
        m_rows = rows_between(f"{months_range[0]}-01",
                              f"{months_range[-1]}-{days_in(months_range[-1]):02d}")
        act_of: Dict[str, int] = {}
        for t in m_rows:
            if t.type in ("expense", "income") and t.item_id:
                # income received for an item counts against its spending (decision 13 Dec 2026)
                act_of[t.item_id] = act_of.get(t.item_id, 0) + (-t.amt if t.type == "income" else t.amt)
    filtered = bool(period.cat or period.acc or period.tag or period.item)
    for mk_ in months_range:
        plan = get_plan(db, user_id, mk_)
        if not plan:
            continue
        for it in plan.items:
            if it.removed or (it.hidden and not (inc_hidden and shown(db, item_id=it.id))):
                continue
            act = act_of.get(it.id, 0)
            if filtered and not act:
                continue   # a filtered report shows only the items the filter touches
            # a hidden item's name is encrypted: show the phone's decrypted name, never merge two
            key = ("h:" + it.id) if it.hidden else it.name
            label_ = (names.get(it.id) or "Hidden item") if it.hidden else it.name
            if key not in budget:
                budget[key] = {"v": 0, "m": 0, "k": label_}
            budget[key]["v"] += act
            budget[key]["m"] += it.E
    budget_rows = []
    for bv in budget.values():
        name = bv["k"]
        c = "#E45D50" if bv["v"] > bv["m"] else "#F4B740" if bv["v"] * 100 >= bv["m"] * 75 else "#08765D"
        budget_rows.append(ChartRow(k=name, v=[bv["v"]], m=bv["m"], c=c))

    # Exceeded records
    exceeded = []
    for mk_ in months_range:
        plan = get_plan(db, user_id, mk_)
        if not plan:
            continue
        items = {it.id: it for it in plan.items}
        for er in plan.exceeded:
            if er.hidden and not (inc_hidden and shown(db, item_id=er.item_id)):
                continue
            it = items.get(er.item_id)
            now = max(0, spent(db, user_id, mk_, er.item_id) - it.E) if it else er.over
            nm = (names.get(er.item_id) or er.name or "Hidden item") if er.hidden else er.name
            exceeded.append({"name": nm, "date": er.date, "over": er.over,
                             "month_key": mk_, "now_over": now})

    def note_of(t) -> str:
        return (notes.get(t.id) or t.note or "") if is_hidden(t) else (t.note or "")

    # 31 Dec 2026: all spends, largest first (was the top 10); shown 10 to a page
    top = [{"id": t.id, "date": t.date, "cat": _cat_name(t.cat), "cat_id": t.cat, "amt": t.amt,
            "note": note_of(t), "item": "Unplanned" if est_key(t) == "none" else key_label[est_key(t)]}
           for t in sorted(ex_txns, key=lambda t: (-t.amt, t.date))]

    # HIS-108: calendar (spending per day)
    cal: Dict[str, int] = {}
    for t in ex_txns:
        cal[t.date] = cal.get(t.date, 0) + t.amt
    calendar = [{"d": d, "v": v} for d, v in sorted(cal.items())]

    # HIS-108: the same period one year earlier
    pa, pb = _year_back(a), _year_back(b)
    prev = rows_between(pa, pb)
    p_cat: Dict[Optional[str], int] = {}
    for t in prev:
        if t.type == "expense":
            p_cat[t.cat] = p_cat.get(t.cat, 0) + t.amt
    yoy_cats = [{"k": r.k, "id": r.id, "now": r.v[0], "prev": p_cat.get(r.id, 0)} for r in cats]
    yoy_cats += [{"k": _cat_name(i), "id": i, "now": 0, "prev": v}
                 for i, v in sorted(p_cat.items(), key=lambda kv: -kv[1])
                 if i not in {r.id for r in cats}]
    yoy = {"from_date": pa, "to_date": pb,
           "inc": sum(t.amt for t in prev if t.type == "income"),
           "exp": sum(t.amt for t in prev if t.type == "expense"),
           "cats": yoy_cats[:10]}

    # HIS-108: unusual spending (decision 06 Dec 2026)
    base_a = f"{add_month(mk_of(a), -3)}-{a[8:10]}" if a[8:10] <= "28" else f"{add_month(mk_of(a), -3)}-28"
    base_b = add_days(a, -1)
    base = [t for t in rows_between(base_a, base_b) if t.type == "expense"]
    base_days = (date.fromisoformat(base_b) - date.fromisoformat(base_a)).days + 1
    unusual = []
    b_sum: Dict[Optional[str], int] = {}
    b_cnt: Dict[Optional[str], int] = {}
    for t in base:
        b_sum[t.cat] = b_sum.get(t.cat, 0) + t.amt
        b_cnt[t.cat] = b_cnt.get(t.cat, 0) + 1
    for r in cats:
        tot = b_sum.get(r.id, 0)
        if not tot:
            continue
        expected = Fraction(tot * span, base_days)   # the 3-month average, scaled to this period
        if r.v[0] >= UNUSUAL_RATIO * expected and r.v[0] - expected >= UNUSUAL_MIN:
            unusual.append({"kind": "category", "k": r.k, "id": r.id, "now": r.v[0],
                            "avg": round_half_up(expected), "a": a, "b": b})
    for t in sorted(ex_txns, key=lambda t: -t.amt):
        n = b_cnt.get(t.cat, 0)
        if n < UNUSUAL_MIN_ENTRIES:
            continue
        avg = Fraction(b_sum[t.cat], n)
        if t.amt >= UNUSUAL_ENTRY_RATIO * avg and t.amt - avg >= UNUSUAL_MIN:
            unusual.append({"kind": "entry", "k": _cat_name(t.cat), "id": t.cat, "txn_id": t.id,
                            "now": t.amt, "avg": round_half_up(avg), "a": t.date, "b": t.date})
        if len(unusual) >= 12:
            break

    # ES
    closing_mk = months_range[-1] if months_range else None
    es = None
    if closing_mk and not omitted and not filtered:
        plan = get_plan(db, user_id, closing_mk)
        if plan:
            es = approved_es(plan)

    tx_out = [{
        "id": t.id, "type": t.type, "amt": t.amt, "date": t.date, "time": t.time,
        "cat": _cat_name(t.cat), "acc": _acc_name(t.acc),
        "to_acc": _acc_name(t.to_acc) if t.to_acc else None,
        "note": note_of(t),
        "tags": t.tags or [],
    } for t in tx]

    return ReportData(
        label=label, from_date=a, to_date=b,
        inc=inc, exp=exp, bal=bal, rate=rate, omitted=omitted,
        es=es, es_mk=closing_mk,
        ive=ive, daily=daily, trend=trend,
        cats=cats, sources=sources, budget=budget_rows, accts=accts,
        exceeded=exceeded, top=top, transactions=tx_out, items=est_rows, estimates=estimates,
        filter_label=filter_label, calendar=calendar, yoy=yoy, unusual=unusual,
    )


def _fmt(p: int, sign: bool = False) -> str:
    """Full Indian-grouped amount: ₹1,23,45,678.50 ; '.00' hidden when paise are zero."""
    neg = p < 0
    a = abs(int(p))
    rupees, paise = divmod(a, 100)
    digits = str(rupees)
    if len(digits) > 3:
        head, last3 = digits[:-3], digits[-3:]
        groups = []
        while len(head) > 2:
            groups.insert(0, head[-2:])
            head = head[:-2]
        if head:
            groups.insert(0, head)
        digits = ",".join(groups) + "," + last3
    s = "₹" + digits
    if paise:
        s += f".{paise:02d}"
    return ("−" if neg else ("+" if sign and p > 0 else "")) + s


def _short_num(num: int, den: int) -> str:
    """One decimal, half-up, trailing .0 dropped (integer math)."""
    tenths = round_half_up(Fraction(num * 10, den))
    whole, frac = divmod(tenths, 10)
    return f"{whole}" if frac == 0 else f"{whole}.{frac}"


def _short(p: int) -> str:
    """Compact amount for AXIS TICKS ONLY (₹950, ₹1.5k, ₹12k, ₹2.5L, ₹1.2Cr)."""
    a = abs(int(p))
    sgn = "−" if p < 0 else ""
    if a >= 100 * 10_000_000:
        return f"{sgn}₹{_short_num(a, 100 * 10_000_000)}Cr"
    if a >= 100 * 100_000:
        return f"{sgn}₹{_short_num(a, 100 * 100_000)}L"
    if a >= 100 * 10_000:
        return f"{sgn}₹{round_half_up(Fraction(a, 100 * 1000))}k"
    if a >= 100 * 1000:
        return f"{sgn}₹{_short_num(a, 100 * 1000)}k"
    return f"{sgn}₹{round_half_up(Fraction(a, 100))}"


def build_html_report(db: Session, user_id: str, period: ReportPeriod, pages: List[int],
                      hide_amounts: bool, hide_notes: bool) -> str:
    """Generate a self-contained HTML report exactly like the prototype's buildReport().

    HIS-20: tooltips, value labels and the donut centre use the full _fmt amount;
    _short is reserved for axis ticks."""
    data = build_report_data(db, user_id, period)
    h = hide_amounts
    m = lambda v: "—" if h else _fmt(v)

    PAGES = ["Summary","Income","Expenses","Trends","Budgets & savings","Transactions"]

    def tile(k, v):
        return f'<div class="tile"><span>{k}</span><b>{v}</b></div>'

    def card(t, c):
        return f'<section><h2>{t}</h2>{c}</section>'

    def esc(s):
        return str(s).replace("&","&amp;").replace("<","&lt;").replace(">","&gt;").replace('"',"&quot;")

    def ch_bars(rows, series, label):
        if not rows:
            return '<p class="muted">No data.</p>'
        max_v = max((v for r in rows for v in r.v), default=0)
        if not max_v:
            return '<p class="muted">No data.</p>'
        W = 312 / len(rows)
        bw = min(22, (W - 6) / len(series))
        b = '<line class="ax" x1="4" y1="130" x2="316" y2="130"/>'
        if not h:  # y-axis tick for the scale maximum (compact format is for axis ticks only)
            b += f'<text class="tx" x="4" y="18">{_short(max_v)}</text>'
        PAL_S = ["#08765D","#F4B740"]
        for i, row in enumerate(rows):
            x0 = 4 + i * W + (W - bw * len(series)) / 2
            for j, v in enumerate(row.v):
                hh = v / max_v * 108
                b += (f'<rect x="{x0+j*bw:.1f}" y="{130-hh:.1f}" '
                      f'width="{max(1,bw-1):.1f}" height="{hh:.1f}" rx="2" '
                      f'fill="{PAL_S[j % len(PAL_S)]}"><title>{esc(row.k)}{"" if h else " " + _fmt(v)}</title></rect>')
            if i % max(1, len(rows)//8) == 0:
                b += f'<text class="tx" x="{4+i*W+W/2:.1f}" y="145" text-anchor="middle">{esc(row.k)}</text>'
        legend = ""
        if len(series) > 1:
            sc = [("Income","#08765D"),("Expense","#F4B740")]
            legend = '<div class="legend">' + "".join(
                f'<span><i style="background:{c}"></i>{n}</span>' for n,c in sc) + "</div>"
        return f'<svg class="ch" viewBox="0 0 320 152" role="img" aria-label="{esc(label)}">{b}</svg>{legend}'

    def ch_donut(rows, label, unit="categories"):
        tot = sum(r.v[0] for r in rows)
        if not tot:
            return '<p class="muted">No data.</p>'
        if len(rows) > 8:
            rest = sum(r.v[0] for r in rows[7:])
            rows = rows[:7] + [ChartRow(k=f"Rest ({len(rows)-7} {unit})", v=[rest])]
        C = 2 * 3.14159 * 52
        off = 0
        circles = ""
        for i, r in enumerate(rows):
            l = r.v[0] / tot * C
            circles += (f'<circle cx="70" cy="70" r="52" fill="none" stroke="{PAL[i%8]}" '
                        f'stroke-width="24" stroke-dasharray="{l:.2f} {C-l:.2f}" '
                        f'stroke-dashoffset="{-off:.2f}" transform="rotate(-90 70 70)"/>')
            off += l
        center = "" if h else f'<text class="tx big" x="70" y="75" text-anchor="middle">{_fmt(tot)}</text>'
        legend = '<div class="legend col">' + "".join(
            f'<span><i style="background:{PAL[i%8]}"></i>{esc(r.k)} <b>{round(r.v[0]/tot*100)}%</b>'
            + ("" if h else f" · {_fmt(r.v[0])}") + "</span>"
            for i, r in enumerate(rows)) + "</div>"
        return (f'<div class="donut"><svg class="ch" viewBox="0 0 140 140" role="img" aria-label="{esc(label)}">'
                f'{circles}{center}</svg>{legend}</div>')

    def ch_line(rows, label):
        max_v = max((r.v[0] for r in rows), default=0)
        if not max_v:
            return '<p class="muted">No data.</p>'
        n = len(rows)
        x = lambda i: 24 + i * (272 / max(1, n-1))
        y = lambda v: 118 - v / max_v * 92
        pts = " ".join(f"{x(i):.1f},{y(r.v[0]):.1f}" for i, r in enumerate(rows))
        b = (f'<line class="ax" x1="8" y1="118" x2="312" y2="118"/>'
             f'<polygon points="24,118 {pts} {x(n-1)},118" fill="#08765D" opacity=".14"/>'
             f'<polyline points="{pts}" fill="none" stroke="#08765D" stroke-width="3" stroke-linejoin="round"/>')
        for i, r in enumerate(rows):
            b += (f'<circle cx="{x(i)}" cy="{y(r.v[0])}" r="3.5" fill="#08765D">'
                  f'<title>{esc(r.k)}{"" if h else " " + _fmt(r.v[0])}</title></circle>'
                  f'<text class="tx" x="{x(i)}" y="134" text-anchor="middle">{esc(r.k)}</text>')
            if not h:
                b += f'<text class="tx" x="{x(i)}" y="{y(r.v[0])-8}" text-anchor="middle">{_fmt(r.v[0])}</text>'
        return f'<svg class="ch" viewBox="0 0 320 140" role="img" aria-label="{esc(label)}">{b}</svg>'

    def ch_h(rows, label):
        if not rows:
            return '<p class="muted">No data.</p>'
        max_v = max((max(abs(r.v[0]), r.m or 0) for r in rows), default=1) or 1
        b = ""
        for i, r in enumerate(rows):
            yi = i * 34
            w = abs(r.v[0]) / max_v * 312
            c = r.c or "#08765D"
            b += f'<text class="tx" x="4" y="{yi+11}">{esc(r.k)}</text>'
            if not h:
                mark_txt = f" of {_fmt(r.m)}" if r.m else ""
                b += f'<text class="tx" x="316" y="{yi+11}" text-anchor="end">{_fmt(r.v[0])}{mark_txt}</text>'
            b += (f'<rect class="track" x="4" y="{yi+17}" width="312" height="9" rx="4.5"/>'
                  f'<rect x="4" y="{yi+17}" width="{w:.1f}" height="9" rx="4.5" fill="{c}"/>')
            if r.m:
                mx = min(314, 4 + r.m / max_v * 312 - 1)
                b += f'<rect class="mark" x="{mx:.1f}" y="{yi+14}" width="2.5" height="15"/>'
        return f'<svg class="ch" viewBox="0 0 320 {len(rows)*34+2}" role="img" aria-label="{esc(label)}">{b}</svg>'

    def calendar_html() -> str:
        """HIS-108: a month grid with each day's spending (periods of up to two months)."""
        months = sorted({r["d"][:7] for r in data.calendar} | {data.from_date[:7]})
        months = [mk for mk in months if data.from_date[:7] <= mk <= data.to_date[:7]]
        if len(months) > 2:
            return ""
        by = {r["d"]: r["v"] for r in data.calendar}
        top_v = max(by.values(), default=0)
        out = ""
        from datetime import date as _dt
        for mk in months:
            first = _dt.fromisoformat(f"{mk}-01")
            pad = (first.weekday() + 1) % 7    # weeks start on Sunday (HIS-62)
            cells = ['<td></td>'] * pad
            for day in range(1, days_in(mk) + 1):
                d = f"{mk}-{day:02d}"
                v = by.get(d, 0)
                lvl = 0 if not v or not top_v else min(4, 1 + v * 4 // (top_v + 1))
                tip = "" if h or not v else f' title="{_fmt(v)}"'
                cells.append(f'<td class="c{lvl}"{tip}>{day}</td>')
            cells += ['<td></td>'] * (-len(cells) % 7)
            rows = "".join("<tr>" + "".join(cells[i:i + 7]) + "</tr>" for i in range(0, len(cells), 7))
            out += (f'<p class="muted">{m_label(mk)}</p><table class="cal"><tr>'
                    + "".join(f"<th>{w}</th>" for w in "SMTWTFS") + f"</tr>{rows}</table>")
        return card("Calendar", out + '<p class="muted">Darker days had more spending.</p>')

    def yoy_html() -> str:
        y = data.yoy
        if not y or (not y["exp"] and not y["inc"]):
            return card("Compared with last year", '<p class="muted">Nothing recorded in the same period last year.</p>')
        if h:
            body = "".join(f"<p>{esc(c['k'])}: {'up' if c['now'] > c['prev'] else 'down' if c['now'] < c['prev'] else 'same'}</p>"
                           for c in y["cats"])
        else:
            body = ('<div class="scroll"><table><tr><th></th><th class="num">This period</th><th class="num">Last year</th></tr>'
                    f'<tr><td>Income</td><td class="num">{_fmt(data.inc)}</td><td class="num">{_fmt(y["inc"])}</td></tr>'
                    f'<tr><td>Expense</td><td class="num">{_fmt(data.exp)}</td><td class="num">{_fmt(y["exp"])}</td></tr>'
                    + "".join(f'<tr><td>{esc(c["k"])}</td><td class="num">{_fmt(c["now"])}</td>'
                              f'<td class="num">{_fmt(c["prev"])}</td></tr>' for c in y["cats"])
                    + "</table></div>")
        return card("Compared with last year",
                    f'<p class="muted">{_d_full(y["from_date"])} to {_d_full(y["to_date"])}</p>' + body)

    def unusual_html() -> str:
        if not data.unusual:
            return '<p class="muted">No unusual spending.</p>'
        out = ""
        for u in data.unusual:
            if u["kind"] == "category":
                out += (f"<p>{esc(u['k'])}: spending is well above the last 3 months"
                        + ("" if h else f" ({_fmt(u['now'])} against about {_fmt(u['avg'])})") + ".</p>")
            else:
                out += (f"<p>{esc(u['k'])} on {_d_full(u['a'])}: one large entry"
                        + ("" if h else f" of {_fmt(u['now'])} (usual about {_fmt(u['avg'])})") + ".</p>")
        return out

    def spend_rows() -> List[str]:
        """31 Dec 2026: one short row per expense, largest first (All spends)."""
        return [f'<tr><td>{d_label(t["date"])}</td><td>{esc(t["cat"])}</td><td>{esc(t.get("item") or "")}</td>'
                + ("" if h else f'<td>{_fmt(t["amt"])}</td>') + "</tr>" for t in data.top]

    def spends_html(rows: List[str], total: int) -> str:
        """31 Dec 2026: every expense, largest first, 10 to a page. Pages switch with radio
        buttons and CSS only (the file has no script)."""
        if not total:
            return '<p class="muted">No expenses in this period.</p>'
        per = SPENDS_PER_PAGE
        n = (len(rows) + per - 1) // per
        head = '<tr><th>Date</th><th>Category</th><th>Estimate</th>' + ("" if h else "<th>Amount</th>") + "</tr>"
        bodies = "".join(f'<tbody class="s{i}">' + "".join(rows[i * per:(i + 1) * per]) + "</tbody>"
                         for i in range(n))
        paged = n > 1
        radios = "".join(f'<input type="radio" name="sp" id="sp{i}"{" checked" if i == 0 else ""}>'
                         for i in range(n)) if paged else ""
        pager = ('<div class="pager">Page ' + "".join(f'<label for="sp{i}">{i + 1}</label>' for i in range(n))
                 + "</div>") if paged else ""
        style = ("<style>" + "".join(
            f"#sp{i}:checked~.scroll .s{i}{{display:table-row-group}}"
            f"#sp{i}:checked~.pager label[for=sp{i}]{{background:#086B55;color:#fff;border-color:#086B55}}"
            for i in range(n)) + "</style>") if paged else ""
        left = total - len(rows)
        more = (f'<p class="muted">{left} smaller expenses are not shown here, to keep this file small. '
                "They are on the Transactions page.</p>") if left else ""
        return (f'<p class="muted">{total} expenses, largest first.</p>' + style + radios + pager
                + f'<div class="scroll"><table class="sp{" paged" if paged else ""}">{head}{bodies}</table></div>' + more)

    def tx_rows() -> List[str]:
        """HIS-96 (NF-07): one short row per entry, a date row when the date changes."""
        out: List[str] = []
        last = None
        for t in data.transactions:
            if t["date"] != last:
                last = t["date"]
                out.append(f'<tr class="d"><td colspan="2">{_d_full(t["date"])}</td></tr>')
            note = "" if hide_notes else (t.get("note") or "")
            if len(note) > NOTE_MAX:
                note = note[:NOTE_MAX - 1] + "…"
            sub = esc(t["acc"]) + (f' → {esc(t["to_acc"])}' if t.get("to_acc") else "") + (f" · {esc(note)}" if note else "")
            amt = "" if h else (f'<td class="n i">+{_fmt(t["amt"])}</td>' if t["type"] == "income"
                                else f'<td class="n">{_fmt(t["amt"])}</td>')
            out.append(f'<tr><td><b>{"Transfer" if t["type"] == "transfer" else esc(t["cat"])}</b><small>{sub}</small></td>{amt}</tr>')
        return out

    # Build page content
    content = [
        # 0: Summary
        card("Summary", f'<p class="muted">{esc(data.label)}</p>'
             + (f'<div class="tiles">{tile("Income",m(data.inc))}{tile("Expense",m(data.exp))}'
                + ("" if data.omitted else tile("Balance",m(data.bal))
                   + tile("Savings rate","—" if data.rate is None else f"{data.rate}%"))
                + "</div>"))
        + card("Income against expense",
               ch_bars(data.ive, ["Income","Expense"], "Income against expense")),
        # 1: Income
        card("Income sources", ch_donut(data.sources, "Income sources"))
        + card("Income over time",
               ch_bars([ChartRow(k=r.k, v=[r.v[0]]) for r in data.ive], ["Income"], "Income over time")),
        # 2: Expenses
        card("Category share", ch_donut(data.cats, "Category share"))
        + card("Estimate share", ch_donut(data.items, "Spending by estimate", "estimates"))
        + card("All spends", SP_SLOT)
        + card("Account split", ch_h(data.accts, "Account split")),
        # 3: Trends
        card("Daily spending", ch_bars(data.daily, ["Spent"], "Daily spending"))
        + card("Monthly trend", ch_line(data.trend, "Monthly spending trend"))
        + calendar_html()
        + yoy_html()
        + card("Unusual spending", unusual_html()),
        # 4: Budgets & savings
        card("Estimate against actual", ch_h(data.budget, "Estimate against actual"))
        + card("Exceeded items",
               ("".join(f"<p>{esc(r['name'])}: first exceeded {_d_full(r['date'])}"
                        + ("" if h else f", over by {_fmt(r['over'])}")
                        + ("" if r.get("now_over", r["over"]) >= r["over"] else
                           " (corrected, no longer over)" if not r.get("now_over") else
                           " (corrected" + ("" if h else f", now over by {_fmt(r['now_over'])}") + ")")
                        + ".</p>"
                        for r in data.exceeded)
                or '<p class="muted">No item exceeded its estimate.</p>'))
        + ("" if h or data.es is None else
           card("Estimated saving", f'<div class="tiles">{tile(m_label(data.es_mk or ""), _fmt(data.es))}</div>')),
        # 5: Transactions (HIS-96: compact rows, filled in below within the size limit)
        card("Transactions", TX_SLOT if data.transactions else '<p class="muted">No transactions.</p>'),
    ]

    on = pages
    css = """:root{--bg:#F4F7F6;--card:#fff;--fg:#18232B;--mu:#5A6B75;--ln:#DCE5E2;--in:#08765D}
@media(prefers-color-scheme:dark){:root{--bg:#10171B;--card:#182228;--fg:#EAF1EF;--mu:#9DB0B8;--ln:#2A383F;--in:#6FDCB5}}
*{box-sizing:border-box}body{overflow-wrap:anywhere;margin:0;background:var(--bg);color:var(--fg);font:15px/1.5 Inter,Roboto,system-ui,sans-serif}
.wrap{max-width:640px;margin:auto;padding:12px}header{background:#086B55;color:#fff;border-radius:16px;padding:16px;display:flex;gap:12px;align-items:center}
header b{font-size:20px;display:block}header span{color:#B9F0D8}
input{position:absolute;opacity:0}nav{display:flex;flex-wrap:wrap;gap:6px;margin:12px 0}
nav label{padding:8px 13px;border-radius:99px;border:1px solid var(--ln);background:var(--card);cursor:pointer;font-size:13px;font-weight:600}
.pg{display:none}section{background:var(--card);border-radius:16px;padding:14px;margin-bottom:12px}
h2{font-size:16px;margin:0 0 8px}.tiles{display:grid;grid-template-columns:1fr 1fr;gap:8px}
.tile{border:1px solid var(--ln);border-radius:12px;padding:10px}.tile span{display:block;color:var(--mu);font-size:12px}.tile b{font-size:20px}
.ch{width:100%;height:auto}.ch .tx{fill:var(--fg);font-size:10px;font-weight:600}.ch .big{font-size:17px;font-weight:800}
.ch .ax{stroke:var(--ln)}.ch .track{fill:var(--ln)}.ch .mark{fill:var(--fg)}
.donut{display:flex;flex-wrap:wrap;gap:12px;align-items:center}.donut .ch{width:150px}
.legend{display:flex;flex-wrap:wrap;gap:6px 14px;font-size:13px}.legend.col{flex-direction:column}.legend i{display:inline-block;width:10px;height:10px;border-radius:3px;margin-right:6px}
.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%;font-size:13px}td,th{text-align:left;padding:6px 8px;border-bottom:1px solid var(--ln)}
.log td{vertical-align:top}.log small{display:block;color:var(--mu);font-size:12px;overflow-wrap:anywhere}
.nw,.num{white-space:nowrap}th.num,td.num{text-align:right}td.num{font-weight:700}.num.in{color:var(--in)}.muted{color:var(--mu)}
footer{color:var(--mu);font-size:12px;text-align:center;padding:8px}
.sp.paged tbody{display:none}.sp td:first-child{white-space:nowrap}.sp td:nth-child(4){text-align:right;font-weight:700;white-space:nowrap}.pager{display:flex;flex-wrap:wrap;gap:6px;align-items:center;margin:6px 0;font-size:13px;color:var(--mu)}
.pager label{min-width:32px;text-align:center;padding:5px 8px;border-radius:99px;border:1px solid var(--ln);background:var(--card);color:var(--fg);cursor:pointer;font-weight:600}
.log td{padding:4px 8px}.log tr.d td{background:var(--bg);font-weight:700;font-size:12px;color:var(--mu)}
.log .n{text-align:right;white-space:nowrap;font-weight:700}.log .i{color:var(--in)}
.cal{table-layout:fixed;text-align:center}.cal td,.cal th{text-align:center;padding:4px 0;border:0}
.c1{background:#D9F2E8}.c2{background:#A8E0CA}.c3{background:#5FBF9B;color:#fff}.c4{background:#08765D;color:#fff}
@media(prefers-color-scheme:dark){.c1{background:#1E3A32}.c2{background:#2A5A4C}}"""
    css += "".join(
        f'#p{i}:checked~nav label[for=p{i}]{{background:#086B55;color:#fff;border-color:#086B55}}'
        f'#p{i}:checked~.pg{i}{{display:block}}'
        f'#p{i}:focus-visible~nav label[for=p{i}]{{outline:3px solid #F4B740}}'
        for i in on
    )
    # Shield SVG
    shield = ('<svg width="40" height="48" viewBox="174 74 906 1096" aria-hidden="true">'
               '<path d="M606 86 Q627 74 648 86 C760 142 880 196 1000 244 Q1078 280 1078 372 L1078 570 C1078 820 900 1010 648 1156 Q627 1170 606 1156 C354 1010 176 820 176 570 L176 372 Q176 280 254 244 C374 196 494 142 606 86 Z" fill="#08765D"/>'
               '<path d="M612 224 Q627 215 642 224 C730 268 840 315 928 348 Q959 360 959 394 L959 560 C959 750 840 880 646 1003 Q627 1016 608 1003 C414 880 295 750 295 560 L295 394 Q295 360 326 348 C414 315 524 268 612 224 Z" fill="#B9F0D8"/>'
               '<path d="M612 307 Q627 298 642 307 C710 340 800 378 868 401 Q891 410 891 436 L891 570 C891 718 800 830 644 928 Q627 940 610 928 C454 830 363 718 363 570 L363 436 Q363 410 386 401 C454 378 544 340 612 307 Z" fill="#FBFBFB"/>'
               '<path d="M496 451H771M496 540H771" stroke="#08765D" stroke-width="52" stroke-linecap="round" fill="none"/>'
               '<path d="M596 451C662 451 696 492 696 540C696 598 648 628 580 628H497" stroke="#08765D" stroke-width="50" stroke-linecap="round" fill="none"/>'
               '<path fill="#08765D" d="M474 618C480 606 490 603 504 603H530L732 808C746 822 736 838 718 838H684Q672 838 664 830L478 645Q466 632 474 618Z"/></svg>')

    inputs = "".join(f'<input type="radio" name="p" id="p{i}"{" checked" if j==0 else ""}>'
                      for j, i in enumerate(on))
    nav_html = "<nav>" + "".join(f'<label for="p{i}">{PAGES[i]}</label>' for i in on) + "</nav>"
    pages_html = "".join(f'<div class="pg pg{i}">{content[i]}</div>' for i in on)

    filt = f" · Filter: {esc(data.filter_label)}" if data.filter_label else ""
    html = (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="color-scheme" content="light dark">'
            f'<title>Hisabdoot report {esc(data.label)}</title>'
            f'<style>{css}</style></head><body>'
            f'<div class="wrap">'
            f'<header>{shield}<div><b>Hisabdoot</b><span>Report · {esc(data.label)}{filt}</span></div></header>'
            f'{inputs}{nav_html}{pages_html}'
            f'<footer>Know your money. Stay in control.</footer>'
            f'</div></body></html>')
    if SP_SLOT in html:
        # 31 Dec 2026: All spends gets the room the Transactions page leaves; should every
        # expense not fit, the largest are kept and the rest counted
        html = html.replace(SP_SLOT, "\x00SPX\x00")
    html = _fit_transactions(html, tx_rows) if TX_SLOT in html else html
    if "\x00SPX\x00" not in html:
        return html
    sp = spend_rows()
    room = MAX_REPORT_BYTES - len(html.encode()) - 600
    k, used = 0, 0
    while k < len(sp):
        extra = len(sp[k].encode()) + (240 if k % SPENDS_PER_PAGE == 0 else 0)   # a new page's rule and label
        if used + extra > room:
            break
        used += extra
        k += 1
    return html.replace("\x00SPX\x00", spends_html(sp[:k], len(sp)))


def _fit_transactions(html: str, tx_rows) -> str:
    # HIS-96 (NF-07): the file stays under the size limit. Should a year of entries not fit,
    # the newest ones are kept and the rest are counted.
    rows = tx_rows()
    room = MAX_REPORT_BYTES - len(html.encode()) - 400
    start, used = len(rows), 0
    while start > 0 and used + len(rows[start - 1].encode()) <= room:
        start -= 1
        used += len(rows[start].encode())
    kept = rows[start:]
    if kept and not kept[0].startswith('<tr class="d">'):
        # cut inside a day: repeat that day's date row
        kept.insert(0, next(r for r in reversed(rows[:start]) if r.startswith('<tr class="d">')))
    dropped = sum(1 for r in rows[:start] if not r.startswith('<tr class="d">'))
    note = (f'<p class="muted">{dropped} earlier entries are not shown, to keep this file small.</p>'
            if dropped else "")
    return html.replace(TX_SLOT, note + '<table class="log">' + "".join(kept) + "</table>")

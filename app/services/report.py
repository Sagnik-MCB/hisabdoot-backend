"""
Report data service — mirrors prototype reportData() and buildReport().
"""
from typing import List, Dict, Any, Optional
from sqlalchemy.orm import Session

from app.models.transaction import Transaction
from app.models.plan import MonthlyPlan
from app.schemas.report import ReportPeriod, ReportData, ChartRow
from app.services.calc import (
    mk_of, today_str, days_in, add_days, add_month,
    approved_es, get_plan, hidden_item_ids, round_half_up,
    MONTHS, d_label, m_label, spent,
)
from fractions import Fraction

PAL = ["#08765D","#F4B740","#E45D50","#3B6FD4","#7BD3B1","#8B5CC4","#C2417A","#6B7C86"]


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
        return a, b, f"{_d_full(a)} to {_d_full(b)}"


def _d_full(d: str) -> str:
    return f"{d_label(d)} {d[:4]}"


def build_report_data(db: Session, user_id: str, period: ReportPeriod) -> ReportData:
    from datetime import date
    from app.models.account import Account
    from app.models.category import Category
    inc_hidden = period.inc_hidden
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

    all_txns = db.query(Transaction).filter(
        Transaction.user_id == user_id,
        Transaction.date >= a, Transaction.date <= b
    ).order_by(Transaction.date, Transaction.time).all()

    tx = [t for t in all_txns if inc_hidden or not is_hidden(t)]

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

    # Group helper
    def group_by(lst, key_fn):
        o: Dict[str, int] = {}
        for t in lst:
            k = key_fn(t)
            o[k] = o.get(k, 0) + t.amt
        rows = sorted([ChartRow(k=k, v=[v]) for k, v in o.items()], key=lambda r: r.v[0], reverse=True)
        return rows

    ex_txns = [t for t in tx if t.type == "expense"]
    in_txns = [t for t in tx if t.type == "income"]

    cats = group_by(ex_txns, lambda t: _cat_name(t.cat))
    sources = group_by(in_txns, lambda t: _cat_name(t.cat))
    accts = group_by(ex_txns, lambda t: _acc_name(t.acc))

    # Income vs expense bars
    span = (date.fromisoformat(b) - date.fromisoformat(a)).days + 1
    if span <= 45:
        d = a
        ive = []
        daily = []
        while d <= b and d <= td:
            d_in = [t for t in in_txns if t.date == d]
            d_ex = [t for t in ex_txns if t.date == d]
            day_num = str(int(d[8:10]))
            ive.append(ChartRow(k=day_num, v=[sum(t.amt for t in d_in), sum(t.amt for t in d_ex)]))
            daily.append(ChartRow(k=day_num, v=[sum(t.amt for t in d_ex)]))
            d = add_days(d, 1)
    else:
        ive = []
        daily = []
        for mk_ in months_range:
            m_in = sum(t.amt for t in in_txns if mk_of(t.date) == mk_)
            m_ex = sum(t.amt for t in ex_txns if mk_of(t.date) == mk_)
            ml = MONTHS[int(mk_[5:7]) - 1]
            ive.append(ChartRow(k=ml, v=[m_in, m_ex]))
            daily.append(ChartRow(k=ml, v=[m_ex]))

    # Monthly trend (last 7 months ending at close of period)
    end_mk = mk_of(b) if mk_of(b) <= mk_of(td) else mk_of(td)
    trend = []
    for i in range(6, -1, -1):
        tmk = add_month(end_mk, -i)
        v = sum(t.amt for t in db.query(Transaction).filter(
            Transaction.user_id == user_id,
            Transaction.type == "expense",
            Transaction.date.startswith(tmk),
        ).all() if inc_hidden or not is_hidden(t))
        trend.append(ChartRow(k=MONTHS[int(tmk[5:7]) - 1], v=[v]))

    # Budget vs actual
    budget: Dict[str, dict] = {}
    for mk_ in months_range:
        plan = get_plan(db, user_id, mk_)
        if not plan:
            continue
        for it in plan.items:
            if it.removed or (it.hidden and not inc_hidden):
                continue
            act = sum(t.amt for t in db.query(Transaction).filter(
                Transaction.user_id == user_id,
                Transaction.type == "expense",
                Transaction.item_id == it.id,
                Transaction.date.startswith(mk_),
            ).all() if inc_hidden or not is_hidden(t))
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
            if not inc_hidden and er.hidden:
                continue
            it = items.get(er.item_id)
            now = max(0, spent(db, user_id, mk_, er.item_id) - it.E) if it else er.over
            nm = (names.get(er.item_id) or er.name or "Hidden item") if er.hidden else er.name
            exceeded.append({"name": nm, "date": er.date, "over": er.over,
                             "month_key": mk_, "now_over": now})

    top5 = sorted(ex_txns, key=lambda t: t.amt, reverse=True)[:5]
    top = [{"date": t.date, "cat": _cat_name(t.cat), "amt": t.amt} for t in top5]

    # ES
    closing_mk = months_range[-1] if months_range else None
    es = None
    if closing_mk and not omitted:
        plan = get_plan(db, user_id, closing_mk)
        if plan:
            es = approved_es(plan)

    tx_out = [{
        "id": t.id, "type": t.type, "amt": t.amt, "date": t.date, "time": t.time,
        "cat": _cat_name(t.cat), "acc": _acc_name(t.acc),
        "to_acc": _acc_name(t.to_acc) if t.to_acc else None,
        "note": (notes.get(t.id) or t.note or "") if is_hidden(t) else t.note,
        "tags": t.tags or [],
    } for t in tx]

    return ReportData(
        label=label, from_date=a, to_date=b,
        inc=inc, exp=exp, bal=bal, rate=rate, omitted=omitted,
        es=es, es_mk=closing_mk,
        ive=ive, daily=daily, trend=trend,
        cats=cats, sources=sources, budget=budget_rows, accts=accts,
        exceeded=exceeded, top=top, transactions=tx_out,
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

    def ch_donut(rows, label):
        tot = sum(r.v[0] for r in rows)
        if not tot:
            return '<p class="muted">No data.</p>'
        if len(rows) > 8:
            rest = sum(r.v[0] for r in rows[7:])
            rows = rows[:7] + [ChartRow(k=f"Rest ({len(rows)-7} categories)", v=[rest])]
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
        + card("Top items", '<div class="scroll"><table><tr><th>Date</th><th>Category</th>'
               + ("" if h else "<th>Amount</th>") + "</tr>"
               + "".join(f'<tr><td>{d_label(t["date"])}</td><td>{esc(t["cat"])}</td>'
                         + ("" if h else f'<td>{_fmt(t["amt"])}</td>') + "</tr>"
                         for t in data.top) + "</table></div>")
        + card("Account split", ch_h(data.accts, "Account split")),
        # 3: Trends
        card("Daily spending", ch_bars(data.daily, ["Spent"], "Daily spending"))
        + card("Monthly trend", ch_line(data.trend, "Monthly spending trend")),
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
        # 5: Transactions
        card("Transactions",
             '<table class="log"><tr><th>Date</th><th>Details</th>'
             + ("" if h else '<th class="num">Amount</th>') + "</tr>"
             + "".join(
                f'<tr><td class="nw">{d_label(t["date"])}</td>'
                f'<td><b>{"Transfer" if t["type"]=="transfer" else esc(t["cat"])}</b>'
                f'<small>{esc(t["acc"])}'
                + (f' → {esc(t["to_acc"])}' if t.get("to_acc") else "")
                + ("" if hide_notes or not t.get("note") else f' · {esc(t["note"])}')
                + "</small></td>"
                + ("" if h else
                   f'<td class="num{"" if t["type"]!="income" else " in"}">'
                   + ("+" if t["type"]=="income" else "")
                   + _fmt(t["amt"]) + "</td>")
                + "</tr>"
                for t in data.transactions)
             + "</table>" if data.transactions else '<p class="muted">No transactions.</p>'),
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
footer{color:var(--mu);font-size:12px;text-align:center;padding:8px}"""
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

    return (f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
            f'<meta name="viewport" content="width=device-width,initial-scale=1">'
            f'<meta name="color-scheme" content="light dark">'
            f'<title>Hisabdoot report {esc(data.label)}</title>'
            f'<style>{css}</style></head><body>'
            f'<div class="wrap">'
            f'<header>{shield}<div><b>Hisabdoot</b><span>Report · {esc(data.label)}</span></div></header>'
            f'{inputs}{nav_html}{pages_html}'
            f'<footer>Know your money. Stay in control.</footer>'
            f'</div></body></html>')

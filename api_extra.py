"""RetailIQ extra API: overview, sales, inventory, customers (udhaar), sentiment, bills, CSV reports."""
import csv
import io
import math
import shutil
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Header, HTTPException
from fastapi.responses import Response
from pydantic import BaseModel

import time

import demo
from manage import check, log_act

router = APIRouter()
ROOT = Path(__file__).resolve().parent
DB = ROOT / "data" / "retailiq.db"
IST = timezone(timedelta(hours=5, minutes=30))
CATS = ["Rent", "Salary", "Electricity", "Transport", "Supplies", "Marketing", "Other"]
WD = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]

if not DB.exists() and (ROOT / "retailiq.db").exists():
    DB.parent.mkdir(exist_ok=True)
    shutil.copy(ROOT / "retailiq.db", DB)

SALE = "s.quantity*s.unit_price"
PROFIT = "s.quantity*(s.unit_price-p.cost_price)"
BILL = "COUNT(DISTINCT COALESCE(s.bill_id,'r'||s.rowid))"
D = "substr(s.sale_date,1,10)"


START = time.time()


def con():
    return sqlite3.connect(str(demo.path()))


def prepare():
    """Create helper columns/tables once (safe to run many times)."""
    c = con()
    try:
        if not any(r[1] == "bill_id" for r in c.execute("PRAGMA table_info(sales)")):
            c.execute("ALTER TABLE sales ADD COLUMN bill_id TEXT")
        c.execute("CREATE TABLE IF NOT EXISTS credits (id INTEGER PRIMARY KEY AUTOINCREMENT, customer_name TEXT, "
                  "amount REAL, phone TEXT DEFAULT '', created_at TEXT, status TEXT DEFAULT 'pending')")
        c.execute("CREATE TABLE IF NOT EXISTS expenses (id INTEGER PRIMARY KEY AUTOINCREMENT, date TEXT, "
                  "category TEXT, amount REAL, note TEXT DEFAULT '')")
        c.execute("CREATE TABLE IF NOT EXISTS sentiment_log (id INTEGER PRIMARY KEY AUTOINCREMENT, created_at TEXT, "
                  "kind TEXT, text TEXT, label TEXT, score REAL, reason TEXT)")
        c.commit()
    finally:
        c.close()


try:
    prepare()
except Exception:
    pass


def q(sql, args=()):
    c = con()
    try:
        return c.execute(sql, args).fetchall()
    except sqlite3.OperationalError:
        return []
    finally:
        c.close()


def latest():
    r = q("SELECT MAX(substr(sale_date,1,10)) FROM sales")
    try:
        return datetime.strptime(r[0][0], "%Y-%m-%d").date()
    except Exception:
        return datetime.now(IST).date()


def iso(d):
    return d.strftime("%Y-%m-%d")


def pct(cur, prev):
    return round((cur - prev) / prev * 100, 1) if prev else None


def rng(a, b):
    r = q(f"SELECT COALESCE(SUM({SALE}),0), COALESCE(SUM({PROFIT}),0), {BILL}, COALESCE(SUM(s.quantity),0) "
          f"FROM sales s JOIN products p ON p.id=s.product_id WHERE {D} BETWEEN ? AND ?", (a, b))
    rev, pro, bills, units = r[0] if r else (0, 0, 0, 0)
    return {"revenue": round(rev), "profit": round(pro), "bills": bills, "units": units,
            "avg_bill": round(rev / bills) if bills else 0,
            "margin": round(pro / rev * 100, 1) if rev else 0}


def daily(a, b):
    rows = q(f"SELECT {D}, COALESCE(SUM({SALE}),0), COALESCE(SUM({PROFIT}),0), {BILL}, COALESCE(SUM(s.quantity),0) "
             f"FROM sales s JOIN products p ON p.id=s.product_id WHERE {D} BETWEEN ? AND ? GROUP BY {D}", (a, b))
    m = {r[0]: r for r in rows}
    start = datetime.strptime(a, "%Y-%m-%d").date()
    end = datetime.strptime(b, "%Y-%m-%d").date()
    out, d = [], start
    while d <= end:
        r = m.get(iso(d))
        out.append({"date": iso(d), "revenue": round(r[1]) if r else 0, "profit": round(r[2]) if r else 0,
                    "bills": r[3] if r else 0, "units": r[4] if r else 0})
        d += timedelta(days=1)
    return out


def today_ist():
    return datetime.now(IST).date()


def exp_total(a, b):
    r = q("SELECT COALESCE(SUM(amount),0) FROM expenses WHERE date BETWEEN ? AND ?", (a, b))
    return round(r[0][0]) if r else 0


def forecast(series, n=7):
    ys = [x["revenue"] for x in series[-14:]]
    if len(ys) < 3:
        return []
    k = len(ys)
    xm, ym = (k - 1) / 2, sum(ys) / k
    base = sum(ys[-7:]) / len(ys[-7:])
    den = sum((i - xm) ** 2 for i in range(k)) or 1
    slope = sum((i - xm) * (y - ym) for i, y in enumerate(ys)) / den
    slope *= 0.6
    last = datetime.strptime(series[-1]["date"], "%Y-%m-%d").date()
    return [{"date": iso(last + timedelta(days=i + 1)), "revenue": max(0, round(base + slope * (i + 1)))}
            for i in range(n)]


def inventory_rows(end):
    a30 = iso(end - timedelta(days=29))
    sold = {r[0]: r[1] for r in q(f"SELECT s.product_id, SUM(s.quantity) FROM sales s WHERE {D} BETWEEN ? AND ? GROUP BY s.product_id", (a30, iso(end)))}
    out = []
    for pid, name, cat, price, cost, stock in q("SELECT id, name, COALESCE(category,''), price, COALESCE(cost_price,0), stock FROM products"):
        s30 = sold.get(pid, 0)
        rate = s30 / 30.0
        left = round(stock / rate, 1) if rate else None
        if stock <= 0:
            st = "out"
        elif left is not None and left <= 3 or stock <= 2:
            st = "critical"
        elif left is not None and left <= 7 or stock <= 5:
            st = "low"
        elif s30 == 0:
            st = "dead"
        else:
            st = "ok"
        need = max(0, math.ceil(rate * 14 - stock)) if rate else (5 if stock <= 2 else 0)
        out.append({"id": pid, "name": name, "category": cat, "price": price, "cost": cost, "stock": stock,
                    "sold30": s30, "rate": round(rate, 2), "days_left": left, "status": st,
                    "reorder": need if st in ("out", "critical", "low") else 0,
                    "value": round(stock * cost), "margin": round((price - cost) / price * 100, 1) if price else 0})
    order = {"out": 0, "critical": 1, "low": 2, "dead": 3, "ok": 4}
    out.sort(key=lambda x: (order[x["status"]], x["stock"]))
    return out


def udhaar_rows():
    rows = q("SELECT id, customer_name, amount, COALESCE(phone,''), created_at, COALESCE(status,'pending') FROM credits ORDER BY id DESC")
    now = datetime.now(IST).date()
    out = []
    for i, n, a, ph, ca, st in rows:
        try:
            age = (now - datetime.strptime(str(ca)[:10], "%Y-%m-%d").date()).days
        except Exception:
            age = 0
        out.append({"id": i, "customer": n, "amount": a, "phone": ph, "created": str(ca)[:10], "status": st, "age": age})
    return out


@router.get("/api/overview")
async def overview(days: int = 7):
    days = days if days in (7, 30, 90) else 7
    end = latest()
    a, b = iso(end - timedelta(days=days - 1)), iso(end)
    pa, pb = iso(end - timedelta(days=2 * days - 1)), iso(end - timedelta(days=days))
    cur, prev = rng(a, b), rng(pa, pb)
    series = daily(a, b)
    today, yest = series[-1], (series[-2] if len(series) > 1 else {"revenue": 0, "profit": 0, "bills": 0})
    cur["expenses"] = exp_total(a, iso(max(end, today_ist())))
    prev["expenses"] = exp_total(pa, pb)
    cur["net"], prev["net"] = cur["profit"] - cur["expenses"], prev["profit"] - prev["expenses"]
    kp = {}
    for k in ("revenue", "profit", "bills", "avg_bill", "margin", "expenses", "net"):
        kp[k] = {"value": cur[k], "prev": prev[k], "change": pct(cur[k], prev[k])}
    cats = q(f"SELECT COALESCE(p.category,'Other'), SUM({SALE}) FROM sales s JOIN products p ON p.id=s.product_id WHERE {D} BETWEEN ? AND ? GROUP BY 1 ORDER BY 2 DESC", (a, b))
    top = q(f"SELECT p.name, SUM(s.quantity), SUM({SALE}), SUM({PROFIT}) FROM sales s JOIN products p ON p.id=s.product_id WHERE {D} BETWEEN ? AND ? GROUP BY p.id ORDER BY 3 DESC LIMIT 6", (a, b))
    # weekday pattern (last 90 days)
    wd_rows = daily(iso(end - timedelta(days=89)), iso(end))
    buckets = {i: [] for i in range(7)}
    for r in wd_rows:
        if r["revenue"] > 0:
            buckets[datetime.strptime(r["date"], "%Y-%m-%d").weekday()].append(r["revenue"])
    weekday = [{"day": WD[i][:3], "full": WD[i], "avg": round(sum(v) / len(v)) if v else 0} for i, v in buckets.items()]
    inv = inventory_rows(end)
    low = [x for x in inv if x["status"] in ("out", "critical", "low")]
    dead = [x for x in inv if x["status"] == "dead"]
    n = max(len(inv), 1)
    wk = daily(iso(end - timedelta(days=6)), iso(end))
    wrev, wpro = sum(x["revenue"] for x in wk), sum(x["profit"] for x in wk)
    margin = wpro / wrev if wrev else 0
    last3 = sum(x["revenue"] for x in wk[-3:]) / 3
    prev4 = sum(x["revenue"] for x in wk[:4]) / 4
    ratio = last3 / prev4 if prev4 else 1
    parts = {"Stock health": round(30 * (1 - len(low) / n)), "Profit margin": round(25 * min(margin / 0.35, 1)),
             "Sales trend": round(25 * min(max(ratio, 0), 1)), "Dead stock": round(20 * (1 - len(dead) / n))}
    month_start = end.replace(day=1)
    mtd = rng(iso(month_start), iso(end))["revenue"]
    pend = [u for u in udhaar_rows() if u["status"] == "pending"]
    pend_total = round(sum(u["amount"] for u in pend))
    neg = q("SELECT COUNT(*) FROM sentiment_log WHERE label='negative' AND substr(created_at,1,10)>=?", (iso(end - timedelta(days=7)),))
    neg_n = neg[0][0] if neg else 0

    # insights (rule based, from real data)
    ins = []
    best = max(weekday, key=lambda x: x["avg"])
    if best["avg"]:
        ins.append({"icon": "calendar", "text": f"{best['full']} is your strongest day, about {best['avg']:,} rupees on average. Keep stock ready before it."})
    if top and cur["revenue"]:
        share = round(top[0][2] / cur["revenue"] * 100)
        ins.append({"icon": "star", "text": f"{top[0][0]} brings {share}% of revenue in this period."})
    if kp["revenue"]["change"] is not None:
        ch = kp["revenue"]["change"]
        ins.append({"icon": "up" if ch >= 0 else "down", "text": f"Revenue is {'up' if ch >= 0 else 'down'} {abs(ch)}% compared with the previous {days} days."})
    lm = [x for x in inv if x["price"] and x["margin"] < 15 and x["sold30"] > 0]
    if lm:
        ins.append({"icon": "tag", "text": f"{lm[0]['name']} sells but earns only {lm[0]['margin']}% margin. Consider raising its price."})
    if dead:
        ins.append({"icon": "box", "text": f"{len(dead)} items did not sell in 30 days. {sum(x['value'] for x in dead):,} rupees is tied up in them."})
    if cur["expenses"] and cur["revenue"]:
        ins.append({"icon": "tag", "text": f"Expenses are {round(cur['expenses'] / cur['revenue'] * 100)}% of revenue. Net profit is {cur['net']:,} rupees."})
    fc = forecast(series if days >= 14 else daily(iso(end - timedelta(days=13)), iso(end)))
    if fc:
        ins.append({"icon": "spark", "text": f"Forecast: about {sum(x['revenue'] for x in fc):,} rupees expected in the next 7 days."})

    actions = []
    for x in low[:3]:
        actions.append({"level": "high", "page": "inventory", "text": f"Reorder {x['name']}: only {x['stock']} left" + (f", about {x['days_left']} days" if x["days_left"] else "")})
    if yest["revenue"] and today["revenue"] < 0.6 * yest["revenue"]:
        actions.append({"level": "high", "page": "sales", "text": "Sales are well below the previous day. Check stock and staff."})
    if pend_total:
        actions.append({"level": "mid", "page": "customers", "text": f"{pend_total:,} rupees pending from {len(pend)} credit entries. Send reminders."})
    if neg_n:
        actions.append({"level": "mid", "page": "sentiment", "text": f"{neg_n} negative feedback messages this week. Read them."})
    for x in dead[:2]:
        actions.append({"level": "mid", "page": "inventory", "text": f"Offer a discount on {x['name']}: no sales in 30 days."})
    if top:
        actions.append({"level": "low", "page": "sales", "text": f"Keep {top[0][0]} well stocked: best seller."})

    hist = [x["revenue"] for x in daily(iso(end - timedelta(days=15)), iso(end - timedelta(days=1)))]
    anomalies = []
    if len(hist) >= 7 and sum(hist) > 0:
        mean = sum(hist) / len(hist)
        sd = (sum((v - mean) ** 2 for v in hist) / len(hist)) ** 0.5 or 1
        z = (today["revenue"] - mean) / sd
        if z <= -1.5:
            anomalies.append({"level": "high", "page": "sales", "text": f"Unusual drop: {today['revenue']:,} rupees on the last day vs a normal {round(mean):,}. Open Sales and press Why?"})
        elif z >= 2:
            anomalies.append({"level": "low", "page": "sales", "text": f"Unusual spike: {today['revenue']:,} rupees vs a normal {round(mean):,}. Find out why and repeat it."})
    actions = anomalies + actions
    return {
        "data_date": iso(end), "days": days, "today": today, "yesterday": yest, "kpis": kp, "daily": series,
        "forecast": fc, "categories": [{"name": r[0], "revenue": round(r[1])} for r in cats],
        "top": [{"name": r[0], "units": r[1], "revenue": round(r[2]), "profit": round(r[3])} for r in top],
        "weekday": weekday, "score": sum(parts.values()), "parts": parts, "mtd": mtd,
        "stock_value": sum(x["value"] for x in inv), "low_count": len(low), "dead_count": len(dead),
        "dead_value": sum(x["value"] for x in dead), "pending": pend_total, "insights": ins[:6],
        "actions": actions[:7],
    }


@router.get("/api/sales")
async def sales(days: int = 30):
    days = max(1, min(days, 365))
    end = latest()
    a, b = iso(end - timedelta(days=days - 1)), iso(end)
    prods = q(f"SELECT p.name, COALESCE(p.category,''), SUM(s.quantity), SUM({SALE}), SUM({PROFIT}) FROM sales s JOIN products p ON p.id=s.product_id WHERE {D} BETWEEN ? AND ? GROUP BY p.id ORDER BY 4 DESC", (a, b))
    cats = q(f"SELECT COALESCE(p.category,'Other'), SUM(s.quantity), SUM({SALE}), SUM({PROFIT}) FROM sales s JOIN products p ON p.id=s.product_id WHERE {D} BETWEEN ? AND ? GROUP BY 1 ORDER BY 3 DESC", (a, b))
    return {"data_date": iso(end), "summary": rng(a, b), "previous": rng(iso(end - timedelta(days=2 * days - 1)), iso(end - timedelta(days=days))),
            "daily": daily(a, b),
            "products": [{"name": r[0], "category": r[1], "units": r[2], "revenue": round(r[3]), "profit": round(r[4])} for r in prods],
            "categories": [{"name": r[0], "units": r[1], "revenue": round(r[2]), "profit": round(r[3])} for r in cats]}


@router.get("/api/bills")
async def bills(limit: int = 25):
    limit = max(1, min(limit, 100))
    rows = q(f"SELECT COALESCE(s.bill_id,'r'||s.rowid) b, MAX(s.sale_date), SUM({SALE}), SUM(s.quantity), GROUP_CONCAT(p.name, ', ') "
             f"FROM sales s JOIN products p ON p.id=s.product_id GROUP BY b ORDER BY MAX(s.sale_date) DESC, MAX(s.rowid) DESC LIMIT ?", (limit,))
    return [{"bill": (r[0] if not str(r[0]).startswith("r") else str(r[0])[1:]), "date": str(r[1])[:16], "total": round(r[2]), "units": r[3], "items": r[4]} for r in rows]


@router.get("/api/inventory")
async def inventory():
    end = latest()
    rows = inventory_rows(end)
    cnt = {k: sum(1 for x in rows if x["status"] == k) for k in ("out", "critical", "low", "dead", "ok")}
    return {"data_date": iso(end), "items": rows, "counts": cnt, "total_value": sum(x["value"] for x in rows),
            "dead_value": sum(x["value"] for x in rows if x["status"] == "dead"),
            "retail_value": sum(x["stock"] * x["price"] for x in rows)}


@router.get("/api/customers")
async def customers():
    rows = udhaar_rows()
    pend = [r for r in rows if r["status"] == "pending"]
    by = {}
    for r in pend:
        c = by.setdefault(r["customer"].strip().title(), {"customer": r["customer"].strip().title(), "amount": 0, "phone": r["phone"], "oldest": r["age"], "entries": 0})
        c["amount"] += r["amount"]
        c["entries"] += 1
        c["oldest"] = max(c["oldest"], r["age"])
        c["phone"] = c["phone"] or r["phone"]
    cust = sorted(by.values(), key=lambda x: -x["amount"])
    paid = [r for r in rows if r["status"] != "pending"]
    return {"pending_total": round(sum(r["amount"] for r in pend)), "pending_count": len(cust), "paid_total": round(sum(r["amount"] for r in paid)),
            "customers": cust, "history": rows[:40]}


class Credit(BaseModel):
    customer: str
    amount: float
    phone: str = ""


class Clear(BaseModel):
    customer: str


@router.post("/api/udhaar")
async def add_udhaar(b: Credit, x_pin: str = Header("")):
    check(x_pin)
    name = b.customer.strip()[:60]
    if not name or b.amount <= 0:
        raise HTTPException(400, "Enter a name and an amount above zero")
    c = con()
    try:
        c.execute("INSERT INTO credits (customer_name, amount, phone, created_at, status) VALUES (?,?,?,?, 'pending')",
                  (name, b.amount, b.phone.strip()[:15], datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S")))
        log_act(c, "Credit added", f"{name}: {b.amount:.0f}")
        c.commit()
    finally:
        c.close()
    return {"ok": True}


@router.post("/api/udhaar/clear")
async def clear_udhaar(b: Clear, x_pin: str = Header("")):
    check(x_pin)
    c = con()
    try:
        cur = c.execute("UPDATE credits SET status='paid' WHERE lower(customer_name)=lower(?) AND status='pending'", (b.customer.strip(),))
        n = cur.rowcount
        log_act(c, "Credit cleared", b.customer.strip())
        c.commit()
    finally:
        c.close()
    if not n:
        raise HTTPException(400, "No pending credit found")
    return {"ok": True, "cleared": n}


@router.get("/api/sentiment")
async def sentiment():
    end = datetime.now(IST).date()
    rows = q("SELECT id, created_at, kind, text, label, score, reason FROM sentiment_log ORDER BY id DESC LIMIT 200")
    items = [{"id": r[0], "at": str(r[1])[:16], "kind": r[2], "text": r[3], "label": r[4], "score": r[5] or 0, "reason": r[6] or ""} for r in rows]

    def summ(kind):
        sub = [x for x in items if x["kind"] == kind]
        return {"total": len(sub), "positive": sum(1 for x in sub if x["label"] == "positive"),
                "neutral": sum(1 for x in sub if x["label"] == "neutral"),
                "negative": sum(1 for x in sub if x["label"] == "negative"),
                "avg": round(sum(x["score"] for x in sub) / len(sub), 2) if sub else 0}

    trend = []
    for i in range(13, -1, -1):
        d = iso(end - timedelta(days=i))
        sc = [x["score"] for x in items if x["at"][:10] == d]
        trend.append({"date": d, "score": round(sum(sc) / len(sc), 2) if sc else None})
    return {"customer": summ("customer"), "owner": summ("owner"), "trend": trend, "items": items[:30]}


@router.get("/api/report/{kind}.csv")
async def report(kind: str, days: int = 30):
    end = latest()
    days = max(1, min(days, 365))
    buf = io.StringIO()
    w = csv.writer(buf)
    if kind == "sales":
        w.writerow(["Date", "Revenue", "Profit", "Bills", "Units"])
        for r in daily(iso(end - timedelta(days=days - 1)), iso(end)):
            w.writerow([r["date"], r["revenue"], r["profit"], r["bills"], r["units"]])
    elif kind == "products":
        d = (await sales(days))["products"]
        w.writerow(["Product", "Category", "Units", "Revenue", "Profit"])
        for r in d:
            w.writerow([r["name"], r["category"], r["units"], r["revenue"], r["profit"]])
    elif kind in ("inventory", "reorder"):
        w.writerow(["Product", "Category", "Stock", "Sold 30d", "Days left", "Status", "Reorder qty", "Stock value"])
        for r in inventory_rows(end):
            if kind == "reorder" and not r["reorder"]:
                continue
            w.writerow([r["name"], r["category"], r["stock"], r["sold30"], r["days_left"] or "", r["status"], r["reorder"], r["value"]])
    elif kind == "expenses":
        w.writerow(["Date", "Category", "Amount", "Note"])
        for r in (await expenses(days))["items"]:
            w.writerow([r["date"], r["category"], r["amount"], r["note"]])
    elif kind == "udhaar":
        w.writerow(["Customer", "Amount", "Phone", "Date", "Status"])
        for r in udhaar_rows():
            w.writerow([r["customer"], r["amount"], r["phone"], r["created"], r["status"]])
    elif kind == "bills":
        w.writerow(["Bill", "Date", "Total", "Units", "Items"])
        for r in await bills(100):
            w.writerow([r["bill"], r["date"], r["total"], r["units"], r["items"]])
    else:
        raise HTTPException(404, "Unknown report")
    return Response(buf.getvalue(), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="retailiq_{kind}.csv"'})


class Expense(BaseModel):
    category: str = "Other"
    amount: float
    note: str = ""
    date: str = ""


@router.get("/api/expenses")
async def expenses(days: int = 30):
    days = max(1, min(days, 365))
    end = max(latest(), today_ist())
    a, b = iso(end - timedelta(days=days - 1)), iso(end)
    rows = q("SELECT id, date, category, amount, COALESCE(note,'') FROM expenses WHERE date BETWEEN ? AND ? ORDER BY date DESC, id DESC", (a, b))
    by = {}
    for r in rows:
        by[r[2]] = by.get(r[2], 0) + r[3]
    sales_end = latest()
    s = rng(a, iso(sales_end)) if sales_end >= end - timedelta(days=days - 1) else rng(a, b)
    total = round(sum(r[3] for r in rows))
    return {"categories": CATS, "days": days, "total": total, "revenue": s["revenue"], "gross_profit": s["profit"],
            "net_profit": s["profit"] - total, "ratio": round(total / s["revenue"] * 100, 1) if s["revenue"] else 0,
            "by_category": [{"name": k, "amount": round(v)} for k, v in sorted(by.items(), key=lambda x: -x[1])],
            "items": [{"id": r[0], "date": r[1], "category": r[2], "amount": r[3], "note": r[4]} for r in rows[:150]]}


@router.post("/api/expenses")
async def add_expense(b: Expense, x_pin: str = Header("")):
    check(x_pin)
    if b.amount <= 0:
        raise HTTPException(400, "Amount must be above zero")
    try:
        d = iso(datetime.strptime(b.date, "%Y-%m-%d").date()) if b.date else iso(today_ist())
    except ValueError:
        raise HTTPException(400, "Date must be YYYY-MM-DD")
    c = con()
    try:
        c.execute("INSERT INTO expenses (date, category, amount, note) VALUES (?,?,?,?)", (d, b.category.strip()[:30] or "Other", b.amount, b.note.strip()[:120]))
        log_act(c, "Expense added", f"{b.category}: {b.amount:.0f}")
        c.commit()
    finally:
        c.close()
    return {"ok": True}


@router.delete("/api/expenses/{eid}")
async def del_expense(eid: int, x_pin: str = Header("")):
    check(x_pin)
    c = con()
    try:
        c.execute("DELETE FROM expenses WHERE id=?", (eid,))
        log_act(c, "Expense deleted", f"id {eid}")
        c.commit()
    finally:
        c.close()
    return {"ok": True}


FEST = [("Christmas", 12, 25), ("New Year", 12, 31), ("Makar Sankranti", 1, 14), ("Republic Day", 1, 26),
        ("Valentine's Day", 2, 14), ("Women's Day", 3, 8), ("Independence Day", 8, 15), ("Children's Day", 11, 14)]


def upcoming_festivals(t, within=30):
    out = []
    for n, m, d in FEST:
        for y in (t.year, t.year + 1):
            dt = datetime(y, m, d).date()
            if 0 <= (dt - t).days <= within:
                out.append({"name": n, "date": iso(dt), "days": (dt - t).days})
                break
    return sorted(out, key=lambda x: x["days"])


def offers_data():
    end = latest()
    inv = inventory_rows(end)
    top = sorted([x for x in inv if x["sold30"] > 0], key=lambda x: -x["sold30"])
    offers = []

    def disc_for(x):
        return int(max(0, min(30, x["margin"] * 0.5)) // 5 * 5)

    for x in [i for i in inv if i["status"] == "dead" and i["stock"] > 0][:4]:
        dc = disc_for(x)
        if dc >= 5:
            now = round(x["price"] * (1 - dc / 100))
            offers.append({"type": "Clear dead stock", "title": f"{dc}% off on {x['name']}",
                           "detail": f"No sales in 30 days. {x['stock']} units, {x['value']:,} rupees tied up. After {dc}% off you still earn {now - x['cost']:,.0f} rupees per piece.",
                           "message": f"Special offer! {x['name']} now {dc}% off: just Rs {now} (was Rs {x['price']:.0f}). Limited stock. Visit us today!"})
        elif top:
            offers.append({"type": "Bundle", "title": f"Bundle {x['name']} with {top[0]['name']}",
                           "detail": f"{x['name']} has a low margin, so do not discount it. Offer it free or at a small price with {top[0]['name']}, your best seller.",
                           "message": f"Buy {top[0]['name']} and get a special price on {x['name']}! Limited time. Visit us today!"})
    for x in [i for i in inv if i["status"] == "ok" and i["sold30"] > 0 and (i["days_left"] or 0) > 60][:2]:
        dc = max(5, disc_for(x) // 2 // 5 * 5)
        offers.append({"type": "Slow mover", "title": f"{dc}% festival-style offer on {x['name']}",
                       "detail": f"Stock lasts {x['days_left']} days at the current pace. A small offer frees cash.",
                       "message": f"{x['name']} now {dc}% off this week only! Visit us today!"})
    for f in upcoming_festivals(datetime.now(IST).date(), 30)[:2]:
        names = ", ".join(x["name"] for x in top[:3]) or "your best sellers"
        offers.append({"type": f"{f['name']} in {f['days']} days" if f["days"] else f"{f['name']} today",
                       "title": f"{f['name']} sale",
                       "detail": f"Stock up on {names} before {f['name']}. Announce a combo offer a week early on WhatsApp and Telegram.",
                       "message": f"Happy {f['name']}! Special festival offers on {names} at our shop. Visit us today!"})
    return {"data_date": iso(end), "festivals": upcoming_festivals(datetime.now(IST).date(), 45), "offers": offers}


@router.get("/api/offers")
async def offers():
    return offers_data()


@router.get("/api/explain")
async def explain(day: str = ""):
    try:
        d = datetime.strptime(day, "%Y-%m-%d").date() if day else latest()
    except ValueError:
        raise HTTPException(400, "Date must be YYYY-MM-DD")
    p = d - timedelta(days=1)
    cur, prv = rng(iso(d), iso(d)), rng(iso(p), iso(p))

    def prod(x):
        return {r[0]: (r[1], r[2]) for r in q(f"SELECT p.name, SUM({SALE}), AVG(s.unit_price) FROM sales s JOIN products p ON p.id=s.product_id WHERE {D}=? GROUP BY p.id", (iso(x),))}
    a, b = prod(d), prod(p)
    moves = sorted(((n, round(a.get(n, (0, 0))[0] - b.get(n, (0, 0))[0])) for n in set(a) | set(b)), key=lambda m: m[1])
    same = [rng(iso(d - timedelta(days=7 * k)), iso(d - timedelta(days=7 * k)))["revenue"] for k in range(1, 5)]
    same = [v for v in same if v > 0]
    low = {r[0] for r in q("SELECT name FROM products WHERE stock <= 5")}
    pts = []
    if not cur["revenue"]:
        pts.append(f"No sales were recorded on {iso(d)}.")
    ch = pct(cur["revenue"], prv["revenue"])
    pts.append(f"Revenue on {d.strftime('%A %d %b')} was {cur['revenue']:,} rupees" + (f", {'up' if ch >= 0 else 'down'} {abs(ch)}% from {prv['revenue']:,} the day before." if ch is not None else "."))
    if cur["bills"] != prv["bills"] or cur["avg_bill"] != prv["avg_bill"]:
        pts.append(f"Bills: {prv['bills']} to {cur['bills']}. Average bill: {prv['avg_bill']:,} to {cur['avg_bill']:,} rupees.")
    drops = [m for m in moves if m[1] < 0][:3]
    gains = [m for m in reversed(moves) if m[1] > 0][:3]
    if drops:
        pts.append("Biggest drops: " + ", ".join(f"{n} ({c:,})" for n, c in drops) + ".")
    if gains:
        pts.append("Biggest gains: " + ", ".join(f"+{c:,} {n}" for n, c in gains) + ".")
    for n in a:
        if n in b and b[n][1] and abs(a[n][1] - b[n][1]) > 0.03 * b[n][1]:
            pts.append(f"Price of {n} changed from {round(b[n][1])} to {round(a[n][1])}.")
    gone = [n for n in b if n not in a and n in low]
    if gone:
        pts.append("Possible stock-out (sold yesterday, none today, stock is low): " + ", ".join(gone) + ".")
    if same and cur["revenue"]:
        avg = round(sum(same) / len(same))
        pts.append(f"Compared with the usual {d.strftime('%A')}: {avg:,} rupees on average, so this day was {'above' if cur['revenue'] >= avg else 'below'} normal.")
    return {"date": iso(d), "revenue": cur["revenue"], "previous": prv["revenue"], "change": ch, "points": pts}


@router.get("/api/activity")
async def activity():
    rows = q("SELECT created_at, action, COALESCE(detail,'') FROM activity_log ORDER BY id DESC LIMIT 60")
    return [{"at": str(r[0])[:16], "action": r[1], "detail": r[2]} for r in rows]


@router.get("/api/system")
async def system():
    import os
    def n(t):
        r = q(f"SELECT COUNT(*) FROM {t}")
        return r[0][0] if r else 0
    try:
        size = round(demo.path().stat().st_size / 1024)
    except Exception:
        size = 0
    last = None
    try:
        import persist
        last = persist._state.get("mtime") or None
    except Exception:
        pass
    env = lambda k: bool(os.getenv(k, "").strip())
    return {"demo": demo.on(), "uptime_min": round((time.time() - START) / 60), "db_kb": size,
            "counts": {"Products": n("products"), "Sales rows": n("sales"), "Credit entries": n("credits"), "Expenses": n("expenses"), "Feedback": n("sentiment_log")},
            "services": [{"name": "AI assistant (Groq key)", "ok": env("GROQ_API_KEY")}, {"name": "Telegram bot token", "ok": env("TELEGRAM_BOT_TOKEN")},
                         {"name": "Telegram owner ID", "ok": env("TELEGRAM_OWNER_ID")}, {"name": "PIN set", "ok": env("APP_PIN")},
                         {"name": "Permanent storage (Supabase)", "ok": env("SUPABASE_URL") and env("SUPABASE_SERVICE_KEY")}],
            "last_sync": datetime.fromtimestamp(last, IST).strftime("%d %b %H:%M") if last else None}


@router.get("/api/backup")
async def backup(x_pin: str = Header("")):
    check(x_pin)
    import os
    import tempfile
    tmp = tempfile.NamedTemporaryFile(delete=False, suffix=".db")
    tmp.close()
    try:
        s, d = sqlite3.connect(str(demo.path())), sqlite3.connect(tmp.name)
        s.backup(d)
        d.close()
        s.close()
        data = Path(tmp.name).read_bytes()
    finally:
        os.unlink(tmp.name)
    return Response(data, media_type="application/octet-stream", headers={"Content-Disposition": 'attachment; filename="retailiq_backup.db"'})


@router.post("/api/demo/reset")
async def demo_reset():
    demo.build()
    return {"ok": True}


SYN = {
    "products": {"name": ("name", "productname", "item", "itemname", "product", "description", "article"),
                 "category": ("category", "group", "itemgroup", "department", "section"),
                 "price": ("price", "mrp", "sellingprice", "rate", "saleprice", "rsp"),
                 "cost_price": ("cost", "costprice", "purchaseprice", "cp", "landedcost"),
                 "stock": ("stock", "qty", "quantity", "closingstock", "balance", "onhand", "balanceqty")},
    "sales": {"date": ("date", "saledate", "billdate", "invoicedate", "txndate"),
              "product": ("product", "item", "name", "productname", "itemname", "article"),
              "quantity": ("qty", "quantity", "qtysold", "units"),
              "price": ("price", "rate", "unitprice", "mrp", "sellingprice", "netrate"),
              "bill": ("bill", "billno", "invoice", "invoiceno", "billnumber")}}


class Csv(BaseModel):
    csv: str


def _norm(s):
    return "".join(ch for ch in str(s).lower() if ch.isalnum())


def _num(v, default=None):
    try:
        return float(str(v).replace(",", "").replace("\u20b9", "").strip())
    except Exception:
        return default


@router.post("/api/import/{kind}")
async def import_csv(kind: str, b: Csv, preview: bool = False, x_pin: str = Header("")):
    if kind not in SYN:
        raise HTTPException(404, "Unknown import")
    if not preview:
        check(x_pin)
    rd = csv.DictReader(io.StringIO(b.csv.strip().lstrip("\ufeff")))
    if not rd.fieldnames:
        raise HTTPException(400, "The file looks empty")
    heads = {_norm(h): h for h in rd.fieldnames}
    cols = {}
    for key, names in SYN[kind].items():
        for nm in names:
            if nm in heads:
                cols[key] = heads[nm]
                break
    need = ("name", "price") if kind == "products" else ("date", "product", "quantity")
    miss = [k for k in need if k not in cols]
    if miss:
        raise HTTPException(400, "Could not find column(s): " + ", ".join(miss) + ". Found: " + ", ".join(rd.fieldnames))
    rows, bad = [], []
    for i, r in enumerate(rd, 2):
        g = lambda k: (r.get(cols[k]) or "").strip() if k in cols else ""
        if kind == "products":
            if not g("name") or _num(g("price")) is None:
                bad.append(f"Row {i}: name or price missing")
                continue
            rows.append({"name": g("name")[:80], "category": g("category")[:40], "price": _num(g("price")), "cost": _num(g("cost_price"), 0), "stock": int(_num(g("stock"), 0) or 0)})
        else:
            try:
                dd = datetime.strptime(g("date")[:10], "%Y-%m-%d").date()
            except ValueError:
                try:
                    dd = datetime.strptime(g("date")[:10], "%d-%m-%Y").date()
                except ValueError:
                    try:
                        dd = datetime.strptime(g("date")[:10], "%d/%m/%Y").date()
                    except ValueError:
                        bad.append(f"Row {i}: date not understood ({g('date')})")
                        continue
            qn = _num(g("quantity"))
            if not g("product") or not qn or qn <= 0:
                bad.append(f"Row {i}: product or quantity missing")
                continue
            rows.append({"date": iso(dd), "product": g("product"), "qty": int(qn), "price": _num(g("price")), "bill": g("bill")})
        if len(rows) >= 5000:
            bad.append("Only the first 5000 rows are imported at a time")
            break
    out = {"columns": cols, "ok": len(rows), "bad": len(bad), "errors": bad[:8], "sample": rows[:5], "imported": 0, "skipped": 0}
    if preview:
        return out
    c = con()
    try:
        if kind == "products":
            for x in rows:
                ex = c.execute("SELECT id FROM products WHERE lower(name)=lower(?)", (x["name"],)).fetchone()
                if ex:
                    c.execute("UPDATE products SET category=COALESCE(NULLIF(?,''),category), price=?, cost_price=?, stock=? WHERE id=?", (x["category"], x["price"], x["cost"], x["stock"], ex[0]))
                else:
                    c.execute("INSERT INTO products (name, category, price, stock, cost_price) VALUES (?,?,?,?,?)", (x["name"], x["category"], x["price"], x["stock"], x["cost"]))
                out["imported"] += 1
        else:
            ids = {r[1].lower(): (r[0], r[2]) for r in c.execute("SELECT id, name, price FROM products")}
            for x in rows:
                pr = ids.get(x["product"].lower())
                if not pr:
                    out["skipped"] += 1
                    continue
                c.execute("INSERT INTO sales (product_id, quantity, unit_price, sale_date, bill_id) VALUES (?,?,?,?,?)",
                          (pr[0], x["qty"], x["price"] if x["price"] else pr[1], x["date"], x["bill"] or "imp" + x["date"].replace("-", "")))
                out["imported"] += 1
        log_act(c, "CSV import", f"{kind}: {out['imported']} rows")
        c.commit()
    finally:
        c.close()
    return out

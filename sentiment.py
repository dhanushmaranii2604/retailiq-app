import json
import os
import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from dotenv import load_dotenv
from openai import AsyncOpenAI

load_dotenv()
IST = timezone(timedelta(hours=5, minutes=30))
DB = Path(__file__).resolve().parent / "data" / "retailiq.db"
MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
client = AsyncOpenAI(api_key=os.getenv("GROQ_API_KEY"), base_url="https://api.groq.com/openai/v1")

PROMPT = (
    "Classify the sentiment of the message. Reply with ONLY a JSON object: "
    '{"label":"positive|neutral|negative","score":-1 to 1,"reason":"max 8 words"}. '
    "The message may be in English, Hindi, Kannada or Telugu."
)


def _db():
    DB.parent.mkdir(exist_ok=True)
    con = sqlite3.connect(str(DB))
    con.execute(
        "CREATE TABLE IF NOT EXISTS sentiment_log (id INTEGER PRIMARY KEY, created_at TEXT, "
        "kind TEXT, text TEXT, label TEXT, score REAL, reason TEXT)"
    )
    return con


def parse(raw):
    m = re.search(r"\{.*\}", raw or "", re.S)
    try:
        d = json.loads(m.group(0))
        label = str(d.get("label", "neutral")).lower()
        if label not in ("positive", "neutral", "negative"):
            label = "neutral"
        score = max(-1.0, min(1.0, float(d.get("score", 0))))
        return {"label": label, "score": score, "reason": str(d.get("reason", ""))[:80]}
    except Exception:
        return {"label": "neutral", "score": 0.0, "reason": "could not analyse"}


async def analyze(text):
    r = await client.chat.completions.create(
        model=MODEL,
        messages=[{"role": "system", "content": PROMPT}, {"role": "user", "content": text[:1000]}],
        max_tokens=400,
        temperature=0,
    )
    return parse(r.choices[0].message.content)


def save(kind, text, res):
    con = _db()
    try:
        con.execute(
            "INSERT INTO sentiment_log (created_at, kind, text, label, score, reason) VALUES (?,?,?,?,?,?)",
            (datetime.now(IST).strftime("%Y-%m-%d %H:%M:%S"), kind, text[:500], res["label"], res["score"], res["reason"]),
        )
        con.commit()
    finally:
        con.close()


def summary(days=7):
    con = _db()
    try:
        since = (datetime.now(IST) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
        lines = []
        for kind, title in (("customer", "Customer feedback"), ("owner", "Your tone")):
            rows = dict(con.execute(
                "SELECT label, COUNT(*) FROM sentiment_log WHERE kind=? AND created_at>=? GROUP BY label",
                (kind, since)).fetchall())
            total = sum(rows.values())
            if not total:
                lines.append("%s (last %d days): none yet" % (title, days))
                continue
            lines.append("%s (last %d days): %d positive, %d neutral, %d negative" % (
                title, days, rows.get("positive", 0), rows.get("neutral", 0), rows.get("negative", 0)))
        neg = con.execute(
            "SELECT text FROM sentiment_log WHERE kind='customer' AND label='negative' AND created_at>=? "
            "ORDER BY id DESC LIMIT 3", (since,)).fetchall()
        if neg:
            lines.append("\nLatest complaints:")
            lines += ["- " + r[0][:100] for r in neg]
        return "\n".join(lines)
    finally:
        con.close()

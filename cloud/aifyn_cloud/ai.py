# -*- coding: utf-8 -*-
"""AI query service (WORKPLAN P4-4): a masked question in, a parameterised SELECT out.

POST /api/ai/query (install auth) with {"question": masked text, "views": qa_views.describe() from the PC}.
- The question must be masked: digits only inside placeholders (PARTY_1, AMOUNT_1, DATE_1 ...), else 400.
- Normalised (spaces, case outside placeholders, trailing ?!.) and looked up by (normalised question, views
  version). A hit returns the stored SQL with no AI call; every ask counts (for the most-asked report, P4-6).
- A miss calls Anthropic (env ANTHROPIC_API_KEY; model env AIFYN_AI_MODEL, default claude-sonnet-5-5) with the view
  descriptions; the answer is structured {sql, params, explanation}. Kept: masked question, count, SQL. Never names,
  figures or results (the AI never sees any).
- Another provider: with env AIFYN_AI_BASE_URL set (any OpenAI-compatible API, e.g. https://api.grok.com/v1), that one is
  used instead, with AIFYN_AI_KEY and AIFYN_AI_MODEL. The cache is per model, so a trial model's SQL is never reused.
- Rate limit per install per day: env AIFYN_AI_DAILY_LIMIT (default 200), 429 above it.
The PC still runs the SQL only through its query guard (app/qa_guard.py)."""
import datetime as dt
import hashlib
import json
import os
import re
import time
from typing import Any, Dict, List

import httpx
from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel, ConfigDict, Field

from .auth import require_admin

DEFAULT_MODEL = "claude-sonnet-5-5"
PH = re.compile(r"\b(?:COMPANY|PARTY|LEDGER|ITEM|PERSON|AMOUNT|DATE)_\d+\b")
OUT_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": "string"},
        "params": {"type": "array", "items": {"type": "string"}},
        "explanation": {"type": "string"},
    },
    "required": ["sql", "params", "explanation"],
    "additionalProperties": False,
}
SYSTEM = """You write one SQLite SELECT that answers a business owner's question about their accounting books.
Rules:
- Read only the views described below (no other tables). One statement, no comments, no quoted identifiers,
  no schema prefixes, no recursive CTEs. LIMIT, if used, is a plain number up to 500.
- Names, amounts and dates in the question are placeholders. Use them only as named parameters:
  :PARTY_1, :LEDGER_1, :ITEM_1, :COMPANY_1, :PERSON_1 are names (text, compare with = or LIKE);
  :AMOUNT_1 is a number in rupees; for DATE_1 use :DATE_1_FROM and :DATE_1_TO (YYYYMMDD numbers, compare
  with the ymd columns) or :DATE_1 (its first day). :TODAY is today's date as YYYYMMDD. Never invent other
  parameters and never write literal names or dates from the question.
- Relative periods ("last month", "this year") are worked out from :TODAY with date functions on the 'YYYY-MM-DD'
  date columns, e.g. date(substr(:TODAY,1,4)||'-'||substr(:TODAY,5,2)||'-01', '-1 month'). The Indian financial
  year runs April to March.
- Give columns short readable names. Amounts are in rupees.
- params: the parameter names you used, without the colon. explanation: one plain-English sentence saying what
  the query works out (no figures).
- If the views cannot answer the question, return sql "" and say why in explanation."""


class Ask(BaseModel):
    model_config = ConfigDict(extra="forbid")
    question: str = Field(min_length=1, max_length=500)
    views: Dict[str, Any]


def normalise(q):
    q = re.sub(r"\s+", " ", q.strip()).rstrip("?!. ")
    parts = PH.split(q)
    keep = PH.findall(q)
    out = parts[0].lower()
    for p, rest in zip(keep, parts[1:]):
        out += p + rest.lower()
    return out


def check_masked(q):
    if re.search(r"\d", PH.sub("", q)):
        raise HTTPException(400, "question is not masked (digits outside placeholders)")


def _views_version(views):
    v = views.get("version")
    if not isinstance(v, int) or not isinstance(views.get("views"), list) or not views["views"]:
        raise HTTPException(400, "views description missing")
    if len(json.dumps(views)) > 60000:
        raise HTTPException(400, "views description too long")
    return v


class OpenAICompatible:
    """A provider with an OpenAI-style /chat/completions endpoint (httpx, no extra package)."""

    def __init__(self, base_url, key, model, transport=None):
        self.model = model
        self.http = httpx.Client(base_url=base_url.rstrip("/"), timeout=25, transport=transport,
                                 headers={"Authorization": "Bearer " + key})

    def ask(self, system, question):
        """The model's JSON text."""
        system += "\n\nReply with one JSON object only, matching this schema:\n" + json.dumps(OUT_SCHEMA)
        try:
            r = self.http.post("/chat/completions", json={
                "model": self.model, "temperature": 0, "response_format": {"type": "json_object"},
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": question}]})
            r.raise_for_status()
            return r.json()["choices"][0]["message"]["content"] or ""
        except httpx.HTTPStatusError as e:
            raise HTTPException(502, f"AI provider answered {e.response.status_code}")
        except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError):
            raise HTTPException(502, "AI provider could not be reached")


def ai_client():
    """The configured AI client, or None when no key is set."""
    base = os.environ.get("AIFYN_AI_BASE_URL")
    if base:
        key, model = os.environ.get("AIFYN_AI_KEY"), os.environ.get("AIFYN_AI_MODEL")
        return OpenAICompatible(base, key, model) if key and model else None
    if not os.environ.get("ANTHROPIC_API_KEY"):
        return None
    import anthropic                       # cloud only; imported when first needed
    return anthropic.Anthropic()


def _ask_anthropic(client, system, question):
    """The model's JSON text (structured output), or None when it refused."""
    resp = client.beta.messages.create(
        model=os.environ.get("AIFYN_AI_MODEL") or DEFAULT_MODEL,
        max_tokens=16000,
        betas=["server-side-fallback-2026-07-01"],
        fallbacks="default",
        system=system,
        messages=[{"role": "user", "content": question}],
        output_config={"format": {"type": "json_schema", "schema": OUT_SCHEMA}},
    )
    if getattr(resp, "stop_reason", None) == "refusal":
        return None
    return next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")


def ask_ai(client, question, views):
    """{sql, params, explanation} from the configured AI (refusal = can't answer)."""
    system = SYSTEM + "\n\nViews:\n" + json.dumps(views, ensure_ascii=False)
    text = client.ask(system, question) if isinstance(client, OpenAICompatible) else _ask_anthropic(client, system, question)
    if text is None:
        return {"sql": "", "params": [], "explanation": "The AI could not help with this question."}
    try:
        out = json.loads(text)
        if not isinstance(out, dict):
            raise ValueError
    except ValueError:
        raise HTTPException(502, "AI answer was not readable")
    sql = str(out.get("sql") or "").strip()
    if sql and not re.match(r"(?is)\s*(select|with)\b", sql):
        sql = ""
    return {"sql": sql, "params": [str(p) for p in out.get("params") or []][:20],
            "explanation": str(out.get("explanation") or "")[:500]}


def router(store, require_install, client_factory=ai_client, clock=time.time):
    r = APIRouter()

    @r.post("/api/ai/query")
    def query(body: Ask, iid=Depends(require_install)):
        check_masked(body.question)
        vv = _views_version(body.views)
        limit = int(os.environ.get("AIFYN_AI_DAILY_LIMIT") or 200)
        day = dt.datetime.fromtimestamp(clock(), dt.timezone.utc).strftime("%Y%m%d")
        if store.incr(f"ai:rate:{iid}:{day}", ex=2 * 86400) > limit:
            raise HTTPException(429, "daily AI question limit reached")
        norm = normalise(body.question)
        h = hashlib.sha256(f"{vv}|{os.environ.get('AIFYN_AI_MODEL') or DEFAULT_MODEL}|{norm}".encode("utf-8")).hexdigest()[:32]
        key = f"ai:q:{h}"
        rec = store.hgetall(key)
        now = str(int(clock()))
        if rec.get("sql") is not None and "explanation" in rec:
            store.hset(key, {"count": int(rec.get("count") or 0) + 1, "last": now})
            return {"ok": True, "cached": True, "sql": rec["sql"], "params": json.loads(rec.get("params") or "[]"),
                    "explanation": rec["explanation"], "views_version": vv}
        client = client_factory()
        if client is None:
            raise HTTPException(503, "AI not configured")
        out = ask_ai(client, norm, body.views)
        store.hset(key, {"masked": norm, "views_version": vv, "sql": out["sql"], "params": json.dumps(out["params"]),
                         "explanation": out["explanation"], "count": 1, "first": now, "last": now})
        store.sadd("ai:questions", h)
        return {"ok": True, "cached": False, **out, "views_version": vv}

    @r.get("/api/admin/ai/questions")
    def top_questions(n: int = 50, _=Depends(require_admin)):
        return {"ok": True, "questions": top(store, n)}

    @r.get("/admin/ai", response_class=HTMLResponse)
    def admin_page():
        # holds no data; asks for the admin token and calls the token-protected JSON endpoint
        return ADMIN_HTML

    return r


def top(store, n=50) -> List[dict]:
    """Most-asked masked questions with counts and cached SQL (P4-6)."""
    rows = []
    for h in store.smembers("ai:questions"):
        rec = store.hgetall(f"ai:q:{h}")
        if rec:
            rows.append({"id": h, "masked": rec.get("masked", ""), "count": int(rec.get("count") or 0),
                         "sql": rec.get("sql", ""), "params": json.loads(rec.get("params") or "[]"),
                         "explanation": rec.get("explanation", ""), "views_version": int(rec.get("views_version") or 0),
                         "last": int(rec.get("last") or 0)})
    rows.sort(key=lambda x: (-x["count"], -x["last"], x["masked"]))
    return rows[:max(1, min(int(n), 500))]


ADMIN_HTML = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>AiFyn most-asked</title>
<meta name="referrer" content="no-referrer">
<style>body{font:14px system-ui,sans-serif;margin:24px;color:#121417;background:#f6f5f1}
table{border-collapse:collapse;width:100%;background:#fff}th,td{padding:6px 8px;border-bottom:1px solid #e5e2da;
text-align:left;vertical-align:top}th{color:#626872}code{font-size:12px;white-space:pre-wrap;word-break:break-word}
input{padding:6px 10px;min-width:280px}.bad{color:#b83a27}</style></head>
<body><h1>Most-asked AI questions</h1>
<p>Masked questions (no names or figures) with how often they were asked and the cached SQL. Turn the top ones into
rules with <code>python tools/promote_questions.py</code>.</p>
<p><input type="password" id="tok" placeholder="Admin token"> <button id="go">Show</button> <span id="msg"></span></p>
<table id="t"></table>
<script>
const $=s=>document.querySelector(s),esc=s=>String(s??"").replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
try{$("#tok").value=sessionStorage.getItem("aifyn_admin")||""}catch(e){}
async function load(){const t=$("#tok").value.trim();try{sessionStorage.setItem("aifyn_admin",t)}catch(e){}
  const r=await fetch("/api/admin/ai/questions?n=200",{headers:{Authorization:"Bearer "+t}});
  if(!r.ok){$("#msg").textContent="Refused ("+r.status+")";$("#msg").className="bad";return}
  $("#msg").textContent="";const d=await r.json();
  $("#t").innerHTML="<tr><th>#</th><th>Asked</th><th>Masked question</th><th>SQL</th><th>Explanation</th></tr>"+
   d.questions.map((q,i)=>`<tr><td>${i+1}</td><td>${esc(q.count)}</td><td>${esc(q.masked)}</td>`+
   `<td><code>${esc(q.sql||"(AI could not answer)")}</code></td><td>${esc(q.explanation)}</td></tr>`).join("")}
$("#go").onclick=load;if($("#tok").value)load();
</script></body></html>"""

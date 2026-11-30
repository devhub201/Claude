#!/usr/bin/env python3
"""Legacy AI - a small private chat app on top of the Claude API.

Python standard library only. One file, plus index.html next to it.

  python3 chat.py        # starts the server, then open the page and finish setup there

First visit: choose a password and paste your Anthropic API key in the page.
The app asks Anthropic which models your key can use and keeps the newest
Opus, Sonnet and Haiku in the model picker. Everything else is in Settings.

Optional environment variables (or a .env file next to this script):
  CHAT_HOST   default 127.0.0.1        CHAT_PORT   default 8090
  CHAT_DATA   data folder (default ./data)
  CHAT_API_BASE   API base URL (default https://api.anthropic.com)
  CHAT_API_KEY / CHAT_PASSWORD   only used until you save them in the page
"""
import hashlib
import hmac
import http.client
import json
import os
import re
import secrets
import sqlite3
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

VERSION = "2.0"
HERE = Path(__file__).resolve().parent
ENV_FILE = HERE / ".env"


def load_env_file():
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))


load_env_file()


def env(key, default=""):
    return os.environ.get(key, default)


ENV_KEY = env("CHAT_API_KEY") or env("ANTHROPIC_API_KEY")
ENV_PASSWORD = env("CHAT_PASSWORD")
HOST = env("CHAT_HOST", "127.0.0.1")
PORT = int(env("CHAT_PORT", "8090"))
API_BASE = env("CHAT_API_BASE", "https://api.anthropic.com").rstrip("/")
ENV_MODEL = env("CHAT_MODEL", "claude-sonnet-5-5")
ENV_BUDGET = int(env("CHAT_BUDGET", "50000000"))
DATA = Path(env("CHAT_DATA", str(HERE / "data")))
DEFAULT_NAME = "Legacy AI"

FALLBACK_MODELS = [
    {"id": "claude-sonnet-5-5", "label": "Sonnet 5.5", "created": "3"},
    {"id": "claude-opus-5-5", "label": "Opus 5.5", "created": "2"},
    {"id": "claude-haiku-5-5", "label": "Haiku 5.5", "created": "1"},
]

# ───────────────────────── storage ─────────────────────────

DB_PATH = None
SECRET = b""
_db_lock = threading.Lock()


def init_storage():
    global DB_PATH, SECRET
    DATA.mkdir(parents=True, exist_ok=True)
    DB_PATH = DATA / "chat.db"
    sec = DATA / "secret"
    if not sec.exists():
        sec.write_bytes(secrets.token_bytes(32))
        try:
            os.chmod(sec, 0o600)
        except OSError:
            pass
    SECRET = sec.read_bytes()
    c = db()
    try:
        c.executescript(
            """
            CREATE TABLE IF NOT EXISTS chats(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              title TEXT NOT NULL DEFAULT 'New chat',
              model TEXT NOT NULL,
              created REAL NOT NULL,
              updated REAL NOT NULL);
            CREATE TABLE IF NOT EXISTS messages(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              chat_id INTEGER NOT NULL REFERENCES chats(id) ON DELETE CASCADE,
              role TEXT NOT NULL,
              content TEXT NOT NULL,
              model TEXT,
              in_tok INTEGER NOT NULL DEFAULT 0,
              out_tok INTEGER NOT NULL DEFAULT 0,
              cut INTEGER NOT NULL DEFAULT 0,
              created REAL NOT NULL);
            CREATE INDEX IF NOT EXISTS idx_msg_chat ON messages(chat_id, id);
            CREATE TABLE IF NOT EXISTS settings(k TEXT PRIMARY KEY, v TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS prompts(
              id INTEGER PRIMARY KEY AUTOINCREMENT,
              title TEXT NOT NULL,
              body TEXT NOT NULL,
              created REAL NOT NULL);
            """
        )
        c.commit()
    finally:
        c.close()
    try:
        os.chmod(DB_PATH, 0o600)
    except OSError:
        pass


def db():
    c = sqlite3.connect(DB_PATH, timeout=15)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.execute("PRAGMA journal_mode=WAL")
    return c


def q_all(sql, args=()):
    c = db()
    try:
        return [dict(r) for r in c.execute(sql, args).fetchall()]
    finally:
        c.close()


def q_one(sql, args=()):
    rows = q_all(sql, args)
    return rows[0] if rows else None


def q_run(sql, args=()):
    with _db_lock:
        c = db()
        try:
            cur = c.execute(sql, args)
            c.commit()
            return cur.lastrowid
        finally:
            c.close()


def get_setting(k, default=None):
    r = q_one("SELECT v FROM settings WHERE k=?", (k,))
    return r["v"] if r else default


def set_setting(k, v):
    q_run("INSERT INTO settings(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, str(v)))


def del_setting(k):
    q_run("DELETE FROM settings WHERE k=?", (k,))


def get_json(k, default=None):
    raw = get_setting(k)
    if raw is None:
        return default
    try:
        return json.loads(raw)
    except Exception:
        return default


# ───────────────────────── settings helpers ─────────────────────────


def clean_name(s):
    return re.sub(r"[^\w .\-]", "", str(s or "")).strip()[:30]


def app_name():
    return clean_name(get_setting("app_name")) or clean_name(env("CHAT_NAME")) or DEFAULT_NAME


def default_system():
    return (
        f"You are {app_name()}, a helpful assistant built on Claude. "
        "Reply in the language the user writes in; if they write Hinglish, answer in Hinglish. "
        "Be direct and practical. For code, give complete working code in fenced blocks."
    )


GUIDE_DIR = HERE / "guide"


def guide_files():
    try:
        return sorted(GUIDE_DIR.glob("*.md"))
    except OSError:
        return []


def guide_text():
    parts = []
    for f in guide_files():
        try:
            parts.append(f.read_text(encoding="utf-8").strip())
        except OSError:
            continue
    return "\n\n---\n\n".join(parts).replace("{{NAME}}", app_name())


def guide_on():
    return get_setting("guide_on", "1") != "0" and bool(guide_files())


def system_prompt(model=None):
    custom = (get_setting("system") or "").strip() or env("CHAT_SYSTEM")
    if not guide_on():
        return custom or default_system()
    today = time.strftime("%A, %d %B %Y", time.gmtime())
    runtime = f"# Runtime\nModel: {model or 'unknown'}. Today (UTC): {today}. Active tools: none beyond plain chat."
    out = guide_text() + "\n\n---\n\n" + runtime
    if custom:
        out += "\n\n---\n\n# The user's own instructions (follow them)\n" + custom
    return out


def max_tokens():
    try:
        return max(256, min(64000, int(get_setting("max_tokens", 8192))))
    except ValueError:
        return 8192


def budget():
    try:
        return max(0, int(get_setting("budget", ENV_BUDGET)))
    except ValueError:
        return ENV_BUDGET


def api_key():
    return get_setting("api_key") or ENV_KEY


def key_source():
    if get_setting("api_key"):
        return "app"
    return "env" if ENV_KEY else None


def key_hint(k):
    return (k[:7] + "…" + k[-4:]) if len(k) > 14 else "saved"


# ---- password ----

def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    h = hashlib.pbkdf2_hmac("sha256", pw.encode(), salt, 200_000)
    return f"pbkdf2$200000${salt.hex()}${h.hex()}"


def check_hash(pw: str, stored: str) -> bool:
    try:
        _, it, salt, h = stored.split("$")
        got = hashlib.pbkdf2_hmac("sha256", pw.encode(), bytes.fromhex(salt), int(it))
        return hmac.compare_digest(got.hex(), h)
    except Exception:
        return False


def password_configured():
    return bool(get_setting("pass_hash") or ENV_PASSWORD)


def verify_password(pw: str) -> bool:
    stored = get_setting("pass_hash")
    if stored:
        return check_hash(pw, stored)
    return bool(ENV_PASSWORD) and hmac.compare_digest(pw.encode(), ENV_PASSWORD.encode())


# ---- models ----

def family(mid: str) -> str:
    m = mid.lower()
    for f in ("opus", "sonnet", "haiku", "fable", "mythos"):
        if f in m:
            return f
    return "other"


def model_table():
    """All known models with family, newest and enabled flags. Second value: True when detected from the API."""
    cache = get_json("models_cache")
    detected = bool(cache)
    models = sorted(cache if cache else FALLBACK_MODELS, key=lambda m: m.get("created", ""), reverse=True)
    seen, out = set(), []
    for m in models:
        fam = family(m["id"])
        newest = fam != "other" and fam not in seen
        seen.add(fam)
        out.append({"id": m["id"], "label": m.get("label") or m["id"], "created": m.get("created", ""), "family": fam, "newest": newest})
    dflt = default_model(out)
    chosen = get_json("enabled_models")
    for m in out:
        m["enabled"] = (m["id"] in chosen) if isinstance(chosen, list) else m["newest"]
        if m["id"] == dflt:
            m["enabled"] = True
    return out, detected


def default_model(table=None):
    if table is None:
        table, _ = model_table()
    ids = [m["id"] for m in table]
    pick = get_setting("default_model")
    if pick in ids:
        return pick
    for fam in ("sonnet", "opus", "haiku"):
        for m in table:
            if m["family"] == fam and m["newest"]:
                return m["id"]
    return ids[0] if ids else ENV_MODEL


def title_model():
    table, _ = model_table()
    for m in table:
        if m["family"] == "haiku" and m["newest"]:
            return m["id"]
    return default_model(table)


def model_ids():
    table, _ = model_table()
    return {m["id"] for m in table}


# ───────────────────────── auth + limits ─────────────────────────

COOKIE = "chat_s"
SESSION_DAYS = 30


def sign(payload: str) -> str:
    return hmac.new(SECRET, payload.encode(), hashlib.sha256).hexdigest()


def make_session() -> str:
    exp = str(int(time.time()) + SESSION_DAYS * 86400)
    return f"{exp}.{sign(exp)}"


def check_session(token: str) -> bool:
    try:
        exp, sig = token.split(".", 1)
        return int(exp) > time.time() and hmac.compare_digest(sig, sign(exp))
    except Exception:
        return False


def rotate_secret():
    global SECRET
    SECRET = secrets.token_bytes(32)
    (DATA / "secret").write_bytes(SECRET)


_hits = {}
_hits_lock = threading.Lock()


def rate_ok(key: str, limit: int, window: float) -> bool:
    now = time.time()
    with _hits_lock:
        arr = [t for t in _hits.get(key, []) if now - t < window]
        if len(arr) >= limit:
            _hits[key] = arr
            return False
        arr.append(now)
        _hits[key] = arr
        return True


# ───────────────────────── Anthropic client ─────────────────────────


def _conn(timeout):
    u = urllib.parse.urlparse(API_BASE)
    cls = http.client.HTTPSConnection if u.scheme == "https" else http.client.HTTPConnection
    return cls(u.netloc, timeout=timeout), (u.path.rstrip("/") or "")


def open_upstream(body: dict, timeout=180, key=None):
    conn, prefix = _conn(timeout)
    conn.request(
        "POST",
        prefix + "/v1/messages",
        body=json.dumps(body).encode(),
        headers={
            "x-api-key": key or api_key(),
            "anthropic-version": "2023-06-01",
            "content-type": "application/json",
            "accept": "text/event-stream" if body.get("stream") else "application/json",
        },
    )
    return conn, conn.getresponse()


def upstream_error(resp) -> str:
    raw = resp.read().decode("utf-8", "replace")
    try:
        msg = json.loads(raw).get("error", {}).get("message") or raw
    except Exception:
        msg = raw
    hint = ""
    if resp.status == 401:
        hint = " Check the API key in Settings."
    elif resp.status == 429:
        hint = " Rate limited, wait a moment and retry."
    elif resp.status == 529:
        hint = " The API is overloaded, retry shortly."
    return f"API error {resp.status}: {msg[:400]}{hint}"


def detect_models(key: str):
    """Ask Anthropic which models this key can use. Returns (models, error)."""
    try:
        conn, prefix = _conn(25)
        conn.request("GET", prefix + "/v1/models?limit=1000", headers={"x-api-key": key, "anthropic-version": "2023-06-01"})
        resp = conn.getresponse()
        raw = resp.read().decode("utf-8", "replace")
        conn.close()
    except Exception as e:
        return None, f"Could not reach Anthropic: {e}"
    try:
        j = json.loads(raw)
    except Exception:
        j = {}
    if resp.status == 401:
        return None, "Anthropic rejected this key (401). Check it and paste again."
    if resp.status == 403:
        return None, "This key is not allowed to list models (403)."
    if resp.status != 200:
        return None, f"Anthropic returned {resp.status}: {(j.get('error') or {}).get('message', raw[:200])}"
    models = [
        {"id": m["id"], "label": m.get("display_name") or m["id"], "created": m.get("created_at", "")}
        for m in j.get("data", []) if m.get("id")
    ]
    if not models:
        return None, "The key works but Anthropic returned no models."
    models.sort(key=lambda m: m["created"], reverse=True)
    return models, None


def save_models(models):
    set_setting("models_cache", json.dumps(models))
    set_setting("models_at", int(time.time()))


def build_history(chat_id: int):
    rows = q_all("SELECT role, content FROM messages WHERE chat_id=? AND role IN ('user','assistant') ORDER BY id", (chat_id,))
    msgs, size = [], 0
    for r in reversed(rows):
        size += len(r["content"])
        if size > 400_000 and msgs:
            break
        msgs.append({"role": r["role"], "content": r["content"]})
    msgs.reverse()
    while msgs and msgs[0]["role"] != "user":
        msgs.pop(0)
    return msgs


def fallback_title(text: str) -> str:
    t = re.sub(r"\s+", " ", text).strip()
    return (t[:44] + "…") if len(t) > 45 else (t or "New chat")


def ai_title(chat_id: int, first_user: str, first_reply: str, fallback: str):
    try:
        tm = title_model()
        body = {
            "model": tm,
            "max_tokens": 24,
            "system": "Write a title of 2 to 5 words for this chat. Same language as the user. "
                      "No quotes and no ending punctuation. Output only the title.",
            "messages": [{"role": "user", "content": f"User: {first_user[:500]}\n\nAssistant: {first_reply[:400]}"}],
        }
        conn, resp = open_upstream(body, timeout=30)
        if resp.status != 200:
            conn.close()
            return
        j = json.loads(resp.read().decode())
        conn.close()
        title = "".join(b.get("text", "") for b in j.get("content", []) if b.get("type") == "text").strip()
        title = title.strip("\"'` .")[:60]
        usage = j.get("usage", {})
        if title:
            q_run("UPDATE chats SET title=? WHERE id=? AND title=?", (title, chat_id, fallback))
        extra = int(usage.get("input_tokens", 0)), int(usage.get("output_tokens", 0))
        if any(extra):
            q_run(
                "INSERT INTO messages(chat_id,role,content,model,in_tok,out_tok,created) VALUES(?,?,?,?,?,?,?)",
                (chat_id, "meta", "", tm, extra[0], extra[1], time.time()),
            )
    except Exception:
        pass


def fold_usage(where_sql: str, args=()):
    """Keep token counts for messages that are about to be deleted, in one hidden chat."""
    rows = q_all(
        "SELECT strftime('%Y-%m-%d', created,'unixepoch') d, model, MIN(created) c, SUM(in_tok) i, SUM(out_tok) o "
        f"FROM messages WHERE {where_sql} GROUP BY d, model",
        args,
    )
    rows = [r for r in rows if (r["i"] or 0) + (r["o"] or 0) > 0]
    if not rows:
        return
    keep = q_one("SELECT id FROM chats WHERE title='.usage'")
    keep_id = keep["id"] if keep else q_run(
        "INSERT INTO chats(title,model,created,updated) VALUES('.usage',?,0,0)", (ENV_MODEL,)
    )
    for r in rows:
        q_run(
            "INSERT INTO messages(chat_id,role,content,model,in_tok,out_tok,created) VALUES(?,?,?,?,?,?,?)",
            (keep_id, "meta", "", r["model"], r["i"], r["o"], r["c"]),
        )


def usage_report():
    tot = q_one("SELECT COALESCE(SUM(in_tok),0) i, COALESCE(SUM(out_tok),0) o FROM messages")
    by_model = q_all(
        "SELECT COALESCE(model,'other') model, SUM(in_tok) i, SUM(out_tok) o FROM messages "
        "GROUP BY COALESCE(model,'other') HAVING SUM(in_tok)+SUM(out_tok) > 0 ORDER BY SUM(in_tok)+SUM(out_tok) DESC"
    )
    since = time.time() - 14 * 86400
    rows = q_all(
        "SELECT strftime('%Y-%m-%d', created,'unixepoch','localtime') d, SUM(in_tok+out_tok) t FROM messages "
        "WHERE created > ? GROUP BY d", (since,),
    )
    byday = {r["d"]: r["t"] for r in rows}
    days = []
    for k in range(13, -1, -1):
        d = time.strftime("%Y-%m-%d", time.localtime(time.time() - k * 86400))
        days.append({"day": d, "tokens": byday.get(d, 0)})
    return {"in": tot["i"], "out": tot["o"], "budget": budget(), "by_model": by_model, "daily": days}


def settings_payload():
    table, detected = model_table()
    k = api_key()
    return {
        "version": VERSION,
        "name": app_name(),
        "system": (get_setting("system") or "").strip() or env("CHAT_SYSTEM") or default_system(),
        "guide_on": guide_on(),
        "guide_count": len(guide_files()),
        "system_is_default": not (get_setting("system") or "").strip(),
        "system_default": default_system(),
        "default_model": default_model(table),
        "max_tokens": max_tokens(),
        "budget": budget(),
        "has_key": bool(k),
        "key_hint": key_hint(k) if k else "",
        "key_source": key_source(),
        "models": table,
        "detected": detected,
        "models_at": int(get_setting("models_at", 0) or 0),
        "data_dir": str(DATA),
    }


def me_payload(authed: bool):
    base = {"auth": authed, "configured": password_configured(), "name": app_name()}
    if authed:
        table, detected = model_table()
        base.update({
            "models": [m for m in table if m["enabled"]],
            "default": default_model(table),
            "budget": budget(),
            "has_key": bool(api_key()),
            "detected": detected,
        })
    return base


# ───────────────────────── HTTP handler ─────────────────────────

INDEX = HERE / "index.html"
FAVICON = (
    '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 32 32"><defs><radialGradient id="g" cx="38%" cy="34%" r="70%">'
    '<stop offset="0" stop-color="#FFE9B8"/><stop offset=".5" stop-color="#FF8A1F"/><stop offset="1" stop-color="#FF3D77"/>'
    '</radialGradient></defs><circle cx="16" cy="16" r="12" fill="url(#g)"/></svg>'
)


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "LegacyAI"

    def log_message(self, fmt, *args):
        if env("CHAT_LOG"):
            sys.stderr.write("%s - %s\n" % (self.address_string(), fmt % args))

    # ---- helpers ----
    def ip(self):
        fwd = self.headers.get("CF-Connecting-IP") or self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        return fwd or self.client_address[0]

    def sec_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; "
            "font-src https://fonts.gstatic.com; script-src 'self' 'unsafe-inline'; img-src 'self' data:; "
            "connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'",
        )

    def send_bytes(self, code, data: bytes, ctype, extra=None):
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.sec_headers()
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(data)

    def send_json(self, code, obj, extra=None):
        self.send_bytes(code, json.dumps(obj).encode(), "application/json; charset=utf-8", extra)

    def err(self, code, msg):
        self.send_json(code, {"error": msg})

    def authed(self):
        for part in self.headers.get("Cookie", "").split(";"):
            k, _, v = part.strip().partition("=")
            if k == COOKIE:
                return check_session(v)
        return False

    def body_json(self):
        try:
            n = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            n = 0
        if n > 2_000_000:
            return None
        raw = self.rfile.read(n) if n else b""
        try:
            return json.loads(raw.decode("utf-8") or "{}")
        except Exception:
            return None

    def csrf_ok(self):
        return self.headers.get("X-Chat") == "1"

    def session_cookie(self):
        ck = f"{COOKIE}={make_session()}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_DAYS * 86400}"
        if self.headers.get("X-Forwarded-Proto") == "https" or self.headers.get("CF-Visitor"):
            ck += "; Secure"
        return {"Set-Cookie": ck}

    # ---- GET ----
    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path
        if p in ("/", "/index.html"):
            try:
                html = INDEX.read_text(encoding="utf-8").replace("{{NAME}}", app_name())
                self.send_bytes(200, html.encode(), "text/html; charset=utf-8")
            except FileNotFoundError:
                self.err(500, "index.html is missing next to chat.py")
            return
        if p in ("/favicon.svg", "/favicon.ico"):
            return self.send_bytes(200, FAVICON.encode(), "image/svg+xml")
        if p == "/api/guide":
            if not self.authed():
                return self.err(401, "Sign in first.")
            return self.send_json(200, {"on": guide_on(), "files": [{"name": f.name, "text": f.read_text(encoding="utf-8")} for f in guide_files()]})
        if p == "/api/me":
            return self.send_json(200, me_payload(self.authed()))
        if not self.authed():
            return self.err(401, "Sign in first.")
        if p == "/api/chats":
            rows = q_all("SELECT id,title,model,updated FROM chats WHERE title != '.usage' ORDER BY updated DESC LIMIT 500")
            return self.send_json(200, {"chats": rows})
        if p == "/api/usage":
            return self.send_json(200, usage_report())
        if p == "/api/settings":
            return self.send_json(200, settings_payload())
        if p == "/api/prompts":
            return self.send_json(200, {"prompts": q_all("SELECT id,title,body FROM prompts ORDER BY id DESC")})
        if p == "/api/export-all":
            chats = q_all("SELECT id,title,model,created FROM chats WHERE title != '.usage' ORDER BY id")
            for c in chats:
                c["messages"] = q_all(
                    "SELECT role,content,model FROM messages WHERE chat_id=? AND role IN ('user','assistant') ORDER BY id", (c["id"],)
                )
                del c["id"]
            data = json.dumps({"app": app_name(), "exported": int(time.time()), "chats": chats}, indent=1, ensure_ascii=False)
            return self.send_bytes(200, data.encode(), "application/json; charset=utf-8",
                                   {"Content-Disposition": 'attachment; filename="chats-export.json"'})
        m = re.fullmatch(r"/api/chats/(\d+)", p)
        if m:
            chat = q_one("SELECT id,title,model FROM chats WHERE id=?", (int(m.group(1)),))
            if not chat:
                return self.err(404, "Chat not found.")
            msgs = q_all(
                "SELECT id,role,content,model,cut FROM messages WHERE chat_id=? AND role IN ('user','assistant') ORDER BY id",
                (chat["id"],),
            )
            return self.send_json(200, {"chat": chat, "messages": msgs})
        m = re.fullmatch(r"/api/chats/(\d+)/export", p)
        if m:
            chat = q_one("SELECT id,title FROM chats WHERE id=?", (int(m.group(1)),))
            if not chat:
                return self.err(404, "Chat not found.")
            msgs = q_all("SELECT role,content FROM messages WHERE chat_id=? AND role IN ('user','assistant') ORDER BY id", (chat["id"],))
            md = f"# {chat['title']}\n\n" + "\n\n".join(
                f"**{'You' if r['role'] == 'user' else app_name()}**\n\n{r['content']}" for r in msgs
            )
            safe = re.sub(r"[^A-Za-z0-9_-]+", "-", chat["title"]).strip("-")[:40] or "chat"
            return self.send_bytes(200, md.encode(), "text/markdown; charset=utf-8",
                                   {"Content-Disposition": f'attachment; filename="{safe}.md"'})
        self.err(404, "Not found.")

    # ---- POST ----
    def do_POST(self):
        p = urllib.parse.urlparse(self.path).path
        if not self.csrf_ok():
            return self.err(403, "Bad request origin.")
        body = self.body_json()
        if body is None:
            return self.err(400, "Invalid or too large request body.")

        if p == "/api/setup":
            if password_configured():
                return self.err(409, "Already set up. Sign in instead.")
            if not rate_ok("setup:" + self.ip(), 8, 60):
                return self.err(429, "Too many attempts. Wait a minute.")
            pw = str(body.get("password", ""))
            key = str(body.get("api_key", "")).strip()
            if len(pw) < 8:
                return self.err(400, "Password must be at least 8 characters.")
            found = 0
            if key:
                models, e = detect_models(key)
                if e:
                    return self.err(400, e)
                set_setting("api_key", key)
                save_models(models)
                found = len(models)
            set_setting("pass_hash", hash_password(pw))
            return self.send_json(200, {"ok": True, "models_found": found}, self.session_cookie())

        if p == "/api/login":
            if not password_configured():
                return self.err(409, "Finish setup first.")
            if not rate_ok("login:" + self.ip(), 6, 60):
                return self.err(429, "Too many attempts. Wait a minute.")
            if verify_password(str(body.get("password", ""))):
                return self.send_json(200, {"ok": True}, self.session_cookie())
            return self.err(401, "Wrong password.")

        if p == "/api/logout":
            return self.send_json(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0"})

        if not self.authed():
            return self.err(401, "Sign in first.")

        if p == "/api/chats":
            ids = model_ids()
            model = body.get("model") if body.get("model") in ids else default_model()
            now = time.time()
            cid = q_run("INSERT INTO chats(title,model,created,updated) VALUES('New chat',?,?,?)", (model, now, now))
            return self.send_json(200, {"id": cid, "title": "New chat", "model": model})

        if p == "/api/chats/delete-all":
            if body.get("confirm") is not True:
                return self.err(400, "Confirmation missing.")
            fold_usage("chat_id IN (SELECT id FROM chats WHERE title != '.usage')")
            q_run("DELETE FROM chats WHERE title != '.usage'")
            return self.send_json(200, {"ok": True})

        if p == "/api/settings/key":
            if not rate_ok("key:" + self.ip(), 10, 60):
                return self.err(429, "Too many attempts. Wait a minute.")
            key = str(body.get("key", "")).strip()
            if not key.startswith("sk-"):
                return self.err(400, "That does not look like an API key (it should start with sk-).")
            models, e = detect_models(key)
            if e:
                return self.err(400, e)
            set_setting("api_key", key)
            save_models(models)
            return self.send_json(200, settings_payload())

        if p == "/api/settings/key/test" or p == "/api/models/refresh":
            k = api_key()
            if not k:
                return self.err(400, "No API key saved yet.")
            models, e = detect_models(k)
            if e:
                return self.err(400, e)
            save_models(models)
            return self.send_json(200, settings_payload())

        if p == "/api/settings/password":
            cur, new = str(body.get("current", "")), str(body.get("new", ""))
            if not rate_ok("pw:" + self.ip(), 6, 60):
                return self.err(429, "Too many attempts. Wait a minute.")
            if not verify_password(cur):
                return self.err(400, "Current password is wrong.")
            if len(new) < 8:
                return self.err(400, "New password must be at least 8 characters.")
            set_setting("pass_hash", hash_password(new))
            return self.send_json(200, {"ok": True})

        if p == "/api/signout-all":
            rotate_secret()
            return self.send_json(200, {"ok": True}, {"Set-Cookie": f"{COOKIE}=; Path=/; Max-Age=0"})

        if p == "/api/prompts":
            title = re.sub(r"\s+", " ", str(body.get("title", ""))).strip()[:60]
            text = str(body.get("body", "")).strip()[:8000]
            if not title or not text:
                return self.err(400, "A prompt needs a title and some text.")
            if q_one("SELECT COUNT(*) n FROM prompts")["n"] >= 100:
                return self.err(400, "Prompt limit reached (100).")
            pid = q_run("INSERT INTO prompts(title,body,created) VALUES(?,?,?)", (title, text, time.time()))
            return self.send_json(200, {"id": pid, "title": title, "body": text})

        m = re.fullmatch(r"/api/chats/(\d+)/(messages|regenerate)", p)
        if m:
            chat = q_one("SELECT * FROM chats WHERE id=?", (int(m.group(1)),))
            if not chat:
                return self.err(404, "Chat not found.")
            if not rate_ok("msg:" + self.ip(), 20, 60):
                return self.err(429, "Slow down a little, too many messages in a minute.")
            if not api_key():
                return self.err(400, "No API key yet. Add one in Settings, API and models.")
            model = body.get("model") if body.get("model") in model_ids() else chat["model"]
            if m.group(2) == "messages":
                text = str(body.get("content", "")).strip()
                if not text:
                    return self.err(400, "Message is empty.")
                if len(text) > 120_000:
                    return self.err(400, "Message is too long (max 120,000 characters).")
                return self.stream_reply(chat, model, text)
            return self.stream_reply(chat, model, None)
        self.err(404, "Not found.")

    # ---- PATCH ----
    def do_PATCH(self):
        p = urllib.parse.urlparse(self.path).path
        if not self.csrf_ok():
            return self.err(403, "Bad request origin.")
        if not self.authed():
            return self.err(401, "Sign in first.")
        body = self.body_json()
        if body is None:
            return self.err(400, "Invalid request body.")

        if p == "/api/settings":
            table, _ = model_table()
            ids = {m["id"] for m in table}
            if "app_name" in body:
                n = clean_name(body["app_name"])
                if not n:
                    return self.err(400, "App name cannot be empty (letters, numbers, spaces, - and .).")
                set_setting("app_name", n)
            if "system" in body:
                s = str(body["system"]).strip()
                if len(s) > 8000:
                    return self.err(400, "Instructions are too long (max 8000 characters).")
                if s:
                    set_setting("system", s)
                else:
                    del_setting("system")
            if "guide_on" in body:
                set_setting("guide_on", "1" if body["guide_on"] else "0")
            if "default_model" in body:
                if body["default_model"] not in ids:
                    return self.err(400, "Unknown model.")
                set_setting("default_model", body["default_model"])
            if "max_tokens" in body:
                try:
                    v = int(body["max_tokens"])
                except (TypeError, ValueError):
                    return self.err(400, "Reply length must be a number.")
                if not 256 <= v <= 64000:
                    return self.err(400, "Reply length must be between 256 and 64000 tokens.")
                set_setting("max_tokens", v)
            if "budget" in body:
                try:
                    v = int(body["budget"])
                except (TypeError, ValueError):
                    return self.err(400, "Budget must be a number.")
                if v < 0:
                    return self.err(400, "Budget cannot be negative.")
                set_setting("budget", v)
            if "enabled_models" in body:
                lst = body["enabled_models"]
                if not isinstance(lst, list) or not all(x in ids for x in lst):
                    return self.err(400, "Unknown model in the list.")
                if not lst:
                    return self.err(400, "Keep at least one model in the picker.")
                set_setting("enabled_models", json.dumps(lst))
            return self.send_json(200, settings_payload())

        m = re.fullmatch(r"/api/prompts/(\d+)", p)
        if m:
            pid = int(m.group(1))
            if not q_one("SELECT id FROM prompts WHERE id=?", (pid,)):
                return self.err(404, "Prompt not found.")
            title = re.sub(r"\s+", " ", str(body.get("title", ""))).strip()[:60]
            text = str(body.get("body", "")).strip()[:8000]
            if not title or not text:
                return self.err(400, "A prompt needs a title and some text.")
            q_run("UPDATE prompts SET title=?, body=? WHERE id=?", (title, text, pid))
            return self.send_json(200, {"ok": True})

        m = re.fullmatch(r"/api/chats/(\d+)", p)
        if not m:
            return self.err(404, "Not found.")
        cid = int(m.group(1))
        if not q_one("SELECT id FROM chats WHERE id=?", (cid,)):
            return self.err(404, "Chat not found.")
        if "title" in body:
            t = re.sub(r"\s+", " ", str(body["title"])).strip()[:80]
            if not t:
                return self.err(400, "Title cannot be empty.")
            q_run("UPDATE chats SET title=? WHERE id=?", (t, cid))
        if body.get("model") in model_ids():
            q_run("UPDATE chats SET model=? WHERE id=?", (body["model"], cid))
        self.send_json(200, {"ok": True})

    # ---- DELETE ----
    def do_DELETE(self):
        p = urllib.parse.urlparse(self.path).path
        if not self.csrf_ok():
            return self.err(403, "Bad request origin.")
        if not self.authed():
            return self.err(401, "Sign in first.")
        if p == "/api/settings/key":
            del_setting("api_key")
            del_setting("models_cache")
            del_setting("models_at")
            return self.send_json(200, settings_payload())
        m = re.fullmatch(r"/api/prompts/(\d+)", p)
        if m:
            q_run("DELETE FROM prompts WHERE id=?", (int(m.group(1)),))
            return self.send_json(200, {"ok": True})
        m = re.fullmatch(r"/api/chats/(\d+)", p)
        if not m:
            return self.err(404, "Not found.")
        cid = int(m.group(1))
        fold_usage("chat_id=?", (cid,))
        q_run("DELETE FROM chats WHERE id=? AND title != '.usage'", (cid,))
        self.send_json(200, {"ok": True})

    # ---- streaming ----
    def sse(self, obj) -> bool:
        try:
            self.wfile.write(b"data: " + json.dumps(obj).encode() + b"\n\n")
            self.wfile.flush()
            return True
        except (BrokenPipeError, ConnectionResetError, OSError):
            return False

    def stream_reply(self, chat, model, user_text):
        cid = chat["id"]
        user_id = None
        if user_text is not None:
            user_id = q_run(
                "INSERT INTO messages(chat_id,role,content,created) VALUES(?,?,?,?)", (cid, "user", user_text, time.time())
            )
        else:
            last = q_one(
                "SELECT id,role,in_tok,out_tok,model FROM messages WHERE chat_id=? AND role IN ('user','assistant') ORDER BY id DESC LIMIT 1",
                (cid,),
            )
            if last and last["role"] == "assistant":
                # tokens were really spent: keep them in the counter after the reply is replaced
                q_run(
                    "INSERT INTO messages(chat_id,role,content,model,in_tok,out_tok,created) VALUES(?,?,?,?,?,?,?)",
                    (cid, "meta", "", last["model"], last["in_tok"], last["out_tok"], time.time()),
                )
                q_run("DELETE FROM messages WHERE id=?", (last["id"],))
        history = build_history(cid)
        if not history or history[-1]["role"] != "user":
            return self.err(400, "Nothing to reply to.")

        body = {"model": model, "max_tokens": max_tokens(), "system": system_prompt(model), "messages": history, "stream": True}
        try:
            conn, resp = open_upstream(body)
        except Exception as e:
            if user_id:
                q_run("DELETE FROM messages WHERE id=?", (user_id,))
            return self.err(502, f"Could not reach the API: {e}")
        if resp.status != 200:
            msg = upstream_error(resp)
            conn.close()
            if user_id:
                q_run("DELETE FROM messages WHERE id=?", (user_id,))
            return self.err(502, msg)

        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Accel-Buffering", "no")
        self.send_header("Connection", "close")
        self.sec_headers()
        self.end_headers()
        self.close_connection = True

        parts, in_tok, out_tok, stop = [], 0, 0, ""
        alive, failed = True, None
        try:
            while True:
                line = resp.readline()
                if not line:
                    break
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                try:
                    ev = json.loads(line[5:].strip())
                except Exception:
                    continue
                t = ev.get("type")
                if t == "content_block_delta":
                    d = ev.get("delta", {})
                    if d.get("type") == "text_delta":
                        parts.append(d.get("text", ""))
                        if not self.sse({"t": d.get("text", "")}):
                            alive = False
                            break
                elif t == "message_start":
                    u = ev.get("message", {}).get("usage", {})
                    in_tok = (int(u.get("input_tokens", 0)) + int(u.get("cache_creation_input_tokens", 0) or 0)
                              + int(u.get("cache_read_input_tokens", 0) or 0))
                    out_tok = int(u.get("output_tokens", 0))
                elif t == "message_delta":
                    out_tok = int(ev.get("usage", {}).get("output_tokens", out_tok))
                    stop = ev.get("delta", {}).get("stop_reason") or stop
                elif t == "error":
                    failed = ev.get("error", {}).get("message", "The API stopped the reply.")
                    break
                elif t == "message_stop":
                    break
        except Exception as e:
            failed = f"Connection to the API dropped: {e}"
        finally:
            try:
                conn.close()
            except Exception:
                pass

        text = "".join(parts)
        if not alive and out_tok == 0:
            out_tok = max(1, len(text) // 4)
        msg_id = None
        if text.strip():
            msg_id = q_run(
                "INSERT INTO messages(chat_id,role,content,model,in_tok,out_tok,cut,created) VALUES(?,?,?,?,?,?,?,?)",
                (cid, "assistant", text, model, in_tok, out_tok, 1 if (stop == "max_tokens" or not alive or failed) else 0, time.time()),
            )
        elif user_id:
            q_run("DELETE FROM messages WHERE id=?", (user_id,))
        q_run("UPDATE chats SET updated=?, model=? WHERE id=?", (time.time(), model, cid))

        title = chat["title"]
        if title == "New chat" and user_text and text.strip():
            title = fallback_title(user_text)
            q_run("UPDATE chats SET title=? WHERE id=?", (title, cid))
            threading.Thread(target=ai_title, args=(cid, user_text, text, title), daemon=True).start()

        if alive:
            if failed:
                self.sse({"error": failed, "id": msg_id, "title": title})
            else:
                self.sse({"done": True, "id": msg_id, "title": title, "in": in_tok, "out": out_tok, "cut": stop == "max_tokens"})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def background_refresh():
    """On start, refresh the detected model list if it is missing or older than a day."""
    try:
        k = api_key()
        if not k:
            return
        age = time.time() - int(get_setting("models_at", 0) or 0)
        if get_json("models_cache") and age < 86400:
            return
        models, e = detect_models(k)
        if models:
            save_models(models)
    except Exception:
        pass


def main():
    init_storage()
    threading.Thread(target=background_refresh, daemon=True).start()
    srv = Server((HOST, PORT), Handler)
    print(f"{app_name()} is running on http://{HOST}:{PORT}  (data: {DATA})")
    if not password_configured():
        print("First run: open the page and finish setup (password + API key).")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")


if __name__ == "__main__":
    main()

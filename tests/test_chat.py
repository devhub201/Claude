#!/usr/bin/env python3
"""End-to-end test: starts the mock API and the app, then drives the HTTP API."""
import http.client
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
MOCK_PORT, APP_PORT = 8099, 8098


def wait_port(port):
    for _ in range(50):
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
            c.request("GET", "/api/me" if port == APP_PORT else "/v1/models")
            c.getresponse()
            return
        except Exception:
            time.sleep(0.1)
    raise SystemExit(f"port {port} never came up")


class Client:
    def __init__(self):
        self.cookie = ""

    def req(self, method, path, body=None, raw=False, csrf=True):
        h = {"Content-Type": "application/json"}
        if csrf:
            h["X-Chat"] = "1"
        if self.cookie:
            h["Cookie"] = self.cookie
        data = json.dumps(body).encode() if body is not None else None
        r = urllib.request.Request(f"http://127.0.0.1:{APP_PORT}{path}", data=data, method=method, headers=h)
        try:
            resp = urllib.request.urlopen(r, timeout=20)
        except urllib.error.HTTPError as e:
            resp = e
        raw_body = resp.read()
        sc = resp.headers.get("Set-Cookie")
        if sc and "Max-Age=0" not in sc:
            self.cookie = sc.split(";")[0]
        if raw:
            return resp.status, raw_body.decode("utf-8", "replace")
        return resp.status, json.loads(raw_body.decode() or "{}")

    def stream(self, path, body):
        status, text = self.req("POST", path, body, raw=True)
        if status != 200:
            return status, json.loads(text)
        return status, [json.loads(l[6:]) for l in text.splitlines() if l.startswith("data: ")]


def text_of(ev):
    return "".join(e.get("t", "") for e in ev)


def main():
    tmp = tempfile.mkdtemp()
    mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_api.py"), str(MOCK_PORT)])
    env = {k: v for k, v in os.environ.items() if not k.startswith("CHAT_") and k != "ANTHROPIC_API_KEY"}
    env.update(CHAT_PORT=str(APP_PORT), CHAT_API_BASE=f"http://127.0.0.1:{MOCK_PORT}", CHAT_DATA=tmp, CHAT_MSG_LIMIT="500", CLAUSE_WORKSPACE=os.path.join(tmp, "ws"))
    app = subprocess.Popen([sys.executable, os.path.join(ROOT, "chat.py")], env=env)
    try:
        wait_port(MOCK_PORT)
        wait_port(APP_PORT)
        c = Client()

        # ---- first-run setup ----
        s, j = c.req("GET", "/api/me")
        assert s == 200 and j["auth"] is False and j["configured"] is False and "models" not in j, j
        s, j = c.req("POST", "/api/login", {"password": "anything-long"})
        assert s == 409, "login before setup must be refused"
        s, j = c.req("POST", "/api/setup", {"password": "short", "api_key": "sk-test"})
        assert s == 400 and "8 characters" in j["error"], j
        s, j = c.req("POST", "/api/setup", {"password": "correct-horse", "api_key": "sk-bad"})
        assert s == 400 and "rejected" in j["error"], j
        s, j = c.req("GET", "/api/me")
        assert j["configured"] is False, "a failed setup must not half-configure the app"
        s, j = c.req("POST", "/api/setup", {"password": "correct-horse", "api_key": "sk-test"}, csrf=False)
        assert s == 403, "csrf header required"
        s, j = c.req("POST", "/api/setup", {"password": "correct-horse", "api_key": "sk-test"})
        assert s == 200 and j["models_found"] == 5 and c.cookie.startswith("chat_s="), (s, j)
        s, j = c.req("POST", "/api/setup", {"password": "other-password", "api_key": "sk-test"})
        assert s == 409, "setup must work only once"

        # ---- model detection ----
        s, j = c.req("GET", "/api/me")
        ids = {m["id"] for m in j["models"]}
        assert j["auth"] and j["has_key"] and j["detected"], j
        assert ids == {"claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5", "claude-fable-5-2"}, ids
        assert j["default"] == "claude-sonnet-5-5", j["default"]
        s, st = c.req("GET", "/api/settings")
        assert st["key_source"] == "app" and st["detected"] and len(st["models"]) == 5, st
        assert "api_key" not in json.dumps(st) and "sk-test" not in json.dumps(st), "key must never be sent back"
        old = [m for m in st["models"] if m["id"] == "claude-3-5-haiku-20241022"][0]
        assert old["enabled"] is False and old["newest"] is False, old

        # ---- settings ----
        s, j = c.req("PATCH", "/api/settings", {"default_model": "nope"})
        assert s == 400
        s, j = c.req("PATCH", "/api/settings", {"max_tokens": 10})
        assert s == 400
        s, j = c.req("PATCH", "/api/settings", {"enabled_models": []})
        assert s == 400
        s, j = c.req("PATCH", "/api/settings", {"app_name": "<b>Legacy</b> Chat", "system": "Be brief.", "default_model": "claude-haiku-5-5",
                                                  "max_tokens": 1234, "budget": 5000, "enabled_models": ["claude-haiku-5-5", "claude-3-5-haiku-20241022"]})
        assert s == 200 and j["name"] == "bLegacyb Chat", j["name"]
        assert j["default_model"] == "claude-haiku-5-5" and j["max_tokens"] == 1234 and j["budget"] == 5000
        s, me = c.req("GET", "/api/me")
        assert {m["id"] for m in me["models"]} == {"claude-haiku-5-5", "claude-3-5-haiku-20241022"}, me["models"]
        s, html = c.req("GET", "/", raw=True)
        assert "bLegacyb Chat" in html and "{{NAME}}" not in html
        s, j = c.req("PATCH", "/api/settings", {"app_name": "Claude", "enabled_models": ["claude-sonnet-5-5", "claude-haiku-5-5"], "default_model": "claude-sonnet-5-5"})
        assert s == 200

        # ---- chat flow ----
        s, chat = c.req("POST", "/api/chats", {"model": "claude-haiku-5-5"})
        cid = chat["id"]
        assert chat["model"] == "claude-haiku-5-5"
        s, ev = c.stream(f"/api/chats/{cid}/messages", {"content": "ECHO please", "model": "claude-haiku-5-5"})
        assert s == 200, ev
        t = text_of(ev)
        assert t.startswith("SYS=# Identity and purpose") and "Be brief." in t and "Model: claude-haiku-5-5" in t and "<artifact" in t, t[:200]
        assert "MAX=1234 MODEL=claude-haiku-5-5 THINK=null TOOLS=null" in t, t[-120:]
        s, j = c.req("PATCH", "/api/settings", {"guide_on": False}); assert s == 200 and j["guide_on"] is False, j
        s, g = c.req("POST", "/api/chats", {"model": "claude-haiku-5-5"})
        s, ev = c.stream(f"/api/chats/{g['id']}/messages", {"content": "ECHO", "model": "claude-haiku-5-5"})
        c.req("DELETE", f"/api/chats/{g['id']}")
        assert text_of(ev).startswith("SYS=Be brief. MAX=1234 MODEL=claude-haiku-5-5 THINK=null"), text_of(ev)
        s, j = c.req("PATCH", "/api/settings", {"guide_on": True}); assert s == 200 and j["guide_on"] is True
        s, j = c.req("GET", "/api/guide"); assert s == 200 and len(j["files"]) == 9, j
        time.sleep(1.2)
        s, j = c.req("GET", "/api/chats")
        assert j["chats"][0]["title"] == "Wings Debug Help", j

        s, ev = c.stream(f"/api/chats/{cid}/messages", {"content": "Wings offline hai kya karu?"})
        assert s == 200 and "```python" in text_of(ev)
        done = [e for e in ev if e.get("done")]
        assert done and done[0]["in"] == 42, done

        s, ev = c.stream(f"/api/chats/{cid}/regenerate", {})
        assert s == 200 and any(e.get("done") for e in ev), ev
        s, j = c.req("GET", f"/api/chats/{cid}")
        assert [m["role"] for m in j["messages"]] == ["user", "assistant", "user", "assistant"], j

        s, j = c.stream(f"/api/chats/{cid}/messages", {"content": "FAIL please"})
        assert s == 502 and "529" in j["error"], (s, j)
        s, j = c.req("GET", f"/api/chats/{cid}")
        assert len(j["messages"]) == 4, "failed send must not leave a dangling user message"

        s, j = c.req("PATCH", f"/api/chats/{cid}", {"title": "  My   chat  "})
        s, md = c.req("GET", f"/api/chats/{cid}/export", raw=True)
        assert md.startswith("# My chat") and "**Claude**" in md, md[:80]

        # ---- prompts ----
        s, j = c.req("POST", "/api/prompts", {"title": "", "body": "x"})
        assert s == 400
        s, p1 = c.req("POST", "/api/prompts", {"title": "Debug", "body": "Help me debug this."})
        assert s == 200
        s, j = c.req("PATCH", f"/api/prompts/{p1['id']}", {"title": "Debug logs", "body": "Help me debug these logs."})
        s, j = c.req("GET", "/api/prompts")
        assert j["prompts"][0]["title"] == "Debug logs", j
        s, j = c.req("DELETE", f"/api/prompts/{p1['id']}")
        s, j = c.req("GET", "/api/prompts")
        assert j["prompts"] == []

        # ---- usage ----
        s, u = c.req("GET", "/api/usage")
        total = u["in"] + u["out"]
        assert total > 100 and u["budget"] == 5000 and len(u["daily"]) == 14 and u["daily"][-1]["tokens"] > 0, u
        models_seen = {m["model"] for m in u["by_model"]}
        assert "claude-haiku-5-5" in models_seen, u["by_model"]
        s, allx = c.req("GET", "/api/export-all", raw=True)
        ex = json.loads(allx)
        assert ex["chats"][0]["title"] == "My chat" and len(ex["chats"][0]["messages"]) == 4

        # delete one chat + delete all keep totals
        s, j = c.req("DELETE", f"/api/chats/{cid}")
        s, u2 = c.req("GET", "/api/usage")
        assert u2["in"] + u2["out"] == total, ("usage lost on delete", total, u2)
        s, j = c.req("POST", "/api/chats/delete-all", {})
        assert s == 400
        s, chat2 = c.req("POST", "/api/chats", {})
        c.stream(f"/api/chats/{chat2['id']}/messages", {"content": "hello"})
        time.sleep(2)      # let background title requests finish so they cannot change the totals mid-check
        s, u3 = c.req("GET", "/api/usage")
        s, j = c.req("POST", "/api/chats/delete-all", {"confirm": True})
        assert s == 200
        s, j = c.req("GET", "/api/chats")
        assert j["chats"] == []
        s, u4 = c.req("GET", "/api/usage")
        assert u4["in"] + u4["out"] == u3["in"] + u3["out"], ("usage lost on delete-all", u3, u4)

        # stopped stream keeps the partial reply
        s, chat3 = c.req("POST", "/api/chats", {})
        conn = http.client.HTTPConnection("127.0.0.1", APP_PORT, timeout=10)
        conn.request("POST", f"/api/chats/{chat3['id']}/messages", json.dumps({"content": "SLOW one"}),
                     {"Content-Type": "application/json", "X-Chat": "1", "Cookie": c.cookie})
        r = conn.getresponse()
        assert b'"t"' in r.read(300)
        r.close()
        if conn.sock:
            conn.sock.shutdown(2)
        conn.close()
        time.sleep(2.0)
        s, j = c.req("GET", f"/api/chats/{chat3['id']}")
        assert [m["role"] for m in j["messages"]] == ["user", "assistant"] and j["messages"][1]["cut"] == 1, j

        # ---- key management ----
        s, j = c.req("POST", "/api/settings/key", {"key": "not-a-key"})
        assert s == 400
        s, j = c.req("POST", "/api/settings/key", {"key": "cc_abcdefgh12345", "base": "https://api.anthropic.com"})
        assert s == 400 and "sk-" in j["error"], j          # other providers' keys need a custom base URL
        s, j = c.req("POST", "/api/settings/key", {"key": "cc_abcdefgh12345"})
        assert s == 400 and "sk-" not in j["error"], j       # custom base (the mock): format accepted, the provider rejects it
        s, j = c.req("POST", "/api/settings/key", {"key": "sk-wrong"})
        assert s == 400 and "rejected" in j["error"]
        s, j = c.req("POST", "/api/models/refresh", {})
        assert s == 200 and j["detected"] and j["models_at"] > 0
        s, j = c.req("DELETE", "/api/settings/key")
        assert s == 200 and j["has_key"] is False and j["detected"] is False
        s, chat4 = c.req("POST", "/api/chats", {})
        s, j = c.stream(f"/api/chats/{chat4['id']}/messages", {"content": "hi"})
        assert s == 400 and "No API key" in j["error"], (s, j)
        s, j = c.req("POST", "/api/settings/key", {"key": "sk-test"})
        assert s == 200 and j["has_key"] and j["detected"]

        # ---- installable app (PWA) ----
        import json as _json
        s_, man = c.req("GET", "/manifest.webmanifest")
        mj = man if isinstance(man, dict) else _json.loads(man)
        assert s_ == 200 and mj["display"] == "standalone" and {i["sizes"] for i in mj["icons"]} == {"192x192", "512x512"}, man
        for ic in ("/icon-192.png", "/icon-512.png", "/icon-maskable.png"):
            s_, raw_ = c.req("GET", ic, raw=True); assert s_ == 200 and raw_[1:4] == "PNG", ic
        s_, sw_ = c.req("GET", "/sw.js", raw=True); assert s_ == 200 and "fetch" in sw_
        s_, page = c.req("GET", "/", raw=True); assert 'rel="manifest"' in page and "serviceWorker" in page

        # ---- v3: attachments ----
        import base64
        png = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"0" * 40).decode()
        s, j = c.req("POST", "/api/upload", {"name": "shot.png", "data": png})
        assert s == 200 and j["kind"] == "image", j
        img_id = j["id"]
        s, j = c.req("POST", "/api/upload", {"name": "fake.png", "data": base64.b64encode(b"just text").decode()})
        assert s == 400 and "Unsupported" in j["error"], j
        s, j = c.req("POST", "/api/upload", {"name": "x.exe", "data": base64.b64encode(b"MZ\x00\x00").decode()})
        assert s == 400
        s, j = c.req("POST", "/api/upload", {"name": "a.py", "data": base64.b64encode("print('hi')\n".encode()).decode()})
        assert s == 200 and j["kind"] == "text", j
        txt_id = j["id"]
        s, j = c.req("POST", "/api/upload", {"name": "a.py", "data": "!!!not base64"})
        assert s == 400
        s, att_chat = c.req("POST", "/api/chats", {})
        s, ev = c.stream(f"/api/chats/{att_chat['id']}/messages", {"content": "ECHO look", "attachments": [img_id, txt_id]})
        t = text_of(ev)
        assert s == 200 and "BLOCKS=image,text,text" in t, t[-200:]
        s, full = c.req("GET", f"/api/chats/{att_chat['id']}")
        u = full["messages"][0]
        assert [a["kind"] for a in u["attachments"]] == ["image", "text"], u
        s, raw = c.req("GET", f"/api/attachments/{img_id}", raw=True)
        assert s == 200
        s, j = c.stream(f"/api/chats/{att_chat['id']}/messages", {"content": "again", "attachments": [img_id]})
        assert s == 400 and "no longer available" in j["error"], "an attachment belongs to one message"
        s, ev = c.stream(f"/api/chats/{att_chat['id']}/messages", {"content": "", "attachments": []})
        assert s == 400
        # a failed reply keeps the file so it can be resent
        s, up = c.req("POST", "/api/upload", {"name": "n.txt", "data": base64.b64encode(b"hello").decode()})
        s, j = c.stream(f"/api/chats/{att_chat['id']}/messages", {"content": "FAIL", "attachments": [up["id"]]})
        assert s == 502
        s, ev = c.stream(f"/api/chats/{att_chat['id']}/messages", {"content": "ECHO retry", "attachments": [up["id"]]})
        assert s == 200 and "BLOCKS=text,text" in text_of(ev)

        # ---- v3: thinking and web search ----
        s, tc = c.req("POST", "/api/chats", {})
        s, ev = c.stream(f"/api/chats/{tc['id']}/messages", {"content": "ECHO deep", "thinking": True, "search": True})
        t = text_of(ev)
        assert s == 200 and '"type": "enabled"' in t and "web_search_20250305" in t, t[-300:]
        assert any(e.get("th") for e in ev) and any(e.get("sources") for e in ev) and any(e.get("searching") == "latest wings release" for e in ev), ev[:8]
        assert all(not x["url"].startswith("javascript") for e in ev for x in e.get("sources", [])), "only http links"
        s, full = c.req("GET", f"/api/chats/{tc['id']}")
        ex = full["messages"][-1]["extra"]
        assert ex["thinking"].startswith("Let me think") and ex["sources"][0]["title"] == "Wings releases" and ex["queries"] == ["latest wings release"], ex
        assert "web search" in t and "extended thinking" in t, "runtime section lists the active tools"
        s, ev = c.stream(f"/api/chats/{tc['id']}/messages", {"content": "ECHO plain"})
        assert "THINK=null TOOLS=null" in text_of(ev)
        s, j = c.req("PATCH", "/api/settings", {"thinking_budget": 10})
        assert s == 400
        s, j = c.req("PATCH", "/api/settings", {"thinking_budget": 2048})
        assert s == 200 and j["thinking_budget"] == 2048
        s, ev = c.stream(f"/api/chats/{tc['id']}/messages", {"content": "ECHO deep2", "thinking": True})
        t = text_of(ev)
        assert '"budget_tokens": 2048' in t and "MAX=4096" in t, t[-300:]

        # ---- v3: memory ----
        s, j = c.req("POST", "/api/memory", {"text": "My brand is Legacy Cloud"})
        assert s == 200
        mem_id = j["id"]
        assert c.req("POST", "/api/memory", {"text": "my brand is legacy cloud"})[1].get("duplicate")
        s, j = c.req("POST", "/api/memory", {"text": "my key is sk-ant-abcdefghijklmnopqrstuvwx"})
        assert s == 400 and "secret" in j["error"]
        assert c.req("POST", "/api/memory", {"text": "card 4111111111111111"})[0] == 400
        s, ev = c.stream(f"/api/chats/{tc['id']}/messages", {"content": "ECHO mem"})
        assert "# Memory" in text_of(ev) and "My brand is Legacy Cloud" in text_of(ev)
        c.req("PATCH", "/api/settings", {"memory_on": False})
        s, ev = c.stream(f"/api/chats/{tc['id']}/messages", {"content": "ECHO mem2"})
        assert "My brand is Legacy Cloud" not in text_of(ev), "memory off must not reach the model"
        c.req("PATCH", "/api/settings", {"memory_on": True})
        assert c.req("DELETE", f"/api/memory/{mem_id}")[0] == 200
        assert c.req("GET", "/api/memory")[1]["items"] == []

        # ---- v3: projects and styles ----
        assert c.req("POST", "/api/projects", {"name": " "})[0] == 400
        s, pj = c.req("POST", "/api/projects", {"name": "Wings Debug", "instructions": "Always answer in Hinglish."})
        assert s == 200
        s, up = c.req("POST", f"/api/projects/{pj['id']}/files", {"name": "notes.md", "data": base64.b64encode(b"The node is called heal-1").decode()})
        assert s == 200, up
        s, j = c.req("POST", f"/api/projects/{pj['id']}/files", {"name": "a.png", "data": png})
        assert s == 400 and "text and code" in j["error"]
        assert c.req("POST", "/api/chats", {"project_id": 9999})[0] == 400
        s, pc = c.req("POST", "/api/chats", {"project_id": pj["id"], "style": "concise"})
        s, ev = c.stream(f"/api/chats/{pc['id']}/messages", {"content": "ECHO proj"})
        t = text_of(ev)
        assert "# Project: Wings Debug" in t and "Always answer in Hinglish." in t and "heal-1" in t and "# Style" in t and "short and to the point" in t, t[-400:]
        s, ev = c.stream(f"/api/chats/{tc['id']}/messages", {"content": "ECHO other"})
        assert "Project: Wings Debug" not in text_of(ev), "chats outside the project must not see it"
        assert c.req("PATCH", f"/api/chats/{tc['id']}", {"project_id": pj["id"], "style": "formal"})[0] == 200
        assert c.req("GET", f"/api/chats/{tc['id']}")[1]["chat"]["project_id"] == pj["id"]
        assert c.req("GET", "/api/projects")[1]["projects"][0]["chats"] == 2
        assert c.req("DELETE", f"/api/projects/{pj['id']}")[0] == 200
        assert c.req("GET", f"/api/chats/{pc['id']}")[1]["chat"]["project_id"] is None, "chats survive project deletion"
        assert c.req("DELETE", f"/api/chats/{att_chat['id']}")[0] == 200

        # ---- password + sessions ----
        s, j = c.req("POST", "/api/settings/password", {"current": "wrong-one", "new": "brand-new-pass"})
        assert s == 400
        s, j = c.req("POST", "/api/settings/password", {"current": "correct-horse", "new": "short"})
        assert s == 400
        s, j = c.req("POST", "/api/settings/password", {"current": "correct-horse", "new": "brand-new-pass"})
        assert s == 200
        c2 = Client()
        s, j = c2.req("POST", "/api/login", {"password": "correct-horse"})
        assert s == 401, "old password must stop working"
        s, j = c2.req("POST", "/api/login", {"password": "brand-new-pass"})
        assert s == 200
        s, j = c2.req("GET", "/api/chats")
        assert s == 200
        s, j = c.req("POST", "/api/signout-all", {})
        assert s == 200
        s, j = c2.req("GET", "/api/chats")
        assert s == 401, "sign out everywhere must end other sessions"
        s, j = c2.req("POST", "/api/login", {"password": "brand-new-pass"})
        s, j = c2.req("GET", "/api/chats")
        assert s == 200

        # ---- agent tools (terminal runs only after Allow) ----
        s, tchat = c2.req("POST", "/api/chats", {"model": "claude-haiku-5-5"})
        tid_chat = tchat["id"]
        s, ev = c2.stream(f"/api/chats/{tid_chat}/messages", {"content": "TOOLDEMO plain", "agent": False})
        assert s == 200, ev
        assert "<tool>" in text_of(ev) and not any("tool" in e for e in ev), "agent off: raw text, nothing executed"
        c2.req("POST", "/api/tools/auto", {"on": True})
        s, ev = c2.stream(f"/api/chats/{tid_chat}/messages", {"content": "TOOLDEMO auto", "agent": True})
        tx = text_of(ev)
        assert "<tool" not in tx and "Checking now." in tx and "The command said: agent-ok" in tx, tx
        res = [e["tool_result"] for e in ev if "tool_result" in e]
        assert res and res[0]["status"] == "done" and "agent-ok" in res[0]["output"], res
        c2.req("POST", "/api/tools/auto", {"on": False})

        def drive(allow):
            conn = http.client.HTTPConnection("127.0.0.1", APP_PORT, timeout=30)
            conn.request("POST", f"/api/chats/{tid_chat}/messages", json.dumps({"content": "TOOLDEMO ask", "agent": True}),
                         {"Content-Type": "application/json", "X-Chat": "1", "Cookie": c2.cookie})
            r = conn.getresponse()
            evs, asked = [], False
            for line in iter(r.readline, b""):
                line = line.decode().strip()
                if not line.startswith("data:"):
                    continue
                e = json.loads(line[5:]); evs.append(e)
                if e.get("tool", {}).get("status") == "approval" and not asked:
                    asked = True
                    assert not [x for x in evs if "tool_result" in x], "must not run before Allow"
                    s2, j2 = c2.req("POST", "/api/tools/" + e["tool"]["id"], {"allow": allow})
                    assert s2 == 200, (s2, j2)
            conn.close()
            return asked, evs
        asked, evs = drive(True)
        assert asked and "The command said: agent-ok" in text_of(evs), text_of(evs)
        asked, evs = drive(False)
        r2 = [e["tool_result"] for e in evs if "tool_result" in e]
        assert asked and r2[0]["status"] == "denied" and "did not allow" in text_of(evs), (r2, text_of(evs))
        s, j = c2.req("POST", "/api/tools/abcdefabcdef", {"allow": True})
        assert s == 404, "unknown approval id"
        s, hist = c2.req("GET", f"/api/chats/{tid_chat}")
        assert any(((m.get("extra") or {}).get("tools")) for m in hist["messages"]), "tool calls are saved with the reply"
        print("ALL OK")
    finally:
        app.terminate()
        mock.terminate()
        shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    main()

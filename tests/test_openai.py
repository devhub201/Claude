#!/usr/bin/env python3
"""OpenAI-only gateway: /v1/messages 404s, /v1/chat/completions works. The app must fall back and translate."""
import json, sys, threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
sys.path.insert(0, __file__.rsplit("/tests/", 1)[0])
import chat

class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    def log_message(self, *a): pass
    def do_POST(self):
        n = int(self.headers.get("content-length", 0)); body = json.loads(self.rfile.read(n) or b"{}")
        if self.path != "/v1/chat/completions":
            d = b'{"error":{"message":"Unknown endpoint."}}'; self.send_response(404); self.send_header("content-length", str(len(d))); self.end_headers(); self.wfile.write(d); return
        if self.headers.get("authorization") != "Bearer k1":
            d = b'{"error":{"message":"bad key"}}'; self.send_response(401); self.send_header("content-length", str(len(d))); self.end_headers(); self.wfile.write(d); return
        H.last = body
        if body.get("stream"):
            self.send_response(200); self.send_header("content-type", "text/event-stream"); self.send_header("connection", "close"); self.end_headers()
            for w in ["Hel", "lo ", "world"]:
                self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {"content": w}}]}) + "\n\n").encode())
            self.wfile.write(("data: " + json.dumps({"choices": [{"delta": {}, "finish_reason": "stop"}], "usage": {"prompt_tokens": 7, "completion_tokens": 3}}) + "\n\n").encode())
            self.wfile.write(b"data: [DONE]\n\n"); self.close_connection = True
        else:
            d = json.dumps({"choices": [{"message": {"content": "Short Title"}}], "usage": {"prompt_tokens": 5, "completion_tokens": 2}}).encode()
            self.send_response(200); self.send_header("content-type", "application/json"); self.send_header("content-length", str(len(d))); self.end_headers(); self.wfile.write(d)

srv = ThreadingHTTPServer(("127.0.0.1", 0), H); threading.Thread(target=srv.serve_forever, daemon=True).start()
store = {}
chat.get_setting = lambda k, d=None: store.get(k, d)
chat.set_setting = lambda k, v: store.__setitem__(k, v)
chat.api_key = lambda: "k1"
store["api_base"] = f"http://127.0.0.1:{srv.server_address[1]}/v1"
ok = fail = 0
def check(name, cond):
    global ok, fail
    if cond: ok += 1
    else: fail += 1; print("FAIL", name)

body = {"model": "m", "max_tokens": 50, "system": "be brief", "stream": True, "messages": [{"role": "user", "content": [{"type": "text", "text": "hi"}, {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": "AAAA"}}]}]}
conn, resp = chat.open_upstream(body)
check("auto falls back to openai", resp.status == 200 and store.get("api_style") == "openai")
evs = []
while True:
    l = resp.readline()
    if not l: break
    l = l.decode().strip()
    if l.startswith("data:"): evs.append(json.loads(l[5:]))
text = "".join(e["delta"]["text"] for e in evs if e.get("type") == "content_block_delta" and e["delta"]["type"] == "text_delta")
check("text streamed", text == "Hello world")
check("usage", [e for e in evs if e["type"] == "message_delta"][-1]["usage"]["output_tokens"] == 3)
check("ends with message_stop", evs[-1]["type"] == "message_stop")
sent = H.last
check("system role", sent["messages"][0] == {"role": "system", "content": "be brief"})
check("image part", sent["messages"][1]["content"][1]["image_url"]["url"].startswith("data:image/png;base64,AAAA"))
check("no anthropic-only fields", "system" not in sent and "thinking" not in sent)
conn, resp = chat.open_upstream({"model": "m", "max_tokens": 24, "messages": [{"role": "user", "content": "t"}]}, timeout=10)
j = json.loads(resp.read())
check("non-stream shape", resp.status == 200 and j["content"][0]["text"] == "Short Title" and j["usage"]["input_tokens"] == 5)
conn, resp = chat.open_upstream(body, key="wrong")
check("401 passes through", resp.status == 401 and "bad key" in chat.upstream_error(resp))
print(f"openai gateway tests: {ok} passed, {fail} failed"); sys.exit(1 if fail else 0)

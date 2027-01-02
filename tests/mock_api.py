#!/usr/bin/env python3
"""Tiny fake of the Anthropic /v1/messages endpoint, for testing Claude offline.

Streams a canned markdown reply word by word. Send the text "FAIL" to get a 529,
"SLOW" for a long reply (to test Stop), "TITLE" requests (non-stream) get a title.
"""
import json
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

REPLY = (
    "Sure, here is a **quick** answer.\n\n"
    "## Steps\n\n"
    "1. Check the node with `.node test main`\n"
    "2. Restart Wings\n\n"
    "- bullet one\n- bullet two\n\n"
    "```python\nprint('hello from the app')\n```\n\n"
    "| Plan | RAM |\n|---|---|\n| Free | 1 GB |\n| Pro | 4 GB |\n\n"
    "> Tip: keep backups.\n\nMore at [Legacy Cloud](https://legacycloud.fun)."
)


class H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def do_GET(self):
        if not self.path.startswith("/v1/models"):
            return self.reply_json(404, {"error": {"message": "not found"}})
        if self.headers.get("x-api-key") != "sk-test":
            return self.reply_json(401, {"error": {"type": "authentication_error", "message": "invalid x-api-key"}})
        data = [
            {"id": "claude-opus-5-5", "display_name": "Claude Opus 5.5", "created_at": "2026-05-20T00:00:00Z", "type": "model"},
            {"id": "claude-sonnet-5-5", "display_name": "Claude Sonnet 5.5", "created_at": "2026-05-22T00:00:00Z", "type": "model"},
            {"id": "claude-haiku-5-5", "display_name": "Claude Haiku 5.5", "created_at": "2026-05-24T00:00:00Z", "type": "model"},
            {"id": "claude-fable-5-2", "display_name": "Claude Fable 5.2", "created_at": "2026-06-30T00:00:00Z", "type": "model"},
            {"id": "claude-3-5-haiku-20241022", "display_name": "Claude Haiku 3.5", "created_at": "2024-10-22T00:00:00Z", "type": "model"},
        ]
        self.reply_json(200, {"data": data, "has_more": False})

    def do_POST(self):
        n = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(n))
        last = body["messages"][-1]["content"]
        kinds = []
        if isinstance(last, list):
            kinds = [b["type"] for b in last]
            last = " ".join(b.get("text", "") for b in last if b["type"] == "text")
        if self.headers.get("x-api-key") != "sk-test":
            return self.reply_json(401, {"error": {"type": "authentication_error", "message": "invalid x-api-key"}})
        if "FAIL" in last:
            return self.reply_json(529, {"error": {"type": "overloaded_error", "message": "Overloaded"}})
        if not body.get("stream"):
            return self.reply_json(200, {"content": [{"type": "text", "text": "Wings Debug Help"}], "usage": {"input_tokens": 30, "output_tokens": 5}})
        text = REPLY * (6 if "SLOW" in last else 1)
        if "TOOLDEMO" in last or last.startswith("Tool result"):
            if last.startswith("Tool result"):
                text = "The command said: " + last.split("\n\n", 1)[-1].split("\n")[0]
            else:
                text = 'Checking now.\n<tool>{"name":"run","args":{"command":"echo agent-ok"}}</tool>'
        if "ARTIFACT" in last:
            text = ("Stopwatch ready.\n\n<artifact id=\"clock\" type=\"html\" title=\"Clock\">\n<!doctype html><html><body style=\"background:#123\"><h1 id=\"t\">hello artifact</h1>"
                    "<script>document.getElementById('t').textContent='script ran'</script></body></html>\n</artifact>\n\nOpen it in the panel.")
            if "TWICE" in last:
                text = text.replace("hello artifact", "second version").replace("Stopwatch ready", "Updated")
            if "DOC" in last:
                text = "Here is the plan.\n\n<artifact id=\"plan\" type=\"markdown\" title=\"Plan\">\n# Plan\n\n- step one\n- step two\n</artifact>\n\nDone."
        if "ECHO" in last:
            text = (f"SYS={body.get('system')} MAX={body.get('max_tokens')} MODEL={body.get('model')} "
                    f"THINK={json.dumps(body.get('thinking'))} TOOLS={json.dumps(body.get('tools'))} BLOCKS={','.join(kinds)} LAST={last}")
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Connection", "close")
        self.end_headers()

        def ev(name, obj):
            self.wfile.write(f"event: {name}\ndata: {json.dumps(obj)}\n\n".encode())
            self.wfile.flush()

        ev("message_start", {"type": "message_start", "message": {"usage": {"input_tokens": 42, "output_tokens": 1}}})
        base = 0
        if body.get("thinking"):
            ev("content_block_start", {"type": "content_block_start", "index": 0, "content_block": {"type": "thinking", "thinking": ""}})
            ev("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": "Let me think about this carefully."}})
            ev("content_block_delta", {"type": "content_block_delta", "index": 0, "delta": {"type": "signature_delta", "signature": "sig"}})
            ev("content_block_stop", {"type": "content_block_stop", "index": 0})
            base = 1
        if body.get("tools"):
            ev("content_block_start", {"type": "content_block_start", "index": base, "content_block": {"type": "server_tool_use", "id": "srv_1", "name": "web_search", "input": {}}})
            for part in ('{"que', 'ry": "latest wings release"}'):
                ev("content_block_delta", {"type": "content_block_delta", "index": base, "delta": {"type": "input_json_delta", "partial_json": part}})
            ev("content_block_stop", {"type": "content_block_stop", "index": base})
            ev("content_block_start", {"type": "content_block_start", "index": base + 1, "content_block": {"type": "web_search_tool_result", "tool_use_id": "srv_1", "content": [
                {"type": "web_search_result", "title": "Wings releases", "url": "https://github.com/pterodactyl/wings/releases", "page_age": "1 day"},
                {"type": "web_search_result", "title": "Bad link", "url": "javascript:alert(1)"}]}})
            ev("content_block_stop", {"type": "content_block_stop", "index": base + 1})
            base += 2
        ev("content_block_start", {"type": "content_block_start", "index": base, "content_block": {"type": "text", "text": ""}})
        words = text.split(" ")
        if "ECHO" in last:      # echoes are long (the whole system prompt): send big chunks, no delay
            words = [text[i:i + 400] for i in range(0, len(text), 400)]
        delay = 0.12 if "SLOW" in last else (0 if "ECHO" in last else 0.01)
        try:
            for i, w in enumerate(words):
                ev("content_block_delta", {"type": "content_block_delta", "index": base, "delta": {"type": "text_delta", "text": w + ("" if "ECHO" in last else (" " if i < len(words) - 1 else ""))}})
                time.sleep(delay)
            ev("content_block_stop", {"type": "content_block_stop", "index": base})
            ev("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": len(words)}})
            ev("message_stop", {"type": "message_stop"})
        except (BrokenPipeError, ConnectionResetError):
            pass

    def reply_json(self, code, obj):
        data = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 8099
    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()

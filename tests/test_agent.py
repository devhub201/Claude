#!/usr/bin/env python3
import os, sys, tempfile
os.environ["CLAUSE_WORKSPACE"] = tempfile.mkdtemp()
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import agent
ok = bad = 0
def check(n, c):
    global ok, bad
    if c: ok += 1
    else: bad += 1; print("FAIL", n)
tf = agent.ToolFilter(); out = "".join(tf.feed(c) for c in ['Hi <to', 'ol>{"name":"run","args":{"command":"echo 1"}}', '</tool> extra'])
check("filter hides the call", out == "Hi " and agent.parse_call(tf.rest())[0] == "run")
tf = agent.ToolFilter(); check("normal < passes", "".join(tf.feed(c) for c in ["a < b ", "x"]) + tf.rest() == "a < b x")
check("bad json ignored", agent.parse_call("<tool>{nope}</tool>") is None)
check("fenced json ok", agent.parse_call('<tool>```json\n{"name":"list_files","args":{}}\n```</tool>')[0] == "list_files")
check("run works", agent.run({"command": "echo hi"}) == (True, "hi\n\n[exit code 0]"))
ok_, o = agent.run({"command": "sleep 5", "timeout": 1}); check("timeout", not ok_ and "timeout" in o)
check("deny list", not agent.run({"command": "mkfs.ext4 /dev/x"})[0])
check("write+read", agent.write_file({"path": "a/b.txt", "content": "x"})[0] and agent.read_file({"path": "a/b.txt"}) == (True, "x"))
check("jail", not agent.read_file({"path": "../../etc/passwd"})[0] and not agent.write_file({"path": "../x", "content": "1"})[0])
check("ssrf blocked", not agent.fetch_url({"url": "http://127.0.0.1:8090/"})[0] and not agent.fetch_url({"url": "file:///etc/passwd"})[0])
r = agent.parse_ddg('<a rel="nofollow" class="result__a" href="//duckduckgo.com/l/?uddg=https%3A%2F%2Fexample.com%2Fx&amp;rut=1">Ex &amp; <b>T</b></a><a class="result__snippet" href="x">A <b>sn</b></a>')
check("ddg parse", r == [("Ex & T", "https://example.com/x", "A sn")])
check("skills", "web-research" in [n for n, _ in agent.list_skills()] and agent.load_skill({"name": "web-research"})[0])
check("tool not allowed", not agent.run_tool("run", {"command": "echo"}, {"web_search"})[0])
print(f"agent tests: {ok} passed, {bad} failed"); sys.exit(1 if bad else 0)

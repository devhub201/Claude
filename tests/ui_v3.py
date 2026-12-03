"""Drives the v3 UI in Chromium against the mock API: attachments, tools, artifacts, projects, memory."""
import http.client, os, subprocess, sys, tempfile, time, base64
from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__)); ROOT = os.path.dirname(HERE)
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp"
tmp = tempfile.mkdtemp()
mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_api.py"), "8199"])
env = {k: v for k, v in os.environ.items() if not k.startswith("CHAT_")}
env.update(CHAT_PORT="8198", CHAT_API_BASE="http://127.0.0.1:8199", CHAT_DATA=tmp)
app = subprocess.Popen([sys.executable, os.path.join(ROOT, "chat.py")], env=env)
for _ in range(50):
    try:
        c = http.client.HTTPConnection("127.0.0.1", 8198, timeout=1); c.request("GET", "/api/me"); c.getresponse(); break
    except Exception:
        time.sleep(0.1)
URL = "http://127.0.0.1:8198/"
png = base64.b64decode("iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")
open(f"{tmp}/pic.png", "wb").write(png); open(f"{tmp}/notes.py", "w").write("print('hello')\n")
fail = []
def check(c, msg):
    print(("ok   " if c else "FAIL ") + msg)
    if not c: fail.append(msg)
try:
    with sync_playwright() as pw:
        b = pw.chromium.launch()
        for name, ctxargs in (("desktop", dict(viewport={"width": 1280, "height": 820}, device_scale_factor=1)), ("phone", dict(viewport={"width": 390, "height": 800}, device_scale_factor=2, is_mobile=True, has_touch=True))):
            ctx = b.new_context(**ctxargs); pg = ctx.new_page(); errs = []
            pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None); pg.on("pageerror", lambda e: errs.append(str(e)))
            pg.goto(URL)
            if name == "desktop":
                pg.fill("#sPw", "correct-horse"); pg.fill("#sPw2", "correct-horse"); pg.fill("#sKey", "sk-test"); pg.click("#setupForm button[type=submit]")
            else:
                pg.fill("#pw", "correct-horse"); pg.click("#loginForm button")
            pg.wait_for_selector("#app:not([hidden])", timeout=8000)
            tag = name + ": "
            # attachments
            pg.set_input_files("#fileIn", [f"{tmp}/pic.png", f"{tmp}/notes.py"])
            pg.wait_for_selector(".att:not(.up) img", timeout=8000)
            check(pg.locator(".att").count() == 2, tag + "two attachment chips")
            pg.fill("#input", "look at these"); pg.click("#send")
            pg.wait_for_selector(".msg.bot .prose:not(.streaming)", timeout=15000)
            pg.wait_for_selector(".msg.user .uatts img")
            check(pg.locator(".uatts a").count() == 2 and pg.locator(".att").count() == 0, tag + "attachments shown in the message and cleared from the composer")
            check(pg.evaluate("document.querySelector('.uatts img').naturalWidth") == 1, tag + "image served back from the server")
            # thinking + search
            pg.click('[data-tool="think"]'); pg.click('[data-tool="search"]')
            check(pg.get_attribute('[data-tool="think"]', "aria-pressed") == "true", tag + "think toggle on")
            pg.fill("#input", "what is new"); pg.click("#send")
            pg.wait_for_selector(".msg.bot:last-child .src a", timeout=15000)
            pg.wait_for_function if False else None
            pg.wait_for_selector(".msg.bot:last-child .prose:not(.streaming)", timeout=15000)
            check(pg.locator(".msg.bot:last-child details.think").count() == 1, tag + "thinking block")
            check(pg.locator(".msg.bot:last-child .src a").count() == 1 and "pterodactyl" in pg.get_attribute(".msg.bot:last-child .src a", "href"), tag + "one safe source link")
            pg.screenshot(path=f"{OUT}/v3-{name}-tools.png")
            pg.click('[data-tool="think"]'); pg.click('[data-tool="search"]')
            # style + project chips
            pg.click('[data-tool="style"]'); pg.click('[data-style="concise"]')
            check("Concise" in pg.inner_text('[data-tool="style"]'), tag + "style chip updates")
            # artifact
            pg.fill("#input", "ARTIFACT please"); pg.click("#send")
            pg.wait_for_selector("body.artopen #art iframe", timeout=15000)
            fr = pg.frame_locator("#art iframe")
            fr.locator("#t").wait_for(timeout=8000)
            check(fr.locator("#t").inner_text() == "script ran", tag + "artifact scripts run inside the sandbox")
            check(pg.locator(".acard").count() == 1, tag + "artifact card in the chat")
            pg.screenshot(path=f"{OUT}/v3-{name}-artifact.png")
            sandbox = pg.get_attribute("#art iframe", "sandbox")
            check("allow-same-origin" not in sandbox, tag + "sandbox has no same-origin")
            pg.click('[data-av="code"]'); check("hello artifact" in pg.inner_text("#artBody"), tag + "code tab shows source")
            pg.click("#artClose"); check(not pg.evaluate("document.body.classList.contains('artopen')"), tag + "panel closes")
            pg.fill("#input", "ARTIFACT TWICE"); pg.click("#send")
            pg.wait_for_selector("#art iframe", timeout=15000); pg.wait_for_selector("#artVer:not([hidden])", timeout=8000)
            check(pg.locator("#artVer option").count() == 2, tag + "version selector after an update")
            pg.click("#artClose")
            pg.fill("#input", "ARTIFACT DOC"); pg.click("#send")
            pg.wait_for_selector("#artBody .prose h1", timeout=15000)
            check("step one" in pg.inner_text("#artBody"), tag + "markdown artifact renders")
            pg.click("#artClose")
            # remember
            pg.fill("#input", "/remember I run BoxPVP"); pg.press("#input", "Enter") if name == "desktop" else pg.click("#send")
            pg.wait_for_selector(".toast", timeout=5000)
            # memory page
            pg.evaluate("location.hash='#/memory'"); pg.wait_for_selector(".mem p", timeout=8000)
            check(pg.locator(".mem >> text=BoxPVP").count() == 1, tag + "memory saved from /remember")
            pg.fill("#memIn", "I use Termius"); pg.click('[data-do="addMem"]'); pg.wait_for_function if False else None
            pg.wait_for_function if False else None
            pg.wait_for_selector(".mem >> text=Termius", timeout=5000)
            pg.screenshot(path=f"{OUT}/v3-{name}-memory.png")
            # projects
            pg.evaluate("location.hash='#/projects'"); pg.wait_for_selector('[data-do="newProject"]')
            pg.click('[data-do="newProject"]'); pg.fill("#pdName", "Wings debug" if name == "desktop" else "Phone project"); pg.fill("#pdBody", "Reply in Hinglish."); pg.click('#pdlg button[value="ok"]')
            pg.wait_for_selector('[data-do="projChat"]', timeout=8000)
            pg.set_input_files("#projFile", [f"{tmp}/notes.py"]); pg.wait_for_selector(".frow", timeout=8000)
            pg.screenshot(path=f"{OUT}/v3-{name}-project.png")
            pg.click('[data-do="projChat"]'); pg.wait_for_selector("#tools")
            pn = "Wings debug" if name == "desktop" else "Phone project"
            check(pn in pg.inner_text('[data-tool="project"]'), tag + "new chat inside the project")
            pg.fill("#input", "hello"); pg.click("#send"); pg.wait_for_selector(".msg.bot .prose:not(.streaming)", timeout=15000)
            pg.wait_for_selector(".row .pt2", timeout=5000)
            check(pn in pg.inner_text("#list"), tag + "project tag in the chat list")
            pg.screenshot(path=f"{OUT}/v3-{name}-chat.png")
            check(not [e for e in errs if "ERR_TUNNEL" not in e and "ERR_NAME" not in e], tag + "no console errors: " + str(errs[:3]))
            ctx.close()
        b.close()
finally:
    app.terminate(); mock.terminate()
print("FAILED: " + str(fail) if fail else "UI OK"); sys.exit(1 if fail else 0)

import http.client
import os
import shutil
import subprocess
import sys
import tempfile
import time

from playwright.sync_api import sync_playwright

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT = sys.argv[1] if len(sys.argv) > 1 else "/tmp"
tmp = tempfile.mkdtemp()
mock = subprocess.Popen([sys.executable, os.path.join(HERE, "mock_api.py"), "8099"])
env = {k: v for k, v in os.environ.items() if not k.startswith("CHAT_")}
env.update(CHAT_PORT="8098", CHAT_API_BASE="http://127.0.0.1:8099", CHAT_DATA=tmp)
app = subprocess.Popen([sys.executable, os.path.join(ROOT, "chat.py")], env=env)
for _ in range(50):
    try:
        c = http.client.HTTPConnection("127.0.0.1", 8098, timeout=1)
        c.request("GET", "/api/me")
        c.getresponse()
        break
    except Exception:
        time.sleep(0.1)

URL = "http://127.0.0.1:8098/"


def run(b, name, ctxargs, theme=None):
    ctx = b.new_context(**ctxargs)
    if theme:
        ctx.add_init_script(f"localStorage.setItem('theme','{theme}')")
    pg = ctx.new_page()
    errs = []
    pg.on("console", lambda m: errs.append(m.text) if m.type == "error" else None)
    pg.on("pageerror", lambda e: errs.append(str(e)))
    shot = lambda n: pg.screenshot(path=f"{OUT}/v2-{name}-{n}.png")
    pg.goto(URL)
    pg.wait_for_selector("#setup:not([hidden])")
    time.sleep(0.4)
    shot("setup")
    # wrong key first: error must show
    pg.fill("#sPw", "correct-horse"); pg.fill("#sPw2", "correct-horse"); pg.fill("#sKey", "sk-wrong")
    pg.click("#setupForm button[type=submit]")
    pg.wait_for_selector("#setupErr:not(:empty)")
    assert "rejected" in pg.inner_text("#setupErr"), pg.inner_text("#setupErr")
    pg.fill("#sKey", "sk-test")
    pg.click("#setupForm button[type=submit]")
    pg.wait_for_selector("#app:not([hidden])")
    pg.wait_for_selector(".hero")
    time.sleep(0.8)
    shot("home")
    # chat
    pg.fill("#input", "Wings offline hai kya karu?")
    pg.click("#send")
    pg.wait_for_selector(".acts", timeout=15000)
    # model picker shows detected models
    pg.click("#modelBtn")
    labels = pg.locator("#pop .nm").all_inner_texts()
    assert any("Opus" in l for l in labels) and any("Sonnet" in l for l in labels) and any("Haiku" in l for l in labels), labels
    assert not any("3.5" in l for l in labels), labels
    time.sleep(0.2)
    shot("picker")
    pg.keyboard.press("Escape")
    # settings tabs
    for tab in ("general", "api", "appearance", "usage", "security"):
        pg.goto(URL + "#/settings/" + tab)
        pg.wait_for_selector(f".tab.on[href='#/settings/{tab}']")
        pg.wait_for_selector(".set")
        time.sleep(0.6)
        shot("settings-" + tab)
    # rename app live
    pg.goto(URL + "#/settings/general")
    pg.wait_for_selector("#sName")
    pg.fill("#sName", "Legacy Mind")
    pg.click("[data-do=saveName]")
    pg.wait_for_function("document.title === 'Legacy Mind'") if False else time.sleep(0.8)
    assert pg.title() == "Legacy Mind", pg.title()
    pg.fill("#sName", "Legacy AI"); pg.click("[data-do=saveName]"); time.sleep(0.6)
    # prompts page
    if pg.is_visible("#menu"):
        pg.click("#menu"); time.sleep(0.4)
    pg.click("[data-nav=prompts]")
    pg.wait_for_selector("[data-do=newPrompt]")
    time.sleep(0.4)
    shot("prompts-empty")
    pg.click("[data-do=newPrompt]")
    pg.fill("#pdName", "Bug report")
    pg.fill("#pdBody", "I found a bug. Here is what I did, what I expected and what happened:\n\n1. ")
    shot("prompt-dialog")
    pg.click("#pdlg button[value=ok]")
    pg.wait_for_selector(".pcard")
    time.sleep(0.4)
    shot("prompts")
    pg.click("[data-do=usePrompt]")
    pg.wait_for_selector("#thread:not([hidden])")
    assert "I found a bug" in pg.input_value("#input")
    print(name, "errors:", [e for e in errs if "401" not in e and "400" not in e and "ERR_TUNNEL" not in e])
    ctx.close()


try:
    with sync_playwright() as p:
        b = p.chromium.launch()
        run(b, "desktop", dict(viewport={"width": 1280, "height": 800}))
        b.close()
    # fresh server data for each viewport run
    app.terminate(); app.wait()
    shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
    app = subprocess.Popen([sys.executable, os.path.join(ROOT, "chat.py")], env=env)
    time.sleep(1.2)
    with sync_playwright() as p:
        b = p.chromium.launch()
        run(b, "mobile", dict(viewport={"width": 390, "height": 780}, device_scale_factor=2, is_mobile=True, has_touch=True))
        b.close()
    app.terminate(); app.wait()
    shutil.rmtree(tmp, ignore_errors=True); os.makedirs(tmp)
    app = subprocess.Popen([sys.executable, os.path.join(ROOT, "chat.py")], env=env)
    time.sleep(1.2)
    with sync_playwright() as p:
        b = p.chromium.launch()
        run(b, "aurora", dict(viewport={"width": 1280, "height": 800}), theme="aurora")
        b.close()
finally:
    app.terminate()
    mock.terminate()
    shutil.rmtree(tmp, ignore_errors=True)

# Claude

Your own private chat app on the Claude API: streaming replies, saved chat history,
saved prompts, model picker, light and dark themes, phone friendly.
Python standard library only. No pip install.

## Run

    cd legacy-ai
    python3 chat.py

Open http://127.0.0.1:8090 and finish setup on the page: choose a password and paste
your Anthropic API key. The app asks Anthropic which models your key can use and keeps
the newest Opus, Sonnet and Haiku in the picker. Everything else is under Settings.

Keep it running in the background (no systemd needed):

    setsid nohup python3 chat.py > chat.log 2>&1 &

## Open it from your phone

Finish the first-time setup BEFORE you expose the app, because whoever opens the page
first can choose the password. Then start a Cloudflare quick tunnel:

    cloudflared tunnel --url http://127.0.0.1:8090

It prints an https://something.trycloudflare.com link. Open it and sign in.
For a permanent address, add a public hostname for http://localhost:8090 in your tunnel.

## Pages

- Chat: history, search, rename, export, regenerate, copy, stop
- Prompts: saved prompts, tap Use to start a chat with one
- Settings: General (name, custom instructions, defaults), API and models
  (key, detected models, picker), Appearance (themes, text size), Usage and data
  (budget, last 14 days, per model, export or delete everything), Security (password,
  sign out everywhere)

## New in v3

- **Attachments:** paste, drag in or pick images (PNG, JPG, GIF, WebP, 5 MB), PDFs (9 MB) and text or code files
  (400 KB). Up to 8 per message. If a reply fails, your files stay attached so you can resend.
- **Artifacts:** when Claude writes a web page, diagram (Mermaid), SVG, document or full script, it opens in a side
  panel with Preview and Code, Copy, Download and versions. Web pages run in a sandbox with no network and no access
  to this app (see /artifact-frame).
- **Think:** extended thinking with a budget you set in Settings. The reasoning shows in a collapsible block.
- **Web search:** Anthropic's search tool. Searched queries and source links appear under the reply. It needs web search
  to be enabled for your API organization in the Anthropic console, and search calls are billed separately.
- **Projects:** shared instructions and reference files for a group of chats.
- **Memory:** short facts sent with every chat. Add them with `/remember ...`, the Remember button under a reply, or
  the Memory page. Switch memory off at any time. Keys, card numbers and passwords are refused.
- **Styles:** Normal, Concise, Explanatory, Formal and Learning, per chat.
- Test the UI in a real browser (no tokens spent): `python3 tests/ui_v3.py /tmp`

## Install it as an app

- **Quickest (no build):** open your server address in Chrome, menu, **Install app** (or **Add to Home screen**).
  It opens full screen with its own icon. This needs the https address from your tunnel.
- **APK:** the repo builds one in GitHub's cloud. Open the **Actions** tab, pick **Build Android app**, press
  **Run workflow**. After a few minutes download `Claude.apk` from the **Releases** page and install it
  (Android asks to allow installs from your browser). On first launch it asks for your server address; to bake the
  address in, write it in `android/server_url.txt` before building. The app is only a window onto your server:
  chats, the key and the password stay on the server. It allows plain `http://` addresses so a home network works.
  The APK is debug-signed, which is fine for your own phone but not for the Play Store.

## Notes

- The API key is stored in data/chat.db on this server and is never sent back to the
  browser. Never commit data/ or .env (the .gitignore already excludes them).
- The usage meter counts tokens spent inside this app, not your Anthropic balance.
- Do not share the link or password: every message spends your tokens.
- Test without spending tokens: python3 tests/test_chat.py
- Optional environment variables: CHAT_HOST, CHAT_PORT, CHAT_DATA, CHAT_API_BASE.

## Free models (OmniRoute)

`./free-setup.sh` installs [OmniRoute](https://github.com/cheaper-inference/OmniRoute), a router that pools free provider tiers, and starts it on localhost:20128. Create a key in its dashboard, then run `./free-setup.sh YOUR-KEY` to wire this app to it. Non-Claude models (like `auto`) run without extended thinking and web search. Keep the router port closed to the internet.

## Tools (terminal, files, web search, skills)

Turn on the **Tools** chip (terminal, files, skills) and/or **Web search** under the message box. They work with any model, including OpenAI-style gateways.
- The AI can run shell commands in the `workspace/` folder. **Every command waits for your Allow tap** ("Always allow" lasts until the app restarts). This is not a hardened sandbox: it runs as your user, so only allow what you understand.
- Files are limited to `workspace/`. Web pages are fetched only from public addresses. Search uses DuckDuckGo.
- **Skills** are folders in `skills/<name>/SKILL.md` (front matter with `name` and `description`, then instructions). Add your own, or ask the AI to save one.

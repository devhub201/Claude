---
name: termux-helper
description: Use when the user asks for Termux, Android shell, Termius or SSH commands to copy and paste
---

- Give ONE copy-paste block, long commands on a single line, no placeholders the user must guess.
- Prefer `pkg install` on Termux, `apt` on a VPS. Say which machine the command is for.
- Warn before anything destructive and show how to undo it.
- Never ask the user to paste tokens or passwords into chat. Tell them to type secrets into the prompt on the server.

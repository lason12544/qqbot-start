# Fork Notes

This folder is a **non-commercial, modified fork** of qq-bridge v0.2.1-r2, now vendored inside QQbotStart as `qq-bridge/`.

- Upstream: <https://github.com/Derpyu520/qq-bridge> (archived; it no longer receives updates, so there is nothing to merge back).
- License: PolyForm Noncommercial License 1.0.0 (see `LICENSE` and `NOTICE.md`; Required Notice: Copyright 2026 Derpyu520 and qq-bridge / QSH contributors). Because of this license the whole QQbotStart repository is for personal / non-commercial use.
- Local changes: group-mute protection (no DSH wake-ups while the bot is muted), model fail-over and hot model switching (`/api/dsh/model`, `/api/dsh/fallbacks`, `/api/dsh/catalog`), image sending (`/api/socialV2/send-image`), web-search fixes (Bing user-agent, Google Programmable Search), conversation-level settings, and other QQ-bot adjustments. Not an official qq-bridge release.
- Do not remove `LICENSE`, `NOTICE.md`, or attribution notices.
- Personal runtime files (`config.json`, `state/`, logs, audio, local roles) are not included. Run `npm install` in this folder, then copy `config.example.json` to `config.json`.
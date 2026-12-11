"""Post a playlist's links to a Discord channel through a webhook.

The webhook URL is a secret: it is read from the MUSICLIB_DISCORD_WEBHOOK environment variable or
the library's settings table, and is never printed in full.
"""
import os
import re
import time

from .pick import song_link

LIMIT = 1900  # Discord rejects content over 2000 characters
_WEBHOOK = re.compile(r"^https://(?:ptb\.|canary\.)?(?:discord|discordapp)\.com/api/(?:v\d+/)?webhooks/\d+/[\w-]+/?(\?.*)?$")


def valid_webhook(url) -> bool:
    return bool(url and _WEBHOOK.match(url.strip()))


def mask(url) -> str:
    return re.sub(r"(/webhooks/\d+/).+", r"\1…", url or "")


def get_webhook(lib=None):
    return os.environ.get("MUSICLIB_DISCORD_WEBHOOK") or (lib.get_setting("discord_webhook") if lib else None)


def format_messages(playlist_name, playlist_url, rows, numbered=True):
    """Split into messages under Discord's limit. Song links are wrapped in <> so Discord does not
    unfurl dozens of previews; the playlist link is left bare so it gets one preview card."""
    head = f"**{playlist_name}**" + (f"\n{playlist_url}" if playlist_url else "")
    lines = []
    for i, r in enumerate(rows, 1):
        label = f"{r['artist']} - {r['title']}" if r["artist"] else r["title"]
        link = song_link(r)
        prefix = f"{i}. " if numbered else "• "
        lines.append(f"{prefix}{label}" + (f" — <{link}>" if link else ""))
    messages, cur = [], head
    for line in lines:
        if len(line) > LIMIT:
            line = line[:LIMIT - 1] + "…"
        if len(cur) + 1 + len(line) > LIMIT:
            messages.append(cur)
            cur = line
        else:
            cur += "\n" + line
    messages.append(cur)
    return messages


def post(webhook_url, messages, username="Music Library", sleep=time.sleep, session=None):
    """Send messages in order. Honours Discord's rate limit. Returns number sent."""
    if not valid_webhook(webhook_url):
        raise ValueError("not a Discord webhook URL (expected https://discord.com/api/webhooks/<id>/<token>)")
    import requests

    http = session or requests
    sent = 0
    for content in messages:
        for _attempt in range(4):
            resp = http.post(webhook_url.strip(), json={
                "content": content, "username": username,
                "allowed_mentions": {"parse": []},  # titles must never ping @everyone/@roles
            }, timeout=20)
            if resp.status_code == 429:
                try:
                    wait = float(resp.json().get("retry_after", 1.0))
                except Exception:
                    wait = 1.0
                sleep(min(wait, 30.0) + 0.1)
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f"Discord answered {resp.status_code}: {resp.text[:120]}")
            break
        else:
            raise RuntimeError("Discord kept rate-limiting; try again later")
        sent += 1
        sleep(0.6)  # stay well under the per-webhook rate limit
    return sent

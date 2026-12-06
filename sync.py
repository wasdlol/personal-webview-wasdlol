#!/usr/bin/env python3
"""Sync Google Calendar (ai.ymaeda.1126) events into data-8f3kq.json.

- Google events are regenerated each run (src="gcal").
- Non-gcal events (manual board entries), todos, checks, messages are preserved.
"""
import json, subprocess, sys, datetime, os

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data-8f3kq.json")
ACCOUNT = "632655f01154427f95636a257322517a"
CLI = "/opt/hatch/bin/hatch_gws_cli"

out = subprocess.run([CLI, "calendar", "+agenda", "--days", "62",
                      "--account", ACCOUNT, "--format", "json"],
                     capture_output=True, text=True, timeout=120)
if out.returncode != 0:
    print("agenda failed:", out.stdout[:500], out.stderr[:500]); sys.exit(1)
agenda = json.loads(out.stdout)

gcal_events = []
for e in agenda.get("events", []):
    title = e.get("summary", "")
    if not title:
        continue
    if e.get("all_day"):
        d = e["start"]; t = ""
    else:
        local = e["event_starts_at"]["user_local"]  # 2026-12-06T12:33:03+09:00
        d = local[:10]; t = local[11:16]
    if e.get("calendar") == "仕事（コピー）":
        continue  # work copy must never reach the public fridge data file
    who = "祝日" if e.get("calendar") == "日本の祝日" else ""
    gcal_events.append({"d": d, "t": t, "title": title, "who": who, "src": "gcal"})

with open(DATA) as f:
    data = json.load(f)
manual = [e for e in data.get("events", []) if e.get("src") != "gcal"]
data["events"] = sorted(manual + gcal_events, key=lambda e: (e["d"], e.get("t", "")))
JST = datetime.timezone(datetime.timedelta(hours=9))
data["updated"] = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M")
with open(DATA, "w") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print("events total:", len(data["events"]), "(gcal:", len(gcal_events), ", manual:", len(manual), ")")

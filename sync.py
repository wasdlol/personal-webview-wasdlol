#!/usr/bin/env python3
"""Sync Google Calendar (ai.ymaeda.1126) into data-8f3kq.json.

- Normal calendars: events regenerated each run (src="gcal").
- Work-copy calendar: NOT copied by title. Aggregated per day into one
  summary event (src="work"): "仕事 N件（HH:MM〜HH:MM）".
- Other people's shared calendars: who = calendar name.
- Non-gcal events (manual board entries), todos, checks, messages preserved.
"""
import json, subprocess, sys, datetime, os

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data-8f3kq.json")
ACCOUNT = "632655f01154427f95636a257322517a"
WORK_CAL = "8af5c3297fb65ca2f9108e148316fddeb5bce58d56d6c6294ee549c6fc5df141@group.calendar.google.com"
WORK_NAME = "仕事（コピー）"
CLI = "/opt/hatch/bin/hatch_gws_cli"
JST = datetime.timezone(datetime.timedelta(hours=9))

def run_cli(args):
    out = subprocess.run([CLI, "calendar"] + args, capture_output=True, text=True, timeout=120)
    if out.returncode != 0:
        print("cli failed:", args[:2], out.stdout[:400], out.stderr[:400]); sys.exit(1)
    return json.loads(out.stdout)

# --- account-wide agenda (includes work-copy; filtered below) ---
agenda = run_cli(["+agenda", "--days", "62", "--account", ACCOUNT, "--format", "json"])
gcal_events = []
for e in agenda.get("events", []):
    title = e.get("summary", "")
    if not title:
        continue
    cal = e.get("calendar", "")
    if cal == WORK_NAME:
        continue
    if e.get("all_day"):
        d = e["start"]; t = ""
    else:
        local = e["event_starts_at"]["user_local"]
        d = local[:10]; t = local[11:16]
    if cal == "日本の祝日":
        who = "祝日"
    elif cal and cal != "ai.ymaeda.1126@gmail.com":
        who = cal  # someone else's shared calendar (e.g. Kana's)
    else:
        who = ""
    gcal_events.append({"d": d, "t": t, "title": title, "who": who, "src": "gcal"})

# --- work-copy calendar: per-day summary only ---
now = datetime.datetime.now(JST)
params = {"calendarId": WORK_CAL,
          "timeMin": now.strftime("%Y-%m-%dT00:00:00+09:00"),
          "timeMax": (now + datetime.timedelta(days=62)).strftime("%Y-%m-%dT00:00:00+09:00"),
          "maxResults": 1000, "singleEvents": True, "orderBy": "startTime"}
lst = run_cli(["events", "list", "--account", ACCOUNT, "--params", json.dumps(params), "--format", "json"])
by_day = {}
for e in lst.get("items", []):
    s = e.get("start", {}); en = e.get("end", {})
    if "date" in s:
        d = s["date"]; st = None; et = None
    else:
        st = datetime.datetime.fromisoformat(s["dateTime"]).astimezone(JST)
        et = datetime.datetime.fromisoformat(en["dateTime"]).astimezone(JST)
        d = st.strftime("%Y-%m-%d")
    rec = by_day.setdefault(d, {"n": 0, "first": None, "last": None, "items": []})
    rec["n"] += 1
    rec["items"].append({"title": e.get("summary", ""), "allDay": "date" in s,
                         "start": st.strftime("%H:%M") if st else "",
                         "location": e.get("location", "")})
    if st:
        if rec["first"] is None or st < rec["first"]: rec["first"] = st
        if rec["last"] is None or et > rec["last"]: rec["last"] = et
work_events = []
KEYWORDS = ("現場", "出張", "移動", "訪問", "来訪", "来客", "来社", "Stay", "stay", "Field", "宿泊", "ホテル", "実証")
for d in sorted(by_day):
    rec = by_day[d]
    items = rec["items"]
    picked = []
    used = set()
    def add(i, label):
        if i not in used and len(picked) < 3:
            used.add(i); picked.append((items[i]["start"] or "00:00", label))
    # few events: list them all, in time order
    if rec["n"] <= 3:
        for i, it in enumerate(items):
            lab = it["title"] + ("（" + it["location"] + "）" if it["location"] else "") if it["allDay"] else it["start"] + " " + it["title"] + ("＠" + it["location"] if it["location"] else "")
            add(i, lab)
    # 1) all-day events first (trips / overnight stays)
    for i, it in enumerate(items):
        if it["allDay"]:
            lab = it["title"] + ("（" + it["location"] + "）" if it["location"] else "")
            add(i, lab)
    # 2) events outside the office (location not office room / online)
    for i, it in enumerate(items):
        if it["allDay"]: continue
        loc = it["location"]
        if loc and "東日本橋" not in loc and "Teams" not in loc and "Zoom" not in loc and "zoom" not in loc:
            add(i, it["start"] + " " + it["title"] + "＠" + loc)
    # 3) keyword events (field work, trips, visitors)
    for i, it in enumerate(items):
        if it["allDay"]: continue
        if any(k in it["title"] for k in KEYWORDS):
            add(i, it["start"] + " " + it["title"] + ("＠" + it["location"] if it["location"] and "東日本橋" not in it["location"] else ""))
    rest = rec["n"] - len(used)
    picked.sort()
    sub = " ・ ".join(lab for _, lab in picked)
    if rest > 0:
        sub = (sub + " ・ " if sub else "") + "ほか" + str(rest) + "件"
    if rec["first"]:
        title = f"仕事 {rec['n']}件（{rec['first'].strftime('%H:%M')}〜{rec['last'].strftime('%H:%M')}）"
        t = rec["first"].strftime("%H:%M")
    else:
        title = f"仕事 {rec['n']}件（終日）"
        t = ""
    work_events.append({"d": d, "t": t, "title": title, "who": "仕事", "src": "work", "sub": sub})

with open(DATA) as f:
    data = json.load(f)
manual = [e for e in data.get("events", []) if e.get("src") not in ("gcal", "work")]
data["events"] = sorted(manual + gcal_events + work_events, key=lambda e: (e["d"], e.get("t", "")))
data["updated"] = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M")
with open(DATA, "w") as f:
    json.dump(data, f, ensure_ascii=False, indent=2)
print("events total:", len(data["events"]), "(gcal:", len(gcal_events),
      ", work-days:", len(work_events), ", manual:", len(manual), ")")

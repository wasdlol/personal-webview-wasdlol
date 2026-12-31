#!/usr/bin/env python3
"""Sync Google Calendar into data-8f3kq.json via iCal (ICS) feeds.

Replaces the connector-CLI based sync.py: feeds are fetched directly over
HTTPS, so no connector calls (and no approval prompts) are involved.

Feeds are configured in feeds.json next to this script:
  [{"name": "ai.ymaeda.1126@gmail.com", "kind": "personal", "url": "https://..."},
   {"name": "仕事（コピー）", "kind": "work", "url": "https://..."},
   {"name": "日本の祝日", "kind": "holiday", "url": "https://..."}]
kind: personal -> src="gcal", who=""
      holiday  -> src="gcal", who="祝日"
      shared   -> src="gcal", who=calendar name (or 香奈 if the name says so)
      work     -> aggregated per day into src="work" summaries (no titles)

Non-gcal/work events (manual board entries), todos, checks, messages in the
existing data file are preserved.
"""
import json, sys, datetime, os, urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(HERE, "data-8f3kq.json")
FEEDS = os.path.join(HERE, "feeds.json")
JST = datetime.timezone(datetime.timedelta(hours=9))
DAYS = 62

from zoneinfo import ZoneInfo
from dateutil import rrule as drrule

# ---------------------------------------------------------------- ICS parsing
def fetch(url):
    import time
    last = None
    for attempt in range(4):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "fridge-dashboard-sync"})
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.read().decode("utf-8", "replace")
        except Exception as e:  # proxy occasionally drops the connection mid-body
            last = e
            time.sleep(3 * (attempt + 1))
    raise last

def fetch_feed(feed, idx):
    """Fetch a feed with a local cache. Holiday feeds change rarely and
    Google rate-limits (429) when polled every few minutes, so refetch
    them at most every 6h. For all feeds, a failed fetch falls back to
    the last good cached copy instead of failing the whole sync."""
    import time
    cache = os.path.join(HERE, f"cache-{idx}.ics")
    max_age = 6 * 3600 if feed.get("kind") == "holiday" else 0
    if max_age and os.path.exists(cache) and time.time() - os.path.getmtime(cache) < max_age:
        with open(cache, encoding="utf-8", errors="replace") as f:
            return f.read()
    try:
        text = fetch(feed["url"])
    except Exception:
        if os.path.exists(cache):
            with open(cache, encoding="utf-8", errors="replace") as f:
                return f.read()
        raise
    try:
        with open(cache, "w", encoding="utf-8") as f:
            f.write(text)
    except Exception:
        pass
    return text

def unfold(text):
    lines = []
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if raw[:1] in (" ", "\t") and lines:
            lines[-1] += raw[1:]
        else:
            lines.append(raw)
    return lines

def unescape(v):
    return (v.replace("\\n", "\n").replace("\\,", ",")
             .replace("\\;", ";").replace("\\\\", "\\"))

def parse_events(text):
    """Return list of dicts of raw VEVENT properties (values keep params)."""
    events, cur = [], None
    for line in unfold(text):
        if line == "BEGIN:VEVENT":
            cur = {}
        elif line == "END:VEVENT":
            if cur is not None:
                events.append(cur)
            cur = None
        elif cur is not None and ":" in line:
            head, val = line.split(":", 1)
            parts = head.split(";")
            name = parts[0].upper()
            params = {}
            for p in parts[1:]:
                if "=" in p:
                    k, v = p.split("=", 1)
                    params[k.upper()] = v
            cur.setdefault(name, []).append((params, val))
    return events

def parse_dt(params, val):
    """-> (datetime|date, is_all_day). Naive values are read as JST."""
    if params.get("VALUE") == "DATE" or (len(val) == 8 and val.isdigit()):
        return datetime.date(int(val[0:4]), int(val[4:6]), int(val[6:8])), True
    v = val.strip()
    if v.endswith("Z"):
        dt = datetime.datetime.strptime(v, "%Y%m%dT%H%M%SZ").replace(tzinfo=datetime.timezone.utc)
    else:
        dt = datetime.datetime.strptime(v, "%Y%m%dT%H%M%S")
        tzid = params.get("TZID")
        if tzid:
            try:
                dt = dt.replace(tzinfo=ZoneInfo(tzid))
            except Exception:
                dt = dt.replace(tzinfo=JST)
        else:
            dt = dt.replace(tzinfo=JST)
    return dt, False

def expand(ev, win_start, win_end):
    """Yield (start, end, all_day) occurrences of one VEVENT inside the window.
    start/end are aware datetimes in JST for timed events, dates for all-day."""
    if "DTSTART" not in ev:
        return
    sp, sv = ev["DTSTART"][0]
    start0, all_day = parse_dt(sp, sv)
    if "DTEND" in ev:
        ep, evv = ev["DTEND"][0]
        end0, _ = parse_dt(ep, evv)
    elif "DURATION" in ev:
        end0 = start0  # rare; treat as instantaneous
    elif all_day:
        end0 = start0 + datetime.timedelta(days=1)
    else:
        end0 = start0
    if all_day:
        dur = end0 - start0
        start0 = datetime.datetime.combine(start0, datetime.time.min, JST)
        end0 = start0 + dur
    else:
        start0 = start0.astimezone(JST)
        end0 = end0.astimezone(JST)
    dur = end0 - start0

    exdates = set()
    for name in ("EXDATE",):
        for params, val in ev.get(name, []):
            for piece in val.split(","):
                if not piece.strip():
                    continue
                d, _ = parse_dt(params, piece.strip())
                if isinstance(d, datetime.date) and not isinstance(d, datetime.datetime):
                    d = datetime.datetime.combine(d, datetime.time.min, JST)
                exdates.add(d.astimezone(JST))

    occ = []
    rrule_vals = [v for _, v in ev.get("RRULE", [])]
    if rrule_vals:
        try:
            rr = drrule.rrulestr(rrule_vals[0], dtstart=start0)
            for dt in rr.between(win_start - dur, win_end, inc=True):
                if dt not in exdates:
                    occ.append(dt)
        except Exception as e:
            print("rrule failed:", e, file=sys.stderr)
            if win_start - dur <= start0 < win_end:
                occ.append(start0)
    else:
        if win_start - dur <= start0 < win_end and start0 not in exdates:
            occ.append(start0)
    for params, val in ev.get("RDATE", []):
        for piece in val.split(","):
            if not piece.strip():
                continue
            d, _ = parse_dt(params, piece.strip())
            if isinstance(d, datetime.date) and not isinstance(d, datetime.datetime):
                d = datetime.datetime.combine(d, datetime.time.min, JST)
            d = d.astimezone(JST)
            if win_start - dur <= d < win_end and d not in occ:
                occ.append(d)
    for s in sorted(occ):
        yield s, s + dur, all_day

def collect(feed_text, win_start, win_end):
    """Expand a whole feed, honouring RECURRENCE-ID overrides."""
    raw = parse_events(feed_text)
    overridden = set()
    for ev in raw:
        if "RECURRENCE-ID" in ev and "UID" in ev:
            params, val = ev["RECURRENCE-ID"][0]
            d, _ = parse_dt(params, val)
            if isinstance(d, datetime.date) and not isinstance(d, datetime.datetime):
                d = datetime.datetime.combine(d, datetime.time.min, JST)
            overridden.add((ev["UID"][0][1], d.astimezone(JST)))
    out = []
    for ev in raw:
        uid = ev["UID"][0][1] if "UID" in ev else ""
        is_override = "RECURRENCE-ID" in ev
        title = unescape(ev["SUMMARY"][0][1]) if "SUMMARY" in ev else ""
        loc = unescape(ev["LOCATION"][0][1]) if "LOCATION" in ev else ""
        for s, e, all_day in expand(ev, win_start, win_end):
            if not is_override and (uid, s) in overridden:
                continue
            out.append({"start": s, "end": e, "all_day": all_day,
                        "title": title, "location": loc})
    return out

# ------------------------------------------------------------------- main
def main():
    with open(FEEDS) as f:
        feeds = json.load(f)
    now = datetime.datetime.now(JST)
    win_start = datetime.datetime.combine(now.date(), datetime.time.min, JST)
    win_end = win_start + datetime.timedelta(days=DAYS)

    gcal_events = []
    work_occ = []
    for idx, feed in enumerate(feeds):
        occ = collect(fetch_feed(feed, idx), win_start, win_end)
        kind = feed["kind"]
        name = feed.get("name", "")
        if kind == "work":
            work_occ.extend(occ)
            continue
        if kind == "holiday":
            who = "祝日"
        elif kind == "personal":
            who = ""
        else:  # shared
            who = "香奈" if ("香奈" in name or "kana" in name.lower()) else name
        for o in occ:
            if not o["title"]:
                continue
            if o["all_day"]:
                d = o["start"].strftime("%Y-%m-%d"); t = ""
            else:
                d = o["start"].strftime("%Y-%m-%d"); t = o["start"].strftime("%H:%M")
            ev = {"d": d, "t": t, "title": o["title"], "who": who, "src": "gcal"}
            multi = o["all_day"] and (o["end"] - o["start"]).days > 1
            if multi or "出張" in o["title"] or "ホテル" in o["title"] or o["title"].startswith("Stay"):
                ev["trip"] = True
            gcal_events.append(ev)

    # --- work-copy calendar: per-day summary only (same rules as sync.py) ---
    by_day = {}
    for o in work_occ:
        if o["all_day"]:
            days = []
            cur = o["start"].date()
            while cur < o["end"].date():
                days.append(cur.isoformat()); cur += datetime.timedelta(days=1)
            st = None; et = None
        else:
            st = o["start"]; et = o["end"]
            days = [st.strftime("%Y-%m-%d")]
        for d in days:
            rec = by_day.setdefault(d, {"n": 0, "first": None, "last": None, "items": []})
            rec["n"] += 1
            rec["items"].append({"title": o["title"], "allDay": o["all_day"],
                                 "start": st.strftime("%H:%M") if st else "",
                                 "location": o["location"]})
            if st:
                if rec["first"] is None or st < rec["first"]: rec["first"] = st
                if rec["last"] is None or et > rec["last"]: rec["last"] = et

    def short_head(it):
        t = it["title"]
        if t.startswith("Stay at") or "ホテル" in t:
            return "清水・宿泊" if ("清水" in t or "清水" in it["location"]) else "宿泊"
        t = t.split("＠")[0].split("（")[0].split("(")[0].strip()
        return t[:8] if t else "仕事"

    work_events = []
    KEYWORDS = ("現場", "出張", "移動", "訪問", "来訪", "来客", "来社", "Stay", "stay", "Field", "宿泊", "ホテル", "実証")
    for d in sorted(by_day):
        rec = by_day[d]
        items = rec["items"]
        picked = []
        used = set()
        def add(i, label):
            if i not in used and len(picked) < 3:
                used.add(i); picked.append((items[i]["start"] or "00:00", label, i))
        if rec["n"] <= 3:
            for i, it in enumerate(items):
                lab = it["title"] + ("（" + it["location"] + "）" if it["location"] else "") if it["allDay"] else it["start"] + " " + it["title"] + ("＠" + it["location"] if it["location"] else "")
                add(i, lab)
        for i, it in enumerate(items):
            if it["allDay"]:
                lab = it["title"] + ("（" + it["location"] + "）" if it["location"] else "")
                add(i, lab)
        for i, it in enumerate(items):
            if it["allDay"]: continue
            loc = it["location"]
            if loc and "東日本橋" not in loc and "Teams" not in loc and "Zoom" not in loc and "zoom" not in loc:
                add(i, it["start"] + " " + it["title"] + "＠" + loc)
        for i, it in enumerate(items):
            if it["allDay"]: continue
            if any(k in it["title"] for k in KEYWORDS):
                add(i, it["start"] + " " + it["title"] + ("＠" + it["location"] if it["location"] and "東日本橋" not in it["location"] else ""))
        rest = rec["n"] - len(used)
        picked.sort()
        sub = " ・ ".join(lab for _, lab, _ in picked)
        if rest > 0:
            sub = (sub + " ・ " if sub else "") + "ほか" + str(rest) + "件"
        head = "仕事"
        for _, _, i in picked:
            it = items[i]
            if ("Field" in it["title"] or "現場" in it["title"] or "出張" in it["title"]
                    or (it["allDay"] and "ホテル" not in it["title"] and not it["title"].startswith("Stay"))):
                head = short_head(it); break
        if head == "仕事":
            for _, _, i in picked:
                h = short_head(items[i])
                if h in ("宿泊", "清水・宿泊"):
                    head = h; break
        if head == "仕事" and picked:
            head = short_head(items[picked[0][2]])
        if rec["first"]:
            title = f"仕事 {rec['n']}件（{rec['first'].strftime('%H:%M')}〜{rec['last'].strftime('%H:%M')}）"
            t = rec["first"].strftime("%H:%M")
        else:
            title = f"仕事 {rec['n']}件（終日）"
            t = ""
        trip = any(it["title"].startswith("Stay") or "ホテル" in it["title"] or "出張" in it["title"] for it in items)
        work_events.append({"d": d, "t": t, "title": title, "who": "仕事", "src": "work", "sub": sub, "head": head, "trip": trip})

    i = 0
    while i < len(work_events):
        j = i
        while (j + 1 < len(work_events)
               and work_events[j + 1]["head"] == work_events[i]["head"]
               and work_events[i]["head"] not in ("仕事",)
               and (datetime.date.fromisoformat(work_events[j + 1]["d"]) - datetime.date.fromisoformat(work_events[j]["d"])).days == 1):
            j += 1
        if j > i:
            for k in range(i, j + 1):
                work_events[k]["span"] = "s" if k == i else ("e" if k == j else "m")
        i = j + 1

    with open(DATA) as f:
        data = json.load(f)
    manual = [e for e in data.get("events", []) if e.get("src") not in ("gcal", "work")]
    data["events"] = sorted(manual + gcal_events + work_events, key=lambda e: (e["d"], e.get("t", "")))
    data["updated"] = datetime.datetime.now(JST).strftime("%Y-%m-%d %H:%M")
    with open(DATA, "w") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    print("events total:", len(data["events"]), "(gcal:", len(gcal_events),
          ", work-days:", len(work_events), ", manual:", len(manual), ")")

if __name__ == "__main__":
    main()

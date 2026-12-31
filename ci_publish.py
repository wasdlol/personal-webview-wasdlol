#!/usr/bin/env python3
"""GitHub Actions publish step for the fridge dashboard.

Runs after sync_ics.py inside the checked-out repository. Mirrors the
change-detection of autosync.py: commit data-8f3kq.json only when its
content changed (ignoring the `updated` timestamp), or when the last
published `updated` is more than ~20 minutes old (heartbeat, so the
fridge can prove liveness). Pushes to main unless CI_PUBLISH_NOPUSH=1.
"""
import json, os, subprocess, sys, datetime

JST = datetime.timezone(datetime.timedelta(hours=9))
DATA = "data-8f3kq.json"


def run(cmd, **kw):
    return subprocess.run(cmd, capture_output=True, text=True, timeout=120, **kw)


def content(blob):
    d = json.loads(blob)
    d.pop("updated", None)
    return d


def main():
    head = run(["git", "show", f"HEAD:{DATA}"])
    with open(DATA) as f:
        new_raw = f.read()
    changed = True
    if head.returncode == 0:
        try:
            changed = content(head.stdout) != content(new_raw)
            if not changed:
                prev = json.loads(head.stdout).get("updated", "")
                prev_dt = datetime.datetime.strptime(prev, "%Y-%m-%d %H:%M").replace(tzinfo=JST)
                if (datetime.datetime.now(JST) - prev_dt).total_seconds() <= 20 * 60:
                    run(["git", "checkout", "--", DATA])
                    print("no change; heartbeat still fresh — nothing to publish")
                    return 0
                print("content unchanged but heartbeat stale — republishing")
        except Exception as e:
            print("compare failed, publishing anyway:", e)
    run(["git", "config", "user.name", "github-actions[bot]"])
    run(["git", "config", "user.email", "41898282+github-actions[bot]@users.noreply.github.com"])
    run(["git", "add", DATA])
    c = run(["git", "commit", "-q", "-m", "fridge sync (actions)"])
    if c.returncode != 0:
        print("commit failed:", c.stdout[-200:], c.stderr[-200:])
        return 1
    if os.environ.get("CI_PUBLISH_NOPUSH") == "1":
        print("committed locally (push skipped by CI_PUBLISH_NOPUSH)")
        return 0
    p = run(["git", "push", "origin", "HEAD:main"])
    if p.returncode != 0:
        print("push failed:", p.stdout[-200:], p.stderr[-200:])
        return 1
    print("published")
    return 0


if __name__ == "__main__":
    sys.exit(main())

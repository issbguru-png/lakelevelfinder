"""Open or update one GitHub Issue per alert label (plan §8.7).

  python3 pipeline/notify.py                    read data/alerts.json and file issues
  python3 pipeline/notify.py --workflow-failed  file a 'workflow-failed' issue
Labels: feed-down, schema-change, count-mismatch, range-reject, jump-held, datum-mismatch, override-expired,
accuracy-mismatch, workflow-failed. Uses GITHUB_TOKEN + GITHUB_REPOSITORY (set in Actions); without them it
only prints, e.g. on the Mac. Alerts are strings "label: text".
The same alert (its text with the numbers taken out) is posted at most once per REPEAT_HOURS; the times are kept
in data/notify-state.json (committed with the data). workflow-failed is never held back.
"""
import datetime as dt
import json
import os
import re
import sys
import urllib.parse
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from pipeline import common  # noqa: E402

API = "https://api.github.com"
LABELS = ("feed-down", "schema-change", "count-mismatch", "range-reject", "jump-held", "datum-mismatch",
          "override-expired", "accuracy-mismatch", "workflow-failed")
REPEAT_HOURS = 24


def alert_key(a):
    """An alert's identity without the readings and times that change every run."""
    return re.sub(r"[-+]?\d[\d.:TZ+-]*", "#", a).strip()


def fresh_only(alerts, state, now, hours=REPEAT_HOURS):
    """Alerts not posted in the last `hours`; updates state {key: iso time} and drops keys older than a week."""
    out = []
    for a in alerts:
        k = alert_key(a)
        last = state.get(k)
        if last and now - dt.datetime.fromisoformat(last) < dt.timedelta(hours=hours):
            continue
        state[k] = now.isoformat(timespec="seconds")
        out.append(a)
    for k in [k for k, t in state.items() if now - dt.datetime.fromisoformat(t) > dt.timedelta(days=7)]:
        del state[k]
    return out


def gh(method, path, body=None):
    req = urllib.request.Request(API + path, method=method, data=json.dumps(body).encode() if body else None,
                                 headers={"Authorization": f"Bearer {os.environ['GITHUB_TOKEN']}",
                                          "Accept": "application/vnd.github+json",
                                          "User-Agent": "lakelevelfinder-notify"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b"null")


def file_issue(label, lines):
    repo = os.environ.get("GITHUB_REPOSITORY")
    if not (repo and os.environ.get("GITHUB_TOKEN")):
        print(f"[notify] {label}: " + " | ".join(lines))
        return False
    text = "\n".join(f"- {x}" for x in lines)
    found = gh("GET", f"/repos/{repo}/issues?state=open&labels={urllib.parse.quote(label)}&per_page=5")
    if found:
        gh("POST", f"/repos/{repo}/issues/{found[0]['number']}/comments", {"body": text})
    else:
        gh("POST", f"/repos/{repo}/issues", {"title": f"[{label}] pipeline alert", "body": text, "labels": [label]})
    return True


def group(alerts):
    """{label: [alert, ...]}; an alert with an unknown label is filed under schema-change."""
    by = {}
    for a in alerts:
        label = a.partition(":")[0].strip()
        by.setdefault(label if label in LABELS else "schema-change", []).append(a)
    return by


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if "--workflow-failed" in argv:
        run = (os.environ.get("GITHUB_SERVER_URL", "") + "/" + os.environ.get("GITHUB_REPOSITORY", "")
               + "/actions/runs/" + os.environ.get("GITHUB_RUN_ID", ""))
        file_issue("workflow-failed", [f"Pipeline run failed: {run}"])
        return 0
    alerts = (common.load_json(common.DATA / "alerts.json", {}) or {}).get("alerts", [])
    sp = common.DATA / "notify-state.json"
    state = common.load_json(sp, {}) or {}
    now = dt.datetime.now(dt.timezone.utc).replace(microsecond=0)
    new = fresh_only(alerts, state, now)
    if len(new) < len(alerts):
        print(f"[notify] {len(alerts) - len(new)} alert(s) already posted in the last {REPEAT_HOURS} h")
    for label, lines in group(new).items():
        file_issue(label, lines)
    common.save_json(sp, state)
    return 0


if __name__ == "__main__":
    sys.exit(main())

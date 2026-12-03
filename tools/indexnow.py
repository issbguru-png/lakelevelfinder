"""Tell IndexNow (Bing, Yandex, Seznam, Naver) which pages changed, from the built sitemaps.

  python3 tools/indexnow.py                 ping pages whose sitemap lastmod is within the last 48 hours
  python3 tools/indexnow.py --hours 720     a wider window (first run / catch-up)
  python3 tools/indexnow.py --dry-run       list the URLs, send nothing

The key is public by design: dist/<key>.txt (copied from src/static/) proves we own the host. Run after deploy, so the
search engines fetch the live pages. One POST of up to 10,000 URLs to api.indexnow.org.
"""
import argparse
import datetime as dt
import json
import re
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DIST = ROOT / "dist"
SITE = json.loads((ROOT / "src" / "site.json").read_text(encoding="utf-8"))
UA = "LakeLevelFinder/1.0 (+https://lakelevelfinder.com/about/)"


def changed_urls(hours):
    since = dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=hours)
    urls = []
    for sm in sorted(DIST.glob("sitemap-*.xml")):
        for loc, lm in re.findall(r"<loc>([^<]+)</loc>(?:<lastmod>([^<]+)</lastmod>)?", sm.read_text(encoding="utf-8")):
            if not lm:
                continue
            t = dt.datetime.fromisoformat(lm.replace("Z", "+00:00"))
            if t.tzinfo is None:
                t = t.replace(tzinfo=dt.timezone.utc)
            if t >= since:
                urls.append(loc)
    return urls


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--hours", type=float, default=48)
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()
    key = SITE.get("indexnow_key")
    host = SITE["domain"]
    if not key or not (DIST / f"{key}.txt").exists():
        sys.exit("indexnow: key missing (src/site.json indexnow_key and src/static/<key>.txt)")
    urls = changed_urls(a.hours)[:10000]
    print(f"indexnow: {len(urls)} changed URL(s) in the last {a.hours:g} h")
    if not urls or a.dry_run:
        for u in urls[:20]:
            print("  " + u)
        return
    body = json.dumps({"host": host, "key": key, "keyLocation": f"https://{host}/{key}.txt", "urlList": urls}).encode()
    req = urllib.request.Request("https://api.indexnow.org/indexnow", data=body, method="POST",
                                 headers={"Content-Type": "application/json; charset=utf-8", "User-Agent": UA})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            print(f"indexnow: HTTP {r.status}")
    except urllib.error.HTTPError as e:      # 202 = accepted; 4xx is logged, never fails the update run
        print(f"indexnow: HTTP {e.code} {e.read()[:200]!r}")
    except OSError as e:
        print(f"indexnow: request failed: {e}")


if __name__ == "__main__":
    main()

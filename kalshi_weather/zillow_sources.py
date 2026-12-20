"""Watch for Zillow's new monthly numbers in public sources, and record when each first shows them.

READ-ONLY. Public files and news feeds only; nothing is traded.

Every 5 minutes (news feeds too; GDELT every 15), from 6 PM ET on January 5 to noon ET on January 18,
writing to data/live/zillow_sources/<until month>/:

Zillow Research data files (files.zillowstatic.com): the ZHVI files for the regions and home types
  Kalshi's Zillow markets name (FILES). Only the first 8 KB is read: the header row of months, plus the
  Last-Modified and ETag headers.
    files.csv            one line per file per check
    file_events.json     per file: the first time we saw a change of ETag or Last-Modified, and the first
                         time we saw a newer month column, with the previous values
    extracts/            when a file changes, it is downloaded once in the background and only the rows
                         for the markets' Zillow region IDs are kept (<file>__<UTC time>.csv.gz)
News: Bing News RSS searches (BING_QUERIES) and the GDELT news index (often refuses: errors are logged).
    news.csv             every check: source, query, status, items, new items
    news_items.json      per article (keyed by headline and outlet): title, link, outlet, stated time, first seen by us, whether the
                         title or summary mentions December or a dollar figure. Articles listed at the
                         first check are the baseline (present_at_start).

Not covered, because they refuse automated requests (HTTP 403): zillow.com's home-value pages, the
Zillow Research data page and the research blog. Google News is excluded by its robots.txt.

"First seen" is late by up to one check interval plus any cache in front of the source.

    python -m kalshi_weather.zillow_sources --from 2027-01-05T18:00 --until 2027-01-18T12:00   # ET
"""

from __future__ import annotations

import argparse
import csv
import gzip
import html
import io
import json
import logging
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from urllib.parse import parse_qs, quote_plus, urlparse

import requests

from kalshi_weather.live_logger import iso, utcnow
from kalshi_weather.zillow_burst import ET, UA, append_csv, et_time, keep_awake

BASE = "https://files.zillowstatic.com/research/public_csvs/zhvi/"
FILES = [f"{g}_zhvi_uc_{t}.csv" for g in ("Metro", "State", "City", "Neighborhood")
         for t in ("sfr_sm_sa_month", "sfr_month", "sfr_tier_0.33_0.67_sm_sa_month", "sfr_tier_0.33_0.67_month")] + \
        [f"City_zhvi_uc_{t}.csv" for t in ("condo_sm_sa_month", "condo_month",
                                            "condo_tier_0.33_0.67_sm_sa_month", "condo_tier_0.33_0.67_month")]
BING_QUERIES = ['Zillow "home values"', 'Zillow "home value index"', 'Zillow "market report"', "Zillow December home prices"]
GDELT_QUERY = 'zillow ("home values" OR "home value index" OR "market report")'
EVERY, GDELT_EVERY = 300, 900
HEAD_BYTES = 8192
DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
FILE_COLUMNS = ["checked_utc", "file", "status", "last_modified", "etag", "size", "latest_month", "error"]
NEWS_COLUMNS = ["checked_utc", "source", "query", "status", "items", "new", "error"]

log = logging.getLogger("kalshi_weather.zillow_sources")


def load_json(path: Path, default):
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else default


def save_json(path: Path, obj) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(obj, indent=1), encoding="utf-8")
    tmp.replace(path)


def region_ids(regular: Path) -> set[str]:
    """Zillow region IDs named in the rules of the open markets (newest daily listing)."""
    ids = set()
    for p in sorted((regular / "static").glob("*.json.gz"))[-1:]:
        with gzip.open(p, "rt", encoding="utf-8") as f:
            for ms in json.load(f)["series"].values():
                ids |= {m for x in ms for m in re.findall(r"region ID (\d+)", x.get("rules_primary", ""))}
    return ids


# ------------------------------------------------------------------ files

def latest_month(head: bytes) -> str | None:
    line = head.split(b"\n", 1)
    if len(line) < 2:
        return None                                  # header longer than what we read
    cols = [c.strip().strip('"') for c in line[0].decode("utf-8", "replace").split(",")]
    dates = [c for c in cols if DATE.match(c)]
    return max(dates) if dates else None


class Files:
    def __init__(self, out: Path, regular: Path, http=None):
        self.out, self.regular = out, regular
        self.http = http or requests.Session()
        self.http.headers["User-Agent"] = UA
        self.events_path = out / "file_events.json"
        self.events = load_json(self.events_path, {})
        self.extracting: set[str] = set()

    def check(self, name: str, now: datetime) -> None:
        row = dict.fromkeys(FILE_COLUMNS, "") | {"checked_utc": iso(now), "file": name}
        try:
            r = self.http.get(BASE + name, headers={"Range": f"bytes=0-{HEAD_BYTES - 1}"}, timeout=30)
            row |= {"status": r.status_code, "last_modified": r.headers.get("Last-Modified", ""),
                    "etag": r.headers.get("ETag", ""), "size": r.headers.get("Content-Range", "").rpartition("/")[2]}
            r.raise_for_status()
            row["latest_month"] = latest_month(r.content) or ""
            if not row["latest_month"]:
                raise RuntimeError("no month columns found in the first 8 KB")
        except Exception as e:  # noqa: BLE001 - recorded, next check tries again
            row["error"] = str(e)[:300]
        append_csv(self.out / "files.csv", FILE_COLUMNS, row)
        if row["error"]:
            return
        ev = self.events.setdefault(name, {"baseline": {k: row[k] for k in ("last_modified", "etag", "latest_month")},
                                           "baseline_utc": iso(now), "changes": []})
        last = ev["changes"][-1]["now"] if ev["changes"] else ev["baseline"]
        cur = {k: row[k] for k in ("last_modified", "etag", "latest_month")}
        if cur != last:
            change = {"first_seen_utc": iso(now), "before": last, "now": cur,
                      "new_month": cur["latest_month"] > last["latest_month"]}
            ev["changes"].append(change)
            log.info("FILE CHANGED %s: %s", name, change)
            if name not in self.extracting:
                self.extracting.add(name)
                threading.Thread(target=self.extract, args=(name, now), daemon=True).start()
        save_json(self.events_path, self.events)

    def extract(self, name: str, seen: datetime) -> None:
        """Download the file once and keep the header and the rows for the markets' regions."""
        try:
            ids = region_ids(self.regular)
            with self.http.get(BASE + name, stream=True, timeout=120) as r:
                r.raise_for_status()
                lines = r.iter_lines()
                header = next(lines).decode("utf-8")
                keep = [header] + [x.decode("utf-8") for x in lines if x.split(b",", 1)[0].strip(b'"').decode() in ids]
            path = self.out / "extracts" / f"{name[:-4]}__{seen.strftime('%Y%m%dT%H%M%SZ')}.csv.gz"
            path.parent.mkdir(parents=True, exist_ok=True)
            with gzip.open(path, "wt", encoding="utf-8", newline="") as f:
                f.write("\n".join(keep) + "\n")
            log.info("extracted %d regions from %s", len(keep) - 1, name)
        except Exception:
            log.exception("extract of %s failed", name)
        finally:
            self.extracting.discard(name)


# ------------------------------------------------------------------- news

def parse_bing(text: str) -> list[dict]:
    out = []
    for item in re.findall(r"<item>(.*?)</item>", text, re.S):
        f = {k: html.unescape(m.group(1).strip()) if (m := re.search(rf"<{k}[^>]*>(.*?)</{k}>", item, re.S)) else ""
             for k in ("title", "link", "description", "pubDate", "News:Source")}
        if f["link"]:
            stated = parsedate_to_datetime(f["pubDate"]).astimezone(timezone.utc) if f["pubDate"] else None
            real = parse_qs(urlparse(f["link"]).query).get("url", [f["link"]])[0]    # Bing wraps it in a click link
            out.append({"title": f["title"], "link": real, "summary": re.sub(r"<[^>]+>", "", f["description"]),
                        "outlet": f["News:Source"], "stated_utc": iso(stated) if stated else ""})
    return out


def parse_gdelt(text: str) -> list[dict]:
    out = []
    for a in json.loads(text).get("articles", []):
        stated = datetime.strptime(a["seendate"], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
        out.append({"title": a.get("title", ""), "link": a["url"], "summary": "", "outlet": a.get("domain", ""),
                    "stated_utc": iso(stated)})
    return out


def story_key(it: dict) -> str:
    """Bing's links change between requests, so a story is its headline and outlet."""
    return re.sub(r"\W+", " ", f"{it['title']}|{it['outlet']}").strip().lower()


def bing_url(q: str) -> str:
    return f"https://www.bing.com/news/search?q={quote_plus(q)}&format=rss"


def gdelt_url(q: str) -> str:
    return ("https://api.gdeltproject.org/api/v2/doc/doc?mode=artlist&format=json&maxrecords=75&timespan=1d"
            f"&sort=datedesc&query={quote_plus(q)}")


class News:
    def __init__(self, out: Path, http=None):
        self.out = out
        self.http = http or requests.Session()
        self.http.headers["User-Agent"] = UA
        self.path = out / "news_items.json"
        self.state = load_json(self.path, {"checked": [], "items": {}})

    def check(self, source: str, query: str, now: datetime) -> int:
        url, parse = (bing_url(query), parse_bing) if source == "bing" else (gdelt_url(query), parse_gdelt)
        row = dict.fromkeys(NEWS_COLUMNS, "") | {"checked_utc": iso(now), "source": source, "query": query}
        new = 0
        try:
            r = self.http.get(url, timeout=30)
            row["status"] = r.status_code
            r.raise_for_status()
            items = parse(r.text)
            key = f"{source}|{query}"
            first = key not in self.state["checked"]
            for it in items:
                key_ = story_key(it)
                if key_ in self.state["items"]:
                    continue
                text = f"{it['title']} {it['summary']}"
                self.state["items"][key_] = {
                    **it, "source": source, "query": query, "first_seen_utc": iso(now), "present_at_start": first,
                    "mentions_december": bool(re.search(r"\bDec(ember|\.)?\b", text)),
                    "has_dollar_figure": bool(re.search(r"\$\s?\d", text))}
                new += not first
                if not first:
                    log.info("NEW STORY via %s: %s (%s, stated %s)", source, it["title"], it["outlet"], it["stated_utc"])
            if first:
                self.state["checked"].append(key)
            row |= {"items": len(items), "new": new}
            save_json(self.path, self.state)
        except Exception as e:  # noqa: BLE001 - recorded, next check tries again
            row["error"] = str(e)[:300]
        append_csv(self.out / "news.csv", NEWS_COLUMNS, row)
        return new


# -------------------------------------------------------------------- run

def run(out: Path, regular: Path, until: float) -> None:
    files, news = Files(out, regular), News(out)
    last_gdelt = 0.0
    while time.time() < until:
        started = time.time()
        for name in FILES:
            files.check(name, utcnow())
            time.sleep(0.5)
        for q in BING_QUERIES:
            news.check("bing", q, utcnow())
            time.sleep(2)
        if time.time() - last_gdelt >= GDELT_EVERY:
            last_gdelt = time.time()
            news.check("gdelt", GDELT_QUERY, utcnow())
        time.sleep(max(0.0, min(EVERY - (time.time() - started), until - time.time())))


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--from", dest="start", type=et_time, required=True, help="ET, e.g. 2027-01-05T18:00")
    p.add_argument("--until", type=et_time, required=True, help="ET, e.g. 2027-01-18T12:00")
    p.add_argument("--out-dir", type=Path, default=Path("data/live/zillow_sources"))
    p.add_argument("--regular-dir", type=Path, default=Path("data/live/zillow"))
    p.add_argument("--log-file", type=Path, default=Path("logs/zillow_sources.log"))
    a = p.parse_args(argv)
    if not a.start <= datetime.now(ET) < a.until:
        return 0
    a.log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(a.log_file, encoding="utf-8")]
    if sys.stderr is not None:
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    out = a.out_dir / a.until.strftime("%Y-%m")
    out.mkdir(parents=True, exist_ok=True)
    log.info("watching sources into %s until %s", out, a.until)
    keep_awake(True)
    try:
        run(out, a.regular_dir, a.until.timestamp())
    finally:
        keep_awake(False)
    return 0


if __name__ == "__main__":
    sys.exit(main())

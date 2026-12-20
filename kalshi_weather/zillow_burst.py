"""Record Zillow markets every minute around a Zillow press release, and time the release.

PAPER ANALYSIS ONLY, READ-ONLY: public market data and public press pages; never order endpoints.

Built for the release expected 2027-01-06: the scheduled task (scripts/install_zillow_burst_task.ps1)
runs it from 18:00 ET on January 5 to 12:00 ET on January 6. Two independent loops write to
data/live/zillow_burst/<date of --until>/ (backed up hourly with the rest of data/live):

Markets, every minute at :20 (clear of the 15-minute loggers, which start on the minute)
  snapshots/YYYYMMDDTHHMMSSZ.json.gz   quotes and full order books (bids only: a NO bid at p is
                                       a YES ask at 1 - p), with the UTC fetch time of each batch
  runs.csv                             one line per snapshot; check it for gaps and errors
  Tickers come from the newest 15-minute zillow_logger snapshot, so new strikes are picked up.

Press release, every 2 minutes, from four pages (caches measured 2026-12-20):
  prn_all     PR Newswire's list of every release, newest 100; at most about 2 minutes old
  prn_public  the same for public companies; about 5 minutes
  prn_zillow  PR Newswire's Zillow page; was up to 18 minutes old
  rss         Zillow's own press feed; was up to 10 minutes old
  The first two cover all companies. Zillow's market-report headline and snippet need not say
  "Zillow" (December's didn't), so cards are picked by housing words, then opened, and kept only
  if the page says "SOURCE Zillow".
  press/polls.csv         every check: time, HTTP status, cache age, number of releases listed
  press/first_seen.json   per source and release: its stated time, when we first saw it, the last
                          check that did not list it, the saved files, and is_market_report
  press/*.html, *.txt     the release itself, raw and as plain text
  Releases already listed at a source's first check are marked present_at_start, and saved only if
  stated to be less than 3 days old.

PR Newswire states the release time to the minute. Use that as the publication time, and first_seen
(late by up to 2 minutes plus the cache age) as the check on it.

    python -m kalshi_weather.zillow_burst --from 2027-01-05T18:00 --until 2027-01-06T12:00   # ET
"""

from __future__ import annotations

import argparse
import csv
import ctypes
import gzip
import html
import json
import logging
import re
import sys
import threading
import time
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import requests

from kalshi_weather import zillow_logger
from kalshi_weather.history import KalshiClient
from kalshi_weather.live_logger import iso, utcnow
from kalshi_weather.zillow_logger import MARKET_FIELDS

ET = ZoneInfo("America/New_York")
UA = "kalshi-weather-paper-bot/0.1 (research; read-only)"
BATCH = 100
MARKET_EVERY, MARKET_OFFSET = 60, 20
PRESS_EVERY = 120
STALE_TICKERS = timedelta(minutes=40)
PRN = "https://www.prnewswire.com"
SOURCES = {"prn_all": PRN + "/news-releases/news-releases-list/?page=1&pagesize=100",
           "prn_public": PRN + "/news-releases/all-public-company-news/?page=1&pagesize=100",
           "prn_zillow": PRN + "/news/zillow/",
           "rss": "https://zillow.mediaroom.com/press-releases?pagetemplate=rss"}
RUNS_COLUMNS = ["run_started_utc", "run_finished_utc", "snapshot", "markets", "orderbooks", "errors"]
POLL_COLUMNS = ["checked_utc", "source", "status", "cache_age_s", "last_modified", "releases", "new", "error"]

log = logging.getLogger("kalshi_weather.zillow_burst")


def append_csv(path: Path, columns: list[str], row: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        if new:
            w.writeheader()
        w.writerow(row)


# ---------------------------------------------------------------- markets

def latest_tickers(regular: Path) -> tuple[list[str], datetime | None]:
    """Tickers in the newest 15-minute snapshot, and when it was taken."""
    for p in sorted(regular.glob("20*/*.json.gz"), reverse=True)[:5]:
        try:
            with gzip.open(p, "rt", encoding="utf-8") as f:
                tickers = [m["ticker"] for m in json.load(f)["markets"]]
        except (OSError, EOFError, ValueError):      # still being written
            continue
        if tickers:
            return tickers, datetime.strptime(p.name[:16], "%Y%m%dT%H%M%SZ").replace(tzinfo=timezone.utc)
    return [], None


def snapshot(client, tickers: list[str], out: Path, note: str = "") -> dict:
    started, errors = utcnow(), [note] if note else []
    markets, books = [], {}
    for i in range(0, len(tickers), BATCH):
        chunk = tickers[i:i + BATCH]
        try:
            at = iso(utcnow())
            got = client.get("/markets", {"tickers": ",".join(chunk), "limit": 1000}).get("markets", [])
            markets += [{**{k: m.get(k) for k in MARKET_FIELDS}, "fetched_at_utc": at} for m in got]
            at = iso(utcnow())
            for b in client.get("/markets/orderbooks", [("tickers", t) for t in chunk]).get("orderbooks", []):
                books[b["ticker"]] = {"fetched_at_utc": at, "orderbook_fp": b.get("orderbook_fp")}
        except Exception as e:  # noqa: BLE001 - recorded, the rest of the snapshot carries on
            errors.append(f"batch {i}: {e}")
    if not errors and not len(markets) == len(books) == len(tickers):
        errors.append(f"asked {len(tickers)}, got {len(markets)} markets and {len(books)} books")
    finished = utcnow()
    path = out / "snapshots" / (started.strftime("%Y%m%dT%H%M%SZ") + ".json.gz")
    path.parent.mkdir(parents=True, exist_ok=True)
    with gzip.open(path, "wt", encoding="utf-8") as f:
        json.dump({"run_started_utc": iso(started), "run_finished_utc": iso(finished), "read_only": True,
                   "markets": markets, "orderbooks": books, "errors": errors}, f)
    row = {"run_started_utc": iso(started), "run_finished_utc": iso(finished), "snapshot": path.name,
           "markets": len(markets), "orderbooks": len(books), "errors": " | ".join(errors)}
    append_csv(out / "runs.csv", RUNS_COLUMNS, row)
    return row


def market_loop(out: Path, regular: Path, until: float) -> None:
    client = KalshiClient(min_interval=0.35)
    relisted = 0.0
    while True:
        wait = MARKET_EVERY - (time.time() - MARKET_OFFSET) % MARKET_EVERY
        if time.time() + wait >= until:
            return
        time.sleep(wait)
        try:
            tickers, at = latest_tickers(regular)
            stale = at is None or utcnow() - at > STALE_TICKERS
            if stale and time.time() - relisted > 900:
                relisted = time.time()
                zillow_logger.run(regular)           # the 15-minute logger is not running: list them here
                tickers, at = latest_tickers(regular)
                stale = False
            snapshot(client, tickers, out, f"ticker list from {at}" if stale else "")
        except Exception:
            log.exception("market snapshot failed")


# ----------------------------------------------------------------- press

HOUSING = re.compile(r"zillow|\bhom(e|es|eowners?|ebuyers?)\b|housing|listings|rent(s|al|ers?)?\b|mortgage", re.I)


def parse_prn(text: str, now: datetime | None = None) -> dict[str, dict]:
    """PR Newswire cards. Today's say '08:00 ET', older ones 'Dec 14, 2026, 08:00 ET'."""
    out = {}
    now = now or datetime.now(ET)
    for card in re.split(r'(?=<div class="[^"]*\bnewsCards\b)', text)[1:]:
        link = re.search(r'href="(/news-releases/[^"]+-\d{6,}\.html)"', card)
        when = re.search(r"<small>\s*(?:([A-Z][a-z]{2} \d{1,2}, \d{4}), )?(\d{2}:\d{2}) ET\s*</small>(.*?)</h3>",
                         card, re.S)
        if link and when:
            day = when.group(1) or now.strftime("%b %d, %Y")
            stated = datetime.strptime(f"{day} {when.group(2)}", "%b %d, %Y %H:%M").replace(tzinfo=ET)
            if not when.group(1) and stated > now + timedelta(minutes=30):
                stated -= timedelta(days=1)          # a copy cached before midnight
            out[PRN + link.group(1)] = {"title": to_text(when.group(3)), "stated": stated,
                                        "candidate": bool(HOUSING.search(to_text(card)))}
    return out


def parse_rss(text: str) -> dict[str, dict]:
    out = {}
    for item in re.findall(r"<item>(.*?)</item>", text, re.S):
        f = {k: html.unescape(m.group(1).strip()) if (m := re.search(rf"<{k}>(.*?)</{k}>", item, re.S)) else ""
             for k in ("title", "link", "pubDate")}
        if f["link"]:
            out[f["link"]] = {"title": f["title"], "stated": parsedate_to_datetime(f["pubDate"]),
                              "candidate": True}
    return out


PARSERS = {"rss": parse_rss}                          # every other source is PR Newswire


def to_text(page: str) -> str:
    page = re.sub(r"(?is)<(script|style)\b.*?</\1>", " ", page)
    page = re.sub(r"(?i)</(tr|p|div|h\d|li)>|<br\s*/?>", "\n", page)
    page = html.unescape(re.sub(r"<[^>]+>", " ", page))
    return re.sub(r"\s*\n\s*", "\n", re.sub(r"[ \t\xa0]+", " ", page)).strip()


def from_zillow(text: str, source: str) -> bool:
    return source == "rss" or bool(re.search(r"SOURCE\s+Zillow", text))


def is_market_report(text: str) -> bool:
    """The monthly report with the metro table, not just any Zillow release."""
    return bool(re.search(r"Zillow\W+\w+\s+Market\s+Report", text)) and "ZHVI" in text


class Press:
    def __init__(self, out: Path, session=None):
        self.out = out / "press"
        self.out.mkdir(parents=True, exist_ok=True)
        self.state_path = self.out / "first_seen.json"
        self.state = json.loads(self.state_path.read_text(encoding="utf-8")) if self.state_path.exists() else {}
        self.http = session or requests.Session()
        self.http.headers["User-Agent"] = UA

    def save(self) -> None:
        tmp = self.state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.state, indent=1), encoding="utf-8")
        tmp.replace(self.state_path)

    def fetch_release(self, url: str, rec: dict) -> None:
        r = self.http.get(url, timeout=20)
        r.raise_for_status()
        if not from_zillow(to_text(r.text), rec["source"]):
            rec.update(wanted=False, zillow=False)
            return
        name = rec["source"] + "_" + re.sub(r"[^A-Za-z0-9]+", "-", url.rsplit("/", 1)[-1])[:90]
        text = to_text(r.text)
        (self.out / f"{name}.html").write_bytes(r.content)
        (self.out / f"{name}.txt").write_text(text, encoding="utf-8")
        rec.update(saved_utc=iso(utcnow()), file=name, zillow=True, is_market_report=is_market_report(text))
        log.info("SAVED %s: %s (stated %s, first seen %s, market report: %s)", rec["source"], rec["title"],
                 rec["stated_utc"], rec["first_seen_utc"], rec["is_market_report"])

    def poll(self, source: str) -> int:
        seen = self.state.setdefault(source, {"last_check_utc": None, "releases": {}})
        now = utcnow()
        row = dict.fromkeys(POLL_COLUMNS, "") | {"checked_utc": iso(now), "source": source}
        new = 0
        try:
            r = self.http.get(SOURCES[source], timeout=20)
            row |= {"status": r.status_code, "cache_age_s": r.headers.get("Age", ""),
                    "last_modified": r.headers.get("Last-Modified", "")}
            r.raise_for_status()
            found = PARSERS.get(source, parse_prn)(r.text)
            if not found:
                raise RuntimeError("no releases parsed; the page layout may have changed")
            first = seen["last_check_utc"] is None
            for url, f in found.items():
                if url in seen["releases"] or not f["candidate"]:
                    continue
                new += not first
                seen["releases"][url] = {
                    "source": source, "title": f["title"], "stated_utc": iso(f["stated"].astimezone(timezone.utc)),
                    "first_seen_utc": iso(now), "cache_age_s": row["cache_age_s"], "present_at_start": first,
                    "last_check_without_it_utc": seen["last_check_utc"],
                    "wanted": not first or now - f["stated"] < timedelta(days=3)}
            seen["last_check_utc"] = iso(now)
            row |= {"releases": len(found), "new": new}
        except Exception as e:  # noqa: BLE001 - recorded; next check tries again
            row["error"] = str(e)[:300]
            log.warning("%s check failed: %s", source, e)
        self.save()
        append_csv(self.out / "polls.csv", POLL_COLUMNS, row)
        for url, rec in seen["releases"].items():          # includes retries of earlier failures
            if rec["wanted"] and "file" not in rec:
                try:
                    self.fetch_release(url, rec)
                except Exception as e:  # noqa: BLE001
                    log.warning("could not save %s: %s", url, e)
        self.save()
        return new


def press_loop(out: Path, until: float) -> None:
    press = Press(out)
    while time.time() < until:
        t = time.time()
        for source in SOURCES:
            try:
                press.poll(source)
            except Exception:
                log.exception("press check failed")
        time.sleep(max(0.0, min(PRESS_EVERY - (time.time() - t), until - time.time())))


# ------------------------------------------------------------------- run

def keep_awake(on: bool) -> None:
    """Ask Windows not to idle-sleep while this runs. Closing the lid still sleeps the laptop."""
    if sys.platform == "win32":
        ctypes.windll.kernel32.SetThreadExecutionState(0x80000001 if on else 0x80000000)


def et_time(s: str) -> datetime:
    return datetime.fromisoformat(s).replace(tzinfo=ET)


def main(argv=None) -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--from", dest="start", type=et_time, required=True, help="ET, e.g. 2027-01-05T18:00")
    p.add_argument("--until", type=et_time, required=True, help="ET, e.g. 2027-01-06T12:00")
    p.add_argument("--out-dir", type=Path, default=Path("data/live/zillow_burst"))
    p.add_argument("--regular-dir", type=Path, default=Path("data/live/zillow"))
    p.add_argument("--log-file", type=Path, default=Path("logs/zillow_burst.log"))
    a = p.parse_args(argv)
    if not a.start <= datetime.now(ET) < a.until:
        return 0                                     # a late or early task start has nothing to do
    a.log_file.parent.mkdir(parents=True, exist_ok=True)
    handlers = [logging.FileHandler(a.log_file, encoding="utf-8")]
    if sys.stderr is not None:                       # None under pythonw.exe
        handlers.append(logging.StreamHandler())
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    out = a.out_dir / a.until.strftime("%Y-%m-%d")
    out.mkdir(parents=True, exist_ok=True)
    log.info("recording to %s until %s", out, a.until)
    until = a.until.timestamp()
    keep_awake(True)
    try:
        press = threading.Thread(target=press_loop, args=(out, until), daemon=True)
        press.start()
        market_loop(out, a.regular_dir, until)
        press.join(timeout=max(0.0, until - time.time()) + 60)
    finally:
        keep_awake(False)
    log.info("finished")
    return 0


if __name__ == "__main__":
    sys.exit(main())

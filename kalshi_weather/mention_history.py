"""Download every non-earnings Kalshi mention market: metadata, milestones, hourly candles.

Read-only: public market-data endpoints only, never order endpoints. No transcripts.
The earnings code is locked (earnings_gate2_lock.json), so nothing there is edited; its
helpers are only imported.

Series: category "Mentions" (or "Mentions" among `categories`), or the ticker or contract-terms
file name contains MENTION, or one of EXTRA (older one-offs filed elsewhere); minus the
earnings series of section 15 (earnings_history.is_earnings_series).

Which markets get candles (fixed 2026-12-21, before any candle was downloaded): Kalshi serves
candles for markets settled before its cutoff one market at a time, about 4 a second, so words
are sampled and events are not. Every event is kept; from each, a random CAP[family] words
(seeded by event ticker) out of those that were open 1 hour before the scheduled start (all
words if the start is unknown). Left out: parlays (MENTIONCOMBO), how-long / how-late / how-many
contracts, topic and written-comment contracts, "event does not qualify" strikes, and anything
naming an earnings call.

Outputs, in data/mentions/:
  series.json               series used, with lifetime volume
  milestones.json           all milestones in category Mentions
  meta/<series>.json.gz     settled markets (raw API fields + endpoint)
  open.json                 markets open now (status=open)
  candles/<series>.json.gz  {ticker: [[end_ts, yes_bid_close, yes_ask_close, price_close, volume], ...]}

    python -m kalshi_weather.mention_history --meta
    python -m kalshi_weather.mention_history --candles
"""

from __future__ import annotations

import argparse
import gzip
import json
import logging
import random
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from kalshi_weather.earnings_history import compact, is_earnings_series
from kalshi_weather.earnings_analysis import NOQUAL_RE, milestone_map, word_of
from kalshi_weather.gpu_history import fetch_candles_chunked
from kalshi_weather.history import fetch_settled_markets, parse_ts
from kalshi_weather.scout_calibration import fetch_batched
from kalshi_weather.series_scan import SharedClient

log = logging.getLogger("kalshi_weather.mention_history")
OUT = Path("data/mentions")
SINCE = datetime(2021, 1, 1, tzinfo=timezone.utc)
EXTRA = {"KXVANCEINGRAHAM", "KXCOMMENTSWIFTRUMP", "KXSTATEMENTCOUNTSWIFTTRUMP", "KXWHBRIEFING", "KXWHBRIEFINGEY"}

SKIP_TERMS = ("MENTIONCOMBO", "SPEAKDURATION", "EVENTLATE", "MENTIONCOUNT", "TOPICSMENTION", "COMMENT.", "WHBRIEFING")

# family -> series. Anything not listed is "politicians".
FAMILIES = {
    "trump_events": "KXTRUMPMENTION KXTRUMPMENTIONB KXPRESMENTION KXBILATERALMENTION KXCRYPTOSUMMIT KXBUSINESSROUNDTABLE "
                    "KXTRUMPZELENSKYY",  # and every KXDJT* series
    "trump_window": "",                  # every KXTRUMPSAY* series: said anywhere before a deadline
    "press_briefing": "KXSECPRESSMENTION KXLEAVITTMENTION",
    "fed": "KXFEDMENTION KXJPOWMENTION KXPOWELLMENTION KXWARSHMENTION KXFEDGOVMENTION KXWALLERMENTION KXBOWMANMENTION "
           "KXMIRANMENTION KXBARRMENTION KXECBMENTION",
    "sports": "KXNFLMENTION KXNBAMENTION KXMLBMENTION KXNCAAMENTION KXNCAABMENTION KXNHLMENTION KXWNBAMENTION KXWCMENTION "
              "KXFIGHTMENTION KXTNFMENTION KXSNFMENTION KXCFBMENTION KXWOMENTION KXWBCMENTION KXEPLMENTION KXUEFAMENTION "
              "KXATPMENTION KXSBMENTION KXMMMENTION KXMARMADUNCSDS KXGAMEDAYMENTION KXNBAFINALSMENTION KXATHLETEMENTION "
              "KXLEBRONMENTION KXNADALMENTION KXBARKLEYMENTION KXSHAQMENTION KXSASMITH KXPAULMENTION KXFURYMENTION "
              "KXINFANTINOMENTION",
    "news_tv": "KXFOXNEWSMENTION KXWORLDNEWSMENTION KXLASTWORDMENTION KXMADDOWMENTION KXPSAKIMENTION KXTHEWEEKNIGHTMENTION "
               "KXMTPMENTION KXFTNMENTION KXNEWSNATIONMENTION KXALLINMENTION KXHANNITYMENTION KXFNSMENTION KXTHEBEAT "
               "KXSPECIALREPORTMENTION KXINGRAHAMMENTION KXWATTERSMENTION KXFOXSATMENTION KXGUTFELDMENTION KX60MINMENTION "
               "KXZAKARIAMENTION KXACOOPERMENTION KXVIEWMENTION",
    "entertainment": "KXLATENIGHTMENTION KXSNLMENTION KXKIMMELMENTION KXCOLBERTMENTION KXSURVIVORMENTION KXLOVEISLMENTION "
                     "KXMRBEASTMENTION KXSWIFTMENTION KXSOUTHPARKMENTION KXAWARDMENTION KXDRAKEMENTION KXENTMENTION "
                     "KXCULTUREMENTION KXOSCARMENTION KXGLASERMENTION KXHARTMENTION KXDWTSMENTION KXDOGSHOWMENTION "
                     "KXCMAMENTION KXMINAJMENTION KXSNOOPMENTION KXBBMENTION KXROGANMENTION KXCOOPERMENTION KXDILLONMENTION "
                     "KXMAHERMENTION KXREEVESMENTION KXKARDASHIANMENTION KXFRANKLINMENTION KXPEARLMANMENTION KXZIWEMENTION "
                     "KXTHREADGUYMENTION KXGILLISESPYS KXCENAMENTION KXGREENDAYMENTION KXCANDACEMENTION",
    "business": "KXALTMANMENTION KXJENSENMENTION KXDIMONMENTION KXVLADTENEVMENTION KXARMSTRONGMENTION KXGRIFFINMENTION "
                "KXZUCKMENTION KXAPPLEMENTION KXWWDCMENTION KXTBPNMENTION KXWEFMENTION KXELONMENTION KXBENIOFFMENTION "
                "KXALTHOFFMENTION KXACKMANMENTION KXAMODEIMENTION KXFINKMENTION KXKARPMENTION KXWALESMENTION KXGOOGLMENTION "
                "KXRDDTMENTION KXABNBMENTION KXFIGMENTION KXVZMENTION KXSPCXMENTION KXSPOTMENTION KXUBERMENTION "
                "KXMSFTMENTION KXNVDAMENTION KXCATMENTION KXWMTMENTION KXCRMMENTION KXBAMENTION KXTSLAMENTION KXWDAYMENTION "
                "KXZMMENTION KXMCDMENTION KXELLISONMENTION KXBIEBERMENTION KXLUCKEYMENTION KXNADELLAMENTION KXORCLMENTION "
                "KXADBEMENTION KXSNOWMENTION KXNBISMENTION",
}
_OWNER = {s: f for f, v in FAMILIES.items() for s in v.split()}
ALL_FAMILIES = [*FAMILIES, "politicians"]
CAP = {"trump_events": 6, "trump_window": 10**6, "press_briefing": 10**6, "fed": 10**6}  # others: 4 words an event
SEED = 20261221


def family(series: str) -> str:
    if series.startswith("KXTRUMPSAY"):
        return "trump_window"
    if "DJT" in series:
        return "trump_events"
    return _OWNER.get(series, "politicians")


def wanted(m: dict, terms: str) -> bool:
    text = " ".join(((m.get("rules_primary") or "") + " " + (m.get("title") or "")).split()).lower()
    return (m.get("result") in ("yes", "no") and not terms.upper().startswith(SKIP_TERMS)
            and not NOQUAL_RE.search(word_of(m)) and "qualifying event does not occur" not in text
            and "earnings call" not in text)


def sample(series: str, terms: str, markets: list[dict], ms: dict[str, dict]) -> list[dict]:
    by: dict[str, list[dict]] = {}
    for m in markets:
        if not wanted(m, terms):
            continue
        mil = ms.get(m["event_ticker"])
        if mil and family(series) != "trump_window":
            t = parse_ts(mil["start_date"]).timestamp() - 3600
            if not parse_ts(m["open_time"]).timestamp() < t < parse_ts(m["close_time"]).timestamp():
                continue
        by.setdefault(m["event_ticker"], []).append(m)
    cap, out = CAP.get(family(series), 4), []
    for e, v in sorted(by.items()):
        v.sort(key=lambda m: m["ticker"])
        out += v if len(v) <= cap else random.Random(f"{SEED}{e}").sample(v, cap)
    return out


def is_mention_series(s: dict) -> bool:
    if is_earnings_series(s):
        return False
    terms = (s.get("contract_terms_url") or "").split("/")[-1].upper()
    return (s.get("category") == "Mentions" or "Mentions" in (s.get("categories") or [])
            or "MENTION" in s["ticker"] or "MENTION" in terms or s["ticker"] in EXTRA)


def save_gz(path: Path, obj) -> None:
    tmp = path.with_suffix(".tmp")
    with gzip.open(tmp, "wt", encoding="utf-8") as f:
        json.dump(obj, f)
    tmp.replace(path)


def load_gz(path: Path):
    with gzip.open(path, "rt", encoding="utf-8") as f:
        return json.load(f)


def get_meta(client, out: Path) -> None:
    (out / "meta").mkdir(parents=True, exist_ok=True)
    series = [s for s in client.get("/series", {"include_volume": "true"})["series"] if is_mention_series(s)]
    (out / "series.json").write_text(json.dumps(series, indent=1), encoding="utf-8")
    ms = list(client.paginate("/milestones", {"limit": 500, "category": "Mentions"}, key="milestones"))
    (out / "milestones.json").write_text(json.dumps(ms), encoding="utf-8")
    log.info("%d series, %d milestones", len(series), len(ms))

    def one(t):
        p = out / "meta" / f"{t}.json.gz"
        if not p.exists():
            save_gz(p, [{**m, "endpoint": ep} for m, ep in fetch_settled_markets(client, t, SINCE)])
        return list(client.paginate("/markets", {"series_ticker": t, "status": "open", "limit": 1000}))
    with ThreadPoolExecutor(4) as ex:
        opened = [m for r in ex.map(one, sorted(s["ticker"] for s in series)) for m in r]
    (out / "open.json").write_text(json.dumps(opened), encoding="utf-8")


def get_candles(client, out: Path) -> None:
    (out / "candles").mkdir(parents=True, exist_ok=True)
    cutoff = parse_ts(client.get("/historical/cutoff")["market_settled_ts"]).timestamp()
    terms = {s["ticker"]: (s.get("contract_terms_url") or "").split("/")[-1]
             for s in json.loads((out / "series.json").read_text(encoding="utf-8"))}
    ms = milestone_map(json.loads((out / "milestones.json").read_text(encoding="utf-8")))
    todo = [p for p in sorted((out / "meta").glob("*.json.gz")) if not (out / "candles" / p.name).exists()]
    for i, p in enumerate(todo, 1):
        t0, series = time.time(), p.name.removesuffix(".json.gz")
        markets = sample(series, terms.get(series, ""), load_gz(p), ms)
        live = [m for m in markets if parse_ts(m["settlement_ts"]).timestamp() >= cutoff]
        got = fetch_batched(client, live) if live else {}
        rest = [m for m in markets if not got.get(m["ticker"])]
        with ThreadPoolExecutor(8) as ex:
            for m, cs in zip(rest, ex.map(lambda m: fetch_candles_chunked(client, series, m, m["endpoint"]), rest)):
                got[m["ticker"]] = cs
        save_gz(out / "candles" / p.name, {k: [compact(c) for c in cs] for k, cs in got.items()})
        log.info("[%d/%d] %s: %d markets, %d without candles, %.0fs", i, len(todo), series, len(markets),
                 sum(not c for c in got.values()), time.time() - t0)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--meta", action="store_true")
    ap.add_argument("--candles", action="store_true")
    ap.add_argument("--interval", type=float, default=0.26, help="seconds between requests, all threads together")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    SharedClient.INTERVAL = args.interval
    client = SharedClient()
    if args.meta:
        get_meta(client, OUT)
    if args.candles:
        get_candles(client, OUT)
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Download settled markets and hourly candles for every active daily-high series.

Runs the history downloader once per series and records the output files in
data/cities/manifest.json (read by city_compare). Resumable: series already in
the manifest are skipped.

    python -m kalshi_weather.download_cities --days 183
"""
import argparse
import json
import logging
import time
from pathlib import Path

from kalshi_weather.history import KalshiClient, run

# Daily-high series with settled markets in the last 183 days as of 2026-12-18
# (one-day test series excluded).
SERIES = """KXHIGHNY KXHIGHAUS KXHIGHCHI KXHIGHDEN KXHIGHLAX KXHIGHMIA KXHIGHPHIL
KXHIGHTATL KXHIGHTBOS KXHIGHTDAL KXHIGHTDC KXHIGHTEWR KXHIGHTHOU KXHIGHTLV
KXHIGHTMIN KXHIGHTNOLA KXHIGHTOKC KXHIGHTPHX KXHIGHTSAN KXHIGHTSATX KXHIGHTSDF
KXHIGHTSEA KXHIGHTSFO KXHIGHTTTN""".split()


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--days", type=int, default=183)
    ap.add_argument("--out-dir", default="data/cities")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")

    out = Path(args.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    man_p = out / "manifest.json"
    man = json.loads(man_p.read_text()) if man_p.exists() else {}
    client = KalshiClient(min_interval=0.25)
    for s in SERIES:
        if s in man:
            continue
        t0 = time.time()
        res = run(args.days, out, s, client)
        man[s] = {"markets_csv": str(res["markets_csv"]), "candles_csv": str(res["candles_csv"]),
                  "n_markets": res["n_markets"], "n_candles": res["n_candles"],
                  "changes": res["changes"]}
        man_p.write_text(json.dumps(man, indent=1))
        logging.info("DONE %s: %d markets, %d candles in %.0fs (%d/%d)", s, res["n_markets"],
                     res["n_candles"], time.time() - t0, len(man), len(SERIES))


if __name__ == "__main__":
    main()

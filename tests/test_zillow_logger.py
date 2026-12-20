"""Offline tests for the Zillow market logger."""

import csv
import gzip
import json

from kalshi_weather import zillow_logger as zl


class Fake:
    def __init__(self):
        self.calls = []
        self.tickers = ["KXAHOME-31DEC26-GT1"]

    def get(self, path, params=None):
        self.calls.append(path)
        if path == "/series":
            z = [{"name": "Zillow", "url": "x"}]
            return {"series": [{"ticker": "KXAHOME", "settlement_sources": z},
                               {"ticker": "KXBHOME", "settlement_sources": z},
                               {"ticker": "KXCPI", "settlement_sources": [{"name": "BLS"}]}]}
        assert path == "/markets/orderbooks"
        return {"orderbooks": [{"ticker": t, "orderbook_fp": {"yes_dollars": []}} for _, t in params]}

    def paginate(self, path, params, key="markets"):
        self.calls.append(params["series_ticker"])
        if params["series_ticker"] == "KXAHOME":
            return [{"ticker": t, "event_ticker": "E", "rules_primary": "long"} for t in self.tickers]
        return []


def test_run_twice_catches_new_strike_and_skips_empty_series(tmp_path):
    c = Fake()
    first = zl.run(tmp_path, c)
    assert (first["series"], first["markets"], first["new_tickers"], first["errors"]) == (1, 1, 1, "")
    assert "KXCPI" not in c.calls
    c.calls.clear()
    c.tickers.append("KXAHOME-31DEC26-GT2")
    second = zl.run(tmp_path, c)
    assert second["new_tickers"] == 1 and second["orderbooks"] == 2
    assert c.calls[:1] == ["KXAHOME"] and "KXBHOME" not in c.calls and "/series" not in c.calls
    with gzip.open(tmp_path / second["snapshot"], "rt") as f:
        snap = json.load(f)
    assert snap["new_tickers"] == ["KXAHOME-31DEC26-GT2"] and "rules_primary" not in snap["markets"][0]
    with (tmp_path / "runs.csv").open() as f:
        assert len(list(csv.DictReader(f))) == 2

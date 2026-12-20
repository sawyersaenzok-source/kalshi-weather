import csv

from kalshi_weather.gpu_watch import run

ORNN = [{"name": "Ornn", "url": "https://dashboard.ornnai.com/compute"}]


class FakeClient:
    def __init__(self, series, markets):
        self.series, self.markets = series, markets

    def get(self, path, params=None):
        assert path == "/series"
        return {"series": self.series}

    def paginate(self, path, params, key="markets"):
        assert path == "/markets"
        yield from self.markets.get((params["series_ticker"], params["status"]), [])


def test_quiet_day_logs_a_line_and_no_alert(tmp_path):
    c = FakeClient([{"ticker": "KXH100WS", "settlement_sources": ORNN},
                    {"ticker": "KXHIGHNY", "settlement_sources": [{"name": "NWS"}]}], {})
    res = run(c, tmp_path)
    assert len(res["series"]) == 1 and res["n_open"] == 0 and not res["new"]
    assert not (tmp_path / "ALERT.txt").exists()
    (row,) = list(csv.DictReader((tmp_path / "runs.csv").open()))
    assert row["ornn_series"] == "1" and row["open_markets"] == "0"


def test_reopen_and_new_series_raise_an_alert(tmp_path):
    c = FakeClient([{"ticker": "KXH100WS", "settlement_sources": ORNN},
                    {"ticker": "KXB300WS", "settlement_sources": ORNN}],
                   {("KXH100WS", "open"): [{"ticker": "KXH100WS-27JAN08-3.000"}],
                    ("KXB300WS", "unopened"): [{"ticker": "KXB300WS-27JAN15-10.000"}]})
    res = run(c, tmp_path)
    assert res["n_open"] == 1 and res["n_unopened"] == 1 and res["new"] == ["KXB300WS"]
    text = (tmp_path / "ALERT.txt").read_text()
    assert "KXH100WS: 1 open, 0 scheduled" in text and "KXB300WS" in text
    assert list(tmp_path.glob("*.json.gz"))

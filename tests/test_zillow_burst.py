"""Offline tests for the per-minute Zillow recorder and press-release watcher."""

import csv
import gzip
import json
from datetime import datetime, timedelta

from kalshi_weather import zillow_burst as zb

CARD = """<div class="row newsCards" lang="en-US"><div class="card col-view">
<a class="newsreleaseconsolidatelink" href="/news-releases/{slug}-302966089.html">
<div class="col-sm-4 card"><img alt="x"></div><div class="col-sm-8 card"><h3>
<small>{when} ET</small>
{title}
</h3><p>text</p></div></a></div></div>"""
RSS = """<rss><channel><title>Zillow</title><item><title>Zillow&apos;s A</title><link>https://z/a</link>
<pubDate>Wed, 06 Jan 2027 08:00:00 -0500</pubDate></item></channel></rss>"""


class Resp:
    def __init__(self, text, status=200):
        self.text, self.content, self.status_code, self.headers = text, text.encode(), status, {"Age": "40"}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")


class Web:
    def __init__(self):
        self.headers, self.pages = {}, {}

    def get(self, url, timeout=None):
        return self.pages.get(url) or Resp("", 404)


def test_parsers():
    r = zb.parse_prn(CARD.format(slug="b", when="Jan 06, 2027, 08:00", title="Homes &amp; more")
                     + CARD.format(slug="a", when="Dec 7, 2026, 06:30", title="Old"))
    assert list(r) == [zb.PRN + "/news-releases/b-302966089.html", zb.PRN + "/news-releases/a-302966089.html"]
    first = next(iter(r.values()))
    assert first["title"] == "Homes & more" and first["stated"].isoformat() == "2027-01-06T08:00:00-05:00"
    (url, item), = zb.parse_rss(RSS).items()
    assert url == "https://z/a" and item["title"] == "Zillow's A" and item["stated"].hour == 8


def test_new_release_is_timed_saved_and_retried_and_survives_restart(tmp_path):
    web, page = Web(), zb.SOURCES["prn_all"]
    old = CARD.format(slug="old", when="Dec 7, 2026, 08:00", title="Old")
    stamp = (datetime.now(zb.ET) - timedelta(minutes=1)).strftime("%b %d, %Y, %H:%M")
    web.pages[page] = Resp(old)
    assert zb.Press(tmp_path, web).poll("prn_all") == 0
    web.pages[page] = Resp(CARD.format(slug="new", when=stamp, title="Pending listings fell") + old)
    press = zb.Press(tmp_path, web)                       # restarted: the baseline must be remembered
    assert press.poll("prn_all") == 1
    url = zb.PRN + "/news-releases/new-302966089.html"
    rec = press.state["prn_all"]["releases"][url]
    assert "file" not in rec and rec["last_check_without_it_utc"] and not rec["present_at_start"]
    seen = rec["first_seen_utc"]
    web.pages[url] = Resp("<p>Zillow&reg; December Market Report: ZHVI $1</p><script>x</script><p>SOURCE Zillow</p>")
    assert press.poll("prn_all") == 0                  # not new twice, but the failed save is retried
    rec = json.loads((tmp_path / "press/first_seen.json").read_text())["prn_all"]["releases"][url]
    assert rec["first_seen_utc"] == seen and rec["is_market_report"]
    assert (tmp_path / "press" / f"{rec['file']}.txt").read_text(encoding="utf-8") == "Zillow® December Market Report: ZHVI $1\nSOURCE Zillow"
    assert len(list((tmp_path / "press").glob("*.html"))) == 1           # the old baseline item isn't fetched


def test_layout_change_is_reported_not_silent(tmp_path):
    web = Web()
    web.pages[zb.SOURCES["rss"]] = Resp("<html>redesigned</html>")
    zb.Press(tmp_path, web).poll("rss")
    with (tmp_path / "press/polls.csv").open() as f:
        assert "no releases parsed" in next(csv.DictReader(f))["error"]


class Kalshi:
    def get(self, path, params=None):
        if path == "/markets":
            t = params["tickers"].split(",")
            if "T0" in t:
                raise RuntimeError("HTTP 500")
            return {"markets": [{"ticker": x, "rules_primary": "long"} for x in t]}
        return {"orderbooks": [{"ticker": x, "orderbook_fp": {}} for _, x in params]}


def test_snapshot_keeps_going_after_a_failed_batch(tmp_path):
    row = zb.snapshot(Kalshi(), [f"T{i}" for i in range(150)], tmp_path)
    assert (row["markets"], row["orderbooks"]) == (50, 50) and "batch 0" in row["errors"]
    with gzip.open(tmp_path / "snapshots" / row["snapshot"], "rt") as f:
        m = json.load(f)["markets"][0]
    assert m["fetched_at_utc"] and "rules_primary" not in m


def test_outside_its_window_it_does_nothing(tmp_path):
    assert zb.main(["--from", "2020-01-01T00:00", "--until", "2020-01-01T01:00", "--out-dir", str(tmp_path)]) == 0
    assert not list(tmp_path.iterdir())


def test_todays_cards_without_a_date_and_unrelated_companies(tmp_path):
    now = datetime(2027, 1, 6, 8, 2, tzinfo=zb.ET)
    (item,) = zb.parse_prn(CARD.format(slug="a", when="08:00", title="Housing cools"), now).values()
    assert item["stated"].isoformat() == "2027-01-06T08:00:00-05:00" and item["candidate"]
    (item,) = zb.parse_prn(CARD.format(slug="a", when="23:50", title="Steel maker"), now).values()
    assert item["stated"].day == 5 and not item["candidate"]
    web, page = Web(), zb.SOURCES["prn_all"]
    web.pages[page] = Resp(CARD.format(slug="old", when="Dec 7, 2026, 08:00", title="Steel"))
    press = zb.Press(tmp_path, web)
    press.poll("prn_all")
    web.pages[page] = Resp(CARD.format(slug="other", when="Dec 7, 2026, 08:01", title="Another home builder"))
    web.pages[zb.PRN + "/news-releases/other-302966089.html"] = Resp("cites Zillow data. SOURCE Builder Inc")
    press.poll("prn_all")
    (rec,) = press.state["prn_all"]["releases"].values()
    assert rec["zillow"] is False and not rec["wanted"] and not list((tmp_path / "press").glob("*.html"))

"""Offline tests for the Zillow early-source watcher."""

import gzip
import json
from datetime import datetime, timezone

from kalshi_weather import zillow_sources as zs

HEAD = b'RegionID,SizeRank,RegionName,2026-10-31,2026-11-30\n6181,0,"New York",1,2\n'
NEW = b'RegionID,SizeRank,RegionName,2026-10-31,2026-11-30,2026-12-31\n'
BING = """<rss><channel><item><title>Zillow: home values fell in December</title><link>http://www.bing.com/news/apiclick.aspx?ref=FexRss&amp;aid=&amp;tid=X1&amp;url=https%3a%2f%2fn%2f1&amp;c=1</link>
<description>Typical value $360,000</description><pubDate>Wed, 06 Jan 2027 05:01:00 GMT</pubDate>
<News:Source>Paper</News:Source></item></channel></rss>"""
NOW = datetime(2027, 1, 6, 5, 10, tzinfo=timezone.utc)


class Resp:
    def __init__(self, content=b"", status=206, headers=None, text=None):
        self.content, self.status_code = content, status
        self.text = text if text is not None else content.decode()
        self.headers = headers or {}

    def raise_for_status(self):
        if self.status_code >= 400:
            raise RuntimeError(f"HTTP {self.status_code}")

    def iter_lines(self):
        return iter(self.content.splitlines())

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Web:
    def __init__(self):
        self.headers, self.resp = {}, None

    def get(self, url, headers=None, timeout=None, stream=False):
        return self.resp(url, headers) if callable(self.resp) else self.resp


def test_latest_month():
    assert zs.latest_month(HEAD) == "2026-11-30"
    assert zs.latest_month(b"RegionID,2026-11-30") is None        # header cut off


def test_file_change_and_new_month_recorded_once_and_extracted(tmp_path):
    regular = tmp_path / "regular"
    (regular / "static").mkdir(parents=True)
    with gzip.open(regular / "static/2027-01-06.json.gz", "wt") as f:
        json.dump({"series": {"KXNYCHOME": [{"rules_primary": "in New York, NY (Zillow region ID 6181) is"}]}}, f)
    web = Web()
    files = zs.Files(tmp_path, regular, web)
    web.resp = Resp(HEAD, headers={"ETag": "a", "Last-Modified": "Wed, 16 Dec 2026 02:09:22 GMT",
                                   "Content-Range": "bytes 0-8191/99"})
    files.check("City_x.csv", NOW)
    files.check("City_x.csv", NOW)
    assert files.events["City_x.csv"]["changes"] == []
    full = NEW + b'6181,0,"New York",1,2,3\n17426,1,"Chicago",1,2,3\n'
    web.resp = lambda url, headers: Resp(full[:8192] if headers else full, headers={"ETag": "b", "Last-Modified": "x"})
    files.check("City_x.csv", NOW)
    (ch,) = files.events["City_x.csv"]["changes"]
    assert ch["new_month"] and ch["before"]["latest_month"] == "2026-11-30" and ch["now"]["etag"] == "b"
    for _ in range(50):
        if not files.extracting:
            break
        __import__("time").sleep(0.05)
    (path,) = (tmp_path / "extracts").glob("City_x__*.csv.gz")
    rows = gzip.open(path, "rt").read().splitlines()
    assert rows[0].endswith("2026-12-31") and len(rows) == 2 and rows[1].startswith("6181")


def test_news_baseline_then_new_story(tmp_path):
    web = Web()
    news = zs.News(tmp_path, web)
    web.resp = Resp(status=200, text="<rss></rss>")
    assert news.check("bing", "q", NOW) == 0
    web.resp = Resp(status=200, text=BING)
    assert news.check("bing", "q", NOW) == 1
    web.resp = Resp(status=200, text=BING.replace("tid=X1", "tid=X2"))
    assert zs.News(tmp_path, web).check("bing", "q", NOW) == 0          # new click link, same story; restarted
    (it,) = zs.News(tmp_path, web).state["items"].values()
    assert it["link"] == "https://n/1"
    assert it["mentions_december"] and it["has_dollar_figure"] and it["outlet"] == "Paper"
    assert it["stated_utc"] == "2027-01-06T05:01:00Z" and not it["present_at_start"]
    web.resp = Resp(status=429, text="slow down")
    assert zs.News(tmp_path, web).check("gdelt", "q", NOW) == 0
    assert "429" in (tmp_path / "news.csv").read_text()

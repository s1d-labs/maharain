"""The family's `crawl` task: one queue item = one Maharain report call (POST endpoint.php with parameters).

Per item: POST, keep the raw HTML table (gzip) in the family's bucket through the hub, and store one record with the parsed table
(title, header rows, body rows as text lists). Parsing is deliberately lossless and does not guess merged cells: the raw HTML
holds the exact answer. Try one call without the hub:
    python crawl.py --local rpt_past_queries_district_wise_daily_rain year=2024 month=8
The pool worker sets SCRAPE_POOL_PROJECT, SCRAPE_JOB_INDEX / SCRAPE_TOTAL_JOBS, SCRAPE_MAX_HOURS and SITE.
"""
import datetime
import gzip
import hashlib
import json
import os
import re
import sys
import time
from html import unescape
from html.parser import HTMLParser

import requests
from scrape_hub_client import HubClient, LocalHub, ca_bundle, stop_flag, timed_post

PROJECT = os.environ.get("SCRAPE_POOL_PROJECT", "")
SITE = os.environ.get("SITE", "https://maharain.maharashtra.gov.in/test/maharain/")
DEADLINE = time.time() + float(os.environ.get("SCRAPE_MAX_HOURS", "1")) * 3600 - 120
UA = "s1d-labs scraper (https://github.com/s1d-labs)"


class _Tables(HTMLParser):
    """Collects every <table>: sections (thead/tbody/tfoot) -> rows -> cell texts. a colspan cell gives its text once, then empty cells to keep columns aligned; rowspan is not expanded (continuation rows have empty cells)."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.tables, self._t, self._row, self._cell, self._sec, self._span = [], None, None, None, "tbody", 1
        self._allth = True
        self._bold = False
        self._p, self.ptitle = None, ""
        self.ncells = 0                      # cells read: a test compares it with the number of <td>/<th> tags

    def _flush_row(self):
        """End the open row. The site often leaves out </tr> (and </td>): a new <tr> or the end of the section ends the row."""
        if self._cell is not None and self._row is not None:
            self._row.extend([re.sub(r"\s+", " ", "".join(self._cell)).strip()] + [""] * (self._span - 1))
            self._cell = None
        if self._row:
            self._t[self._sec].append(self._row)
            self._t.setdefault("hdr_" + self._sec, []).append(self._allth or self._boldrow)
            self._t.setdefault("th_" + self._sec, []).append(self._hasth)   # a header-looking row: only <th> cells, or only bold cells
        self._row = None

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "p" and self._t is None and not self.ptitle:
            self._p = []
        if tag == "b" and self._cell is not None:
            self._bold = True
        if tag == "table":
            self._t = {"thead": [], "tbody": [], "tfoot": []}
            self._sec = "tbody"
        elif self._t is None:
            return
        elif tag in ("thead", "tbody", "tfoot"):
            self._flush_row()
            self._sec = tag
        elif tag == "tr":
            self._flush_row()
            self._row = []
            self._allth = True
            self._hasth = False
            self._boldrow = True
        elif tag in ("td", "th"):
            if self._row is None:                           # cells after </tr> with no <tr>: the site's way to start the next row
                self._row, self._allth, self._hasth, self._boldrow = [], True, False, True
            if self._cell is not None:                      # </td> left out: the new cell ends the open one
                self._row.extend([re.sub(r"\s+", " ", "".join(self._cell)).strip()] + [""] * (self._span - 1))
            self._cell = []
            self.ncells += 1
            self._bold = False
            if tag == "td":
                self._allth = False
            else:
                self._hasth = True
            m = re.match(r"\d+", a.get("colspan") or "")
            self._span = max(1, min(int(m.group()), 200)) if m else 1

    def handle_data(self, data):
        if self._p is not None:
            self._p.append(data)
        if self._cell is not None:
            self._cell.append(data)

    def handle_endtag(self, tag):
        if tag == "p" and self._p is not None:
            self.ptitle = re.sub(r"\s+", " ", "".join(self._p)).strip()
            self._p = None
        if self._t is None:
            return
        if tag in ("td", "th") and self._cell is not None and self._row is not None:
            text = re.sub(r"\s+", " ", "".join(self._cell)).strip()
            self._boldrow = self._bold and getattr(self, "_boldrow", True)
            self._row.extend([text] + [""] * (self._span - 1))
            self._cell = None
        elif tag == "tr" and self._row is not None:
            self._flush_row()
        elif tag in ("thead", "tbody", "tfoot"):
            self._flush_row()
        elif tag == "table":
            self._flush_row()
            self.tables.append(self._t)
            self._t = None


def parse(page):
    """Parse one report answer. Pure: test it on saved pages.

    Returns {"ok": bool, "empty": bool, "title": str, "header_rows": [[str]], "rows": [[str]], "footer_rows": [[str]], "message": str}.
    ok is False when the answer is neither a table nor the site's 'No Records found' text (an error page, a cut answer).
    """
    text = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", " ", page))).strip()
    if re.search(r"Fatal error|<title>\s*Error|Warning: |Notice: ", page) and "<table" not in page:
        return {"ok": False, "empty": False, "title": "", "header_rows": [], "rows": [], "footer_rows": [], "message": text[:200]}
    p = _Tables()
    try:
        p.feed(page)
        p.close()
        if p._t is not None:                                   # </table> missing: keep what was read
            p._flush_row()
            p.tables.append(p._t)
    except Exception as e:                                     # a broken page counts as not ok
        return {"ok": False, "empty": False, "title": "", "header_rows": [], "rows": [], "footer_rows": [], "message": f"parse error: {e}"[:200]}
    if not p.tables:
        empty = bool(re.search(r"No Records? found", text, re.I))
        return {"ok": empty, "empty": empty, "title": "", "header_rows": [], "rows": [], "footer_rows": [], "message": text[:200]}
    t = p.tables[0]
    # Some answers have no <tbody> tag, so every row is in <thead>: the header is the leading header-looking rows of both sections.
    rows = t["thead"] + t["tbody"]
    if t["thead"]:      # header = the leading rows of the <thead> that have a <th> or only bold cells; the rest is data
        flags = [h or b for h, b in zip(t.get("th_thead", []), t.get("hdr_thead", []))] + [False] * len(t["tbody"])
        k = 0
        while k < len(t["thead"]) and flags[k]:
            k += 1
        k = k or len(t["thead"])
        k = min(k, len(rows) - 1) if len(rows) > 1 else k      # a table with rows must keep one data row
    else:               # no <thead>: leading rows made only of <th> cells or only of bold cells (never the last row)
        flags = t.get("hdr_tbody", [])
        k = 0
        while k < len(rows) - 1 and flags[k]:
            k += 1
    head, body = rows[:k], rows[k:]
    title = head[0][0] if head and not any(head[0][1:]) else p.ptitle
    return {"ok": True, "empty": not body, "title": title, "header_rows": head, "rows": body, "footer_rows": t["tfoot"], "message": ""}


def fetch(hub, session, endpoint, params):
    r = timed_post(hub, session, SITE + endpoint + ".php", data=params, timeout=180, headers={"User-Agent": UA})
    if r is None or r.status_code != 200:
        return None
    return r.content


def raw_path(item):
    ep = item["payload"]["endpoint"].removeprefix("rpt_")
    name = re.sub(r"[^A-Za-z0-9._-]+", "_", item["key"].split("|", 1)[-1] if item["payload"].get("snapshot") else item["key"])
    snap = re.sub(r"[^A-Za-z0-9._-]+", "_", item["payload"].get("snapshot") or "past")
    return f"raw/{snap}/{ep}/{name}"[:180] + ".html.gz"


def result(item, body):
    """(record_id, data, upload files) for a fetched body, or None when the answer is not usable."""
    page = body.decode("utf-8", errors="replace")
    t = parse(page)
    if not t["ok"]:
        return None
    pl = item["payload"]
    path = raw_path(item)
    data = {"endpoint": pl["endpoint"], "params": pl["params"], "snapshot": pl.get("snapshot") or None,
            "fetched_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "title": t["title"], "header_rows": t["header_rows"], "rows": t["rows"], "footer_rows": t["footer_rows"],
            "n_rows": len(t["rows"]), "empty": t["empty"], "message": t["message"],
            "raw_sha256": hashlib.sha256(body).hexdigest(), "raw_path": path}
    return item["key"], data, [(path, gzip.compress(body), "application/gzip")]


def local(argv):
    hub = LocalHub()
    endpoint, params = argv[0], dict(a.split("=", 1) for a in argv[1:])
    s = requests.Session()
    s.verify = ca_bundle()
    body = fetch(hub, s, endpoint, params)
    res = result({"key": "local", "payload": {"endpoint": endpoint, "params": params}}, body) if body else None
    if res:
        d = res[1]
        print(json.dumps({k: d[k] for k in ("title", "n_rows", "empty", "header_rows")}, ensure_ascii=False)[:1500])
        print(json.dumps(d["rows"][:3], ensure_ascii=False)[:800])
    print("counters", hub.counts, "ok" if res else "NOT USABLE", file=sys.stderr)


def main():
    hub = HubClient(PROJECT, job_index=int(os.environ.get("SCRAPE_JOB_INDEX", "0")), total_jobs=int(os.environ.get("SCRAPE_TOTAL_JOBS", "1")))
    stop = stop_flag()
    session = requests.Session()
    session.verify = ca_bundle()                  # the site lacks an intermediate certificate; verification stays on
    try:
        while time.time() < DEADLINE and not stop.is_set():
            if hub.settings.get("paused"):
                time.sleep(30)
                continue
            items = hub.claim(1, steal=True, retry_failed=True)
            if not items:
                break
            item = items[0]
            body = fetch(hub, session, item["payload"]["endpoint"], item["payload"]["params"])
            res = result(item, body) if body else None
            if res is None:
                hub.failure("report", item["key"], "no usable answer", endpoint=item["payload"]["endpoint"])
                hub.complete([item["key"]], "failed", error="no usable answer")
                continue
            rid, data, files = res
            try:
                hub.upload_many(files)
            except RuntimeError as e:      # bucket throttling (HTTP 503): fail this item only, the hub retries it
                hub.failure("upload", item["key"], str(e)[:150])
                hub.complete([item["key"]], "failed", error="upload failed")
                time.sleep(5)
                continue
            hub.record(rid, data)
            hub.complete([item["key"]], "done", fetched=1)
            time.sleep(max(1.0, hub.settings.get("delay_ms", 0) / 1000))
        hub.close("failed", "stopped by signal") if stop.is_set() else hub.close()
    except BaseException as e:
        hub.close("failed", f"{type(e).__name__}: {e}"[:200])
        raise


if __name__ == "__main__":
    if sys.argv[1:2] == ["--local"]:
        local(sys.argv[2:])
    else:
        main()

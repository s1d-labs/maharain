"""Parsing and job-list tests on saved Maharain answers (one per report layout) and on the generated queue items."""
from pathlib import Path

import crawl
import family

PAGES = Path(__file__).parent / "pages"
SAVED = sorted(PAGES.glob("*.html"))


def test_every_saved_layout_parses():
    assert len(SAVED) >= 30
    for f in SAVED:
        t = crawl.parse(f.read_text(encoding="utf-8", errors="replace"))
        assert t["ok"], f.name
        if f.name.startswith("EMPTY__"):
            assert t["empty"] and t["rows"] == []
        else:
            assert t["rows"], f.name
            assert t["header_rows"], f.name


def test_district_daily_table_shape():
    f = next(p for p in SAVED if p.name.startswith("past_queries_district_wise_daily_rain"))
    t = crawl.parse(f.read_text(encoding="utf-8"))
    assert "Districtwise Daily Rainfall" in t["title"]
    assert len(t["rows"]) >= 30 and len({len(r) for r in t["rows"]}) == 1      # all body rows have the same width
    assert t["rows"][0][1]                                                       # a district name


def test_circle_daily_keeps_blank_merged_cells():
    f = next(p for p in SAVED if p.name.startswith("past_queries_circle_wise_daily_rain") and not p.name.startswith("EMPTY"))
    t = crawl.parse(f.read_text(encoding="utf-8"))
    assert any(r[1] == "" and r[3] for r in t["rows"])         # continuation rows have an empty district cell and a circle name


def test_error_and_cut_answers_are_not_ok():
    assert not crawl.parse("<html><title>Error</title><body>Fatal error: Uncaught</body></html>")["ok"]
    assert not crawl.parse("")["ok"]
    assert not crawl.parse("<html><body>Bad Gateway</body></html>")["ok"]
    assert crawl.parse("Rain Year -rain2024 No Records found ...")["ok"]


def test_sums_of_saved_district_page_match_stated_total():
    f = next(p for p in SAVED if p.name.startswith("past_queries_district_wise_daily_rain"))
    t = crawl.parse(f.read_text(encoding="utf-8"))
    hdr = t["header_rows"][-1]
    i0, itot = hdr.index("1"), next(i for i, h in enumerate(hdr) if h.lower().startswith("total"))
    for r in t["rows"]:
        days = sum(float(x) for x in r[i0:i0 + 31] if x not in ("", "-"))
        assert abs(days - float(r[itot])) < 1.0, r[:2]          # day columns add up to the stated total


def test_keys_unique_short_and_stable():
    for jobs, prefix in ((family.past_jobs(1997, 2025), ""), (family.current_jobs(), "2026-12-25|")):
        keys = [i["key"] for i in family.items(jobs, prefix)]
        assert len(keys) == len(set(keys)) and all(len(k) <= 200 for k in keys)
    assert family.job_key("rpt_x_y", {"b": 2, "a": 1}) == "x_y|a=1,b=2"


def test_job_counts_match_what_was_downloaded():
    assert len(family.past_jobs(1997, 2025)) == 29 * (34 * 12 + 12 * 2 + 8 + 1 + 6 + 34 * 3 + 9 + 12 * 3)
    assert len(family.current_jobs()) == 5 + 34 * (12 + 3 + 8)


def test_raw_paths_are_valid_for_upload():
    import re
    for jobs, snap in ((family.past_jobs(2024, 2024), ""), (family.current_jobs(), "2026-12-25")):
        for it in family.items(jobs, snap + "|" if snap else "")[:300]:
            assert re.fullmatch(r"[A-Za-z0-9._/-]+", crawl.raw_path(it)) and ".." not in crawl.raw_path(it)


def test_no_cell_is_lost():
    """Every <td>/<th> tag of every saved answer ends up in a parsed row (pages often leave out </tr> and </td>)."""
    import re
    for f in SAVED:
        page = f.read_text(encoding="utf-8", errors="replace")
        p = crawl._Tables()
        p.feed(page)
        p.close()
        if p._t is not None:
            p._flush_row()
            p.tables.append(p._t)
        tags = len(re.findall(r"<t[dh][\s>]", re.sub(r"<!--.*?-->", "", page, flags=re.S)))   # comments hold old, unused cells
        got = sum(len(r) for t in p.tables for sec in ("thead", "tbody", "tfoot") for r in t[sec])
        assert p.ncells == tags, f.name
        if p.tables:
            assert got >= tags, f.name          # colspan padding can only add cells

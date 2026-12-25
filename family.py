"""Maharain family: the rain reports of https://maharain.maharashtra.gov.in/test/maharain/ (Maharashtra only: it is a state site).

Two projects, one task (`crawl`):
  maharain-past     finished years 1997..LAST_YEAR: circle/tehsil/district/division daily rain, dry spells, heavy rain, season totals.
                    A queue item is one report call (endpoint + parameters). Run once; re-run Setup to add a new year.
  maharain-current  the running year's reports. The site serves only the running year here, so each Setup run seeds a new
                    dated snapshot of every report (key has the date). Setup runs daily from the setup workflow's schedule.
The site answers GitHub's runners and uses a certificate chain with a missing intermediate: the task uses ca_bundle().
"""
import datetime
import json
import os
from pathlib import Path

FAMILY = json.loads((Path(__file__).parent / "scrape.json").read_text())["family"]
BASE = "https://maharain.maharashtra.gov.in/test/maharain/"
STATE = 11
FIRST_YEAR = 1997
# division_code -> district codes (the site's Handlers/districtHandler.php, checked 2026-12-24).
# Codes 1 and 36 (Mumbai City, Mumbai Suburban) answer "No Records found" for every report: the portal holds no Mumbai data.
DIV = {1: [35, 3, 4, 5, 2], 2: [10, 7, 9, 8, 6], 3: [15, 11, 14, 13, 12],
       4: [18, 16, 20, 23, 17, 19, 21, 22], 5: [25, 27, 24, 26, 28], 6: [31, 33, 34, 32, 30, 29]}
D2DIV = {d: v for v, ds in DIV.items() for d in ds}
DISTS = sorted(D2DIV)


def last_year(today=None):
    today = today or datetime.date.today()
    return today.year - 1


def past_jobs(first=FIRST_YEAR, last=None):
    """[(endpoint, params)] for the finished years first..last."""
    last = last or last_year()
    J = []
    add = lambda ep, **p: J.append((ep, p))
    for y in range(first, last + 1):
        for d in DISTS:
            for m in range(1, 13):
                add("rpt_past_queries_circle_wise_daily_rain", year=y, stateCode=STATE, districtCode=d, month=m)
        for m in range(1, 13):
            add("rpt_past_queries_tehsil_wise_daily_rain", year=y, month=m)
            add("rpt_past_queries_district_wise_daily_rain", year=y, month=m)
            if m >= 5:
                add("rpt_past_queries_division_wise_daily_rain", year=y, month=m)
        add("rpt_past_rain_reports_season_rain_division_wise", year=y)
        for v in DIV:
            add("rpt_past_rain_reports_season_rain_district_wise", year=y, stateCode=STATE, divisionCode=v)
        for d in DISTS:
            for ep in ("rpt_past_rain_reports_season_rain_circle_wise", "rpt_past_rain_reports_season_rain_tehsil_wise",
                       "rpt_past_rain_reports_season_total_circle_wise"):
                add(ep, year=y, stateCode=STATE, divisionCode=D2DIV[d], districtCode=d)
        for ep in ("circle_wise_dryspell", "circle_wise_heavy_rainfall_count", "circle_wise_heavy_rainfall",
                   "district_wise_heavy_rainfall_count", "district_wise_heavy_rainfall", "division_wise_dryspell",
                   "division_wise_heavy_rainfall_count", "division_wise_heavy_rain", "tehsil_wise_heavy_rainfall"):
            add("rpt_past_queries_" + ep, year=y)
        for m in range(1, 13):
            for ep in ("district_wise_dryspell", "tehsil_wise_dryspell", "tehsil_wise_heavy_rainfall_count"):
                add("rpt_past_queries_" + ep, year=y, month=m)
    return J


def current_jobs():
    """[(endpoint, params)] for the running year's reports (no year parameter: the site serves the running year only)."""
    J = []
    add = lambda ep, **p: J.append((ep, p))
    kinds = ("june_month", "june_september", "june_december", "season")
    for k in kinds + ("month_wise_with_total",):
        add("rpt_division_wise_report_" + k)
    for d in DISTS:
        p = dict(stateCode=STATE, divisionCode=D2DIV[d], districtCode=d)
        for k in kinds:
            add("rpt_circle_wise_report_" + k, **p)
            add("rpt_tehsil_wise_report_" + k, **p)
            add("rpt_district_wise_report_" + k, **p)
        add("rpt_circle_wise_report_month_wise_total", **p)
        add("rpt_tehsil_wise_report_month_wise_with_total", **p)
        add("rpt_district_wise_report_month_wise_with_total", **p)
        for m in range(5, 13):
            add("rpt_circle_wise_comparision_with_last_year", monthCode=m, **p)
    return J


def job_key(ep, params, prefix=""):
    """Stable key (and record id): the report name without 'rpt_', then sorted parameters. At most 200 characters."""
    name = ep[4:] if ep.startswith("rpt_") else ep
    return (prefix + name + "|" + ",".join(f"{k}={v}" for k, v in sorted(params.items())))[:200]


def items(jobs, prefix="", limit=None):
    out = [{"key": job_key(ep, p, prefix), "payload": {"endpoint": ep, "params": p, "expected": 1, "snapshot": prefix.rstrip("|")}}
           for ep, p in jobs]
    return out[:limit] if limit else out


LIMIT = int(os.environ["SEED_LIMIT"]) if os.environ.get("SEED_LIMIT") else None   # first pool run: SEED_LIMIT=5
# The past project (about 17,200 items) is seeded only when asked: SEED_PAST=1 (setup workflow input) or a SEED_LIMIT.
# The daily scheduled setup run seeds the current-year snapshot only.
SEED_PAST = os.environ.get("SEED_PAST") == "1" or LIMIT is not None
TODAY = datetime.date.today().isoformat()

PROJECTS = [
    {
        "name": f"{FAMILY}-past", "title": "Maharain past-year rain reports, 1997 to last year",
        "task": "crawl", "target": "maharain.maharashtra.gov.in", "env": {"SITE": BASE}, "probe": f"{FAMILY}:maharain",
        "unit_label": "report", "record_label": "report table", "items": items(past_jobs(), limit=LIMIT),
    },
    {
        "name": f"{FAMILY}-current", "title": "Maharain running-year rain reports (daily snapshot)",
        "task": "crawl", "target": "maharain.maharashtra.gov.in", "env": {"SITE": BASE}, "probe": f"{FAMILY}:maharain",
        "unit_label": "report", "record_label": "report table", "items": items(current_jobs(), prefix=TODAY + "|", limit=LIMIT),
    },
]

if not SEED_PAST:                       # leave the past project as it is on the hub (do not reset its expected counts)
    PROJECTS = [p for p in PROJECTS if p["name"] != f"{FAMILY}-past"]

PROBES = [{"name": f"{FAMILY}:maharain", "url": BASE, "expect": "Maharain"}]

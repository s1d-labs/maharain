# maharain

Scraper family for **Maharain**, the rain portal of the Maharashtra government (https://maharain.maharashtra.gov.in/test/maharain/).
Maharashtra only. It holds daily and seasonal rainfall by circle, tehsil, district and division from 1997.

## Projects (one task: `crawl`)
- `maharain-past`: finished years 1997 to last year. About 17,200 report calls (circle daily rain, tehsil, district and division daily rain, dry spells, heavy rain, season totals).
- `maharain-current`: the running year. The site serves only the running year here, so the setup workflow (daily) seeds one dated snapshot of every report (about 280 calls).

One queue item = one report call. Per item the task stores the raw HTML table in the bucket (`raw/...html.gz`) and one record with the parsed table
(title, header rows, body rows as text; merged cells stay empty, the raw HTML has the exact answer).

## Facts about the site
- The certificate chain lacks an intermediate: the task uses `ca_bundle()`. Verification stays on.
- Mumbai City and Mumbai Suburban (codes 1 and 36) return "No Records found" for every report.
- Answers often leave out `</tr>` and `</td>`; `parse()` handles this and tests check that no cell is lost.

## Check
`pip install -r requirements.txt pytest "scrape-hub-client @ git+https://github.com/s1d-labs/runner@sdk-stable#subdirectory=sdk"`, then `python -m pytest tests` and `scrape-check`.
First pool run: `SEED_LIMIT=5` in the setup workflow environment, watch scrape.s1d.me, then run setup again without it.

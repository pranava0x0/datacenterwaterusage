# Data refresh playbook

How to bring this tracker's datasets current. Written for the `data-refresh`
skill and for a human doing it by hand.

The pipeline has two halves that work differently, and conflating them is the
main way a refresh goes wrong:

- **Scraped data** (`data/output/results.csv`) — 22 scrapers, append-only,
  re-runs skip already-fetched documents automatically.
- **Curated reference data** (`data/reference/*.json`) — nine datasets: eight
  hand-adjudicated, plus `local_actions.json`, a mirrored county/city table
  (see §4b). `water_security.json` is the cited security research brief and
  must be refreshed from primary government/program sources. **Nothing writes
  to these automatically.** Monitors and research
  propose; a person decides. That is the whole reason these records are worth
  more than a scrape, so don't automate it away.

---

## 1. Start from the monitor queue, not from scratch

```bash
python3 -m scrapers.monitors.run
```

Sweeps every record carrying a `monitor` block (7 today), fingerprints the
watched page, and appends anything that changed to
`data/output/monitor_hits.json`. Rate-limited 2–5 s, sequential.

**This also runs weekly on its own** (`.github/workflows/monitors.yml`, Mondays
07:23 UTC) and **commits its results**, so usually you just pull:

```bash
git pull && cat data/output/monitor_hits.json
```

The sweep's run summary on the Actions page gives the one-line verdict for that
week; the committed queue is the full append-only history. Run the command
above by hand only when you want a sweep right now.

Read the queue before doing any research — it tells you what actually moved,
so you re-verify the two things that changed instead of the sixty that didn't.

| In the output | Means |
|---|---|
| `changed` | The watched page differs from last sweep. Triage it. |
| `baselined` | First observation. No change implied — the sweep just recorded a starting point. |
| `failed` | Fetch failed or the response contained no readable content. The last usable baseline is retained. Inspect the response and monitor URL before changing the record. |

`--dry-run` reports without writing. `--only "<record id>"` runs one watch.

Two monitor kinds need credentials and skip (loudly, as `failed`) without them:

```bash
export LEGISCAN_API_KEY=...     # legiscan watches
```

Federal Register needs no key. **Never commit either key** — CLAUDE.md §10.

## 2. Triage each candidate

For each entry in `monitor_hits.json`, open the `key` URL and decide:

- **Real status change** → update the record's `status` / `status_detail`, set
  `last_verified` to today, and add a `recent_news` entry with a source. If the
  change resolves an unverified claim, flip `verified` to `true`.
- **Cosmetic** → nothing to do. The candidate stays in the queue; it is
  append-only on purpose, so "we looked and it was nothing" is on the record.
- **Page moved** → update `monitor.key`.

The queue is never edited or pruned — it is committed, so the history is in
`git log`. `data/state/monitor_fingerprints.json` and
`monitor_fingerprints_snapshots.json` advance automatically alongside it; a *failed* fetch
deliberately does not advance the fingerprint, so the failure re-reports next
run.

## 3. Verify sources before entering anything

- **Two independent sources per new case.** Anything that cannot be tied to a
  retrievable source is held back, not entered on a plausible-looking link.
- **Justia and CourtListener block automated fetch** — Justia 403s every URL
  including valid ones, CourtListener returns blank. A constructed citation URL
  cannot be verified, and a wrong guess is indistinguishable from a blocked
  valid one. **Use WebSearch**, which returns real resolvable URLs. Budget
  roughly one search per one or two cases.
- Anything unconfirmed ships `verified: false` plus a `status_detail` naming
  what to re-check.

## 4. Adding records

Use a migration script in `scripts/` rather than hand-editing across records —
it is reviewable, idempotent, and re-runnable. Recent examples:

| Script | Adds |
|---|---|
| `add_doctrine_families_batch3.py` | authority families + readings + anchor cases (via `_doctrine_batch.py`) |
| `add_policy_instruments_2026_07.py` | legislation entries + status updates |
| `annotate_outcome_types.py` | re-derives `outcome_type` for all cases |
| `annotate_site_doctrine_mappings.py` | site → doctrine mappings |

All take `--dry-run`. They abort rather than writing partial or unvalidated data.

**Taxonomy rule:** a new value in any closed taxonomy
(`refdata/taxonomies.py`) ships in the *same commit* as the records that use
it. A value with no records renders a filter chip matching nothing, and tests
enforce both directions.

## 4b. Re-syncing the two mirrored datasets

Two datasets mirror the Data Center Community Benefits project
(`pranava0x0/datacentercommunitybenefits`). There is no monitor for it yet, so
this is a by-hand pass — do it when that repo has moved, or before a release.

| This tracker | Source file | Filter |
|---|---|---|
| `data/reference/company_water_claims.json` | `docs/data/claims.json` | `theme == "water"` |
| `data/reference/local_actions.json` | `docs/data/moratoriums.json` | `jurisdiction_type` is county / city / town |

```bash
curl -sL https://raw.githubusercontent.com/pranava0x0/datacentercommunitybenefits/main/docs/data/claims.json      -o /tmp/claims.json
curl -sL https://raw.githubusercontent.com/pranava0x0/datacentercommunitybenefits/main/docs/data/moratoriums.json -o /tmp/moratoriums.json
```

**Claims** need no mapping — the mirror keeps the source shape:

```bash
python3 scripts/sync_community_benefits.py --claims /tmp/claims.json          # report
python3 scripts/sync_community_benefits.py --claims /tmp/claims.json --write
```

New claims arrive without a `claim_type` (the source has no such field); give
each one a value from `CLAIM_TYPE_LABELS` or the suite fails. Existing claims
are never re-written — `statement` is a verbatim quote — and a source
`delivered` block is adopted only when its `assessed_at` is strictly newer than
ours, which as of August 2026 it never is.

**Moratoriums** need mapping first, and the mapping is the judgment:

- Drop anything `jurisdiction_type == "state"` — state measures belong in
  `legislation.json`, and several already are.
- `action_type`: `moratorium` unless the source's own text describes a
  permanent ban (`ordinance`) or a non-binding measure (`resolution`).
- `status`: `failed` → `rejected`; `proposed` → `proposed`; `enacted` → work out
  `active` / `expired` / `superseded` from the duration and any replacement the
  summary names. **Re-check every `proposed` record whose date is more than
  about 60 days old** — the source leaves them at `proposed` past their own
  named vote date.
- `water_related` / `water_angle`: true when the record's reasons or summary
  actually name water, aquifer, sewer or cooling draw. When the source tags
  water without describing an impact, say exactly that rather than inventing
  one.

Then upsert the mapped records:

```bash
python3 scripts/sync_community_benefits.py --actions /tmp/mapped_actions.json          # report
python3 scripts/sync_community_benefits.py --actions /tmp/mapped_actions.json --write
```

The upsert is pure on `action_id`, so re-running an unchanged source changes
nothing. It **reports every field it would overwrite on an existing record** —
read that list against the corrections named in `local_actions.json`'s own
`note` (Hill County TX, Cleveland, Indianapolis, Monterey Park, Maine LD 307)
and re-apply any the source has reverted.

## 5. Scrapers, when you need them

```bash
python3 main.py --scraper epa_echo_dmr --limit 5   # always test small first
python3 main.py --all-fed
```

`--limit` caps fetches while developing. Re-runs skip already-fetched
documents via `data/state/scraper_state.db`.

## 6. Before committing

```bash
python3 -m pytest -q          # must be green; ~1,060 tests, ~30s
python3 build_site.py         # regenerates pages/index.html + pages/llms.txt
```

Commit the regenerated `pages/` artifacts **with** the data change — they are
the deployed site, and a data commit without them ships stale HTML. The
`llms.txt` mirror is test-enforced to contain every record id, so a new entry
that never reaches it fails the suite.

## 7. Known upcoming decisions

Watched automatically (step 1), listed here so a human refresh doesn't miss them:

| What | Expected |
|---|---|
| Virginia water reporting | [October SCC report, p. 2](https://rga.lis.virginia.gov/Published/2026/RD637/PDF): no water volumes. Watch for supplements and the separate DEQ platform targeted for **2027-01-01**. Verify units, period and coverage before ingestion. |
| VA categorized monthly reporting begins | 2027-01-01 |
| Ohio EPA OHD000001 general permit finalized | unscheduled — makes data centers direct DMR filers |
| NY EO 62 moratorium expiry / DEC withdrawal rulemaking | ~2027-07-14 |
| NY S10642 veto | unscheduled (superseded by EO 62) |
| Durbin transparency bill number assigned | unscheduled |

## Learned patterns (append-only, dated)

- 2026-11-22: **A monitor key can point at the wrong page for months and still "work".** The VA waterworks reporting record watched Town Hall `BoardID=125`, which is the Virginia State Bar, not the State Water Control Board (`BoardID=103`). Every sweep reported a cosmetic "changed". The key now watches the 9VAC25-200 chapter page (`ViewChapter.cfm?chapterid=1911`), which lists that chapter's actions. When triaging a `changed` hit, check the excerpt names the agency you expect.
- 2026-11-22: **The url-watch fingerprints still pick up date banners.** The TX PUC FAQ ("Grid Condition for November NN") and the MI legislature header ("Senate adjourned until …") change every week, so they produce a `changed` hit each sweep. Expect that and read the bill history or FAQ body instead.
- 2026-11-22: **The community-benefits mirror now refreshes daily upstream** and had grown to 336 local records vs our 125. A full §4b pass is several sessions of source checks. Upsert the status moves on records we already carry first (cheap, high value), then the water-related new records, then the rest (backlog).
- 2026-11-22: Run tests and the build with the main checkout's venv (`"../../../.venv/bin/python"` from a worktree); worktrees have no `.venv`.
- 2026-12-03: **A watched landing page can change because the data appeared one link deeper.** Utah's HB 76 page only gained "View Submitted Reports" links; the filings themselves (5 land-use notifications, 1 pre-construction report) were on `/data-centers/reports/`. The monitor now watches that page. When a `changed` hit adds a link, follow it before calling it cosmetic.
- 2026-12-03: **Diff the committed snapshots instead of re-fetching to triage.** `git show <rev>:data/state/monitor_fingerprints_snapshots.json` for the before/after sweeps gives the exact words that changed. That took 6 hits to 2 that needed a fetch, in one command.
- 2026-12-03: **Mirrored claim statements are not always verbatim.** CoreWeave's mirrored quote read "for new builds"; the page says "for new self-built data centers". Fetch every new claim's source and store the page's own words. Meta's info sheet is a PDF, so extract it with PyMuPDF.
- 2026-12-03: The Fort Worth city site (`fortworthtexas.gov`) returns 403 to curl but is live; treat it as blocked, not dead.
- 2026-12-03: Sources that produced hits this run: the UT Water Rights monitor (real), the community-benefits claims feed (+2). The upstream moratorium feed had no status moves on our 125 records; the 223 uncarried records are still backlog.

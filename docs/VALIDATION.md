# Validation

## Run the checks

```powershell
python scripts/check_size.py
python -m unittest discover -s tests -v
python -m pip install ".[dev]"
python -m playwright install chromium
python scripts/browser_check.py --capture docs/screenshots
python scripts/benchmark.py --output docs/benchmark.json --browser-python python
```

Playwright is only needed for browser verification. Use `--browser-executable` to select an existing Chromium installation and `--server-python` to run the application under a different supported Python. A fixture test can read a deliberately authorized live GitHub repository when `AIAGENTPM_TEST_GITHUB` is supplied. The normal suite exercises a disposable bare Git remote instead.

## Current results · 16 December 2026

Windows, Python 3.14.6, Chrome and isolated fixtures.

- Backend ran 77 tests. 76 passed and the optional live GitHub read was skipped. New tests cover isolation between two projects with shared IDs, blocked writes to public or unverifiable repositories, resuming briefs from an earlier version, preserving edited briefs, rejected records on Home, projects on a Python without timezone data, expected reports from cron times and reporting history, agents to check on Home, current goals on Home, starting during a background sync and the public data check.
- Browser checks passed at desktop, laptop, tablet and phone sizes. All screenshots were regenerated from the fictional demo projects.
- The scale run below was not repeated for this build. macOS and Linux have not been exercised.

## Results · 15 December 2026

Windows, Python 3.14.6, Chrome and isolated fixtures.

- Backend ran 54 tests. 53 passed, including all three disposable Git remote tests. The optional live GitHub read was skipped. No production push or provider API was tested.
- Browser checks passed at desktop, laptop, tablet and phone sizes. The workflow verifies main-menu Skills, a skill preview, the single Improve page, local experiment tracking, recording results after reload, scoped instructions, a clean sync that preserves the task list, and decision retry after a simulated outage.
- Home wakes for the next reminder, deadline or reporting grace period even without source edits. Regression tests cover the next refresh time, project-specific reviews, changed-record counts, sparse index migration, independent agent work and labeled improvement tasks.
- The core package contains 487,661 bytes of runtime source. The portable build `dist/aiagentpm-2026-12-15.pyz` is 140,396 bytes. In isolated mode with site packages disabled it generated three demo projects, served all ten static resources, and returned Home, Skills, Activity and combined performance and improvement data.
- The [14 December scale run](benchmark-2026-12-14.json) used 100,110 records. The SQLite index took 124.83 MiB compared with 144.78 MiB on [13 December](benchmark-2026-12-13.json). Chrome rendered Home in 1.62 seconds. Filtering took 114 ms. Syncing 100 changed files took 2.69 seconds and an unchanged scan took 1.26 seconds. This run predates the combined Improve page and measures the existing performance query without suggestion generation.

## Previous results · 13 December 2026

Windows with Python 3.14.6 and Chrome, using temporary data directories and fictional repositories.

- Backend ran 48 tests. 44 passed, one live GitHub test was intentionally skipped and three disposable Git remote tests failed during setup. Windows blocked the Git shell with `NtCreateDirectoryObject` access denied. The outside-sandbox launcher failed with `0x80070057`. Remote branch updates, concurrent remote ledger recovery and remote brief publication remain unverified on this build.
- Browser workflows passed at 1440×900, 1280×800, 768×1024 and 390×844. The workflow exercises review state, group filtering, goal details, previews and draft restoration, queued decisions, retry and restart. Earlier screenshots below describe previous builds.
- A periodic worker observed a newly written handoff in a temporary checkout. The test verified all project file contents stayed identical. Other tests cover JSONL field selection, missing sources, malformed lines, edited brief protection, decision readback and fresh-index reconstruction.
- `python scripts/check_size.py` measured 459,741 bytes of runtime files. The portable archive including its launcher and license measured 130,538 bytes. With site packages disabled, the archive generated a demo and served eight static assets plus Home, Activity, Tracking and Goals APIs. The process working set measured 35.89 MiB after those requests. This is one demo measurement.
- The [scale run](benchmark-2026-12-13.json) used 10 repositories, 10,000 files and 100,110 records. Initial indexing took 73.14 seconds. Browser render took 1.61 seconds, task filtering 133 ms and sync for 100 changed files 2.81 seconds. The index occupied 144.78 MiB and peak process memory was 135.68 MiB. These local timings exclude remote fetches.

## Historical results

Projects goal discovery (2026-11-23): every project card now shows Goals, up to three goal titles or an explicit empty state, View goals, and a project-scoped Agent instructions prompt. All 32 backend tests ran successfully (31 passed, one optional live GitHub skip), and browser workflows passed at all four viewports. Checks cover populated cards, empty cards, scoped prompt copying, and the direct goal link. Screenshots in `.local/project-goals-discovery-check` were inspected; the running workspace was also verified with both empty project cards and a working View goals link.

Project goals and GitHub description validation (2026-11-23): 32 backend tests ran, with 31 passing and the optional live GitHub test skipped. Tests cover legacy and structured goal validation, measured progress, unknown versus observed zero, decreasing and maintenance targets, same-project links, GitHub authentication/header handling, fixed endpoints and redirect rejection, cache precedence, failure retention, restart persistence, and the queued HTTP refresh workflow. GitHub responses and credentials in automated tests are mocked.

The browser workflow passed in Chrome at all four viewports, including goal summaries/details, per-goal and project prompts with valid examples, linked task/artifact/evidence previews, escaped GitHub descriptions, source and refresh details, reload, and all existing workflows. Desktop and mobile screenshots under `.local/goals-check` were visually inspected. CLI-generated fixtures in `.local/goals-demo-projects` also validated project definitions and the observed 70% sample goal progress. Browser invocation used the test-only Playwright setup documented below, with capture output `.local/goals-check`.

Tools & access validation (2026-11-23): `python -m unittest discover -s tests -v` ran 26 tests, with 25 passing and the optional live GitHub test skipped. The browser workflow passed in Chrome at 1440×900, 1280×800, 768×1024, and 390×844, including tool/project/agent views, filtering by credential reference, inventory and per-tool prompt copying, source preview, reload, and empty inventories. Screenshots in `.local/tools-access-check` were inspected for desktop/mobile layout. Browser checks used a separate data directory and test-only Playwright under `.local/tools-test-deps`:

```powershell
$env:PYTHONPATH = (Resolve-Path .local/tools-test-deps).Path
python scripts/browser_check.py --browser-executable 'C:/Program Files/Google/Chrome/Application/chrome.exe' --capture .local/tools-access-check
```

| Area | Verified result |
|---|---|
| Package and startup | Built and installed into a clean Python 3.14 environment. Served packaged assets, loaded the protocol schema, and indexed all three demo repositories. |
| Python and SQLite | 21 tests passed on Windows under Python 3.12.3 and 3.14.4. The optional live GitHub test was skipped on both. |
| Protocol and onboarding | Valid and invalid Markdown, deterministic IDs, date offsets, scope, deduplication, safe paths, repeated setup, shared agent assignments, and schedule maintenance. |
| Persistence and synchronization | SQLite migration and rollback, incremental updates and deletes, offline cached reads, durable decisions, reopen and rebuild, authorized Git write-back, rejected writes, and conflict confirmation. |
| Browser | All primary views and details, task filtering and sorting, task completion/reopen and edit, copy, safe preview, a publishing handoff, a visible pending decision, retry, reload and restart, agent filtering, performance and download, global keyboard search, and manual refresh. |
| Connectors | CSV preview, validation and idempotent import. GA4 and Stripe normalization, pagination and provider errors verified with mock responses. |
| Scale | 10 repositories, 100 agent assignments, 10,000 reports and 100,110 canonical records. All measured performance targets met on the Windows test machine. |

The Git tests use the same managed repository code as GitHub, with a file transport limited to tests. Live authenticated GitHub, GA4, and Stripe checks were outside this run. macOS and Linux behavior has not been exercised on those platforms.

## Screenshots

Four Chromium viewport runs covered Home, Projects, project detail, Agents, agent detail, Artifacts, Performance, task detail, empty workspace, and a repository sync issue. Screenshots also show each funnel layout and a pending decision.

| Viewport | Evidence |
|---|---|
| 1440 × 900 desktop | [Home](screenshots/desktop-todo-list.png), [Performance](screenshots/desktop-performance.png), [sync issue](screenshots/desktop-sync-issue.png) |
| 1280 × 800 laptop | [Projects](screenshots/laptop-projects.png), [task details](screenshots/laptop-task-detail.png) |
| 768 × 1024 tablet | [Agents](screenshots/tablet-agents.png), [agent detail](screenshots/tablet-agent-detail.png), [funnel](screenshots/tablet-funnel.png) |
| 390 × 844 mobile | [Home](screenshots/mobile-todo-list.png), [Artifacts](screenshots/mobile-artifacts.png), [funnel](screenshots/mobile-funnel.png), [empty workspace](screenshots/mobile-empty.png) |

Visual fixes included styled sort controls, wider mobile filters, reflowed tablet tables, more readable mobile chart labels, and shorter repository labels. Browser assertions checked layout overflow, focus visibility, and HTTP and JavaScript errors.

## Benchmark

| Operation | Measured | Target |
|---|---:|---:|
| Warm index initialization | 0.003 s | < 3 s |
| Chromium Home render | 1.04 s | < 2 s |
| 10,000-task filtered search | 154 ms | < 300 ms |
| Incremental sync of 100 changed reports | 2.85 s | < 10 s |
| Initial index of 10,000 reports | 61.32 s | < 120 s |
| Peak Python process memory during run | 72.15 MiB | < 200 MB |

Benchmark measurements exclude fixture creation and network cloning from index timings. The initial browser timing includes page navigation through rendering the first task row. See [raw measurements](benchmark.json).

# Changelog

All notable changes to this fork are documented here, following [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

### Added

- `open-mechanic diagnose` and an "AI Diagnosis" item in the tools menu. They check for `ANTHROPIC_API_KEY`, read the fault codes and one sensor snapshot, show the vehicle, the codes and the sensor count, and ask before anything leaves the machine. The default answer is no, closed input counts as no, and `--yes` skips the question. No VIN is sent. The result is shown, written to the JSONL log and saved as a `diagnosis_results` row. The tool stays read-only.
- Colour in the Severity column of the Fault Codes table (info, warning, critical). The diagnosis output escapes the model's text, so a stray bracket can't break the display.
- SQLite session logging. Each CLI session is also written to the database at `DB_PATH` (default `data/sessions.db`), next to the unchanged JSONL log. A database error turns recording off for the rest of the session and logs one `database_error` event, but never stops a scan. If `init_db()` fails, the tool says so and logs to JSONL only.
- Bluetooth adapter detection on Linux. The port scan also checks `/dev/rfcomm*`, and `docs/SETUP_LINUX.md` has a Bluetooth section.
- A `uv.lock` lockfile. Install with `uv sync --locked`.
- Python 3.13 and 3.14 in CI and the package classifiers.
- A security policy that sends reports to GitHub private vulnerability reporting.
- A Dependabot configuration with weekly updates for the Python (uv) dependencies, the website's npm dependencies and GitHub Actions. Minor and patch bumps are grouped, and each updater waits seven days after a release.
- A hardware report issue template for adapter, platform and vehicle results.
- A CI check that the built wheel and source distribution both ship the DTC database.
- Structured outputs for the Claude diagnosis (from Vageesh Hegde's upstream PR #3): the answer comes back in a fixed shape checked by pydantic, through the beta endpoint with server-side fallback (`fallbacks="default"`). A declined, truncated or malformed answer gives the disclaimer-bearing fallback, which is no longer cached.
- A `local` AI provider: any OpenAI-compatible chat-completions server (llama.cpp's llama-server and the like), set with `OPEN_MECHANIC_AI_PROVIDER=local`, `OPEN_MECHANIC_LOCAL_URL` and `OPEN_MECHANIC_LOCAL_MODEL`. Only http(s) URLs without credentials, and redirects are refused.
- An `offline` provider: a basic rule-based diagnosis from the fault code database that sends nothing anywhere. It is used when no provider and no `ANTHROPIC_API_KEY` are set.
- Each CLI diagnosis is saved as a markdown file under `local_data/diagnoses/`, and `scripts/diagnose.py` takes `--markdown PATH`.
- Mode 6 misfire diagnostics (from Josh Archer's upstream PR #2, issue #1): read-only Mode 6 monitor results in a `mode6` tool, `/api/mode6`, the health snapshot, the snapshot API and the AI prompt, with a misfire summary that combines failed misfire monitors, P030x/P031x codes and fuel trims. A pending misfire code is reported as pending, not confirmed.

### Changed

- The default model is `claude-sonnet-5-5` (was `claude-sonnet-4-5`, retired). `max_tokens` went from 1024 to 4096, because Sonnet 5.5 thinks by default and its thinking counts toward the cap. `.env.example` and `AGENTS.md` name the new default.
- The dependency floors in `pyproject.toml` match the versions in `uv.lock` that CI installs. The old floors (for example `anthropic>=0.20.0`) were far below anything tested.
- The local profile's mileage is optional end to end. The `vehicle_profiles` mileage column is nullable, and the diagnosis prompt and cache key say "mileage unknown" instead of failing.
- The website uses TypeScript 7.0.2 (was 5.9.3), with `src/vite-env.d.ts` referencing `vite/client` so `import './style.css'` still type-checks.
- CI installs from `uv.lock` with `uv sync --locked` and runs ruff, mypy and pytest from that environment on Python 3.11 through 3.14. It also runs on pushes and pull requests to the `maintained` branch.
- The CI and Pages workflows use Node 24 actions (checkout, setup-python, cache, setup-node, upload-pages-artifact, deploy-pages), and the site builds on Node 24.
- The docs match the code: the OBDLink EX price ($69.95 at the maker), the README Quick Start (`uv sync --locked`, `open-mechanic diagnose`), Bluetooth adapters and `/dev/rfcomm*`, the `AGENTS.md` repository tree, clone URL and install line, and the bug report template's example command.

### Fixed

- The API extra failed on every request with a `TypeError`: opentelemetry-api 1.46.0 made the `version` and `logger_provider` arguments of `get_logger` keyword-only, and FastAPI 0.165.1 passes them by position. The extra now requires `opentelemetry-api` below 1.46.
- The `datetime.utcnow` deprecation warning on every database insert on Python 3.12 and later. Stored timestamps are unchanged.
- Unclosed-database `ResourceWarning`s in the database tests on Python 3.13 and later.
- The 100% coverage gate failed because `scan_ports()` on macOS had no test.

### Security

- The website uses Vite `^8.4.1` and is relocked. This removes the published advisories on vite 5.4.21, esbuild 0.21.5, postcss 8.5.8, nanoid 3.3.11 and source-map-js 1.2.1. `npm audit` reports no vulnerabilities.
- The CI and Pages workflows have read-only `contents` permission, with Pages write permission on the deploy job only. Checkout no longer persists credentials, and every action is pinned to a commit SHA. zizmor reports no findings, down from 31.

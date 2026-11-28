# Hostel Room Swap Service

UCS503 Software Engineering project, TIET Patiala (2026-27 ODD).

Finds multi-party room swap chains so students stuck with the wrong
hostel room can trade out of it. Each student sees up to three chains,
best for them first; a chain moves only if every member accepts within
three days, and nobody in it ends up worse off.

## Layout

```
code/hostelswap/domain   matching engine, no framework or db imports
code/hostelswap/synth    synthetic pools for demos and benchmarks
code/hostelswap/api.py   fastapi app
code/hostelswap/rounds.py  swap rounds: run, offer, respond, expire, cancel
frontend/                react + typescript ui (built bundle is committed)
db/migrations/           schema, as numbered migrations (python db/migrate.py)
db/seed*.py              demo hostel, warden and an enrolled round
benchmarks/chain_cap.py  reproducible chain-cap benchmark
tests/                   pytest suite
docs/                    mkdocs site, published from main
journals/                weekly journals, one folder per member
project-report-final/    final report (latex)
```

## Setup

``` shell
python -m venv .venv
.venv/Scripts/activate      # source .venv/bin/activate on linux
pip install -e "./code[dev]"
pytest -q
```

Six tests run against a real PostgreSQL and are skipped unless
`TEST_DATABASE_URL` points at a throwaway database (they empty it). CI
always runs them.

## Running the prototype

``` shell
uvicorn hostelswap.api:app --reload
```

Without `DATABASE_URL` the app serves a hardcoded demo cohort. In
production set `APP_ENV=production` (environment or `.env`): the app then
refuses to start without a database instead of serving demo data.

## Database

Put `DATABASE_URL` in `.env` (see `.env.example`), then:

``` shell
python db/migrate.py            # apply pending migrations
python db/migrate.py --status   # see what is applied
```

A schema change is a new file `db/migrations/NNNN_description.sql`;
never edit a migration that has already been applied anywhere.

Live deployment: <https://hostelswap.aakashchawla.space>. Step-by-step
walkthrough of a full round: `docs/tutorial.md`.

## Benchmark

``` shell
python benchmarks/chain_cap.py
```

Ten seeded 300-student cohorts at chain caps 5, 8 and 10; prints the
share of students offered a chain, served, and mean satisfaction.

## Docs

``` shell
make docs
```

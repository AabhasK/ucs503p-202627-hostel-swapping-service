![Thapar Institute of Engineering and Technology](assets/Thapar-logo.png){ .tiet-logo }

**UCS503: Software Engineering (Project)**  
**TIET Patiala**

# Hostel Room Swap Service

**Author(s)**:

- Aakash Chawla, CSED, `1024031097`
- Aabhas Khandelwal, CSED, `1024030673`
- Joy Soni, CSED, `1024030674`

Group `3C51`, under Dr. Raghav B. Venkataramaiyer.

![A hostel at TIET](assets/hostel-m.png)

## Problem

Students are allocated hostel rooms they did not ask for -- wrong
hostel, wrong floor, wrong roommate, wrong room type. Direct one-to-one
swaps rarely work, because two students hardly ever want exactly what
the other has.

A three-way rotation usually does work: A takes B's room, B takes C's,
C takes A's. Nobody can find those chains by hand across a few thousand
rooms.

## What it does

Students enrol in a swap round and set weighted preferences over
floor, side, attached washroom, room type and roommate, marking any of
them as hard (must have) or soft (nice to have). After the warden runs
the matching, each student sees up to three swap chains that include
them, best for them first, with every member's move and match
percentage.

A student offers one chain to the others in it. It goes through only if
every member accepts within three days; one rejection ends it, and an
unanswered chain expires so nobody stays blocked. The warden can
withdraw a stuck chain or cancel the whole round.

| Rule                                         | Value                                  |
| -------------------------------------------- | -------------------------------------- |
| Nobody in an offered chain ends up worse off | always                                 |
| Longest chain offered                        | 8 students (warden can change per run) |
| Time to reply                                | 3 days                                 |
| Chains shown per student                     | up to 3                                |

![A double room](assets/room.png){ width=280 }

## Approach

The pool is closed: the only rooms available are the ones the
participants already hold. So a solution is a permutation of students
over bed slots, and the swap chains are that permutation's cycles.

- **Hungarian algorithm** (`scipy.optimize.linear_sum_assignment`) over
  a students x slots cost matrix finds the best permutation.
- **Murty's algorithm** enumerates the next best ones, which matters
  because the optimal assignment often makes somebody worse off and
  gets rejected.
- A **feasibility layer** keeps only chains where nobody loses and at
  least one student gains.

Why ranking alternatives matters: on the built-in 30-student cohort the
single best assignment needs a 28-student chain, while one of the 50
best reaches the same 77% satisfaction with no chain longer than 11.

## Running it

```shell
pip install -e "./code[dev]"
pytest -q
uvicorn hostelswap.api:app --reload
```

Then open <http://127.0.0.1:8000>. Without `DATABASE_URL` the app
serves a built-in demo cohort, so no database is needed to try it. The
[tutorial](tutorial.md) walks a full round with a database, and the
[API reference](api-reference.md) lists every endpoint.

The deployed app is at <https://hostelswap.aakashchawla.space>.

To work on the web UI, run the Vite dev server next to the API. It
proxies `/api` to port 8000:

```shell
npm --prefix frontend install
npm --prefix frontend run dev
```

## Status

- Matching engine, fairness filter and chain cap: done, unit-tested,
  with the k-best order checked against brute force.
- Swap rounds: enrol, set priorities, lock and run, offer chains,
  respond, execute.
- Three-day proposal deadlines; the warden can withdraw a chain or
  cancel a round, which frees its members.
- FastAPI backend with student and admin logins, on Postgres
  (Supabase), with schema migrations in `db/migrations/` (four so far).
- React + TypeScript web UI for students and admins.
- Profile check on first sign-in, password change, and password reset
  by a one-time email link; repeated wrong passwords are rate-limited.
- 179 tests: 173 unit and integration, plus 6 that run against a real
  PostgreSQL when `TEST_DATABASE_URL` is set (always in CI).
- Reproducible chain-cap benchmark: `python benchmarks/chain_cap.py`.

## Reports

- [Project proposal](https://github.com/AakashChawla07/ucs503p-202627-hostel-swapping-service/blob/main/project-proposal/project-report.pdf)
- [Prototype-stage report](https://github.com/AakashChawla07/ucs503p-202627-hostel-swapping-service/blob/main/project-report-prototype-stage/report-prototype.pdf)
- [Final report](https://github.com/AakashChawla07/ucs503p-202627-hostel-swapping-service/blob/main/project-report-final/main.pdf)

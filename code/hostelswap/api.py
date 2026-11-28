"""Web API for the swap matcher."""

import logging
import re
import time
from datetime import datetime, timezone
from contextlib import asynccontextmanager
from pathlib import Path
from statistics import fmean

import psycopg
import psycopg_pool
from fastapi import BackgroundTasks, Cookie, Depends, FastAPI, HTTPException, Query, Request, Response
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from .domain.matrix import build_matrix
from .domain.cycles import decompose
from .domain.feasibility import feasible_chains
from .domain.kbest import k_best
from .domain.ranking import Outcome
from .domain.preferences import Criterion
from . import auth, db, mailer, rounds
from .auth import CurrentUser
from .demo_data import build_pool

# Show where data comes from in the server console, so a database read
# is visible while it happens rather than only inferable afterwards.
logging.basicConfig(
    level=logging.INFO, format="%(levelname)s:     %(message)s"
)
log = logging.getLogger("hostelswap.api")

@asynccontextmanager
async def lifespan(_app: FastAPI):
    # Crash the worker at boot (systemd shows it) rather than serve demo
    # data to real students because the server's .env is wrong.
    db.require_dsn_in_production()
    yield


app = FastAPI(title="Hostel Swap", lifespan=lifespan)


@app.exception_handler(psycopg_pool.PoolTimeout)
@app.exception_handler(psycopg.OperationalError)
async def database_unavailable(_request: Request, exc: Exception):
    """A busy or unreachable database is a 503 the page can explain,
    not a stack trace."""
    log.error("database unavailable: %s", exc)
    return JSONResponse(
        status_code=503,
        content={"detail": "The service is busy right now. Please try again in a moment."},
    )

# The web UI is a built React bundle. `webui/` is checked in, so the
# server needs no Node toolchain to run; rebuild it with
# `npm --prefix frontend run build` after changing anything under
# frontend/src.
WEBUI = Path(__file__).parent / "webui"
ASSETS = Path(__file__).parents[2] / "assets"
if WEBUI.is_dir():
    app.mount("/webui", StaticFiles(directory=WEBUI), name="webui")
if ASSETS.is_dir():
    app.mount("/assets", StaticFiles(directory=ASSETS), name="assets")


def page() -> FileResponse:
    """The single-page app. Every signed-in route renders the same
    bundle; which screen appears is the router's business, not ours."""
    index = WEBUI / "index.html"
    if not index.is_file():
        raise HTTPException(
            status_code=503,
            detail="web UI is not built: run `npm --prefix frontend install && "
                   "npm --prefix frontend run build`",
        )
    return FileResponse(index)

# Murty's explores K alternative assignments. Measured on this pool every
# K reaches the same 80% satisfaction, but a larger K finds a shorter
# chain -- 12 students at K=1, 4 at K=80 -- and still runs in 0.03s.
K = 80

LABELS = {
    Criterion.ROOM: "Room",
    Criterion.HOSTEL: "Hostel",
    Criterion.FLOOR: "Floor",
    Criterion.DIRECTION: "Direction",
    Criterion.WASHROOM: "Washroom",
    Criterion.ROOM_TYPE: "Room type",
    Criterion.ROOMMATE: "Roommate",
}


def label(preference, names) -> str:
    value = preference.value
    if preference.criterion is Criterion.ROOMMATE:
        value = names.get(str(value), value)
    elif isinstance(value, bool):
        value = "attached" if value else "common"
    elif hasattr(value, "value"):
        value = value.value
    return f"{LABELS[preference.criterion]}: {value}"


def cohort_match(pool, matrix, outcomes) -> float:
    """Mean satisfaction across every student, not just the movers.

    Selecting on this rather than on the movers' average is deliberate.
    A two-person swap where both reach 100% averages better than a
    28-person rotation that lifts the whole hostel -- but it helps 26
    fewer students.
    """
    return fmean(
        outcomes[s.id].match.value
        if s.id in outcomes
        else matrix.score_for(s.id, pool.current_slot_id(s.id)).value
        for s in pool.students
    )


def executable(pool, matrix, assignment):
    """Chains of an assignment that every member would approve, plus
    what each of those members ends up with."""
    chains = feasible_chains(pool, matrix, assignment, decompose(pool, assignment))
    outcomes = {}
    for chain in chains:
        for sid in chain.students:
            to_slot = assignment.slot_by_student[sid]
            current = matrix.score_for(sid, pool.current_slot_id(sid))
            match = matrix.score_for(sid, to_slot)
            outcomes[sid] = Outcome(
                student_id=sid,
                from_slot_id=pool.current_slot_id(sid),
                to_slot_id=to_slot,
                match=match,
                delta=match.value - current.value,
            )
    return chains, outcomes


def current_pool():
    """Read the cohort from Postgres when configured, else the fixed table."""
    connection = db.dsn()
    if connection:
        return db.load_pool(connection), "postgres"
    db.require_dsn_in_production()
    return build_pool(), "hardcoded table"


@app.get("/")
def home():
    return RedirectResponse(url="/login")


@app.get("/login")
def login_page():
    return page()


@app.get("/reset-password")
def reset_password_page():
    return page()


@app.get("/student")
def student_page():
    return page()


@app.get("/admin")
def admin_page():
    return page()


def staff_or_local_demo(
    request: Request,
    session: str | None = Cookie(default=None, alias=auth.COOKIE_NAME),
) -> CurrentUser | None:
    """Admin only, except for a local run with no database at all, where
    the built-in demo cohort is the whole point and there is no data of
    anyone's to protect."""
    if not db.dsn() and not db.is_production():
        return None
    user = auth.current_user(request, session)
    if user.role != "admin":
        raise HTTPException(status_code=403, detail="admin access required")
    return user


@app.get("/api/schema")
def schema(_user: CurrentUser | None = Depends(staff_or_local_demo)):
    """The live database structure, read from Postgres at request time."""
    connection = db.dsn()
    if not connection:
        return {"connected": False, "tables": []}
    return {"connected": True, "tables": db.describe(connection)}


DEMO_TTL = 60.0
_demo_cache: dict[int, tuple[float, dict]] = {}


@app.get("/api/demo")
def demo(
    k: int = Query(K, ge=1, le=200),
    _user: CurrentUser | None = Depends(staff_or_local_demo),
):
    """The engine run is expensive, so a database-backed result is reused
    for a minute rather than recomputed per request."""
    cacheable = bool(db.dsn())
    hit = _demo_cache.get(k)
    if cacheable and hit and hit[0] > time.monotonic():
        return hit[1]
    result = _run_demo(k)
    if cacheable:
        _demo_cache[k] = (time.monotonic() + DEMO_TTL, result)
    return result


def _run_demo(k: int) -> dict:
    pool, source = current_pool()
    matrix = build_matrix(pool)
    names = {s.id: s.name for s in pool.students}
    # Hungarian gives the best assignment; Murty gives K alternatives.
    # Take the one that leaves the cohort best off, and among equals
    # prefer the one that executes in shorter chains.
    candidates = []
    for assignment in k_best(matrix, k):
        chains, outcomes = executable(pool, matrix, assignment)
        if chains:
            candidates.append((chains, outcomes))
    best_chains, best = max(
        candidates,
        key=lambda c: (round(cohort_match(pool, matrix, c[1]), 4),
                       -max(ch.length for ch in c[0])),
        default=(None, {}),
    )

    students = []
    for student in pool.students:
        now = matrix.score_for(student.id, pool.current_slot_id(student.id))
        outcome = best.get(student.id)
        match = outcome.match if outcome else now
        students.append(
            {
                "name": student.name,
                "room": pool.current_room(student.id).id,
                "newRoom": pool.room_of_slot(outcome.to_slot_id).id if outcome else None,
                "before": now.percentage,
                "after": match.percentage,
                "asked": [
                    label(p, names) for p in pool.preferences_of(student.id).preferences
                ],
                "got": [label(p, names) for p in match.satisfied],
                "missed": [label(p, names) for p in match.unsatisfied],
            }
        )

    return {
        "engine": f"Hungarian (scipy) + Murty K-best, K={k}",
        "source": source,
        "hostel": "A",
        "before": round(cohort_match(pool, matrix, {}) * 100),
        "after": round(cohort_match(pool, matrix, best) * 100),
        "moved": sum(1 for s in students if s["newRoom"]),
        "improved": sum(1 for s in students if s["after"] > s["before"]),
        "perfect": sum(1 for s in students if s["after"] == 100),
        "worseOff": sum(1 for s in students if s["after"] < s["before"]),
        "chains": [
            [
                {
                    "name": names[sid],
                    "from": pool.room_of_slot(best[sid].from_slot_id).id,
                    "to": pool.room_of_slot(best[sid].to_slot_id).id,
                    "after": best[sid].match.percentage,
                }
                for sid in chain.students
            ]
            for chain in (best_chains or [])
        ],
        "students": students,
    }


def _connection() -> str:
    connection = db.dsn()
    if not connection:
        raise HTTPException(status_code=503, detail="no database configured")
    return connection


# --------------------------------------------------------------------------
# Auth
# --------------------------------------------------------------------------

class LoginBody(BaseModel):
    identifier: str = Field(min_length=1, max_length=254)
    password: str = Field(min_length=1, max_length=128)


def _client_key(request: Request, identifier: str) -> str:
    host = request.client.host if request.client else "?"
    return f"{identifier.strip().lower()}|{host}"


@app.post("/api/auth/login")
def login(body: LoginBody, request: Request, response: Response):
    connection = _connection()
    key = _client_key(request, body.identifier)
    wait = auth.login_limiter.retry_after(key)
    if wait:
        raise HTTPException(
            status_code=429,
            detail=f"Too many failed attempts. Try again in {max(1, wait // 60)} minute(s).",
            headers={"Retry-After": str(wait)},
        )
    student = db.fetch_student_credentials(connection, body.identifier.strip())
    if not student or not student["password_hash"] or not auth.verify_password(
        body.password, student["password_hash"]
    ):
        auth.login_limiter.record_failure(key)
        raise HTTPException(status_code=401, detail="invalid credentials")
    auth.login_limiter.reset(key)

    must_change = bool(student.get("must_change_password"))
    if auth.needs_rehash(student["password_hash"]):
        # Upgrade old hashes to the current cost while we hold the plaintext.
        db.set_password(connection, student["id"], auth.hash_password(body.password), must_change)

    token = auth.new_session_token()
    db.create_session(connection, token, student["id"], auth.session_expiry())
    # Secure: the browser never sends the session over plain HTTP. Only
    # in production, since local dev runs on http://localhost, where
    # Safari drops Secure cookies and login would silently fail.
    response.set_cookie(
        auth.COOKIE_NAME, token, httponly=True, samesite="lax",
        secure=db.is_production(),
        max_age=int(auth.SESSION_LIFETIME.total_seconds()),
    )
    return {
        "role": student["role"], "name": student["name"], "rollNo": student["roll_no"],
        "mustChangePassword": must_change,
        "profileCompleted": bool(student.get("profile_completed", True))
        or student["role"] != "student",
    }


@app.post("/api/auth/logout")
def logout(
    response: Response,
    session: str | None = Cookie(default=None, alias=auth.COOKIE_NAME),
    user: CurrentUser = Depends(auth.current_user),
):
    # Drop the row and the cached copy of it, not just the cookie: a
    # token that outlives the logout would still authenticate anyone
    # holding it until the cache entry aged out.
    db.delete_session(_connection(), session)
    auth.forget_session(session)
    response.delete_cookie(
        auth.COOKIE_NAME, httponly=True, samesite="lax", secure=db.is_production()
    )
    return {"ok": True}


@app.get("/api/auth/me")
def me(user: CurrentUser = Depends(auth.current_user)):
    return {
        "role": user.role, "name": user.name, "rollNo": user.roll_no,
        "mustChangePassword": user.must_change_password,
        "profileCompleted": user.profile_completed or user.role != "student",
    }


class PasswordBody(BaseModel):
    currentPassword: str = Field(min_length=1, max_length=128)
    newPassword: str = Field(max_length=128)


@app.post("/api/auth/password")
def change_password(
    body: PasswordBody,
    request: Request,
    session: str | None = Cookie(default=None, alias=auth.COOKIE_NAME),
    user: CurrentUser = Depends(auth.current_user),
):
    """Change your own password. Every other session is signed out."""
    connection = _connection()
    key = _client_key(request, f"pw:{user.roll_no}")
    wait = auth.login_limiter.retry_after(key)
    if wait:
        raise HTTPException(
            status_code=429, detail="Too many failed attempts. Try again later.",
            headers={"Retry-After": str(wait)},
        )
    stored = db.fetch_student_credentials(connection, user.roll_no)
    if not stored or not stored["password_hash"] or not auth.verify_password(
        body.currentPassword, stored["password_hash"]
    ):
        auth.login_limiter.record_failure(key)
        raise HTTPException(status_code=403, detail="Your current password is not right.")
    try:
        auth.check_new_password(body.newPassword)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if body.newPassword == body.currentPassword:
        raise HTTPException(status_code=400, detail="Choose a password you have not used.")
    auth.login_limiter.reset(key)
    db.set_password(
        connection, user.id, auth.hash_password(body.newPassword), False, keep_token=session
    )
    auth.clear_session_cache()
    db.record_audit(connection, user.id, "password.change", user.roll_no)
    return {"ok": True}


class ProfileBody(BaseModel):
    name: str = Field(min_length=2, max_length=100)
    rollNo: str = Field(min_length=4, max_length=20, pattern=r"^[A-Za-z0-9]+$")
    email: str = Field(max_length=254)


_EMAIL = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


@app.get("/api/auth/profile")
def get_profile(user: CurrentUser = Depends(auth.current_user)):
    profile = db.fetch_profile(_connection(), user.id)
    if profile is None:
        raise HTTPException(status_code=404, detail="no such account")
    return profile


@app.put("/api/auth/profile")
def save_profile(body: ProfileBody, user: CurrentUser = Depends(auth.current_user)):
    """Confirm or correct name, roll number and email. Students must do this
    once before anything else; it can be edited again later."""
    email = body.email.strip().lower()
    if not _EMAIL.match(email):
        raise HTTPException(status_code=400, detail="Enter a valid email address.")
    name = " ".join(body.name.split())
    if len(name) < 2:
        raise HTTPException(status_code=400, detail="Enter your full name.")
    connection = _connection()
    try:
        db.update_profile(connection, user.id, name, body.rollNo.strip(), email)
    except db.ProfileConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    auth.clear_session_cache()
    db.record_audit(connection, user.id, "profile.save", body.rollNo.strip())
    return {"ok": True, "name": name, "rollNo": body.rollNo.strip(), "email": email}


class ForgotBody(BaseModel):
    email: str = Field(min_length=3, max_length=254)


RESET_REPLY = {
    "ok": True,
    "message": "If an account uses that email, a reset link is on its way. It works for 30 minutes.",
}


def _send_reset_link(connection: str, student: dict, link_base: str) -> None:
    token, token_hash = auth.new_reset_token()
    db.create_password_reset(
        connection, student["id"], token_hash,
        datetime.now(timezone.utc) + auth.RESET_LIFETIME,
    )
    mailer.send(
        student["email"],
        "Reset your Hostel Swap password",
        f"Hello {student['name']},\n\nUse this link to choose a new password. "
        f"It works once, for 30 minutes:\n\n{link_base}/reset-password?token={token}\n\n"
        "If you did not ask for this, ignore this email; your password has not changed.\n",
    )


@app.post("/api/auth/forgot-password")
def forgot_password(body: ForgotBody, request: Request, background: BackgroundTasks):
    """Always answers the same way, so it cannot be used to find out which
    emails are registered. The mail is sent after the reply for the same
    reason: a registered address must not answer more slowly."""
    connection = _connection()
    email = body.email.strip().lower()
    host = request.client.host if request.client else "?"
    key = f"reset|{host}"
    if auth.reset_limiter.retry_after(key):
        raise HTTPException(status_code=429, detail="Too many requests. Try again in a few minutes.")
    auth.reset_limiter.record_failure(key)

    student = db.fetch_student_by_email(connection, email) if _EMAIL.match(email) else None
    if student is not None:
        base = db._setting("APP_BASE_URL") or str(request.base_url)
        background.add_task(_send_reset_link, connection, student, base.rstrip("/"))
    return RESET_REPLY


class ResetBody(BaseModel):
    token: str = Field(min_length=10, max_length=200)
    newPassword: str = Field(max_length=128)


@app.post("/api/auth/reset-password")
def reset_password(body: ResetBody):
    connection = _connection()
    try:
        auth.check_new_password(body.newPassword)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    student_id = db.consume_password_reset(connection, auth.hash_reset_token(body.token))
    if student_id is None:
        raise HTTPException(
            status_code=400, detail="This link has expired or was already used. Request a new one."
        )
    db.set_password(connection, student_id, auth.hash_password(body.newPassword), False)
    auth.clear_session_cache()
    db.record_audit(connection, student_id, "password.reset_by_email")
    return {"ok": True}


# --------------------------------------------------------------------------
# Student
# --------------------------------------------------------------------------

require_student = auth.require_role("student")
require_admin = auth.require_role("admin")


@app.get("/api/student/room")
def student_room(user: CurrentUser = Depends(require_student)):
    connection = _connection()
    room = db.fetch_student_room(connection, user.id)
    if room is None:
        raise HTTPException(status_code=404, detail="no current room on file")
    return room


@app.get("/api/student/round")
def student_round(user: CurrentUser = Depends(require_student)):
    connection = _connection()
    status = db.fetch_student_round_status(connection, user.id)
    if status is None:
        raise HTTPException(status_code=404, detail="no current room on file")
    return {"round": status["round"]}


class EnrollBody(BaseModel):
    enrolled: bool


@app.post("/api/student/round/{round_id}/enroll")
def student_enroll(round_id: str, body: EnrollBody, user: CurrentUser = Depends(require_student)):
    connection = _connection()
    try:
        rounds.enroll(connection, round_id, user.id, body.enrolled)
    except rounds.InvalidRoundState as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}


@app.get("/api/student/round/{round_id}/room-types")
def student_room_types(round_id: str, user: CurrentUser = Depends(require_student)):
    connection = _connection()
    room_types = db.fetch_round_room_types(connection, round_id)
    if room_types is None:
        raise HTTPException(status_code=404, detail="no such round")
    return {"roomTypes": room_types}


class PriorityItem(BaseModel):
    criterion: str
    value: str
    weight: float = 1.0


class PrioritiesBody(BaseModel):
    priorities: list[PriorityItem]


@app.get("/api/student/round/{round_id}/priorities")
def student_get_priorities(round_id: str, user: CurrentUser = Depends(require_student)):
    connection = _connection()
    return {"priorities": db.fetch_preferences(connection, user.id, round_id)}


@app.put("/api/student/round/{round_id}/priorities")
def student_priorities(
    round_id: str, body: PrioritiesBody, user: CurrentUser = Depends(require_student)
):
    connection = _connection()
    try:
        rounds.save_priorities(
            connection, round_id, user.id,
            [p.model_dump() for p in body.priorities],
        )
    except rounds.InvalidRoundState as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}


class RoommateBody(BaseModel):
    rollNo: str


class RoommateAnswerBody(BaseModel):
    accept: bool


@app.get("/api/student/round/{round_id}/roommate")
def student_roommate(round_id: str, user: CurrentUser = Depends(require_student)):
    """The pairing this student asked for, and the asks awaiting them."""
    return db.fetch_roommate_state(_connection(), round_id, user.id)


@app.post("/api/student/round/{round_id}/roommate")
def student_request_roommate(
    round_id: str, body: RoommateBody, user: CurrentUser = Depends(require_student)
):
    connection = _connection()
    try:
        return rounds.request_roommate(connection, round_id, user.id, body.rollNo.strip())
    except rounds.InvalidRoundState as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except db.NoSuchStudent as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.delete("/api/student/round/{round_id}/roommate")
def student_withdraw_roommate(round_id: str, user: CurrentUser = Depends(require_student)):
    connection = _connection()
    try:
        rounds.withdraw_roommate(connection, round_id, user.id)
    except rounds.InvalidRoundState as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    return {"ok": True}


@app.post("/api/student/roommate-requests/{request_id}/respond")
def student_answer_roommate(
    request_id: str, body: RoommateAnswerBody, user: CurrentUser = Depends(require_student)
):
    connection = _connection()
    try:
        return {"status": rounds.answer_roommate(connection, request_id, user.id, body.accept)}
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.get("/api/student/round/{round_id}/results")
def student_results(round_id: str, user: CurrentUser = Depends(require_student)):
    """The chains this student could take, best for them first.

    Options are recommendations, not a plan: two students can be looking
    at chains that cannot both happen. The first to offer reserves its
    members, and every other chain containing any of them is marked
    taken here rather than failing only when someone clicks offer.
    """
    connection = _connection()
    results = db.fetch_round_results(connection, round_id)
    if results is None:
        raise HTTPException(status_code=404, detail="no such round")
    if results["status"] != "completed":
        return {"ready": False, "options": []}

    mine = []
    for chain in results["options"]:
        me = next((m for m in chain["members"] if m["rollNo"] == user.roll_no), None)
        if me is None:
            continue
        taken = [
            m["name"] for m in chain["members"]
            if m["committed"] and m["rollNo"] != user.roll_no
        ]
        mine.append(
            chain | {
                "myMatch": me["match"],
                "myFrom": me["from"],
                "myTo": me["to"],
                "available": not taken,
                "takenBy": taken,
            }
        )

    # Best for this student first, and among equals the chain with the
    # fewest people who have to agree. Chains gone to someone else sink
    # to the bottom instead of disappearing, so the page can say why.
    mine.sort(key=lambda c: (not c["available"], -c["myMatch"], len(c["members"])))

    # Several chains can land this student in the same room and differ
    # only in who else moves. That is one choice to them, so keep the
    # shortest way to each room they could reach and drop the rest.
    by_room: dict[str, dict] = {}
    for chain in mine:
        by_room.setdefault(chain["myTo"], chain)
    return {"ready": True, "options": list(by_room.values())[:rounds.PER_STUDENT_OPTIONS]}


class OfferBody(BaseModel):
    optionKind: str
    chainNo: int


@app.post("/api/student/round/{round_id}/chains/offer")
def student_offer(round_id: str, body: OfferBody, user: CurrentUser = Depends(require_student)):
    connection = _connection()
    try:
        proposal_id = rounds.offer_chain(
            connection, round_id, user.roll_no, body.optionKind, body.chainNo
        )
    except rounds.InvalidRoundState as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except PermissionError as exc:
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except db.AlreadyReserved as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.record_audit(connection, user.id, "chain.offer", round_id, f"proposal {proposal_id}")
    return {"proposalId": proposal_id}


@app.get("/api/student/proposals")
def student_proposals(user: CurrentUser = Depends(require_student)):
    connection = _connection()
    return {"proposals": db.fetch_student_proposals(connection, user.id)}


class RespondBody(BaseModel):
    accept: bool


@app.post("/api/student/proposals/{proposal_id}/respond")
def student_respond(
    proposal_id: str, body: RespondBody, user: CurrentUser = Depends(require_student)
):
    connection = _connection()
    try:
        result = rounds.respond(connection, proposal_id, user.roll_no, body.accept)
    except rounds.InvalidRoundState as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    db.record_audit(
        connection, user.id, "proposal.accept" if body.accept else "proposal.decline",
        proposal_id,
    )
    return result


# --------------------------------------------------------------------------
# Admin
# --------------------------------------------------------------------------

@app.get("/api/admin/hostels")
def admin_hostels(user: CurrentUser = Depends(require_admin)):
    connection = _connection()
    return {"hostels": db.fetch_hostels(connection)}


@app.get("/api/admin/hostels/{hostel_id}/round")
def admin_hostel_round(hostel_id: str, user: CurrentUser = Depends(require_admin)):
    connection = _connection()
    return {"round": db.fetch_active_round_for_hostel(connection, hostel_id)}


class RoomTypeBody(BaseModel):
    roomType: str = Field(min_length=1, max_length=16, pattern=r"^[A-Za-z0-9]+$")
    quantity: int = Field(ge=0, le=10_000)


def _known_hostel(connection: str, hostel_id: str) -> None:
    if not db.hostel_exists(connection, hostel_id):
        raise HTTPException(status_code=404, detail="no such hostel")


@app.put("/api/admin/hostels/{hostel_id}/room-types")
def admin_set_room_type(
    hostel_id: str, body: RoomTypeBody, user: CurrentUser = Depends(require_admin)
):
    connection = _connection()
    _known_hostel(connection, hostel_id)
    db.upsert_room_type_quantity(connection, hostel_id, body.roomType, body.quantity)
    db.record_audit(
        connection, user.id, "roomtype.set", hostel_id, f"{body.roomType}={body.quantity}"
    )
    return {"ok": True}


@app.get("/api/admin/hostels/{hostel_id}/room-types")
def admin_room_types(hostel_id: str, user: CurrentUser = Depends(require_admin)):
    connection = _connection()
    return {"roomTypes": db.fetch_room_type_catalog(connection, hostel_id)}


class CreateRoundBody(BaseModel):
    hostelId: str


@app.post("/api/admin/rounds")
def admin_create_round(body: CreateRoundBody, user: CurrentUser = Depends(require_admin)):
    connection = _connection()
    _known_hostel(connection, body.hostelId)
    round_id = db.create_round(connection, body.hostelId)
    db.record_audit(connection, user.id, "round.create", round_id, body.hostelId)
    return {"roundId": round_id}


def _guard(action):
    """Run a workflow action: a wrong state is 409, a missing row 404."""
    try:
        return action()
    except rounds.InvalidRoundState as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc


@app.post("/api/admin/rounds/{round_id}/open")
def admin_open_round(round_id: str, user: CurrentUser = Depends(require_admin)):
    connection = _connection()
    _guard(lambda: rounds.open_round(connection, round_id))
    db.record_audit(connection, user.id, "round.open", round_id)
    return {"ok": True}


@app.post("/api/admin/rounds/{round_id}/cancel")
def admin_cancel_round(round_id: str, user: CurrentUser = Depends(require_admin)):
    connection = _connection()
    _guard(lambda: rounds.cancel_round(connection, round_id))
    db.record_audit(connection, user.id, "round.cancel", round_id)
    return {"ok": True}


@app.post("/api/admin/proposals/{proposal_id}/cancel")
def admin_cancel_proposal(proposal_id: str, user: CurrentUser = Depends(require_admin)):
    connection = _connection()
    _guard(lambda: rounds.cancel_proposal(connection, proposal_id))
    db.record_audit(connection, user.id, "proposal.cancel", proposal_id)
    return {"ok": True}


@app.post("/api/admin/rounds/{round_id}/lock-and-run")
def admin_lock_and_run(
    round_id: str,
    k: int = Query(50, ge=1, le=200),
    max_chain: int | None = rounds.MAX_CHAIN,
    user: CurrentUser = Depends(require_admin),
):
    """`max_chain` limits how many students one offer may move together;
    omit it to use the round default. Validated here rather than letting
    the domain's ValueError through, which this endpoint reports as a
    missing round."""
    if max_chain is not None and max_chain < 2:
        raise HTTPException(status_code=400, detail="max_chain must be at least 2")
    connection = _connection()
    result = _guard(lambda: rounds.lock_and_run(connection, round_id, k, max_chain))
    db.record_audit(connection, user.id, "round.lock_and_run", round_id, f"k={k} max_chain={max_chain}")
    return result


@app.get("/api/admin/rounds/{round_id}/summary")
def admin_round_summary(round_id: str, user: CurrentUser = Depends(require_admin)):
    summary = db.fetch_round_summary(_connection(), round_id)
    if summary is None:
        raise HTTPException(status_code=404, detail="no such round")
    return {"summary": summary}


@app.get("/api/admin/rounds/{round_id}/proposals")
def admin_round_proposals(round_id: str, user: CurrentUser = Depends(require_admin)):
    connection = _connection()
    return {"proposals": db.fetch_round_proposals(connection, round_id)}


class ResetPasswordBody(BaseModel):
    rollNo: str = Field(min_length=1, max_length=32)


@app.post("/api/admin/students/reset-password")
def admin_reset_password(body: ResetPasswordBody, user: CurrentUser = Depends(require_admin)):
    """Issue a one-time password for a student who cannot sign in. It works
    once: the student must choose their own on first login. Share it with
    them in person or on their institute email, never in a group chat."""
    connection = _connection()
    student = db.fetch_student_id_by_roll(connection, body.rollNo.strip())
    if student is None:
        raise HTTPException(status_code=404, detail="no student with that roll number")
    temporary = auth.new_temporary_password()
    db.set_password(connection, student["id"], auth.hash_password(temporary), True)
    auth.clear_session_cache()
    db.record_audit(connection, user.id, "password.reset", student["roll_no"])
    return {"rollNo": student["roll_no"], "name": student["name"], "temporaryPassword": temporary}

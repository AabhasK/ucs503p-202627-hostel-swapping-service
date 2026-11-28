import hashlib

import pytest
from fastapi.testclient import TestClient

from hostelswap import auth, db
from hostelswap.api import app

client = TestClient(app)


@pytest.fixture(autouse=True)
def fresh_limiter(monkeypatch):
    monkeypatch.setattr(auth, "login_limiter", auth.LoginLimiter())
    auth.clear_session_cache()


def configured(monkeypatch):
    monkeypatch.setenv("DATABASE_URL", "postgresql://unused")


def sign_in_as(monkeypatch, role, must_change=False):
    configured(monkeypatch)
    monkeypatch.setattr(db, "fetch_session_user", lambda *_: {
        "id": "u1", "roll_no": "1", "name": "T", "role": role,
        "must_change_password": must_change,
    })
    client.cookies.set(auth.COOKIE_NAME, "tok")


def test_demo_and_schema_are_closed_to_the_public_when_a_database_is_configured(monkeypatch):
    configured(monkeypatch)
    client.cookies.clear()
    assert client.get("/api/demo").status_code == 401
    assert client.get("/api/schema").status_code == 401


def test_demo_and_schema_refuse_students(monkeypatch):
    sign_in_as(monkeypatch, "student")
    assert client.get("/api/demo").status_code == 403
    assert client.get("/api/schema").status_code == 403


def test_demo_k_is_bounded():
    assert client.get("/api/demo?k=100000").status_code == 422
    assert client.get("/api/demo?k=0").status_code == 422


def test_local_demo_without_a_database_still_works():
    assert client.get("/api/demo").status_code == 200


def test_login_locks_out_after_repeated_failures(monkeypatch):
    configured(monkeypatch)
    monkeypatch.setattr(db, "fetch_student_credentials", lambda *_: None)
    body = {"identifier": "1024030010", "password": "nope"}
    codes = [client.post("/api/auth/login", json=body).status_code for _ in range(7)]
    assert codes[:5] == [401] * 5
    assert codes[5:] == [429, 429]
    blocked = client.post("/api/auth/login", json=body)
    assert int(blocked.headers["retry-after"]) > 0


def test_lockout_is_per_account(monkeypatch):
    configured(monkeypatch)
    monkeypatch.setattr(db, "fetch_student_credentials", lambda *_: None)
    for _ in range(5):
        client.post("/api/auth/login", json={"identifier": "a", "password": "x"})
    other = client.post("/api/auth/login", json={"identifier": "b", "password": "x"})
    assert other.status_code == 401


def test_new_hashes_carry_their_cost_and_verify():
    stored = auth.hash_password("correct horse")
    assert stored.startswith("pbkdf2$600000$")
    assert auth.verify_password("correct horse", stored)
    assert not auth.verify_password("wrong", stored)
    assert not auth.needs_rehash(stored)


def test_legacy_hashes_still_verify_and_are_flagged_for_upgrade():
    salt = "00" * 16
    digest = hashlib.pbkdf2_hmac("sha256", b"old", bytes.fromhex(salt), 200_000).hex()
    legacy = f"{salt}${digest}"
    assert auth.verify_password("old", legacy)
    assert auth.needs_rehash(legacy)


def test_garbage_hash_is_rejected_not_a_crash():
    assert not auth.verify_password("x", "pbkdf2$abc")
    assert not auth.verify_password("x", "zz$yy")


def test_password_rules():
    with pytest.raises(ValueError):
        auth.check_new_password("short")
    auth.check_new_password("long enough")


def test_change_password_rejects_a_wrong_current_password(monkeypatch):
    sign_in_as(monkeypatch, "student")
    monkeypatch.setattr(db, "fetch_student_credentials", lambda *_: {
        "id": "u1", "role": "student", "name": "T", "roll_no": "1",
        "password_hash": auth.hash_password("right-password"),
    })
    response = client.post(
        "/api/auth/password",
        json={"currentPassword": "wrong", "newPassword": "brand new pass"},
    )
    assert response.status_code == 403


def test_change_password_enforces_length_and_novelty(monkeypatch):
    sign_in_as(monkeypatch, "student")
    monkeypatch.setattr(db, "fetch_student_credentials", lambda *_: {
        "id": "u1", "role": "student", "name": "T", "roll_no": "1",
        "password_hash": auth.hash_password("right-password"),
    })
    short = client.post("/api/auth/password",
                        json={"currentPassword": "right-password", "newPassword": "abc"})
    same = client.post("/api/auth/password",
                       json={"currentPassword": "right-password", "newPassword": "right-password"})
    assert short.status_code == 400 and same.status_code == 400


def test_change_password_succeeds_and_signs_out_other_sessions(monkeypatch):
    sign_in_as(monkeypatch, "student", must_change=True)
    saved = {}
    monkeypatch.setattr(db, "fetch_student_credentials", lambda *_: {
        "id": "u1", "role": "student", "name": "T", "roll_no": "1",
        "password_hash": auth.hash_password("temp-pass-1"),
    })
    monkeypatch.setattr(db, "set_password", lambda *a, **k: saved.update(args=a, kw=k))
    monkeypatch.setattr(db, "record_audit", lambda *a, **k: None)
    response = client.post("/api/auth/password",
                           json={"currentPassword": "temp-pass-1", "newPassword": "my own secret"})
    assert response.status_code == 200
    assert saved["args"][3] is False          # no longer forced to change
    assert saved["kw"]["keep_token"] == "tok"  # this session survives


def test_student_blocked_until_password_changed(monkeypatch):
    sign_in_as(monkeypatch, "student", must_change=True)
    assert client.get("/api/student/room").status_code == 403


def test_admin_endpoints_reject_bad_input(monkeypatch):
    sign_in_as(monkeypatch, "admin")
    monkeypatch.setattr(db, "hostel_exists", lambda *_: True)
    monkeypatch.setattr(db, "record_audit", lambda *a, **k: None)
    bad = client.put("/api/admin/hostels/h1/room-types", json={"roomType": "2SAC", "quantity": -3})
    assert bad.status_code == 422
    monkeypatch.setattr(db, "hostel_exists", lambda *_: False)
    missing = client.post("/api/admin/rounds", json={"hostelId": "nope"})
    assert missing.status_code == 404


def test_admin_can_reset_a_password(monkeypatch):
    sign_in_as(monkeypatch, "admin")
    saved = {}
    monkeypatch.setattr(db, "fetch_student_id_by_roll",
                        lambda *_: {"id": "s9", "roll_no": "9", "name": "Nine"})
    monkeypatch.setattr(db, "set_password", lambda *a, **k: saved.update(args=a))
    monkeypatch.setattr(db, "record_audit", lambda *a, **k: None)
    response = client.post("/api/admin/students/reset-password", json={"rollNo": "9"})
    assert response.status_code == 200
    temp = response.json()["temporaryPassword"]
    assert len(temp) >= 12
    assert auth.verify_password(temp, saved["args"][2])
    assert saved["args"][3] is True

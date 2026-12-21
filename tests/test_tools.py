import pytest

from src.db import get_conn, init_db
from src.seed import seed_if_needed
from src.tools import (
    CapacityError,
    ConflictError,
    DuplicateRegistrationError,
    check_conflicts,
    create_student,
    find_student,
    register,
    swap_registration,
)


@pytest.fixture
def conn(tmp_path):
    database = str(tmp_path / "test.db")
    init_db(database)
    seed_if_needed(database)
    connection = get_conn(database)
    yield connection
    connection.close()


def test_duplicate_phone_returns_one_student(conn):
    first = create_student(conn, "Ananya Sharma", "9876543210")
    second = create_student(conn, "Ananya S", "9876543210")
    assert first["student"]["id"] == second["student"]["id"]
    assert find_student(conn, phone="9876543210")["status"] == "found"


def test_conflict_detection_uses_overlap_rule(conn):
    student = create_student(conn, "Rohan Patel", "9123456780")["student"]
    opening = conn.execute("SELECT id FROM events WHERE code = 'EV1'").fetchone()["id"]
    hackathon = conn.execute("SELECT id FROM events WHERE code = 'EV2'").fetchone()["id"]
    register(conn, student["id"], opening)
    result = check_conflicts(conn, student["id"], hackathon)
    assert result["has_conflict"] is True
    assert result["conflicts"][0]["event_name"] == "Opening Ceremony"


def test_swap_registration_is_atomic(conn):
    student = create_student(conn, "Meera Singh", "9988776655")["student"]
    opening = conn.execute("SELECT id FROM events WHERE code = 'EV1'").fetchone()["id"]
    hackathon = conn.execute("SELECT id FROM events WHERE code = 'EV2'").fetchone()["id"]
    register(conn, student["id"], opening)
    result = swap_registration(conn, student["id"], opening, hackathon)
    assert result["swapped"] is True
    summary = conn.execute(
        "SELECT status, event_id FROM registrations WHERE student_id = ? ORDER BY id",
        (student["id"],),
    ).fetchall()
    assert {row["event_id"]: row["status"] for row in summary} == {
        opening: "cancelled",
        hackathon: "registered",
    }


def test_cancelled_registration_can_be_reactivated(conn):
    student = create_student(conn, "Dev Rao", "9000000001")["student"]
    event = conn.execute("SELECT id FROM events WHERE code = 'EV5'").fetchone()["id"]
    register(conn, student["id"], event)
    conn.execute(
        "UPDATE registrations SET status = 'cancelled', cancelled_at = datetime('now') WHERE student_id = ?",
        (student["id"],),
    )
    result = register(conn, student["id"], event)
    assert result["ok"] is True
    assert conn.execute(
        "SELECT COUNT(*) FROM registrations WHERE student_id = ? AND event_id = ? AND status = 'registered'",
        (student["id"], event),
    ).fetchone()[0] == 1


def test_full_event_rejects_registration_and_free_slots_match_sql(conn):
    student = create_student(conn, "Tara Nair", "9000000002")["student"]
    event_row = conn.execute("SELECT id, capacity FROM events WHERE code = 'EV3'").fetchone()
    event_id = event_row["id"]
    for i in range(int(event_row["capacity"])):
        created = create_student(conn, f"Student {i}", f"{1000000000 + i}")["student"]
        register(conn, created["id"], event_id)
    with pytest.raises(CapacityError):
        register(conn, student["id"], event_id)
    count = conn.execute(
        "SELECT COUNT(*) FROM registrations WHERE event_id = ? AND status = 'registered'",
        (event_id,),
    ).fetchone()[0]
    assert count == int(event_row["capacity"])

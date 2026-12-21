import difflib
import re
import sqlite3
from typing import Any, Dict, List, Optional

from .db import row_to_dict, transaction


class ToolError(Exception):
    pass


class NotFoundError(ToolError):
    pass


class DuplicateRegistrationError(ToolError):
    pass


class CapacityError(ToolError):
    pass


class ConflictError(ToolError):
    pass


def normalize_phone(phone: str) -> str:
    return re.sub(r"\D+", "", phone or "")[-10:]


def normalize_text(value: str) -> str:
    return re.sub(r"\s+", " ", (value or "").strip().lower())


def event_card(row: sqlite3.Row | Dict[str, Any]) -> Dict[str, Any]:
    item = row_to_dict(row) if isinstance(row, sqlite3.Row) else dict(row)
    item["registered_count"] = int(item.get("registered_count") or 0)
    item["free_slots"] = max(0, int(item["capacity"]) - item["registered_count"])
    item["day"] = item["start_time"][:10]
    return item


def get_event_row(conn: sqlite3.Connection, event_id: int) -> sqlite3.Row:
    row = conn.execute(
        """
        SELECT e.*, v.name AS venue_name, v.location AS venue_location,
               g.name AS guest_name, g.title AS guest_title,
               COALESCE((
                 SELECT COUNT(*) FROM registrations r
                 WHERE r.event_id = e.id AND r.status = 'registered'
               ), 0) AS registered_count
        FROM events e
        JOIN venues v ON v.id = e.venue_id
        LEFT JOIN guests g ON g.id = e.guest_id
        WHERE e.id = ?
        """,
        (event_id,),
    ).fetchone()
    if not row:
        raise NotFoundError("Event not found")
    return row


def event_by_id(conn: sqlite3.Connection, event_id: int) -> Dict[str, Any]:
    return event_card(get_event_row(conn, int(event_id)))


def _score_event(query: str, event: Dict[str, Any]) -> float:
    q = normalize_text(query)
    candidates = [event["name"], event["code"], event.get("description") or ""]
    best = 0.0
    for candidate in candidates:
        c = normalize_text(candidate)
        if not c:
            continue
        if q == c:
            return 1.0
        if q and (q in c or c in q):
            best = max(best, 0.82)
        ratio = difflib.SequenceMatcher(None, q, c).ratio()
        q_tokens = set(q.split())
        c_tokens = set(c.split())
        overlap = len(q_tokens & c_tokens) / max(1, len(q_tokens | c_tokens))
        best = max(best, ratio * 0.75 + overlap * 0.25)
    return best


def resolve_event(conn: sqlite3.Connection, event_id: Optional[int] = None, name: Optional[str] = None) -> Dict[str, Any]:
    if event_id:
        return event_by_id(conn, int(event_id))
    if not name:
        raise ToolError("Please provide an event name or event_id.")
    events = [event_card(r) for r in conn.execute(
        """
        SELECT e.*, v.name AS venue_name, v.location AS venue_location,
               g.name AS guest_name, g.title AS guest_title, 0 AS registered_count
        FROM events e
        JOIN venues v ON v.id = e.venue_id
        LEFT JOIN guests g ON g.id = e.guest_id
        ORDER BY e.start_time
        """
    ).fetchall()]
    # Refresh counts in a second lightweight query to keep fuzzy scoring simple.
    for event in events:
        event["registered_count"] = conn.execute(
            "SELECT COUNT(*) AS c FROM registrations WHERE event_id = ? AND status = 'registered'",
            (event["id"],),
        ).fetchone()["c"]
        event["free_slots"] = max(0, event["capacity"] - event["registered_count"])
    scored = [(_score_event(name, e), e) for e in events]
    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, best = scored[0]
    second_score = scored[1][0] if len(scored) > 1 else 0
    if best_score < 0.58:
        raise NotFoundError(f"I could not find an event named {name}.")
    if best_score - second_score < 0.07 and second_score >= 0.50:
        matches = [e for score, e in scored[:4] if score >= second_score - 0.02]
        return {"ambiguous": True, "matches": matches, "message": "Which event do you mean?"}
    return best


def list_events(
    conn: sqlite3.Connection,
    day: Optional[str] = None,
    venue_id: Optional[int] = None,
    available_only: bool = False,
) -> Dict[str, Any]:
    clauses: List[str] = []
    params: List[Any] = []
    if venue_id:
        clauses.append("e.venue_id = ?")
        params.append(int(venue_id))
    rows = [event_card(r) for r in conn.execute(
        f"""
        SELECT e.*, v.name AS venue_name, v.location AS venue_location,
               g.name AS guest_name, g.title AS guest_title,
               COALESCE((
                 SELECT COUNT(*) FROM registrations r
                 WHERE r.event_id = e.id AND r.status = 'registered'
               ), 0) AS registered_count
        FROM events e
        JOIN venues v ON v.id = e.venue_id
        LEFT JOIN guests g ON g.id = e.guest_id
        {'WHERE ' + ' AND '.join(clauses) if clauses else ''}
        ORDER BY e.start_time, e.id
        """,
        params,
    ).fetchall()]
    if day:
        wanted = normalize_text(str(day))
        day_map = {normalize_text(d): d for d in sorted({e["day"] for e in rows})}
        mapped = None
        if wanted in day_map:
            mapped = day_map[wanted]
        elif wanted in {"saturday", "sat", "day 1", "day1"} and day_map:
            mapped = list(day_map.values())[0]
        elif wanted in {"sunday", "sun", "day 2", "day2"} and len(day_map) > 1:
            mapped = list(day_map.values())[1]
        else:
            mapped = str(day)
        rows = [e for e in rows if e["day"] == mapped]
    if available_only:
        rows = [e for e in rows if e["free_slots"] > 0]
    return {"events": rows, "count": len(rows)}


def get_event_details(conn: sqlite3.Connection, event_id: Optional[int] = None, name: Optional[str] = None) -> Dict[str, Any]:
    event = resolve_event(conn, event_id=event_id, name=name)
    if event.get("ambiguous"):
        return event
    return {"event": event}


def _student_payload(student: sqlite3.Row, score: float = 1.0) -> Dict[str, Any]:
    return {"status": "found", "student": row_to_dict(student), "match_score": round(score, 3)}


def find_student(conn: sqlite3.Connection, name: Optional[str] = None, phone: Optional[str] = None) -> Dict[str, Any]:
    if phone:
        normalized = normalize_phone(phone)
        if len(normalized) < 10:
            return {"status": "invalid_phone", "message": "Please give a ten-digit phone number."}
        row = conn.execute("SELECT * FROM students WHERE phone = ?", (normalized,)).fetchone()
        if row:
            return _student_payload(row)
        return {"status": "new", "phone": normalized, "message": "No student found with that phone number."}
    if not name:
        raise ToolError("Please provide a name or phone number.")
    rows = conn.execute("SELECT * FROM students ORDER BY id").fetchall()
    normalized_name = normalize_text(name)
    if not rows:
        return {"status": "new", "name": name, "message": "No student records yet."}
    scored = [(difflib.SequenceMatcher(None, normalized_name, normalize_text(r["full_name"])).ratio(), r) for r in rows]
    scored.sort(key=lambda item: item[0], reverse=True)
    best_score, best = scored[0]
    second_score = scored[1][0] if len(scored) > 1 else 0
    if best_score >= 0.82:
        return _student_payload(best, best_score)
    if best_score >= 0.68 and best_score - second_score < 0.07:
        return {
            "status": "ambiguous",
            "matches": [row_to_dict(r) for _, r in scored[:3] if _ >= best_score - 0.03],
            "message": "I found a few similar names. Please confirm the phone number.",
        }
    return {"status": "new", "name": name, "message": "I could not find that student."}


def create_student(conn: sqlite3.Connection, full_name: str, phone: str) -> Dict[str, Any]:
    normalized = normalize_phone(phone)
    if len(normalized) < 10:
        raise ToolError("Phone number must have ten digits.")
    clean_name = re.sub(r"\s+", " ", full_name.strip())
    if len(clean_name) < 2:
        raise ToolError("Please provide the student's full name.")
    existing = conn.execute("SELECT * FROM students WHERE phone = ?", (normalized,)).fetchone()
    if existing:
        return _student_payload(existing)
    with transaction(conn):
        cur = conn.execute(
            "INSERT INTO students(full_name, phone) VALUES (?, ?)",
            (clean_name, normalized),
        )
        student = conn.execute("SELECT * FROM students WHERE id = ?", (cur.lastrowid,)).fetchone()
    return _student_payload(student)


def active_registrations(conn: sqlite3.Connection, student_id: int) -> List[Dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT r.*, e.code, e.name AS event_name, e.start_time, e.end_time, e.capacity,
               v.name AS venue_name, g.name AS guest_name
        FROM registrations r
        JOIN events e ON e.id = r.event_id
        JOIN venues v ON v.id = e.venue_id
        LEFT JOIN guests g ON g.id = e.guest_id
        WHERE r.student_id = ? AND r.status = 'registered'
        ORDER BY e.start_time
        """,
        (student_id,),
    ).fetchall()
    return [row_to_dict(r) for r in rows]


def check_conflicts(conn: sqlite3.Connection, student_id: int, event_id: int) -> Dict[str, Any]:
    new_event = get_event_row(conn, event_id)
    rows = conn.execute(
        """
        SELECT r.id AS registration_id, e.id AS event_id, e.code, e.name AS event_name,
               e.start_time, e.end_time
        FROM registrations r
        JOIN events e ON e.id = r.event_id
        WHERE r.student_id = ? AND r.status = 'registered'
          AND e.start_time < ? AND e.end_time > ?
        ORDER BY e.start_time
        """,
        (student_id, new_event["end_time"], new_event["start_time"]),
    ).fetchall()
    conflicts = [row_to_dict(r) for r in rows]
    return {
        "has_conflict": bool(conflicts),
        "conflicts": conflicts,
        "new_event": event_card(new_event),
    }


def _next_reg_code(conn: sqlite3.Connection, event_id: int) -> str:
    row = get_event_row(conn, event_id)
    prefix = row["code"] + "-"
    existing = conn.execute(
        "SELECT reg_code FROM registrations WHERE reg_code LIKE ? ESCAPE '\\'",
        (prefix.replace("_", "\\_").replace("%", "\\%") + "%",),
    ).fetchall()
    highest = 0
    for item in existing:
        suffix = item["reg_code"][len(prefix):]
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return f"{prefix}{highest + 1:03d}"


def register(conn: sqlite3.Connection, student_id: int, event_id: int) -> Dict[str, Any]:
    with transaction(conn):
        event = get_event_row(conn, event_id)
        student = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
        if not student:
            raise NotFoundError("Student not found. Please create the student first.")
        duplicate = conn.execute(
            """
            SELECT * FROM registrations
            WHERE student_id = ? AND event_id = ? AND status = 'registered'
            """,
            (student_id, event_id),
        ).fetchone()
        if duplicate:
            raise DuplicateRegistrationError(
                f"Already registered for {event['name']} with code {duplicate['reg_code']}."
            )
        if int(event["registered_count"]) >= int(event["capacity"]):
            raise CapacityError(f"{event['name']} is full.")
        reg_code = _next_reg_code(conn, event_id)
        cancelled = conn.execute(
            """
            SELECT * FROM registrations
            WHERE student_id = ? AND event_id = ? AND status = 'cancelled'
            """,
            (student_id, event_id),
        ).fetchone()
        if cancelled:
            conn.execute(
                """
                UPDATE registrations
                SET status = 'registered', reg_code = ?, cancelled_at = NULL,
                    registered_at = datetime('now')
                WHERE id = ?
                """,
                (reg_code, cancelled["id"]),
            )
            registration_id = cancelled["id"]
        else:
            cur = conn.execute(
                """
                INSERT INTO registrations(student_id, event_id, status, reg_code)
                VALUES (?, ?, 'registered', ?)
                """,
                (student_id, event_id, reg_code),
            )
            registration_id = cur.lastrowid
        registration = conn.execute("SELECT * FROM registrations WHERE id = ?", (registration_id,)).fetchone()
        fresh_event = get_event_row(conn, event_id)
    return {
        "ok": True,
        "registration": row_to_dict(registration),
        "event": event_card(fresh_event),
        "student": row_to_dict(student),
        "reg_code": reg_code,
    }


def cancel_registration(conn: sqlite3.Connection, student_id: int, event_id: int) -> Dict[str, Any]:
    with transaction(conn):
        existing = conn.execute(
            """
            SELECT r.*, e.name AS event_name FROM registrations r
            JOIN events e ON e.id = r.event_id
            WHERE r.student_id = ? AND r.event_id = ? AND r.status = 'registered'
            """,
            (student_id, event_id),
        ).fetchone()
        if not existing:
            raise NotFoundError("No active registration found for that event.")
        conn.execute(
            """
            UPDATE registrations SET status = 'cancelled', cancelled_at = datetime('now')
            WHERE id = ?
            """,
            (existing["id"],),
        )
        event = event_card(get_event_row(conn, event_id))
    return {
        "ok": True,
        "cancelled": True,
        "reg_code": existing["reg_code"],
        "event": event,
        "message": f"Cancelled registration {existing['reg_code']} for {existing['event_name']}.",
    }


def swap_registration(conn: sqlite3.Connection, student_id: int, drop_event_id: int, add_event_id: int) -> Dict[str, Any]:
    if int(drop_event_id) == int(add_event_id):
        raise ToolError("The drop and add events must be different.")
    with transaction(conn):
        drop = conn.execute(
            """
            SELECT * FROM registrations
            WHERE student_id = ? AND event_id = ? AND status = 'registered'
            """,
            (student_id, drop_event_id),
        ).fetchone()
        if not drop:
            raise NotFoundError("The existing registration to drop was not found.")
        conflicts = check_conflicts(conn, student_id, add_event_id)["conflicts"]
        other_conflicts = [c for c in conflicts if int(c["event_id"]) != int(drop_event_id)]
        if other_conflicts:
            names = ", ".join(c["event_name"] for c in other_conflicts)
            raise ConflictError(f"That still clashes with {names}.")
        add_event = get_event_row(conn, add_event_id)
        if int(add_event["registered_count"]) >= int(add_event["capacity"]):
            raise CapacityError(f"{add_event['name']} is full.")
        duplicate = conn.execute(
            """
            SELECT * FROM registrations
            WHERE student_id = ? AND event_id = ? AND status = 'registered'
            """,
            (student_id, add_event_id),
        ).fetchone()
        if duplicate:
            raise DuplicateRegistrationError(f"Already registered for {add_event['name']}.")
        conn.execute(
            """
            UPDATE registrations SET status = 'cancelled', cancelled_at = datetime('now')
            WHERE id = ?
            """,
            (drop["id"],),
        )
        reg_code = _next_reg_code(conn, add_event_id)
        cur = conn.execute(
            """
            INSERT INTO registrations(student_id, event_id, status, reg_code)
            VALUES (?, ?, 'registered', ?)
            """,
            (student_id, add_event_id, reg_code),
        )
        registration = conn.execute("SELECT * FROM registrations WHERE id = ?", (cur.lastrowid,)).fetchone()
        dropped_event = event_card(get_event_row(conn, drop_event_id))
        added_event = event_card(get_event_row(conn, add_event_id))
    return {
        "ok": True,
        "swapped": True,
        "dropped_event": dropped_event,
        "registration": row_to_dict(registration),
        "event": added_event,
        "reg_code": reg_code,
    }


def registration_summary(conn: sqlite3.Connection, student_id: int) -> Dict[str, Any]:
    registrations = active_registrations(conn, student_id)
    total = conn.execute(
        "SELECT COUNT(*) AS c FROM registrations WHERE student_id = ? AND status = 'registered'",
        (student_id,),
    ).fetchone()["c"]
    return {"registrations": registrations, "count": total}


def delete_student_data(conn: sqlite3.Connection, student_id: int) -> Dict[str, Any]:
    with transaction(conn):
        student = conn.execute("SELECT * FROM students WHERE id = ?", (student_id,)).fetchone()
        if not student:
            raise NotFoundError("No student record found.")
        count = conn.execute(
            "SELECT COUNT(*) AS c FROM registrations WHERE student_id = ? AND status = 'registered'",
            (student_id,),
        ).fetchone()["c"]
        conn.execute("UPDATE registrations SET status = 'cancelled', cancelled_at = datetime('now') WHERE student_id = ? AND status = 'registered'", (student_id,))
        conn.execute("DELETE FROM registrations WHERE student_id = ?", (student_id,))
        conn.execute("DELETE FROM students WHERE id = ?", (student_id,))
    return {"ok": True, "deleted": True, "cancelled_registrations": count, "student_name": student["full_name"]}

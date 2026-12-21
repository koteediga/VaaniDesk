from typing import Optional

from .db import get_conn, transaction

VENUES = [
    ("Main Auditorium", "Block A, Ground Floor", 500),
    ("Main Stage", "Central Ground", 700),
    ("CS Innovation Lab", "Block C, Second Floor", 220),
    ("Seminar Hall", "Block B, First Floor", 140),
]

GUESTS = [
    ("Aarav Mehta", "Bollywood Actor", "Known for energetic campus appearances."),
    ("DJ Nisha", "Electronic Music Artist", "High-energy closing-night DJ."),
    ("Kabir Rao", "Stand-up Comedian", "Campus favourite with sharp crowd work."),
    ("Dr. Sara Iqbal", "Robotics Researcher", "Builds accessible robotics kits."),
    ("Meera Kavi", "Poet and Author", "Performs in Hindi, English, and Urdu."),
    ("The Midnight Circuit", "Indie Rock Band", "Festival headliner and battle judges."),
]

EVENTS = [
    {
        "code": "EV1",
        "name": "Opening Ceremony",
        "description": "Inauguration, sponsor address, and the first reveal of Fest 2027.",
        "venue": "Main Auditorium",
        "guest": "Aarav Mehta",
        "start_time": "2027-02-13T10:00",
        "end_time": "2027-02-13T11:00",
        "capacity": 500,
    },
    {
        "code": "EV2",
        "name": "Code Sprint Hackathon",
        "description": "Six-hour team hackathon with campus problem statements.",
        "venue": "CS Innovation Lab",
        "guest": None,
        "start_time": "2027-02-13T10:00",
        "end_time": "2027-02-13T14:00",
        "capacity": 200,
    },
    {
        "code": "EV3",
        "name": "Poetry and Storytelling Slam",
        "description": "Open-mic poetry and short stories in Hindi, English, and mixed voices.",
        "venue": "Seminar Hall",
        "guest": "Meera Kavi",
        "start_time": "2027-02-13T11:00",
        "end_time": "2027-02-13T12:30",
        "capacity": 120,
    },
    {
        "code": "EV4",
        "name": "Battle of Bands",
        "description": "Live band competition judged by The Midnight Circuit.",
        "venue": "Main Stage",
        "guest": "The Midnight Circuit",
        "start_time": "2027-02-13T12:00",
        "end_time": "2027-02-13T14:00",
        "capacity": 300,
    },
    {
        "code": "EV5",
        "name": "Robotics Live Demo",
        "description": "Autonomous bots, maze runs, and a live research showcase.",
        "venue": "CS Innovation Lab",
        "guest": "Dr. Sara Iqbal",
        "start_time": "2027-02-13T14:30",
        "end_time": "2027-02-13T16:00",
        "capacity": 150,
    },
    {
        "code": "EV6",
        "name": "Stand-up Night",
        "description": "A one-hour comedy set with crowd interactions.",
        "venue": "Main Auditorium",
        "guest": "Kabir Rao",
        "start_time": "2027-02-13T18:00",
        "end_time": "2027-02-13T19:30",
        "capacity": 400,
    },
    {
        "code": "EV7",
        "name": "DJ Night",
        "description": "Closing DJ set on the main stage.",
        "venue": "Main Stage",
        "guest": "DJ Nisha",
        "start_time": "2027-02-13T20:00",
        "end_time": "2027-02-13T23:00",
        "capacity": 600,
    },
    {
        "code": "EV8",
        "name": "Closing Concert",
        "description": "Festival finale with live acts and awards.",
        "venue": "Main Stage",
        "guest": "The Midnight Circuit",
        "start_time": "2027-02-14T17:00",
        "end_time": "2027-02-14T19:00",
        "capacity": 700,
    },
]


def seed_if_needed(path: Optional[str] = None) -> bool:
    conn = get_conn(path)
    try:
        count = conn.execute("SELECT COUNT(*) AS c FROM events").fetchone()["c"]
        if count:
            return False
        venue_ids = {}
        guest_ids = {}
        with transaction(conn):
            for name, location, capacity in VENUES:
                cur = conn.execute(
                    "INSERT INTO venues(name, location, capacity) VALUES (?, ?, ?)",
                    (name, location, capacity),
                )
                venue_ids[name] = cur.lastrowid
            for name, title, bio in GUESTS:
                cur = conn.execute(
                    "INSERT INTO guests(name, title, bio) VALUES (?, ?, ?)",
                    (name, title, bio),
                )
                guest_ids[name] = cur.lastrowid
            for event in EVENTS:
                conn.execute(
                    """
                    INSERT INTO events(code, name, description, venue_id, guest_id, start_time, end_time, capacity)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        event["code"],
                        event["name"],
                        event["description"],
                        venue_ids[event["venue"]],
                        guest_ids.get(event["guest"]),
                        event["start_time"],
                        event["end_time"],
                        event["capacity"],
                    ),
                )
        return True
    finally:
        conn.close()

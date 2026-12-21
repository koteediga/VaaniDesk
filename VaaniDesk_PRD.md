# PRD: VaaniDesk — Voice-First College Fest Registration Agent

| Field | Value |
|---|---|
| Version | 1.0 |
| Date | 2026-12-19 |
| Status | Approved for build |
| Owner | <student name> |

---

## 1. Problem Statement

During college fests, event registration happens at a physical desk with a laptop and a long queue. Students must type names, scroll lists, and read timetables — slow, error-prone, and painful in a noisy stall. The same questions ("What events are on Saturday?", "Is the DJ night full?") are asked hundreds of times.

**VaaniDesk** replaces the form with a conversation: a student walks up to a laptop with a mic, talks naturally (Hindi, English, or Hinglish), browses events by voice, and registers. The screen mirrors the conversation as clean cards. The system prevents time conflicts and duplicates automatically.

## 2. Goals

- Zero typing for the student. Mic in, voice out, screen confirms.
- Registration completed in under 60 seconds of conversation.
- Accurate conflict detection and duplicate prevention, resolved conversationally.
- The screen always shows what the voice agent is talking about (transcript + event cards).

### Non-Goals (Out of Scope)

- Online/pre-registration from home (desk-use only, local network OK).
- Payments, ticketing, QR codes, email/SMS gateways.
- Multi-user concurrent web sessions (single desk terminal, one conversation at a time).
- User accounts/passwords for students (identity = name + phone, collected at desk).
- Admin editing UI (seed data is static; a read-only dashboard is in scope, editing is not).

## 3. Users

| User | Need |
|---|---|
| Student at the desk | Register for events hands-free; ask about venues, timings, guests, availability |
| Fest organizer (implicit) | Accurate registration data, no double-booked students, no over-capacity events |

## 4. System Constraints (Build Target)

| Resource | Value | Consequence |
|---|---|---|
| RAM | 16 GB | No local LLM. STT/LLM via Groq API only. VAD + audio buffering in-process (< 500 MB). |
| OS | Ubuntu 24.04 LTS | Python 3.12, systemd-free manual run |
| Storage | HDD (slow, plentiful) | SQLite with WAL mode; audio NOT persisted (transcripts only, as text) |
| GPU | None (CPU only) | Silero VAD on CPU; edge-tts streams from network; no local inference |
| AI | Groq free API key | Models: `whisper-large-v3` (STT), `llama-3.3-70b-versatile` (dialog, function-calling); `llama-3.1-8b-instant` as fallback on rate-limit |
| Database | SQLite only | Single file `vaniidesk.db`; no Postgres/Mongo/vector DB |
| Network | Required at runtime | Groq API + edge-tts. App must fail gracefully offline (see §12). |

## 5. Functional Requirements

**FR-1 — Voice-first interaction (Core).** All student interaction is via speech. No form fields are presented for input. The website is display-only + mic control (start/stop listening). A hidden text input may exist as a debug/fallback tool, disabled in demo mode.

**FR-2 — Event browsing by voice.** Students can ask for: list of all events, events on a given day, events at a venue, an event's timing, venue, guest/artist, total capacity, registered count, and free slots. The answer is spoken AND rendered as event cards on screen with name, time, venue, guest, and "X/Y slots left".

**FR-3 — Voice registration with conflict handling.** To register, the agent collects: student name (with spelling confirmation), phone number (digits spoken digit-by-digit, repeated back). Before confirming, the system checks time overlap against the student's existing registrations. On conflict, the agent says which registered event clashes (name + time) and asks: "You can keep only one — should I drop <existing> and register you for <new>?" The swap is transactional: both the cancellation and new registration commit, or neither. The student must explicitly confirm the drop verbally.

**FR-4 — Duplicate prevention.** A student may not hold two registrations for the same event. Duplicates are detected at two levels: (a) exact — same student_id + event_id; (b) fuzzy identity — same phone number with a slightly different name ("Ananya Sharma" vs "Ananya S") normalizes to one student record. The agent says "You're already registered for <event>" and offers alternatives (free slots in similar events).

**FR-5 — Static seed data, no student seeds.** The database ships with realistic seed data only for venues, guests, and events (6–8 events, 3–4 venues, 4–6 guests) with deliberately overlapping times so the conflict path is exercised in demos. The students and registrations tables start empty.

**FR-6 — Confirmation artifact.** Every successful registration ends with a spoken + displayed confirmation: event name, time, venue, and a short registration ID (e.g., `EV3-A104`). ID format: `<EVENTCODE>-<running number>`.

**FR-7 — Cancellation by voice.** "Cancel my registration for <event>" → agent verifies the registration exists, confirms by voice ("Cancelling your <event> registration, say yes to confirm"), then marks it cancelled. Cancelled slots free up immediately for others.

**FR-8 — Waitlist (optional, P2).** If an event is full, the student may say "add me to the waitlist" → stored with timestamp; if a slot frees (cancellation), the desk agent mentions it to the next waiter. Implement only after P1 requirements pass tests.

### Voice Quality Requirements (from NFR-2, detailed for the builder)

- **Endpointing:** Use Silero VAD. End-of-turn triggers after 0.8s of continuous silence (tunable), or 15s max utterance.
- **Barge-in:** While the agent speaks (TTS), if the VAD detects speech, TTS stops within 300ms and the agent yields the turn. This is mandatory for natural feel.
- **Re-prompts:** If silence exceeds 8s mid-dialog, the agent re-asks its last question once, then idles.
- **Naturalness:** System prompt instructs the LLM: short sentences (≤ 15 words), no bullet lists spoken verbatim, acknowledge with fillers sparingly ("haan", "sure", "theek hai"), confirm critical facts by repeating them back. Never read out long event descriptions — summarize in one line.

### Multilingual Requirements (from NFR-3, detailed)

- Whisper auto-detects language per utterance (hi/en). No language switch button.
- The agent replies in the language/mix the student used (Hinglish in → Hinglish out).
- TTS voice selection per turn: `hi-IN-SwaraNeural` for Hindi/Hinglish, `en-IN-PrabhatNeural` for English (edge-tts). Code-mixed text goes to the hi-IN voice (it handles English words acceptably).
- Name handling is language-agnostic: names are captured from transcript, confirmed letter-by-letter ("A-n-a-n-y-a — correct?").

## 6. Non-Functional Requirements

| ID | Requirement | Target |
|---|---|---|
| NFR-1 | Minimalist UI | Single page, light theme, generous whitespace. Three zones only: (1) live transcript, (2) event cards panel, (3) status bar (listening / thinking / speaking). One primary button: mic start/stop. No navigation, no menus. |
| NFR-2 | Pause-aware, natural conversation | Per §5 Voice Quality: VAD endpointing 0.8s, barge-in < 300ms, re-prompts, short-spoken-style prompting. |
| NFR-3 | Multilingual voice | Hindi, English, and code-mixed Hinglish supported per-turn without manual switching (§5). |
| NFR-4 | Latency | Turn-around (end-of-speech → agent starts speaking) p50 < 3s, p95 < 6s on campus Wi-Fi, within Groq free-tier rate limits. |
| NFR-5 | Reliability | All writes are transactional. Crash mid-registration must never leave a student registered without a confirmation or confirmed without a DB row. App restarts cleanly from SQLite state. |
| NFR-6 | Privacy | Minimal PII (name, phone). No audio retention. Transcripts + registration data live in local SQLite only. Provide a voice command "delete my data" that removes the student + their registrations. |
| NFR-7 | Accessibility | Every spoken message is simultaneously shown as text (captions). Mic button large and keyboard-operable (spacebar hold-to-talk). |
| NFR-8 | Graceful degradation | Groq rate-limit → auto-retry with `llama-3.1-8b-instant`; quota exhausted or network down → screen shows "Voice service unavailable — please come back in a few minutes" and the desk reverts to a printable event list. TTS failure → transcript-only mode with a visible banner. |

## 7. Architecture

```
Browser (desk laptop, Chrome/Firefox)
  ├─ Web Audio API → mic stream (16kHz mono PCM chunks over WebSocket)
  ├─ UI: transcript, event cards, status bar
  └─ Spacebar/mic button → start/stop session
        │ WebSocket (audio up, events down)
        ▼
Python Backend (FastAPI + uvicorn)
  ├─ VAD buffer (Silero, CPU) → endpoint detection → utterance audio
  ├─ STT: Groq  audio/transcriptions  whisper-large-v3
  ├─ Dialog engine: Groq chat completions, llama-3.3-70b-versatile
  │     tool-calling loop over backend tools (§8)
  ├─ TTS: edge-tts (hi-IN / en-IN) → audio stream → browser
  ├─ State: SQLite (WAL) — schema in §9
  └─ Logger: plain-file + SQLite table `conversation_logs`
```

Single process, single websocket per desk session, thread/async only for I/O. No queues, no workers.

## 8. Backend Tools (LLM function-calling surface)

The dialog engine may only act through these tools; the LLM never writes SQL:

| Tool | Input | Behavior |
|---|---|---|
| `list_events` | day?, venue_id?, available_only? | Returns event cards JSON |
| `get_event_details` | event_id or fuzzy name | Full card: time, venue, guest, capacity, registered, free slots |
| `find_student` | name?, phone? | Fuzzy name match + phone lookup; returns student or "new" |
| `create_student` | full_name, phone | Inserts student (unique phone) |
| `check_conflicts` | student_id, event_id | Overlap test vs active registrations |
| `register` | student_id, event_id | Transaction: capacity check → insert → return reg_id + card |
| `swap_registration` | student_id, drop_event_id, add_event_id | Single transaction: cancel drop + register add |
| `cancel_registration` | student_id, event_id | Status → cancelled |
| `registration_summary` | student_id | Spoken + displayed list of active registrations |

Conflict rule: two events clash iff `existing.start_time < new.end_time AND existing.end_time > new.start_time` (SQL overlap predicate; index on start_time/end_time).

## 9. Database Design (SQLite)

```sql
PRAGMA journal_mode=WAL; PRAGMA foreign_keys=ON;

CREATE TABLE venues (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL UNIQUE,          -- "Main Auditorium"
  location TEXT NOT NULL,             -- "Block A, Ground Floor"
  capacity INTEGER NOT NULL CHECK(capacity > 0)
);

CREATE TABLE guests (
  id INTEGER PRIMARY KEY,
  name TEXT NOT NULL,
  title TEXT NOT NULL,                -- "Stand-up Comedian"
  bio TEXT
);

CREATE TABLE events (
  id INTEGER PRIMARY KEY,
  code TEXT NOT NULL UNIQUE,          -- 'EV1' … used in registration IDs
  name TEXT NOT NULL,
  description TEXT,
  venue_id INTEGER NOT NULL REFERENCES venues(id),
  guest_id INTEGER REFERENCES guests(id),
  start_time TEXT NOT NULL,           -- ISO 8601 local, e.g. '2026-02-14T10:00'
  end_time   TEXT NOT NULL,
  capacity INTEGER NOT NULL CHECK(capacity > 0),
  CHECK (end_time > start_time)
);
CREATE INDEX idx_events_time ON events(start_time, end_time);

CREATE TABLE students (
  id INTEGER PRIMARY KEY,
  full_name TEXT NOT NULL,
  phone TEXT NOT NULL UNIQUE,         -- identity anchor for fuzzy dedupe
  created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE registrations (
  id INTEGER PRIMARY KEY,
  student_id INTEGER NOT NULL REFERENCES students(id),
  event_id INTEGER NOT NULL REFERENCES events(id),
  status TEXT NOT NULL DEFAULT 'registered'
         CHECK(status IN ('registered','cancelled')),
  reg_code TEXT NOT NULL UNIQUE,        -- 'EV3-104'
  registered_at TEXT NOT NULL DEFAULT (datetime('now')),
  cancelled_at TEXT,
  UNIQUE(student_id, event_id)          -- one active-or-cancelled row per pair;
);                                      -- duplicates blocked at app layer too
CREATE INDEX idx_reg_student ON registrations(student_id) WHERE status='registered';
CREATE INDEX idx_reg_event   ON registrations(event_id)   WHERE status='registered';
```

`reg_code` numbers are per-event counters assigned inside the registration transaction. Seed script populates venues/guests/events only — **students and registrations ship empty**.

## 10. Web UI (minimal spec)

- **Transcript zone:** alternating bubbles (student left, agent right), latest auto-scrolls; captions requirement satisfied here.
- **Cards zone:** event cards appear whenever `list_events`/`get_event_details`/`register` returns data; each card: name, day+time, venue, guest, slots bar (registered/capacity). Confirmation cards show reg_code prominently.
- **Status bar:** one line — "Listening…" / "Thinking…" / "Speaking…" / mic muted state.
- **One control:** mic button (hold spacebar). Everything else is automatic.

## 11. Dialog Flows (normative)

**Registration (happy path):**
Agent greets → "Which event would you like?" → student names event → card shown → collect name → spelling confirmation → collect phone (digit-by-digit, echoed) → `check_conflicts` → none → `register` → confirmation card + ID spoken.

**Conflict path:**
`check_conflicts` returns clash → agent: "That clashes with <existing event>, 10am–12pm. Should I drop <existing> and register you for <new>?" → student confirms → `swap_registration` → single confirmation.

**Duplicate path:**
`register` returns conflict OR fuzzy identity match → agent: "You're already registered for <event>, your code is <code>. Want to see other events that day?"

**Query path:**
Free-form question → LLM routes to `list_events`/`get_event_details` → cards render, agent speaks a one-line summary, not the full card.

## 12. Error Handling & Edge Cases

- Unintelligible audio (Whisper low confidence): "Sorry, I didn't catch that — could you repeat?"
- Ambiguous event name ("the dance one" matching 2 events): agent lists the matches as cards and asks to pick.
- Event full at confirm time: offer waitlist (if FR-8 built) or alternatives same day.
- Rate limit: switch to `llama-3.1-8b-instant` (NFR-8); if both fail, banner + printed fallback list.
- Browser mic permission denied: visible instruction to allow mic; desk operator assists.
- Agent speaks over noise at stall: encourage push-to-talk mode (hold spacebar) — default mode may be PTT for reliability, auto-listen as P2.

## 13. Logging & Observability

- `conversation_logs` table: turn_id, timestamp, role, transcript text, intent/tool called, latency_ms. No audio stored.
- Plain-file logs (`logs/app.log`) for errors/API failures. Log rotation via `logging.handlers.RotatingFileHandler` (HDD-friendly).
- A `metrics` readout for demos: registrations today, avg conversation length, most-asked query (from logs, a SQL GROUP BY).

## 14. Acceptance Criteria (must all pass)

1. A student completes registration end-to-end by voice only, in Hinglish, with zero typing — under 60s.
2. Registering for a clashing event triggers the drop-or-keep conversation; the swap is atomic (never one without the other).
3. Same student (same phone) cannot register twice for one event; fuzzy name variants resolve to one record.
4. Free-slot numbers shown on cards match a direct SQL count at any moment.
5. Barge-in: speaking while the agent talks stops TTS and the agent listens.
6. 0.8s pause ends the turn in normal speech; mid-thought pauses (≤ 0.8s) don't cut the user off.
7. Asking in pure Hindi gets Hindi/Hinglish replies with hi-IN TTS; English gets en-IN.
8. "Delete my data" removes the student and cancels their registrations.
9. Killing the backend mid-conversation and restarting loses no committed registrations.
10. With network/Groq down, the UI shows the fallback message and a printable event list exists.

## 15. Success Metrics (demo day)

- Median registration time < 60s; conflict resolution < 30s.
- 0 duplicate registrations across all trial users.
- ≥ 90% of spoken intents handled without a re-prompt loop (from conversation_logs).
- At least 5 non-builder students complete registration unaided (assignment requirement).

## 16. Suggested Milestones

| # | Deliverable |
|---|---|
| M1 | DB schema + seed script + tool functions with unit tests (conflict, dedupe, capacity) |
| M2 | CLI voice loop (mic → VAD → Groq STT → LLM → TTS) with no UI |
| M3 | Web UI with WebSocket audio + transcript + cards |
| M4 | Full dialog flows incl. conflict/duplicate/cancel + barge-in |
| M5 | Multilingual polish, logging, fallback modes, demo-day hardening |

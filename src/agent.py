import json
import logging
import sqlite3
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

from . import tools
from .config import Settings, settings
from .db import list_all_events, log_turn

logger = logging.getLogger("vaniidesk.agent")

SYSTEM_PROMPT = """
You are VaaniDesk, a voice-first registration agent at a college fest desk.
Rules:
- Speak like a human desk volunteer. Use short sentences, maximum 15 words each.
- Reply in the same language or natural mix used by the student. Hinglish in means Hinglish out.
- Confirm names by spelling important names letter by letter when collecting identity.
- Confirm phone numbers digit by digit and repeat them back.
- Never read long descriptions. Summarize any event in one line.
- Use tools for every event lookup, registration, cancellation, and identity action.
- For registration, first identify/create the student, then check_conflicts, then register.
- If a conflict appears, name the clashing event and its time. Ask whether to drop it and register for the new event. Only use swap_registration after the student explicitly agrees to drop the old event.
- If already registered, say so, include the registration code, and offer alternatives.
- If an event is ambiguous, show the matches and ask which one.
- For successful registration, clearly speak the event name, time, venue, and registration code.
- For cancellation, verify the registration exists and ask for explicit verbal confirmation first.
- If the student asks to delete their data, use registration_summary or find_student to identify them, then use delete_student_data and confirm deletion.
- Keep responses brief because they will be spoken aloud.
""".strip()

TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "list_events",
            "description": "List events, optionally filtered by day, venue, or availability.",
            "parameters": {
                "type": "object",
                "properties": {
                    "day": {"type": "string", "description": "Date, Saturday, Sunday, day 1, or day 2."},
                    "venue_id": {"type": "integer"},
                    "available_only": {"type": "boolean"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "get_event_details",
            "description": "Get one event card by event_id or fuzzy event name.",
            "parameters": {
                "type": "object",
                "properties": {
                    "event_id": {"type": "integer"},
                    "name": {"type": "string"},
                },
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "find_student",
            "description": "Find a student by phone and/or fuzzy name.",
            "parameters": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "phone": {"type": "string"}},
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "create_student",
            "description": "Create a student after collecting full name and phone.",
            "parameters": {
                "type": "object",
                "properties": {
                    "full_name": {"type": "string"},
                    "phone": {"type": "string", "description": "Ten-digit phone number, digits only preferred."},
                },
                "required": ["full_name", "phone"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_conflicts",
            "description": "Check whether an event overlaps a student's active registrations.",
            "parameters": {
                "type": "object",
                "properties": {"student_id": {"type": "integer"}, "event_id": {"type": "integer"}},
                "required": ["student_id", "event_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "register",
            "description": "Register a student for an event after conflict checks and explicit confirmation.",
            "parameters": {
                "type": "object",
                "properties": {"student_id": {"type": "integer"}, "event_id": {"type": "integer"}},
                "required": ["student_id", "event_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "swap_registration",
            "description": "Atomically cancel one active registration and register the student for another event.",
            "parameters": {
                "type": "object",
                "properties": {
                    "student_id": {"type": "integer"},
                    "drop_event_id": {"type": "integer"},
                    "add_event_id": {"type": "integer"},
                },
                "required": ["student_id", "drop_event_id", "add_event_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "cancel_registration",
            "description": "Cancel an active student registration for an event after explicit confirmation.",
            "parameters": {
                "type": "object",
                "properties": {"student_id": {"type": "integer"}, "event_id": {"type": "integer"}},
                "required": ["student_id", "event_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "registration_summary",
            "description": "List a student's active registrations.",
            "parameters": {
                "type": "object",
                "properties": {"student_id": {"type": "integer"}},
                "required": ["student_id"],
                "additionalProperties": False,
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "delete_student_data",
            "description": "Delete a student record and cancel/remove their registrations after explicit request.",
            "parameters": {
                "type": "object",
                "properties": {"student_id": {"type": "integer"}},
                "required": ["student_id"],
                "additionalProperties": False,
            },
        },
    },
]


@dataclass
class AgentTurn:
    text: str
    cards: List[Dict[str, Any]] = field(default_factory=list)
    tool_names: List[str] = field(default_factory=list)
    unavailable: bool = False
    latency_ms: int = 0


class DialogAgent:
    def __init__(self, conn: sqlite3.Connection, cfg: Settings = settings, turn_id: str = "local"):
        self.conn = conn
        self.cfg = cfg
        self.turn_id = turn_id
        self.history: List[Any] = []
        self._client = None
        if cfg.available:
            try:
                from google import genai

                self._client = genai.Client(api_key=cfg.gemini_api_key)
            except Exception as exc:
                logger.warning("Could not initialize Gemini dialog client: %s", exc)

    def process(self, transcript: str, language: str = "en") -> AgentTurn:
        started = time.perf_counter()
        if not self._client:
            return self._offline_turn(started)
        from google.genai import types

        self.history.append(types.Content(role="user", parts=[types.Part(text=transcript)]))
        models = [self.cfg.gemini_dialog_model, self.cfg.gemini_fallback_model]
        for model in dict.fromkeys(models):
            try:
                return self._tool_loop(model, started)
            except Exception as exc:
                last_error = str(exc)
                logger.warning("Dialog model %s failed: %s", model, exc)
        self.history.append(
            types.Content(
                role="model",
                parts=[types.Part(text="Voice service unavailable")],
            )
        )
        return AgentTurn(
            text="Voice service unavailable. Please come back in a few minutes.",
            cards=list_all_events(self.conn),
            unavailable=True,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    def _offline_turn(self, started: float) -> AgentTurn:
        events = list_all_events(self.conn)
        return AgentTurn(
            text="Voice service unavailable. Please come back in a few minutes. The printed event list is ready.",
            cards=events,
            unavailable=True,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )

    def _tool_loop(self, model: str, started: float) -> AgentTurn:
        from google.genai import types

        tool_names: List[str] = []
        cards: List[Dict[str, Any]] = []
        messages = list(self.history)
        response = self._completion(model, messages)
        for _ in range(8):
            function_calls = list(getattr(response, "function_calls", None) or [])
            candidate_content = getattr(response.candidates[0], "content", None) if getattr(response, "candidates", None) else None
            if candidate_content is not None:
                messages.append(candidate_content)
            if not function_calls:
                text = (getattr(response, "text", "") or "").strip() or "Theek hai."
                if candidate_content is not None:
                    self.history = [*self.history, candidate_content][-18:]
                log_turn(self.conn, self.turn_id, "agent", text, ",".join(tool_names) or None, int((time.perf_counter() - started) * 1000))
                return AgentTurn(text=text, cards=cards, tool_names=tool_names, latency_ms=int((time.perf_counter() - started) * 1000))
            function_response_parts = []
            for call in function_calls:
                name = call.name
                tool_names.append(name)
                args = dict(getattr(call, "args", None) or {})
                try:
                    result = self.execute_tool(name, args)
                except Exception as exc:
                    result = {"ok": False, "error": str(exc)}
                log_turn(self.conn, self.turn_id, "tool", json.dumps(args, ensure_ascii=False), name, None)
                cards.extend(self._cards_from_tool_result(name, result))
                function_response_parts.append(types.Part.from_function_response(name=name, response=result))
            messages.append(types.Content(role="user", parts=function_response_parts))
            response = self._completion(model, messages)
        raise RuntimeError("Dialog tool loop exceeded safety limit")

    def _completion(self, model: str, messages: List[Dict[str, Any]]):
        from google.genai import types

        declarations = []
        for schema in TOOL_SCHEMAS:
            function = schema["function"]
            parameters = json.loads(json.dumps(function["parameters"]))
            parameters.pop("additionalProperties", None)
            for property_schema in parameters.get("properties", {}).values():
                property_schema.pop("additionalProperties", None)
            declarations.append(
                types.FunctionDeclaration(
                    name=function["name"],
                    description=function["description"],
                    parameters=parameters,
                )
            )
        return self._client.models.generate_content(
            model=model,
            contents=messages,
            config=types.GenerateContentConfig(
                system_instruction=SYSTEM_PROMPT,
                tools=[types.Tool(function_declarations=declarations)],
                temperature=0.2,
                max_output_tokens=500,
            ),
        )

    def execute_tool(self, name: str, args: Dict[str, Any]) -> Dict[str, Any]:
        conn = self.conn
        if name == "list_events":
            return tools.list_events(conn, day=args.get("day"), venue_id=args.get("venue_id"), available_only=bool(args.get("available_only", False)))
        if name == "get_event_details":
            return tools.get_event_details(conn, event_id=args.get("event_id"), name=args.get("name"))
        if name == "find_student":
            return tools.find_student(conn, name=args.get("name"), phone=args.get("phone"))
        if name == "create_student":
            return tools.create_student(conn, full_name=args.get("full_name", ""), phone=args.get("phone", ""))
        if name == "check_conflicts":
            return tools.check_conflicts(conn, int(args["student_id"]), int(args["event_id"]))
        if name == "register":
            return tools.register(conn, int(args["student_id"]), int(args["event_id"]))
        if name == "swap_registration":
            return tools.swap_registration(conn, int(args["student_id"]), int(args["drop_event_id"]), int(args["add_event_id"]))
        if name == "cancel_registration":
            return tools.cancel_registration(conn, int(args["student_id"]), int(args["event_id"]))
        if name == "registration_summary":
            return tools.registration_summary(conn, int(args["student_id"]))
        if name == "delete_student_data":
            return tools.delete_student_data(conn, int(args["student_id"]))
        raise tools.ToolError(f"Unknown tool: {name}")

    @staticmethod
    def _cards_from_tool_result(name: str, payload: Dict[str, Any]) -> List[Dict[str, Any]]:
        cards: List[Dict[str, Any]] = []
        if "events" in payload:
            cards.extend(payload["events"])
        elif "matches" in payload:
            cards.extend(payload["matches"])
        if isinstance(payload.get("event"), dict):
            cards.append(payload["event"])
        if isinstance(payload.get("dropped_event"), dict):
            cards.append(payload["dropped_event"])
        # Stable de-duplication by id while preserving latest card content.
        by_id: Dict[Any, Dict[str, Any]] = {}
        for card in cards:
            if isinstance(card, dict) and card.get("id") is not None:
                by_id[card["id"]] = card
        return list(by_id.values())

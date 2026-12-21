import asyncio
import base64
import json
import logging
import sqlite3
import uuid
from typing import Any, Dict

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .agent import AgentTurn, DialogAgent
from .audio import GeminiSTT, VADBuffer, detect_language, synthesize_speech, tts_available
from .config import settings
from .db import get_conn, list_all_events, log_turn

logger = logging.getLogger("vaniidesk.ws")
router = APIRouter()


async def send_event(ws: WebSocket, event: str, **payload: Any) -> None:
    await ws.send_json({"type": event, **payload})


async def safe_send_event(ws: WebSocket, event: str, **payload: Any) -> None:
    try:
        await send_event(ws, event, **payload)
    except Exception:
        logger.debug("Could not send websocket event %s", event, exc_info=True)


@router.websocket("/ws/desk")
async def desk_socket(ws: WebSocket) -> None:
    await ws.accept()
    session_id = uuid.uuid4().hex[:12]
    conn = get_conn()
    vad = VADBuffer(settings)
    stt = GeminiSTT(settings)
    agent = DialogAgent(conn, settings, turn_id=session_id)
    tts_cancel = asyncio.Event()
    tts_active = False
    processing = False
    turn_counter = 0

    async def send_unavailable() -> None:
        await safe_send_event(ws, "unavailable", message="Voice service unavailable — please come back in a few minutes")
        await safe_send_event(ws, "printable_events", events=list_all_events(conn))

    async def speak_turn(turn: AgentTurn, language: str) -> None:
        nonlocal tts_active
        if not tts_available():
            await safe_send_event(ws, "tts_unavailable", message="TTS unavailable — captions only")
            await safe_send_event(ws, "status", state="listening")
            return
        tts_active = True
        tts_cancel.clear()
        await safe_send_event(ws, "status", state="speaking")
        try:
            audio = await synthesize_speech(turn.text, language, settings, tts_cancel)
            if not tts_cancel.is_set():
                encoded = base64.b64encode(audio).decode("ascii")
                await safe_send_event(ws, "tts", audio=encoded, mime="audio/mpeg")
        except asyncio.CancelledError:
            pass
        except Exception as exc:
            logger.warning("TTS failed: %s", exc)
            await safe_send_event(ws, "tts_unavailable", message="TTS failed — captions only")
        finally:
            tts_active = False
            await safe_send_event(ws, "status", state="listening")

    if stt.available():
        await safe_send_event(ws, "status", state="listening")
        await safe_send_event(
            ws,
            "agent_message",
            text="Namaste! I can help you browse events or register. What would you like?",
        )
    else:
        await send_unavailable()

    try:
        while True:
            message = await ws.receive()
            if message.get("bytes") is not None:
                chunk = message["bytes"]
                vad.append(chunk)
                utterances = vad.process()

                # Barge-in: the first speech frame while TTS is active cancels playback immediately.
                if tts_active and getattr(vad, "last_frame_speech", False):
                    tts_cancel.set()
                    await safe_send_event(ws, "tts_stop")
                    await safe_send_event(ws, "status", state="listening")
                    vad.reset()
                    continue

                for pcm in utterances:
                    processing = True
                    await safe_send_event(ws, "status", state="thinking")
                    try:
                        transcript, language = stt.transcribe(pcm)
                    except Exception as exc:
                        logger.warning("STT failed: %s", exc)
                        await send_unavailable()
                        processing = False
                        continue
                    normalized_transcript = " ".join(transcript.strip().split()).lower()
                    timestamp_only = all(char.isdigit() or char in ":.-" for char in normalized_transcript)
                    if not normalized_transcript or timestamp_only:
                        vad.reset()
                        await safe_send_event(ws, "status", state="listening")
                        processing = False
                        continue
                    if not transcript:
                        turn = AgentTurn(text="Sorry, I didn't catch that. Could you repeat?")
                        language = "en"
                    else:
                        turn_counter += 1
                        agent.turn_id = f"{session_id}:{turn_counter}"
                        log_turn(conn, agent.turn_id, "student", transcript, None, None, {"language": language})
                        turn = agent.process(transcript, language)
                    await safe_send_event(ws, "student_transcript", text=transcript)
                    await safe_send_event(ws, "agent_message", text=turn.text)
                    if turn.cards:
                        await safe_send_event(ws, "cards", cards=turn.cards)
                    if turn.unavailable:
                        await send_unavailable()
                    await speak_turn(turn, language)
                    processing = False
            else:
                data = message.get("text") or ""
                try:
                    event = json.loads(data)
                except json.JSONDecodeError:
                    continue
                if event.get("type") == "interrupt":
                    if tts_active:
                        tts_cancel.set()
                        await safe_send_event(ws, "tts_stop")
                    vad.reset()
                    await safe_send_event(ws, "status", state="listening")
                elif event.get("type") == "ping":
                    await safe_send_event(ws, "pong")
                elif event.get("type") == "mic_started":
                    tts_cancel.set()
                    await safe_send_event(ws, "tts_stop")
                    await safe_send_event(ws, "status", state="listening")
    except WebSocketDisconnect:
        logger.info("Desk websocket disconnected: %s", session_id)
    except Exception:
        logger.exception("Desk websocket failed")
        await safe_send_event(ws, "error", message="Desk connection failed")
    finally:
        tts_cancel.set()
        try:
            conn.close()
        except Exception:
            pass

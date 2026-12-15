# this file is the web api
# get /api/health checks the server is up
# the confirm and cancel buttons live in actions.py
# post /api/chat takes one new message and streams the reply back and only a signed in customer may call it
# while a prepared change waits for a click the chat is closed with a 409 until the customer decides or the change expires
# a customer may start 5 conversations a day and send 30 messages in each and the numbers are settings and go back to the page with every reply
# get /api/conversation gives the saved chat back after a page reload and post /api/conversation/reset starts it again
# the login urls live in auth.py
# the server keeps the history so the browser sends only the new message and cannot forge earlier turns
# flow is browser then check the token and the limits then load the history then agent then bedrock then stream back then save

import json
import logging
import time
from collections.abc import Iterator

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from pydantic import BaseModel, ConfigDict, field_validator

from .actions import router as actions_router
from .agent import STREAM_NODES, graph
from .auth import Caller, SignedIn, SignedInLimited, router as auth_router
from .chat_store import ChatLimit, ChatStore
from .config import settings
from .context import run_config
from .limits import ConversationGuard, trim_history
from .redaction import LABELS, redact
from .safe_logging import install as hide_identifiers_in_logs
from .guardrails import REFUSAL, screen
from .langfuse_trace import flush as flush_langfuse, mark, traced, tracing_for
from .signing import signing_key

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bank_agent")
# identifiers never reach the log files
hide_identifiers_in_logs()

# what the customer sees while the assistant is switched off
OFF_MESSAGE = "The assistant is switched off for now. Please contact your branch."

# stops the start right here with a clear message when the signing key has not been made yet
signing_key()

chats = ChatStore()
# one request at a time for each conversation and a lock this old is stale
guard = ConversationGuard(settings.chat_request_seconds + 30)

# the web app itself
app = FastAPI(title="bank support agent")


# sends the last traces to langfuse when the api stops
@app.on_event("shutdown")
def stop_tracing() -> None:
    flush_langfuse()

# only the listed pages may call the api from a browser
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
    allow_credentials=True,
)
app.include_router(auth_router)
app.include_router(actions_router)


# the body of a chat request and it holds only the new message
# any other field such as a history is refused so a client cannot send or forge earlier turns
class ChatRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    message: str

    # trims the text and rejects empty or too long messages
    @field_validator("message")
    @classmethod
    def check_message(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("message must not be empty")
        if len(v) > settings.max_message_chars:
            raise ValueError("message too long")
        return v


# formats one server sent event which is the shape the browser reads
def sse(event: str, data: dict) -> str:
    return f"event: {event}\ndata: {json.dumps(data)}\n\n"


# pulls plain text out of a model chunk
def chunk_text(content) -> str:
    # bedrock gives a string or a list of content blocks
    if isinstance(content, str):
        return content
    return "".join(
        b.get("text", "") for b in content if isinstance(b, dict) and b.get("type") == "text"
    )


# says the server is up and which model it uses
@app.get("/api/health")
def health() -> dict:
    return {
        "status": "ok",
        "model": settings.bedrock_model_id,
        "agent_mode": settings.agent_mode,
        "tools_mode": settings.tools_mode,
        "chat_enabled": not settings.chat_is_off(),
    }


# the sentence that tells the customer which of the typed values were removed and what to do instead
def hidden_notice(kinds: list[str]) -> str:
    names = [LABELS[kind] for kind in kinds]
    listed = names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]
    text = f"For your safety I removed your {listed} from the message. Please do not type ID, card or phone numbers in the chat."
    if {"pan", "aadhaar", "passport"} & set(kinds):
        text += " To update a document number, ask for the update and type the number in the field on the card."
    return text


# removes the conversations of sessions that have ended
def purge() -> None:
    chats.purge(settings.session_idle_minutes, settings.session_max_hours)


# the saved chat of this login session so the page can show it again after a reload
# it also lists the prepared changes that still wait for a click so their cards come back too
@app.get("/api/conversation")
def conversation(caller: Caller = SignedIn) -> dict:
    purge()
    return {
        "messages": chats.messages_of_session(caller.session_id),
        "pending": chats.pending_for_session(caller.session_id),
        "limits": chats.usage(caller.session_id),
        "chat_enabled": not settings.chat_is_off(),
    }


# forgets the chat so the next message starts a new one
# a new one uses a conversation of the day so when none are left a reset is refused because it would end this chat and leave none
@app.post("/api/conversation/reset")
def reset_conversation(caller: Caller = SignedIn) -> dict:
    now = chats.usage(caller.session_id)
    if now["has_conversation"] and now["conversations_today"] >= now["conversations_max"]:
        raise HTTPException(
            409,
            f"You have used all {now['conversations_max']} conversations for today. Resetting would end this one and you could not start another until tomorrow.",
        )
    chats.delete_for_session(caller.session_id)
    return {"ok": True, "limits": chats.usage(caller.session_id)}


# takes the new message runs the agent on the saved history and streams the reply
@app.post("/api/chat")
def chat(req: ChatRequest, caller: Caller = SignedInLimited) -> StreamingResponse:
    # the off switch is checked first and it works at once because it is a file
    if settings.chat_is_off():
        raise HTTPException(503, OFF_MESSAGE)
    purge()
    # identifiers the customer typed are hidden before the model sees them and before anything is saved
    message, hidden = redact(req.message)
    if hidden:
        log.info("hid %s in a typed message", hidden)
    # the guardrails screen the cleaned message and a blocked one is never saved and never reaches the model
    # it comes before the conversation is opened so a blocked first message does not use one of the day's conversations
    screening = screen(message)
    if screening.blocked:
        log.warning("blocked a message by %s %s", screening.by, screening.kinds)
        with traced("guardrail_blocked", caller.session_id) as span:
            mark(span, f"{screening.by}: {', '.join(screening.kinds)}", "WARNING")
        raise HTTPException(422, REFUSAL)
    # a prepared change must be confirmed or cancelled or must run out of time before anything else is asked
    # this is checked here and not only in the page because anyone can call the api without the page
    if chats.pending_for_session(caller.session_id):
        raise HTTPException(409, "Please confirm or cancel the request above first.")
    try:
        conversation_id = chats.open_conversation(caller.session_id)
    except ChatLimit as limit:
        raise HTTPException(429, str(limit))
    # one conversation holds only so many customer messages and the next one needs a new conversation
    if chats.usage(caller.session_id)["messages"] >= settings.chat_max_messages:
        raise HTTPException(429, f"This conversation has reached its limit of {settings.chat_max_messages} messages. Please start a new conversation.")
    # a second message while the first is still being answered would mix up the history
    if not guard.acquire(conversation_id):
        raise HTTPException(409, "Please wait for the last answer to finish.")
    try:
        # the saved history plus the new message cut to the token budget and the cut keeps the newest turns
        kept = trim_history(chats.history(conversation_id) + [("user", message)], settings.chat_history_token_budget)
        history = [HumanMessage(text) if role == "user" else AIMessage(text) for role, text in kept]
    except Exception:
        guard.release(conversation_id)
        raise

    # yields the reply piece by piece as the model writes it
    def events() -> Iterator[str]:
        started = time.monotonic()
        reply = ""
        try:
            # the page shows the cleaned message in place of what was typed and says why
            if hidden:
                yield sse("input_cleaned", {"text": message, "notice": hidden_notice(hidden)})
            last_step = None
            # a step limit stops a tool loop that never ends
            # the customer id comes from the signed token and goes to the tools through the config and never through the chat text
            config = run_config(caller.cif, recursion_limit=settings.max_agent_steps * 2 + 3, **tracing_for(caller.session_id))
            for chunk, meta in graph.stream({"messages": history}, config=config, stream_mode="messages"):
                # one request may not run longer than the limit and the check runs each time the model sends a piece
                if time.monotonic() - started > settings.chat_request_seconds:
                    log.warning("chat request stopped after %ss", settings.chat_request_seconds)
                    yield sse("error", {"message": "That took too long. Please try again."})
                    return
                # only the words the model writes go to the customer and never the tool results
                if not isinstance(chunk, AIMessageChunk) or meta.get("langgraph_node") not in STREAM_NODES:
                    continue
                text = chunk_text(chunk.content)
                if not text:
                    continue
                # a blank line between the text before a tool call and the text after it
                step = meta.get("langgraph_step")
                if reply and last_step is not None and step != last_step:
                    reply += "\n\n"
                    yield sse("delta", {"text": "\n\n"})
                last_step = step
                reply += text
                yield sse("delta", {"text": text})
            # the whole reply is checked before it is saved and when it holds an identifier the page swaps the text at once
            # the words already streamed may have been seen for a moment and that is why this is a second line of defence
            cleaned_reply, leaked = redact(reply, strict=True)
            if leaked:
                log.warning("hid %s in a reply", leaked)
                reply = cleaned_reply
                yield sse("replace", {"text": reply})
            # the turn is saved only when it finished so a failed run leaves nothing half saved
            if reply.strip():
                try:
                    chats.add_turn(conversation_id, message, reply.strip())
                except Exception:
                    log.exception("could not save the turn")
            # a write tool may have prepared a change and then the card goes to the customer as its own event
            # none waited before this run so every waiting card is new
            for action in chats.pending_for_session(caller.session_id):
                yield sse("confirm", action)
            yield sse("done", {"limits": chats.usage(caller.session_id)})
        except Exception:
            # details stay in the server log
            log.exception("agent call failed")
            yield sse("error", {"message": "The assistant is unavailable right now."})
        finally:
            guard.release(conversation_id)

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

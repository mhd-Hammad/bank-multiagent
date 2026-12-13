# this file is the web api
# get /api/health checks the server is up
# post /api/chat takes the chat and streams the reply back and only a signed in customer may call it
# the login urls live in auth.py
# flow is browser then check the token then agent then bedrock then stream back

import json
import logging
from collections.abc import Iterator
from typing import Literal

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from langchain_core.messages import AIMessage, AIMessageChunk, HumanMessage
from pydantic import BaseModel, field_validator

from .agent import STREAM_NODES, graph
from .auth import SignedIn, router as auth_router
from .config import settings
from .context import run_config
from .signing import signing_key

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("bank_agent")

# stops the start right here with a clear message when the signing key has not been made yet
signing_key()

# the web app itself
app = FastAPI(title="bank support agent")
# only the listed pages may call the api from a browser
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_methods=["GET", "POST"],
    allow_headers=["Content-Type", "Authorization"],
    allow_credentials=True,
)
app.include_router(auth_router)


# one message in the chat with a role and some text
class ChatMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str

    # trims the text and rejects empty or too long messages
    @field_validator("content")
    @classmethod
    def check_content(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("content must not be empty")
        if len(v) > settings.max_message_chars:
            raise ValueError("content too long")
        return v


# the body of a chat request holding the chat so far
class ChatRequest(BaseModel):
    # step 1 only and the browser sends the history
    # step 7 moves history to the server
    messages: list[ChatMessage]

    # checks the chat is not too long starts and ends with the user and roles alternate
    @field_validator("messages")
    @classmethod
    def check_history(cls, v: list[ChatMessage]) -> list[ChatMessage]:
        if not v or len(v) > settings.max_messages:
            raise ValueError("invalid number of messages")
        if v[0].role != "user" or v[-1].role != "user":
            raise ValueError("history must start and end with a user message")
        for prev, cur in zip(v, v[1:]):
            if prev.role == cur.role:
                raise ValueError("roles must alternate")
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
    return {"status": "ok", "model": settings.bedrock_model_id, "agent_mode": settings.agent_mode, "tools_mode": settings.tools_mode}


# takes the chat runs the agent and streams the reply
@app.post("/api/chat")
def chat(req: ChatRequest, customer_id: str = SignedIn) -> StreamingResponse:
    # turn our messages into the type langgraph expects
    history = [
        HumanMessage(m.content) if m.role == "user" else AIMessage(m.content)
        for m in req.messages
    ]

    # yields the reply piece by piece as the model writes it
    def events() -> Iterator[str]:
        try:
            last_step = None
            wrote = False
            # a step limit stops a tool loop that never ends
            # the customer id comes from the signed token and goes to the tools through the config and never through the chat text
            config = run_config(customer_id, recursion_limit=settings.max_agent_steps * 2 + 3)
            for chunk, meta in graph.stream({"messages": history}, config=config, stream_mode="messages"):
                # only the words the model writes go to the customer and never the tool results
                if not isinstance(chunk, AIMessageChunk) or meta.get("langgraph_node") not in STREAM_NODES:
                    continue
                text = chunk_text(chunk.content)
                if not text:
                    continue
                # a blank line between the text before a tool call and the text after it
                step = meta.get("langgraph_step")
                if wrote and last_step is not None and step != last_step:
                    yield sse("delta", {"text": "\n\n"})
                last_step = step
                wrote = True
                yield sse("delta", {"text": text})
            yield sse("done", {})
        except Exception:
            # details stay in the server log
            log.exception("agent call failed")
            yield sse("error", {"message": "The assistant is unavailable right now."})

    return StreamingResponse(
        events(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )

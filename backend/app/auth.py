# login for the web api
# post /api/auth/login checks the password and starts a session
# post /api/auth/refresh swaps the refresh cookie for a new login token while the session is allowed to live
# post /api/auth/logout ends the session
# current_caller is the check every protected url runs and it returns the customer id from the signed token and never from the request body
# a session ends when it is revoked or idle for session_idle_minutes or older than session_max_hours

import hashlib
import logging
import re
import secrets
import uuid
from typing import NamedTuple

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from fastapi import APIRouter, Depends, Header, HTTPException, Request, Response
from pydantic import BaseModel, field_validator

from . import tokens
from .auth_store import AuthStore
from .chat_store import ChatStore
from .config import settings
from .limits import RateLimiter
from .signing import signing_key

log = logging.getLogger("bank_agent")

router = APIRouter(prefix="/api/auth")
store = AuthStore()
chats = ChatStore()
limiter = RateLimiter(settings.chat_rate_per_minute)
hasher = PasswordHasher()
# checked when the id is unknown so a wrong id takes as long as a wrong password and the two cannot be told apart
DUMMY_HASH = hasher.hash("not-a-real-password")
COOKIE = "refresh_token"
CIF = re.compile(r"^CIF\d{6}$")


# a refresh token is long and random so a fast hash is enough to store it
def hash_refresh(raw: str) -> str:
    return hashlib.sha256(raw.encode()).hexdigest()


def unauthorized(message: str = "Please sign in again.") -> HTTPException:
    return HTTPException(401, message, headers={"WWW-Authenticate": "Bearer"})


# true only when the password matches the stored hash
def password_ok(stored_hash: str, password: str) -> bool:
    try:
        return hasher.verify(stored_hash, password)
    except (VerificationError, InvalidHashError):
        return False


class LoginRequest(BaseModel):
    customer_id: str
    password: str

    @field_validator("customer_id")
    @classmethod
    def check_id(cls, v: str) -> str:
        v = v.strip().upper()
        if not CIF.match(v):
            raise ValueError("a customer id looks like CIF followed by six digits")
        return v

    @field_validator("password")
    @classmethod
    def check_password(cls, v: str) -> str:
        if not 1 <= len(v) <= 128:
            raise ValueError("invalid password length")
        return v


# the login token for the browser and it names the session so a revoked session stops working at once
def issue_access_token(cif: str, session_id: str) -> dict:
    seconds = settings.access_token_minutes * 60
    token = tokens.sign(signing_key(), cif, tokens.API_AUDIENCE, seconds, sid=session_id)
    return {"access_token": token, "token_type": "bearer", "expires_in": seconds, "customer_id": cif}


# the refresh token lives in a cookie that scripts in the page cannot read and that is only sent to the auth urls from the same site
def set_refresh_cookie(response: Response, raw: str) -> None:
    response.set_cookie(
        COOKIE,
        raw,
        max_age=settings.session_max_hours * 3600,
        httponly=True,
        samesite="strict",
        secure=settings.refresh_cookie_secure,
        path="/api/auth",
    )


def clear_refresh_cookie(response: Response) -> None:
    response.delete_cookie(COOKIE, path="/api/auth")


@router.post("/login")
def login(body: LoginRequest, response: Response) -> dict:
    row = store.get_login(body.customer_id)
    if row and row["locked"]:
        store.audit("login_locked", row["customer_id"])
        raise HTTPException(429, "Too many attempts. Please try again in a few minutes.")
    # one hash check happens whether the id exists or not
    correct = password_ok(row["password_hash"] if row else DUMMY_HASH, body.password) and row is not None
    if not correct:
        if row:
            store.record_failure(row["customer_id"], settings.login_max_failures, settings.login_lock_minutes)
        store.audit("login_failed", row["customer_id"] if row else None)
        raise HTTPException(401, "The customer id or password is not right.")
    if row["status"] != "active":
        store.audit("login_refused_blocked", row["customer_id"])
        raise HTTPException(403, "This account cannot be used online. Please contact a branch.")

    store.clear_failures(row["customer_id"])
    refresh = secrets.token_urlsafe(32)
    session_id = store.create_session(row["customer_id"], hash_refresh(refresh))
    store.audit("login", row["customer_id"], {"session": session_id})
    set_refresh_cookie(response, refresh)
    return issue_access_token(body.customer_id, session_id)


@router.post("/refresh")
def refresh(request: Request, response: Response) -> dict:
    old = request.cookies.get(COOKIE)
    if not old:
        raise unauthorized()
    new = secrets.token_urlsafe(32)
    rotated = store.rotate_refresh(hash_refresh(old), hash_refresh(new), settings.session_idle_minutes, settings.session_max_hours)
    if rotated is None:
        # an old token used again means it was copied and the whole session ends
        reused = store.revoke_if_reused(hash_refresh(old))
        if reused is not None:
            store.audit("refresh_reuse_session_revoked", reused)
        clear_refresh_cookie(response)
        raise unauthorized()
    session_id, cif = rotated
    set_refresh_cookie(response, new)
    return issue_access_token(cif, session_id)


@router.post("/logout")
def logout(request: Request, response: Response) -> dict:
    old = request.cookies.get(COOKIE)
    if old:
        ended = store.revoke_by_refresh(hash_refresh(old))
        if ended is not None:
            customer, session_id = ended
            store.audit("logout", customer)
            # the conversation goes with the session
            chats.delete_for_session(session_id)
    clear_refresh_cookie(response)
    return {"ok": True}


# who is calling and which session they are in
class Caller(NamedTuple):
    cif: str
    session_id: str


# runs before every protected url and returns who is calling
# the token must be signed by us and made for the api and not expired and its session must still be open
def current_caller(authorization: str | None = Header(default=None)) -> Caller:
    if not authorization or not authorization.startswith("Bearer "):
        raise unauthorized()
    try:
        claims = tokens.verify(authorization[7:], signing_key().public_key(), tokens.API_AUDIENCE)
        session_id = str(uuid.UUID(str(claims["sid"])))
    except (jwt.PyJWTError, KeyError, ValueError):
        raise unauthorized()
    cif = store.touch_session(session_id, settings.session_idle_minutes, settings.session_max_hours)
    # the session must belong to the customer the token names
    if cif is None or cif != claims["sub"]:
        raise unauthorized()
    return Caller(cif, session_id)


# the same check plus a limit on how many requests one customer may make in a minute
# it runs before the body is read so a flood of bad requests is counted too
def limited_caller(caller: Caller = Depends(current_caller)) -> Caller:
    if not limiter.allow(caller.cif):
        raise HTTPException(429, "You are sending messages too fast. Please wait a moment.")
    return caller


SignedIn = Depends(current_caller)
SignedInLimited = Depends(limited_caller)

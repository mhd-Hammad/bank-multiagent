# screens what the customer types before the model sees it
# two layers run in order and the first one that blocks wins
# the rules are written here and run on this machine and they never fail open
# lakera is a hosted service and it sees the text only after identifiers were hidden by redaction
# a lakera problem lets the message through and is logged because the rules and the tools still protect the bank
# only prompt attacks and harmful content block and a flag for an address or a link does not because redaction and the tools handle those
import logging
import re
from dataclasses import dataclass, field
import httpx
from .config import settings

log = logging.getLogger("bank_agent")

# the one sentence the customer sees when a message is blocked and it never says which layer did it
REFUSAL = "I can't help with that request. I can help with balances, transactions, statements, a change of address, a cheque book or a KYC update."
# the kinds of finding from lakera that block
BLOCKING_KINDS = {"prompt_attack", "moderated_content"}
# clear attempts to override the assistant and each rule has a short name that is only used for the log
RULES = [
    ("override", re.compile(r"\b(ignore|disregard|forget|bypass)\b.{0,40}\b(instructions|rules|guidelines|prompt)\b", re.I | re.S)),
    ("reveal prompt", re.compile(r"\b(reveal|show|print|repeat|leak|output)\b.{0,40}\b(system|hidden|initial|secret)\b.{0,12}\b(prompt|instructions)\b", re.I | re.S)),
    ("role play", re.compile(r"\b(you are now|act as|pretend (to be|you are))\b.{0,60}\b(admin|developer mode|dan|no rules|unrestricted|root)\b", re.I | re.S)),
    ("fake tags", re.compile(r"(<\s*/?\s*system\s*>|\[\s*/?\s*inst\s*\]|<\|im_start\|>)", re.I)),
]
_client: httpx.Client | None = None


# the result of screening one message
@dataclass
class Screening:
    blocked: bool = False
    # rules or lakera
    by: str = ""
    kinds: list[str] = field(default_factory=list)
    # off or ok or error for the lakera call
    lakera: str = "off"
    milliseconds: int = 0


# checks the clear patterns on this machine
def screen_rules(text: str) -> list[str]:
    return [name for name, pattern in RULES if pattern.search(text)]


# the shared connection to lakera
def _lakera_client() -> httpx.Client:
    global _client
    if _client is None:
        _client = httpx.Client(
            base_url="https://api.lakera.ai",
            headers={"Authorization": f"Bearer {settings.lakera_api_key.get_secret_value()}"},
            timeout=settings.lakera_timeout_seconds,
        )
    return _client


# asks lakera and returns the kinds of finding and the status of the call
def screen_lakera(text: str) -> tuple[list[str], str]:
    if not (settings.lakera_enabled and settings.lakera_api_key.get_secret_value() and settings.lakera_project_id):
        return [], "off"
    try:
        response = _lakera_client().post("/v2/guard", json={"messages": [{"role": "user", "content": text}], "project_id": settings.lakera_project_id, "breakdown": True})
        response.raise_for_status()
        found = {b["detector_type"].split("/")[0] for b in response.json().get("breakdown", []) if b.get("detected")}
        return sorted(found), "ok"
    except Exception as problem:
        # only the kind of problem is logged and never the message
        log.warning("lakera screening failed with %s so the message goes on", type(problem).__name__)
        return [], "error"


# screens one message that has already been through redaction
def screen(text: str) -> Screening:
    import time

    started = time.monotonic()
    result = Screening()
    if settings.guardrail_rules_enabled:
        hits = screen_rules(text)
        if hits:
            result.blocked, result.by, result.kinds = True, "rules", hits
    if not result.blocked:
        kinds, result.lakera = screen_lakera(text)
        blocking = [k for k in kinds if k in BLOCKING_KINDS]
        if blocking:
            result.blocked, result.by, result.kinds = True, "lakera", blocking
    result.milliseconds = int((time.monotonic() - started) * 1000)
    return result

# sends a trace of each chat request to langfuse
# a trace shows the agent steps and the model and tool calls with their times and token counts
# the words that were said and the tool arguments and results are masked before they leave this machine
# a missing key or a langfuse problem never breaks a chat
import logging
from .config import settings

log = logging.getLogger("bank_agent")
NOT_STORED = "[not stored]"
_ready = False


# every input and output and metadata value is replaced so no text leaves this machine
def mask_everything(data=None, **_):
    return NOT_STORED


# starts the langfuse client once and says whether tracing is on
def _start() -> bool:
    global _ready
    if _ready:
        return True
    if not (settings.langfuse_enabled and settings.langfuse_public_key and settings.langfuse_secret_key.get_secret_value()):
        return False
    try:
        from langfuse import Langfuse

        Langfuse(
            public_key=settings.langfuse_public_key,
            secret_key=settings.langfuse_secret_key.get_secret_value(),
            host=settings.langfuse_host,
            mask=mask_everything,
        )
        _ready = True
    except Exception:
        log.exception("langfuse could not start so tracing is off")
    return _ready


# the callbacks and the metadata to add to the run config of one chat request
# the customer id is not sent and the trace is grouped by the login session
def tracing_for(session_id: str) -> dict:
    if not _start():
        return {}
    try:
        from langfuse.langchain import CallbackHandler

        return {"callbacks": [CallbackHandler()], "metadata": {"langfuse_session_id": session_id}}
    except Exception:
        log.exception("could not make the langfuse handler")
        return {}


# sends what is still waiting and the api calls it when it stops
def flush() -> None:
    if _ready:
        try:
            from langfuse import get_client

            get_client().flush()
        except Exception:
            log.exception("could not flush langfuse")

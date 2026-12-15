# sends a trace of each chat request to langfuse
# a trace shows the agent steps and the model and tool calls with their times and token counts
# the words that were said and the tool arguments and results are masked before they leave this machine
# a missing key or a langfuse problem never breaks a chat
import logging
from contextlib import ExitStack, contextmanager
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

# traces one customer click such as confirm or cancel as its own trace in the login session
# the trace holds only the name and the outcome code and the time and never the card or the document number
# the body of the with block runs the same whether tracing works or not and its errors are passed on unchanged
@contextmanager
def traced(name: str, session_id: str):
    stack, span = ExitStack(), None
    try:
        if _start():
            from langfuse import get_client, propagate_attributes

            span = stack.enter_context(get_client().start_as_current_observation(name=name, as_type="span"))
            stack.enter_context(propagate_attributes(session_id=session_id))
    except Exception:
        log.exception("could not start the langfuse trace")
        stack.close()
        span = None
    with stack:
        try:
            yield span
        except BaseException as problem:
            # a refused click such as a request that ran out of time is a warning and a server fault is an error
            code = getattr(problem, "status_code", None)
            mark(span, f"http {code}" if code else type(problem).__name__, "ERROR" if not code or code >= 500 else "WARNING")
            raise


# puts the outcome code on the trace and the code is a fixed word and never customer text
def mark(span, outcome: str, level: str = "DEFAULT") -> None:
    if span is not None:
        try:
            span.update(level=level, status_message=outcome)
        except Exception:
            log.exception("could not mark the langfuse trace")

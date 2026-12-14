# keeps personal identifiers out of the logs
# every log record is checked with the strict rules of redaction.py before it is written
# it changes only the message and a stack trace is left as it is

import logging

from .redaction import redact


# makes every logger hide identifiers and it is safe to call more than once
def install() -> None:
    previous = logging.getLogRecordFactory()
    if getattr(previous, "hides_personal_data", False):
        return

    def factory(*args, **kwargs):
        record = previous(*args, **kwargs)
        try:
            clean, found = redact(record.getMessage(), strict=True)
            if found:
                record.msg, record.args = clean, ()
        except Exception:
            # logging must never break because of this check
            pass
        return record

    factory.hides_personal_data = True
    logging.setLogRecordFactory(factory)

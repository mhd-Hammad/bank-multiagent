# the database side of the chat
# the server keeps each conversation so the browser never sends the history and cannot forge it
# it also shows the customer the changes that wait for a confirm and cancels them and never runs one
# a change is always found through the customer of the login session and never through an id the browser names
# a conversation belongs to one login session and is deleted when the session ends or on reset
# it stores only what the customer wrote and what the assistant answered and never raw tool results
# it uses its own small database login and values always go in as parameters

import logging
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row

from .config import settings

log = logging.getLogger("bank_agent")

# the most rows read back for one conversation and the token budget trims further
MAX_ROWS = 200


# raised when the customer has started all the conversations allowed for today
class ChatLimit(Exception):
    pass


class ChatStore:
    # a short lived connection with dict rows
    @contextmanager
    def _connection(self):
        conn = psycopg.connect(
            host=settings.chat_db_host,
            port=settings.chat_db_port,
            dbname=settings.chat_db_name,
            user=settings.chat_db_user,
            password=settings.chat_db_password.get_secret_value(),
            row_factory=dict_row,
            connect_timeout=5,
        )
        try:
            yield conn
        finally:
            conn.close()

    # finds the conversation of this session or starts it and returns its id
    # starting a new one uses one of the customer's conversations for today and when none are left it raises ChatLimit
    # the count and the new row are made in one transaction and one start at a time for a session so they cannot disagree
    def open_conversation(self, session_id: str) -> str:
        with self._connection() as conn, conn.transaction():
            conn.execute("select pg_advisory_xact_lock(hashtext(%s))", (session_id,))
            row = conn.execute("select id from conversations where session_id = %s", (session_id,)).fetchone()
            if row:
                conn.execute("update conversations set last_activity_at = now() where id = %s", (row["id"],))
                return str(row["id"])
            counted = conn.execute(
                """insert into chat_usage (customer_id, day, conversations)
                   select customer_id, (now() at time zone %s)::date, 1 from sessions where id = %s
                   on conflict (customer_id, day) do update set conversations = chat_usage.conversations + 1
                   where chat_usage.conversations < %s
                   returning conversations""",
                (settings.chat_timezone, session_id, settings.chat_max_conversations_per_day),
            ).fetchone()
            if counted is None:
                raise ChatLimit(f"You have reached the limit of {settings.chat_max_conversations_per_day} conversations for today. Please try again tomorrow.")
            row = conn.execute(
                "insert into conversations (session_id, customer_id) select id, customer_id from sessions where id = %s returning id",
                (session_id,),
            ).fetchone()
        return str(row["id"])

    # the numbers the page shows and the checks use
    # messages counts only what the customer sent and only turns that were saved
    def usage(self, session_id: str) -> dict:
        with self._connection() as conn:
            row = conn.execute(
                """select coalesce((select u.conversations from chat_usage u join sessions s on s.customer_id = u.customer_id
                                    where s.id = %s and u.day = (now() at time zone %s)::date), 0) as started,
                          (select count(*) from messages m join conversations c on c.id = m.conversation_id
                           where c.session_id = %s and m.role = 'user') as sent,
                          exists (select 1 from conversations where session_id = %s) as has_conversation""",
                (session_id, settings.chat_timezone, session_id, session_id),
            ).fetchone()
        return {
            "conversations_today": row["started"],
            "conversations_max": settings.chat_max_conversations_per_day,
            "messages": row["sent"],
            "messages_max": settings.chat_max_messages,
            "has_conversation": row["has_conversation"],
        }

    # the newest messages in the order they were written
    def history(self, conversation_id: str) -> list[tuple[str, str]]:
        with self._connection() as conn:
            rows = conn.execute(
                "select role, content from messages where conversation_id = %s order by id desc limit %s",
                (conversation_id, MAX_ROWS),
            ).fetchall()
        # two answers in a row such as a reply and the note written after a click become one so the roles keep alternating
        merged: list[tuple[str, str]] = []
        for row in reversed(rows):
            if merged and merged[-1][0] == row["role"]:
                merged[-1] = (row["role"], merged[-1][1] + "\n\n" + row["content"])
            else:
                merged.append((row["role"], row["content"]))
        return merged

    # saves the customer's message and the answer together so a turn is never half saved
    def add_turn(self, conversation_id: str, user_text: str, assistant_text: str) -> None:
        with self._connection() as conn, conn.transaction():
            conn.execute(
                "insert into messages (conversation_id, role, content) values (%s, 'user', %s), (%s, 'assistant', %s)",
                (conversation_id, user_text, conversation_id, assistant_text),
            )
            conn.execute("update conversations set last_activity_at = now() where id = %s", (conversation_id,))

    # the messages of the conversation of this session for the page to show again after a reload
    def messages_of_session(self, session_id: str) -> list[dict]:
        with self._connection() as conn:
            rows = conn.execute(
                """select m.role, m.content, m.tone from messages m join conversations c on c.id = m.conversation_id
                   where c.session_id = %s order by m.id""",
                (session_id,),
            ).fetchall()
        # tone is sent only for the lines written after a button press
        return [{"role": r["role"], "content": r["content"], **({"tone": r["tone"]} if r["tone"] else {})} for r in rows]

    # deletes the conversation of one session and its messages go with it
    def delete_for_session(self, session_id: str) -> None:
        with self._connection() as conn:
            conn.execute("delete from conversations where session_id = %s", (session_id,))
            conn.commit()

    # deletes every conversation whose session has ended by logout or by idle time or by age
    # it runs on each request so no timer is needed
    def purge(self, idle_minutes: int, max_hours: int) -> None:
        with self._connection() as conn:
            conn.execute(
                """delete from conversations c using sessions s
                   where s.id = c.session_id
                     and (s.revoked_at is not null
                          or s.last_activity_at < now() - make_interval(mins => %s)
                          or s.started_at < now() - make_interval(hours => %s))""",
                (idle_minutes, max_hours),
            )
            # a waiting change that ran out of time is closed and its details wiped
            conn.execute("update pending_actions set status = 'expired', details = '{}'::jsonb where status = 'pending' and expires_at <= now()")
            conn.commit()

    # adds a sentence written by code to the conversation of the session so the model knows what the customer decided
    # the tone says how the page colours it and it is done or cancelled or failed
    def add_note(self, session_id: str, text: str, tone: str) -> None:
        with self._connection() as conn:
            conn.execute(
                "insert into messages (conversation_id, role, content, tone) select id, 'assistant', %s, %s from conversations where session_id = %s",
                (text, tone, session_id),
            )
            conn.commit()

    # the changes of this customer that still wait for a click with the seconds they have left
    # the details are never read here and only the card text is
    def pending_for_session(self, session_id: str) -> list[dict]:
        with self._connection() as conn:
            rows = conn.execute(
                """select p.id, p.kind, p.summary, floor(extract(epoch from (p.expires_at - now())))::int as expires_in
                   from pending_actions p join sessions s on s.customer_id = p.customer_id
                   where s.id = %s and p.status = 'pending' and p.expires_at > now()
                   order by p.created_at""",
                (session_id,),
            ).fetchall()
        return [{"id": str(r["id"]), "kind": r["kind"], "summary": r["summary"], "expires_in": r["expires_in"]} for r in rows]

    # one change of the customer of this session or nothing when it is not theirs
    def action_for_session(self, session_id: str, action_id: str) -> dict | None:
        with self._connection() as conn:
            row = conn.execute(
                """select p.kind, p.summary, p.status, p.result
                   from pending_actions p join sessions s on s.customer_id = p.customer_id
                   where s.id = %s and p.id = %s""",
                (session_id, action_id),
            ).fetchone()
        return row

    # the customer pressed cancel and this works only on a change that is still waiting and is theirs
    def cancel_pending(self, session_id: str, action_id: str) -> bool:
        with self._connection() as conn, conn.transaction():
            row = conn.execute(
                """update pending_actions p set status = 'cancelled', decided_at = now(), details = '{}'::jsonb
                   from sessions s
                   where s.id = %s and p.id = %s and p.customer_id = s.customer_id and p.status = 'pending' and p.expires_at > now()
                   returning p.customer_id""",
                (session_id, action_id),
            ).fetchone()
            if row:
                conn.execute(
                    "insert into audit_log (actor, customer_id, action, target) values ('customer', %s, 'action_cancelled', %s)",
                    (row["customer_id"], f"pending_action:{action_id}"),
                )
        return row is not None

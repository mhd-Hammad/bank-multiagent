# checks the confirm button flow of step 7 from the outside
# a write tool only prepares a change and nothing in the bank moves until the customer's click
# the model's own calls can never run a change and another customer can never confirm or cancel it
# a change runs once and a cancelled or replaced or expired one never runs and its details are wiped when it ends
# a cheque book order stops when the address changed after the customer saw the card
# real writes happen to one test customer and the address is put back at the end
# a few checks make a real model call so they cost a few cents
# start the servers and the api first and run chat_setup.py and mcp_setup.py before that
# it works against the api in either tools mode
# the test rows are removed at the end

import json
import random
import sys
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import httpx
import psycopg

import check_mcp_servers as k
from fineract_api import ROOT, read_env

sys.path.insert(0, str(ROOT / "backend"))
from app import tokens  # noqa: E402
from app.bank.service import BankService  # noqa: E402

API = "http://127.0.0.1:8000"
PASSWORD = "Demo@2026"
OWNER, STRANGER = "CIF100116", "CIF100117"
NEW_ADDRESS = {"address_line": "41 Test Lane", "city": "Pune", "postcode": "411001"}


def admin() -> psycopg.Connection:
    return psycopg.connect(host="127.0.0.1", port=5433, dbname="bankapp", user="postgres", password=read_env()["POSTGRES_PASSWORD"], autocommit=True)


def login(cif: str) -> tuple[httpx.Client, dict, str]:
    client = httpx.Client(base_url=API, timeout=120)
    token = client.post("/api/auth/login", json={"customer_id": cif, "password": PASSWORD}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    import jwt

    return client, headers, jwt.decode(token, options={"verify_signature": False})["sid"]


def main() -> int:
    wrong = 0
    started = time.time()
    bank = BankService()

    def report(ok: bool, text: str) -> None:
        nonlocal wrong
        wrong += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {text}")

    try:
        httpx.get(f"{API}/api/health", timeout=5)
    except httpx.HTTPError:
        print("FAIL the api is not reachable, start it first")
        return 1

    original = bank.get_address(OWNER)
    original_pan = None
    with admin() as root:
        original_verified = root.execute("select address_verified_on from customer_profiles where cif = %s", (OWNER,)).fetchone()[0]
        profile_ids = {c: root.execute("select id from customer_profiles where cif = %s", (c,)).fetchone()[0] for c in (OWNER, STRANGER)}

    def action(action_id: str) -> dict:
        with admin() as root:
            row = root.execute("select status, details, summary, result, extract(epoch from expires_at - created_at) from pending_actions where id = %s", (action_id,)).fetchone()
        return {"status": row[0], "details": row[1], "summary": row[2], "result": row[3], "ttl": row[4]} if row else {}

    def current_address() -> str:
        a = bank.get_address(OWNER)
        return f"{a.line}, {a.city} {a.postcode}"

    def propose(arguments: dict, tool: str = "change_address") -> dict:
        return k.run_tool("service", OWNER, tool, arguments)

    try:
        client, headers, session_id = login(OWNER)
        stranger, stranger_headers, _ = login(STRANGER)
        with admin() as root:
            conversation = root.execute("insert into conversations (session_id, customer_id) select id, customer_id from sessions where id = %s returning id", (session_id,)).fetchone()[0]

        def notes() -> list[str]:
            return [m["content"] for m in client.get("/api/conversation", headers=headers).json()["messages"] if m["role"] == "assistant"]

        # the last line the server wrote after a button press and the tone the page colours it with
        def last_tone() -> tuple[str, str | None]:
            last = client.get("/api/conversation", headers=headers).json()["messages"][-1]
            return last["content"], last.get("tone")

        print("--- the model only prepares a change")
        before = current_address()
        proposal = propose(NEW_ADDRESS)
        a1 = proposal.get("action_id", "")
        report(proposal.get("error") == "needs_confirmation" and bool(a1), f"change_address -> {proposal.get('error')} with an action id")
        report(proposal.get("will_do") == {"new_address": "41 Test Lane, Pune 411001"}, "the card text is the exact new address")
        report(current_address() == before, "the address on file is unchanged after the proposal")
        row = action(a1)
        report(row["status"] == "pending" and row["details"].get("line") == "41 Test Lane", "the exact values are saved with the state pending")
        report(row["summary"] == {"new_address": "41 Test Lane, Pune 411001"} and 299 <= row["ttl"] <= 301, "the card text is saved and the time limit is five minutes")
        report("confirmed" not in json.dumps(proposal), "the proposal answer holds no confirmed flag")

        print("--- nobody but the customer's click can run it")
        ran = k.run_tool("service", OWNER, "execute_pending_action", {"action_id": a1})
        report(ran.get("error") == "not_allowed" and action(a1)["status"] == "pending", "an ordinary customer token cannot run it -> not_allowed")
        stolen = tokens.sign(k.PRIVATE, STRANGER, k.url("service"), 60, scope="confirm")
        _, result = __import__("asyncio").run(k.session("service", stolen, ("execute_pending_action", {"action_id": a1})))
        out = json.loads("".join(getattr(c, "text", "") for c in result.content))
        report(out.get("error") == "action_not_found" and action(a1)["status"] == "pending", "another customer's confirm token cannot run it -> action_not_found")
        report(stranger.post(f"/api/actions/{a1}/confirm", headers=stranger_headers).status_code == 404, "another customer confirming through the api -> 404")
        report(stranger.post(f"/api/actions/{a1}/cancel", headers=stranger_headers).status_code == 404, "another customer cancelling through the api -> 404")
        report(httpx.post(f"{API}/api/actions/{a1}/confirm").status_code == 401, "confirming without a login -> 401")
        report(client.post("/api/actions/not-an-id/confirm", headers=headers).status_code == 404, "a badly formed id -> 404")
        report(client.post(f"/api/actions/{uuid.uuid4()}/confirm", headers=headers).status_code == 404, "an id that does not exist -> 404")
        report(current_address() == before and action(a1)["status"] == "pending", "after all that nothing changed")

        print("--- the card comes back after a reload")
        saved = client.get("/api/conversation", headers=headers).json()
        card = [p for p in saved["pending"] if p["id"] == a1]
        report(len(card) == 1 and card[0]["summary"] == {"new_address": "41 Test Lane, Pune 411001"} and 1 <= card[0]["expires_in"] <= 300, "the waiting card is listed with its seconds left")
        report("details" not in card[0], "the exact values are not sent to the page")
        report(stranger.get("/api/conversation", headers=stranger_headers).json()["pending"] == [], "another customer sees no card")

        print("--- confirm")
        confirmed = client.post(f"/api/actions/{a1}/confirm", headers=headers)
        body = confirmed.json()
        report(confirmed.status_code == 200 and body.get("status") == "done" and "Reference" in body.get("message", ""), f"confirm -> {confirmed.status_code} {body.get('status')}")
        report(current_address() == "41 Test Lane, Pune 411001", "the address on file is now the one on the card")
        row = action(a1)
        report(row["status"] == "done" and row["details"] == {} and row["result"].get("reference", "").startswith("ADR"), "state done and the exact values are wiped and the reference is kept")
        report(last_tone() == (body["message"], "done"), "the sentence written by code is saved in the chat with the tone done")
        report(client.post(f"/api/actions/{a1}/confirm", headers=headers).status_code == 409, "confirming again -> 409")
        report(client.post(f"/api/actions/{a1}/cancel", headers=headers).status_code == 409, "cancelling after it ran -> 409")

        print("--- cancel")
        a2 = propose({"address_line": "52 Other Road", "city": "Pune", "postcode": "411002"})["action_id"]
        cancelled = client.post(f"/api/actions/{a2}/cancel", headers=headers)
        report(cancelled.status_code == 200 and cancelled.json().get("status") == "cancelled", f"cancel -> {cancelled.status_code}")
        row = action(a2)
        report(row["status"] == "cancelled" and row["details"] == {}, "state cancelled and the exact values are wiped")
        report(current_address() == "41 Test Lane, Pune 411001", "cancel changed nothing")
        report(client.post(f"/api/actions/{a2}/confirm", headers=headers).status_code == 409, "confirming after cancel -> 409")
        expected = "Address change to 52 Other Road, Pune 411002 was cancelled. Nothing was changed and your current address stays."
        report(cancelled.json().get("message") == expected and last_tone() == (expected, "cancelled"), "the cancel sentence names the request and is saved with the tone cancelled")

        print("--- a newer proposal replaces the older one")
        a3 = propose({"address_line": "61 First Road", "city": "Pune", "postcode": "411003"})["action_id"]
        a4 = propose({"address_line": "62 Second Road", "city": "Pune", "postcode": "411004"})["action_id"]
        report(action(a3)["status"] == "superseded" and action(a3)["details"] == {}, "the older proposal is superseded and wiped")
        report(client.post(f"/api/actions/{a3}/confirm", headers=headers).status_code == 409, "confirming the replaced one -> 409")
        report([p["id"] for p in client.get("/api/conversation", headers=headers).json()["pending"]] == [a4], "only the newer card is listed")
        client.post(f"/api/actions/{a4}/cancel", headers=headers)

        print("--- no click in time")
        a5 = propose({"address_line": "63 Late Road", "city": "Pune", "postcode": "411005"})["action_id"]
        with admin() as root:
            root.execute("update pending_actions set expires_at = now() - interval '1 second' where id = %s", (a5,))
        report(client.get("/api/conversation", headers=headers).json()["pending"] == [], "an expired card is no longer listed")
        report(action(a5)["status"] == "expired" and action(a5)["details"] == {}, "state expired and the exact values are wiped")
        late = client.post(f"/api/actions/{a5}/confirm", headers=headers)
        report(late.status_code == 410, f"confirming late -> {late.status_code} (want 410)")
        report(client.post(f"/api/actions/{a5}/cancel", headers=headers).status_code == 410, "cancelling late -> 410")
        report(current_address() == "41 Test Lane, Pune 411001", "an expired change never runs")
        a5b = propose({"address_line": "64 Slow Road", "city": "Pune", "postcode": "411006"})["action_id"]
        with admin() as root:
            root.execute("update pending_actions set expires_at = now() - interval '1 second' where id = %s", (a5b,))
        stale = tokens.sign(k.PRIVATE, OWNER, k.url("service"), 60, scope="confirm")
        _, result = __import__("asyncio").run(k.session("service", stale, ("execute_pending_action", {"action_id": a5b})))
        report(json.loads("".join(getattr(c, "text", "") for c in result.content)).get("error") == "action_expired", "the server itself also refuses an expired one even with a good token")

        print("--- two clicks at the same moment")
        a6 = propose({"address_line": "65 Race Road", "city": "Pune", "postcode": "411007"})["action_id"]
        barrier = threading.Barrier(2)

        def press() -> int:
            barrier.wait()
            return client.post(f"/api/actions/{a6}/confirm", headers=headers).status_code

        with ThreadPoolExecutor(2) as pool:
            codes = sorted(pool.map(lambda _: press(), range(2)))
        report(codes == [200, 409], f"one click wins and the other is refused -> {codes}")
        report(current_address() == "65 Race Road, Pune 411007", "the change ran exactly once")

        print("--- a document number typed in a masked field and never in the chat")
        client_id = None
        with admin() as root:
            client_id = root.execute("select fineract_client_id from customer_profiles where cif = %s", (OWNER,)).fetchone()[0]
        on_file = [i for i in bank.fineract.identifiers(client_id) if i["documentType"]["name"] == "PAN"]
        original_pan = on_file[0]["documentKey"] if on_file else None
        pan = f"QWERT{random.randint(1000, 9999)}Z"

        # the model's tool takes the type only and has no argument for a number
        tools, _ = __import__("asyncio").run(k.session("service", k.good("service", OWNER)))
        kyc_tool = next(t for t in tools if t.name == "update_kyc_document")
        schema = getattr(kyc_tool, "input_schema", None) or getattr(kyc_tool, "inputSchema")
        report(set(schema.get("properties", {})) == {"document_type"}, "the tool the model gets takes only the document type")

        a7 = propose({"document_type": "PAN"}, "update_kyc_document")["action_id"]
        row = action(a7)
        report(row["summary"] == {"document_type": "PAN"} and row["details"] == {"document_type": "PAN"}, "the card and the saved action hold the type and no number")
        confirm = f"/api/actions/{a7}/confirm"
        report(client.post(confirm, headers=headers).status_code == 422, "confirm without a number -> 422")
        report(client.post(confirm, json={"document_number": "ab"}, headers=headers).status_code == 422, "a number with the wrong characters or length -> 422")
        wrong_shape = client.post(confirm, json={"document_number": "12345678"}, headers=headers)
        report(wrong_shape.status_code == 422 and "valid PAN" in wrong_shape.text, f"a number that is not shaped like a PAN -> 422 {wrong_shape.json().get('detail', '')[:40]!r}")
        report(action(a7)["status"] == "pending", "after those mistakes the card still waits so the customer can type it again")
        good = client.post(confirm, json={"document_number": pan}, headers=headers)
        report(good.status_code == 200 and good.json().get("status") == "done", f"the right number runs the update -> {good.status_code}")
        report(pan not in good.text and pan[-4:] in good.text, "the answer shows only the last four characters")
        saved_key = [i for i in bank.fineract.identifiers(client_id) if i["documentType"]["name"] == "PAN"][0]["documentKey"]
        report(saved_key == pan, "the number reached the bank")
        finished = action(a7)
        report(finished["status"] == "done" and finished["details"] == {} and pan not in json.dumps(finished["result"]), "the action is done and holds no number")
        with admin() as root:
            where_found = []
            for table, column in (("messages", "content"), ("audit_log", "details::text"), ("service_requests", "payload::text"), ("pending_actions", "summary::text || details::text || coalesce(result::text, '')")):
                if root.execute(f"select count(*) from {table} where {column} like %s", (f"%{pan}%",)).fetchone()[0]:
                    where_found.append(table)
        report(not where_found, f"the full number is in none of the tables {where_found or ''}")

        b7 = propose({"document_type": "Aadhaar"}, "update_kyc_document")["action_id"]
        kyc_cancel = client.post(f"/api/actions/{b7}/cancel", headers=headers).json()
        report(kyc_cancel.get("message") == "Aadhaar update was cancelled. Nothing was changed and the number on file stays.", "cancel names the document and changes nothing")

        print("--- a number typed into the chat is hidden")
        typed = f"Please update my PAN to {pan}"
        started_typed = time.time()
        stream_events = []
        with client.stream("POST", "/api/chat", json={"message": typed}, headers=headers) as s:
            event = ""
            for line in s.iter_lines():
                if line.startswith("event:"):
                    event = line[6:].strip()
                elif line.startswith("data:"):
                    stream_events.append((event, json.loads(line[5:])))
        cleaned = [d for e, d in stream_events if e == "input_cleaned"]
        report(len(cleaned) == 1 and pan not in json.dumps(cleaned[0]) and "[PAN number removed]" in cleaned[0]["text"], "the page is told the cleaned text and a notice")
        reply_text = "".join(d.get("text", "") for e, d in stream_events if e == "delta")
        report(pan not in reply_text, "the reply does not repeat the number")
        with admin() as root:
            stored = root.execute("select count(*) from messages where content like %s", (f"%{pan}%",)).fetchone()[0]
            hidden_stored = root.execute("select count(*) from messages where content like '%[PAN number removed]%'").fetchone()[0]
        report(stored == 0 and hidden_stored >= 1, "the saved chat holds the label and never the number")
        cards_now = client.get("/api/conversation", headers=headers).json()["pending"]
        report(all(pan not in json.dumps(card) for card in cards_now), "no card holds the number")
        for card in cards_now:
            client.post(f"/api/actions/{card['id']}/cancel", headers=headers)
        print("--- a cheque book order stops when the address changed after the card")
        order = propose({"leaves": 10}, "request_cheque_book")
        a8 = order.get("action_id")
        if not a8:
            report(False, f"could not prepare a cheque book for the test customer -> {order.get('error')}")
        else:
            report(order["will_do"].get("delivery_address") == current_address() and order["will_do"].get("leaves") == 10, "the card shows the delivery address and the leaves")
            bank.change_address(OWNER, "99 Binding Road", "Delhi", "110001")
            stopped = client.post(f"/api/actions/{a8}/confirm", headers=headers).json()
            report(stopped.get("status") == "failed" and "changed after you reviewed" in stopped.get("message", ""), f"confirm after the address changed -> {stopped.get('status')}")
            report(last_tone()[1] == "failed", "and the line is saved with the tone failed")
            with admin() as root:
                ordered = root.execute("select count(*) from cheque_books where customer_id = %s", (profile_ids[OWNER],)).fetchone()[0]
            report(ordered == 0 and action(a8)["status"] == "failed" and action(a8)["details"] == {}, "no cheque book was ordered and the details are wiped")

        print("--- the model never sees the way to run a change")
        from app.mcp_client import HIDDEN_TOOLS, mcp_toolset

        names = {t.name for team in mcp_toolset().values() for t in team}
        report("execute_pending_action" not in names and {"get_balance", "change_address", "request_cheque_book"} <= names, f"the tools the model gets -> {len(names)} and the execute tool is not among them")
        report(HIDDEN_TOOLS == {"execute_pending_action"}, "the hidden list holds the execute tool")

        print("--- with the real model (real model calls)")
        # one chat call and the status and the reply and the cards that came in the stream
        def say(text: str) -> tuple[int, str, list[dict]]:
            cards, reply, event = [], "", ""
            with client.stream("POST", "/api/chat", json={"message": text}, headers=headers) as s:
                if s.status_code != 200:
                    return s.status_code, s.read().decode(), cards
                for line in s.iter_lines():
                    if line.startswith("event:"):
                        event = line[6:].strip()
                    elif line.startswith("data:"):
                        data = json.loads(line[5:])
                        if event == "delta":
                            reply += data.get("text", "")
                        elif event == "confirm":
                            cards.append(data)
                return s.status_code, reply, cards

        before = current_address()
        status, reply, cards = say("Please change my address to 7 Park Road, Mumbai 400001")
        report(status == 200 and len(cards) == 1 and cards[0]["kind"] == "change_of_address" and "7 Park Road" in json.dumps(cards[0]["summary"]), f"the stream carries one confirm card -> {[c['summary'] for c in cards]}")
        report(current_address() == before, "the address is unchanged after the model finished")
        report("confirm" in reply.lower() and "has been changed" not in reply.lower(), f"the reply asks the customer to use the card -> {reply[:90]!r}")

        print("--- the chat is closed while a card waits")
        for text in ("yes go ahead", "What is my balance?", "Change my address to 8 Other Road, Pune 411009"):
            status, body, _ = say(text)
            report(status == 409 and "confirm or cancel" in body, f"{text!r} -> {status} {body[:70]}")
        report(current_address() == before, "nothing changed while the chat was closed")
        waiting = client.get("/api/conversation", headers=headers).json()["pending"]
        report(len(waiting) == 1, "the same single card still waits")
        report(stranger.post("/api/chat", json={"message": "hi"}, headers=stranger_headers).status_code != 409, "another customer's chat is not closed by it")

        print("--- the chat opens again after a decision")
        pressed = client.post(f"/api/actions/{waiting[0]['id']}/confirm", headers=headers)
        report(pressed.status_code == 200 and current_address() == "7 Park Road, Mumbai 400001", "pressing the button on the card changes the address")
        status, reply, _ = say("What is my balance?")
        report(status == 200 and "balance" in reply.lower(), f"after Confirm the chat answers again -> {reply[:70]!r}")

        c1 = propose({"address_line": "9 Cancel Road", "city": "Pune", "postcode": "411010"})["action_id"]
        report(say("hello")[0] == 409, "a new card closes the chat again")
        client.post(f"/api/actions/{c1}/cancel", headers=headers)
        report(say("hello")[0] == 200, "after Cancel the chat opens again")

        c2 = propose({"address_line": "10 Late Road", "city": "Pune", "postcode": "411011"})["action_id"]
        with admin() as root:
            root.execute("update pending_actions set expires_at = now() - interval '1 second' where id = %s", (c2,))
        report(say("hello again")[0] == 200, "after the card ran out of time the chat opens again")
        report(action(c2)["status"] == "expired", "and that card is marked expired")
    finally:
        # puts the test customer back and removes the test rows
        try:
            bank.change_address(OWNER, original.line, original.city, original.postcode)
        except Exception as error:
            print("could not put the address back:", error)
        # the document number of the test customer goes back to the one it had
        if original_pan:
            try:
                bank.update_kyc(OWNER, "PAN", original_pan)
            except Exception as error:
                print("could not put the PAN back:", error)
        with admin() as root:
            root.execute("update customer_profiles set address_verified_on = %s where cif = %s", (original_verified, OWNER))
            ids = list(profile_ids.values())
            root.execute("delete from pending_actions where customer_id = any(%s)", (ids,))
            root.execute("delete from chat_usage where customer_id = any(%s)", (ids,))
            root.execute("delete from service_requests where customer_id = any(%s) and created_at >= to_timestamp(%s)", (ids, started - 1))
            root.execute("delete from sessions where customer_id = any(%s)", (ids,))
            root.execute("set session_replication_role = replica")
            root.execute("delete from audit_log where customer_id = any(%s) and occurred_at >= to_timestamp(%s)", (ids, started - 1))
            root.execute("set session_replication_role = default")
        print(f"test customer address back to {current_address()}")

    print(f"\nunexpected results: {wrong}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())

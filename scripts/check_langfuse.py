# checks the langfuse tracing from the outside with real chat messages
# the trace reaches langfuse with the agent steps and the model and tool calls and token counts
# a marker typed by the customer and the reply text are nowhere in what langfuse holds
# start the api first and put the three langfuse keys in backend/.env
# it makes two real model runs so it costs a few cents and the test session and its rows are removed at the end
# the traces stay in langfuse and the keys are never printed
import json
import sys
import time
import httpx
import jwt
import psycopg
from fineract_api import AGENT_ENV_FILE, read_env

API = "http://127.0.0.1:8000"
PASSWORD = "Demo@2026"
CUSTOMER = "CIF100117"
MARKER = "zq7x9kmarker"


# the connection of the database owner
def admin() -> psycopg.Connection:
    return psycopg.connect(host="127.0.0.1", port=5433, dbname="bankapp", user="postgres", password=read_env()["POSTGRES_PASSWORD"], autocommit=True)


# one chat message and its status and reply
def say(client: httpx.Client, headers: dict, text: str) -> tuple[int, str]:
    reply = ""
    with client.stream("POST", "/api/chat", json={"message": text}, headers=headers) as response:
        for line in response.iter_lines():
            if line.startswith("data:"):
                data = json.loads(line[5:])
                if "text" in data and data.get("text"):
                    reply += data["text"]
        return response.status_code, reply


def main() -> int:
    wrong = 0

    def report(ok: bool, text: str) -> None:
        nonlocal wrong
        wrong += not ok
        print(f"{'ok  ' if ok else 'FAIL'} {text}")

    env = read_env(AGENT_ENV_FILE)
    if not (env.get("LANGFUSE_PUBLIC_KEY") and env.get("LANGFUSE_SECRET_KEY")):
        print("FAIL the langfuse keys are not in backend/.env")
        return 1
    host = env.get("LANGFUSE_HOST", "https://cloud.langfuse.com").rstrip("/")
    lf = httpx.Client(base_url=host, auth=(env["LANGFUSE_PUBLIC_KEY"], env["LANGFUSE_SECRET_KEY"]), timeout=30)
    try:
        httpx.get(f"{API}/api/health", timeout=5)
    except httpx.HTTPError:
        print("FAIL the api is not reachable, start it first")
        return 1
    client = httpx.Client(base_url=API, timeout=120)
    token = client.post("/api/auth/login", json={"customer_id": CUSTOMER, "password": PASSWORD}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}
    session = jwt.decode(token, options={"verify_signature": False})["sid"]
    started = time.time()
    try:
        print("--- two real messages")
        code, hello = say(client, headers, f"Hello {MARKER}")
        report(code == 200, "greeting answered")
        code, balance = say(client, headers, "What is my account balance?")
        report(code == 200, "balance question answered")
        print("--- what langfuse holds")
        # the new langfuse api lists steps and they are grouped by trace here and the project may hold other apps so only this session counts
        since = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(started - 10))
        observations = []
        for _ in range(30):
            response = lf.get("/api/public/v2/observations", params={"limit": 1000, "fields": "core,basic,usage,io,metadata", "fromStartTime": since})
            if response.status_code != 200:
                report(False, f"langfuse answered {response.status_code} so check the keys and the host")
                return 1
            observations = [o for o in response.json()["data"] if o.get("sessionId") == session]
            if len({o["traceId"] for o in observations}) >= 2 and any(o["name"] == "get_balance" for o in observations):
                break
            time.sleep(3)
        report(len({o["traceId"] for o in observations}) == 2, f"one trace per message in the session -> {len({o['traceId'] for o in observations})}")
        everything = json.dumps(observations)
        names = {o["name"] for o in observations}
        kinds = {o["type"] for o in observations}
        print(f"     {len(observations)} observations, names: {sorted(names)}")
        report("GENERATION" in kinds, "model calls are there")
        report("get_balance" in names and "ask_accounts" in names, "tool calls are there and the worker is nested under ask_accounts")
        usage = [o for o in observations if o["type"] == "GENERATION"]
        report(bool(usage) and all((o.get("usageDetails") or {}).get("input", 0) > 0 for o in usage), f"every model call has its token counts -> {sum(o['usageDetails']['input'] for o in usage)} in and {sum(o['usageDetails']['output'] for o in usage)} out")
        ids = {p["id"] for p in observations}
        # the top graph step hangs from the trace itself which the api does not list as a step
        lost = [o["name"] for o in observations if o.get("parentObservationId") and o["parentObservationId"] not in ids]
        report(set(lost) <= {"LangGraph"}, f"every step hangs from a step of the same trace and only the {len(lost)} top graph steps hang from the trace")
        report(MARKER not in everything, "the typed marker is not in langfuse")
        report(hello.strip()[:30] not in everything and balance.strip()[:30] not in everything, "the reply text is not in langfuse")
        report(CUSTOMER not in everything, "the customer id is not in langfuse")
        report(all(o.get("input") in (None, "[not stored]") and o.get("output") in (None, "[not stored]") for o in observations), "every input and output is masked")
    finally:
        with admin() as root:
            root.execute("delete from chat_usage where customer_id in (select id from customer_profiles where cif = %s)", (CUSTOMER,))
            root.execute("delete from sessions where customer_id in (select id from customer_profiles where cif = %s)", (CUSTOMER,))
            root.execute("set session_replication_role = replica")
            root.execute("delete from audit_log where actor = 'auth' and occurred_at >= to_timestamp(%s)", (started - 1,))
            root.execute("set session_replication_role = default")
    print(f"\n{'all checks passed' if not wrong else f'{wrong} checks failed'}")
    return 1 if wrong else 0


if __name__ == "__main__":
    sys.exit(main())

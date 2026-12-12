# small client for the fineract rest api
# the setup and seed scripts use it so they share one login and one set of headers
# fineract here is local only with a self signed certificate so we skip cert checks

import secrets
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
ENV_FILE = ROOT / "infra" / ".env"
BASE_URL = "https://localhost:8443/fineract-provider/api/v1"
DEFAULT_USER = "mifos"
DEFAULT_PASSWORD = "password"


# reads key=value lines from the env file
def read_env() -> dict[str, str]:
    values: dict[str, str] = {}
    if ENV_FILE.exists():
        for line in ENV_FILE.read_text().splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                key, value = line.split("=", 1)
                values[key.strip()] = value.strip()
    return values


# sets a key in the env file and replaces the old line if there is one
# it never prints the value
def set_env(key: str, value: str) -> None:
    lines = ENV_FILE.read_text().splitlines() if ENV_FILE.exists() else []
    result, found = [], False
    for line in lines:
        if "=" in line and not line.lstrip().startswith("#") and line.split("=", 1)[0].strip() == key:
            result.append(f"{key}={value}")
            found = True
        else:
            result.append(line)
    if not found:
        result.append(f"{key}={value}")
    ENV_FILE.write_text("\n".join(result) + "\n")


# makes a random password with upper lower digits and a symbol so it passes the policy
def new_password() -> str:
    return secrets.token_urlsafe(24) + "A1!"


# one logged in session to fineract
class Fineract:
    def __init__(self, user: str, password: str) -> None:
        self.http = httpx.Client(
            base_url=BASE_URL,
            auth=(user, password),
            headers={"Fineract-Platform-TenantId": "default"},
            verify=False,
            timeout=60,
        )

    def get(self, path: str, **params):
        r = self.http.get(path, params=params)
        r.raise_for_status()
        return r.json()

    def post(self, path: str, body: dict):
        r = self.http.post(path, json=body)
        self._check(r)
        return r.json()

    def put(self, path: str, body: dict):
        r = self.http.put(path, json=body)
        self._check(r)
        return r.json()

    # shows fineract's own error text, which says what was wrong
    @staticmethod
    def _check(r: httpx.Response) -> None:
        if r.is_error:
            raise RuntimeError(f"{r.request.method} {r.request.url.path} -> {r.status_code}: {r.text[:400]}")


# logs in with the saved password and falls back to the default one
# when the default still works it is replaced with a random password
def connect() -> Fineract:
    env = read_env()
    user = env.get("FINERACT_API_USER", DEFAULT_USER)
    saved = env.get("FINERACT_API_PASSWORD")

    if saved:
        client = Fineract(user, saved)
        if client.http.get("/users").status_code == 200:
            return client

    default = Fineract(DEFAULT_USER, DEFAULT_PASSWORD)
    if default.http.get("/users").status_code != 200:
        raise SystemExit("cannot log in to fineract with the saved or default password")

    users = default.get("/users")
    user_id = next(u["id"] for u in users if u["username"] == DEFAULT_USER)
    password = new_password()
    default.put(f"/users/{user_id}", {"password": password, "repeatPassword": password})
    set_env("FINERACT_API_USER", DEFAULT_USER)
    set_env("FINERACT_API_PASSWORD", password)
    print("default password replaced and the new one saved in infra/.env")
    return Fineract(DEFAULT_USER, password)

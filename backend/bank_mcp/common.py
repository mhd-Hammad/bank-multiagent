# what the three mcp servers share
# each server reads only its own file infra/mcp/NAME.env and never the shared infra/.env and never another server's file
# that file holds the server's own port and token and its own database and fineract addresses and logins
# every call must carry that server's own token as a bearer header and the token must be made for that exact server
# the shared secret check is the step 5 stand in and step 6 swaps it for a signed token of the logged in customer

import hmac
from pathlib import Path

from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app.bank.fineract import FineractApi
from app.bank.service import BankService
from app.bank.store import AppStore

ENV_DIR = Path(__file__).resolve().parents[2] / "infra" / "mcp"
# servers listen on this machine only and this is not read from a file so a typo can never open them to the network
HOST = "127.0.0.1"
# the address of the future login service that will issue the customer tokens in step 6
ISSUER_URL = "http://127.0.0.1:8000"


# everything one server needs and the keys in its file start with MCP_ like MCP_PORT and MCP_DB_PASSWORD
class ServerSettings(BaseSettings):
    port: int
    token: SecretStr
    db_host: str = "127.0.0.1"
    db_port: int = 5433
    db_name: str = "bankapp"
    db_user: str
    db_password: SecretStr
    fineract_url: str = "https://127.0.0.1:8443/fineract-provider/api/v1"
    fineract_user: str
    fineract_password: SecretStr

    model_config = SettingsConfigDict(env_prefix="MCP_", extra="ignore")

    # only the server's own file counts
    # the machine's environment variables are left out on purpose so nothing can override a secret by accident
    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
        return (init_settings, dotenv_settings)


# reads the file of one server and stops with a clear message when it does not exist yet
def load_settings(name: str) -> ServerSettings:
    path = ENV_DIR / f"{name}.env"
    if not path.exists():
        raise SystemExit(f"{path} does not exist. run scripts/mcp_setup.py first")
    return ServerSettings(_env_file=path)


# accepts a call only when its bearer token is this server's own secret
# the token it returns names this server as the resource so a token made for another server is refused
class SharedSecretVerifier:
    def __init__(self, secret: str, resource: str) -> None:
        self._secret = secret.encode()
        self._resource = resource

    async def verify_token(self, token: str) -> AccessToken | None:
        # compare_digest takes the same time whatever the input so the secret cannot be guessed from timing
        if not hmac.compare_digest(token.encode(), self._secret):
            return None
        return AccessToken(token="shared-secret", client_id="bank-agent", scopes=[], expires_at=None, resource=self._resource, subject="bank-agent")


# builds one server and the bank it uses and the bank holds only this server's own addresses and logins
def make_server(name: str) -> tuple[MCPServer, BankService, ServerSettings]:
    cfg = load_settings(name)
    resource = f"http://{HOST}:{cfg.port}/mcp"
    server = MCPServer(
        name=f"bank-{name}",
        token_verifier=SharedSecretVerifier(cfg.token.get_secret_value(), resource),
        auth=AuthSettings(issuer_url=ISSUER_URL, resource_server_url=resource, validate_token_resource=True),
    )
    bank = BankService(
        fineract=FineractApi(cfg.fineract_user, cfg.fineract_password.get_secret_value(), url=cfg.fineract_url),
        store=AppStore(cfg.db_user, cfg.db_password.get_secret_value(), host=cfg.db_host, port=cfg.db_port, dbname=cfg.db_name),
    )
    return server, bank, cfg


# runs the server on localhost only
# stateless means every request stands alone and json means a plain reply and not a stream
def serve(server: MCPServer, cfg: ServerSettings) -> None:
    server.run(transport="streamable-http", host=HOST, port=cfg.port, stateless_http=True, json_response=True)

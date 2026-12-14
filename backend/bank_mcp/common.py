# what the three mcp servers share
# each server reads only its own file infra/mcp/NAME.env and never the shared infra/.env and never another server's file
# that file holds the server's own port and its own database and fineract addresses and logins and where the public key is
# every call must carry a token signed by the api and made for this exact server and the token must not be expired
# the server holds only the public key so it can check a token and can never make one
# the customer id comes from the token and not from anything the model sent

import logging
from pathlib import Path

import jwt
from mcp.server.auth.middleware.auth_context import get_access_token
from mcp.server.auth.provider import AccessToken
from mcp.server.auth.settings import AuthSettings
from mcp.server.mcpserver import MCPServer
from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from app import tokens
from app.bank.fineract import FineractApi
from app.bank.service import CIF_PATTERN, BankService
from app.bank.store import AppStore
from app.safe_logging import install as hide_identifiers_in_logs

log = logging.getLogger("bank_mcp")
# identifiers never reach the log files of a server either
hide_identifiers_in_logs()

ROOT = Path(__file__).resolve().parents[2]
ENV_DIR = ROOT / "infra" / "mcp"
# servers listen on this machine only and this is not read from a file so a typo can never open them to the network
HOST = "127.0.0.1"
# the address of the login service that issues the tokens
ISSUER_URL = "http://127.0.0.1:8000"


# everything one server needs and the keys in its file start with MCP_ like MCP_PORT and MCP_DB_PASSWORD
class ServerSettings(BaseSettings):
    port: int
    # the public key that checks tokens and a path that is not absolute counts from the project folder
    jwt_public_key_file: Path = Path("infra/mcp/jwt_public.pem")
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


# reads the public key and stops with a clear message when it has not been made yet
def load_key(cfg: ServerSettings):
    path = cfg.jwt_public_key_file if cfg.jwt_public_key_file.is_absolute() else ROOT / cfg.jwt_public_key_file
    if not path.exists():
        raise SystemExit(f"{path} does not exist. run scripts/auth_setup.py first")
    return tokens.load_public_key(path)


# accepts a call only when its bearer token is signed by the api and made for this exact server and not expired
# the audience is the url of this server so a token made for another server is refused here
class SignedTokenVerifier:
    def __init__(self, public_key, resource: str) -> None:
        self._key = public_key
        self._resource = resource

    async def verify_token(self, token: str) -> AccessToken | None:
        try:
            claims = tokens.verify(token, self._key, self._resource)
        except jwt.PyJWTError as error:
            # only the kind of failure is logged and never the token
            log.info("token refused: %s", type(error).__name__)
            return None
        # a scope is only there when the api put it in and the model's own calls never carry one
        scopes = str(claims.get("scope", "")).split()
        return AccessToken(token="signed", client_id=claims["iss"], scopes=scopes, expires_at=claims["exp"], resource=self._resource, subject=claims["sub"])


# the signed in customer of the call that is running now
# it is an empty text when the token names no customer like the one that only lists tools and the bank then refuses the call
def customer_id() -> str:
    access = get_access_token()
    subject = access.subject if access else ""
    return subject if subject and CIF_PATTERN.match(subject) else ""


# true when the token of the running call carries this scope
def has_scope(name: str) -> bool:
    access = get_access_token()
    return bool(access and name in access.scopes)


# builds one server and the bank it uses and the bank holds only this server's own addresses and logins
def make_server(name: str) -> tuple[MCPServer, BankService, ServerSettings]:
    cfg = load_settings(name)
    resource = f"http://{HOST}:{cfg.port}/mcp"
    server = MCPServer(
        name=f"bank-{name}",
        token_verifier=SignedTokenVerifier(load_key(cfg), resource),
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

# this file holds every setting in one place
# values come from environment variables or the .env files
# other files import settings from here so nothing is hardcoded elsewhere

from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]


# one object with every setting and its default value
class Settings(BaseSettings):
    # aws keys are not read here and boto3 finds them itself
    aws_region: str = "us-east-1"
    bedrock_model_id: str = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    max_output_tokens: int = 1024

    # coordinated is a coordinator that calls the agents as tools
    # routed is one router plus domain agents and single is the step 2 agent with every tool
    agent_mode: Literal["coordinated", "routed", "single"] = "coordinated"
    # how long one agent may work on a task and how many graph steps it gets
    agent_timeout_seconds: int = 60
    worker_recursion_limit: int = 9
    # a different model for one agent like {"router": "model id"} and the rest use bedrock_model_id
    model_overrides: dict[str, str] = {}
    # how many recent messages the router reads
    router_history_messages: int = 10
    # which web pages may call this api from a browser
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # basic limits until the edge layer exists
    max_message_chars: int = 4000
    # stops a tool loop that never ends
    max_agent_steps: int = 8

    # the chat store and the limits around it
    # the small database login that can reach only the conversation tables and a few session columns
    chat_db_host: str = "127.0.0.1"
    chat_db_port: int = 5433
    chat_db_name: str = "bankapp"
    chat_db_user: str = "chat_api"
    chat_db_password: SecretStr = SecretStr("")
    # how many requests one customer may make in a minute and it counts in this process only
    chat_rate_per_minute: int = 10
    # the history sent to the model is cut to about this many tokens and the count is an estimate
    chat_history_token_budget: int = 6000
    # one chat request must finish within this many seconds
    chat_request_seconds: int = 90
    # how many new conversations one customer may start in a calendar day and how many messages one conversation may hold
    # a conversation starts with the first message after login or after reset and a message here is one the customer sent
    chat_max_conversations_per_day: int = 5
    chat_max_messages: int = 30
    # the day starts and ends at midnight in this time zone
    chat_timezone: str = "Asia/Kolkata"

    # where the tools come from
    # local runs the bank code inside this process and needs the bank logins
    # mcp calls three separate servers and this process then holds only one token per server and no bank login
    tools_mode: Literal["local", "mcp"] = "local"
    mcp_accounts_url: str = "http://127.0.0.1:8101/mcp"
    mcp_transactions_url: str = "http://127.0.0.1:8102/mcp"
    mcp_service_url: str = "http://127.0.0.1:8103/mcp"
    # how long one tool call to a server may take
    mcp_call_timeout_seconds: int = 30
    # how long the signed token for one server lives
    server_token_seconds: int = 60

    # login and sessions
    # the private key signs every token and only this process reads it
    auth_private_key_file: Path = ROOT / "backend" / "keys" / "jwt_private.pem"
    # the small database login that can reach only the login tables and never the bank data
    auth_db_host: str = "127.0.0.1"
    auth_db_port: int = 5433
    auth_db_name: str = "bankapp"
    auth_db_user: str = "auth_api"
    auth_db_password: SecretStr = SecretStr("")

    # checks on what the customer types before the model sees it
    # the rules run here and lakera is a hosted service that gets the text after identifiers were hidden
    guardrail_rules_enabled: bool = True
    lakera_enabled: bool = True
    lakera_api_key: SecretStr = SecretStr("")
    lakera_project_id: str = ""
    lakera_timeout_seconds: float = 3.0

    # tracing in langfuse and it sends names and times and token counts and never the words that were said
    # it stays off when a key is missing
    langfuse_enabled: bool = True
    langfuse_public_key: str = ""
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_host: str = "https://cloud.langfuse.com"
    # the login token is short and a silent refresh makes a new one
    access_token_minutes: int = 15
    # a session ends after this long without a request
    session_idle_minutes: int = 10
    # and it ends this long after login whatever the activity
    session_max_hours: int = 8
    # after this many wrong passwords in a row the id is locked for a while
    login_max_failures: int = 5
    login_lock_minutes: int = 5
    # the refresh cookie must be secure on https and it is off here because local development is plain http
    refresh_cookie_secure: bool = False
    # the off switch of the assistant is a file and the assistant is off while the file exists
    # a file is used so it takes effect at once without a restart and anyone with access to the folder can create or delete it
    chat_off_flag_file: Path = ROOT / "backend" / "chat_switched_off.flag"
    # the agent reads only backend/.env and never infra/.env where the bank passwords are
    model_config = SettingsConfigDict(env_file=ROOT / "backend" / ".env", extra="ignore")

    # true while the off switch file exists
    def chat_is_off(self) -> bool:
        return self.chat_off_flag_file.exists()


# created once here and imported everywhere else
settings = Settings()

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
    max_messages: int = 40
    max_message_chars: int = 4000
    # stops a tool loop that never ends
    max_agent_steps: int = 8

    # where the tools come from
    # local runs the bank code inside this process and needs the bank logins
    # mcp calls three separate servers and this process then holds only one token per server and no bank login
    tools_mode: Literal["local", "mcp"] = "local"
    mcp_accounts_url: str = "http://127.0.0.1:8101/mcp"
    mcp_transactions_url: str = "http://127.0.0.1:8102/mcp"
    mcp_service_url: str = "http://127.0.0.1:8103/mcp"
    mcp_accounts_token: SecretStr = SecretStr("")
    mcp_transactions_token: SecretStr = SecretStr("")
    mcp_service_token: SecretStr = SecretStr("")
    # how long one tool call to a server may take
    mcp_call_timeout_seconds: int = 30
    # the agent reads only backend/.env which holds its three tokens and never infra/.env where the bank passwords are
    model_config = SettingsConfigDict(env_file=ROOT / "backend" / ".env", extra="ignore")


# created once here and imported everywhere else
settings = Settings()

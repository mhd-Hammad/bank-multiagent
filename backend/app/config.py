# this file holds every setting in one place
# values come from environment variables or the .env files
# other files import settings from here so nothing is hardcoded elsewhere

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]

# what the model is told before every chat in step 2
# it can look things up with tools but only for the customer id the user gives
STEP2_SYSTEM_PROMPT = (
    "You are the customer support assistant for Fictional Bank. "
    "Answer politely and briefly. "
    "You can look up balances and transactions and you can raise service requests "
    "for statements, a change of address, a cheque book or a KYC document update using your tools. "
    "Every tool needs the customer id which is the letters CIF followed by six digits. "
    "If you do not have it yet ask the customer for it before using a tool and never suggest or guess an id. "
    "Before you submit a cheque book request always confirm the delivery address with the customer "
    "because the address on file may be outdated. "
    "When the customer asks about a flagged or suspicious transaction look it up with the transactions tool using flagged_only true instead of asking them. "
    "Only state facts that come from a tool result and never guess an amount or a date. "
    "If a tool returns an error explain it simply and say what the customer can do. "
    "Never ask for passwords, PINs, OTPs or full card numbers."
)


# one object with every setting and its default value
class Settings(BaseSettings):
    # aws keys are not read here and boto3 finds them itself
    aws_region: str = "us-east-1"
    bedrock_model_id: str = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    max_output_tokens: int = 1024
    system_prompt: str = STEP2_SYSTEM_PROMPT
    # which web pages may call this api from a browser
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # basic limits until the edge layer exists
    max_messages: int = 40
    max_message_chars: int = 4000
    # stops a tool loop that never ends
    max_agent_steps: int = 8

    # fineract core banking api, passwords come from infra/.env
    fineract_url: str = "https://localhost:8443/fineract-provider/api/v1"
    fineract_api_user: str = "mifos"
    fineract_api_password: SecretStr = SecretStr("")
    # local fineract uses a self signed certificate
    fineract_verify_tls: bool = False

    # our own database for what fineract has no place for
    bankapp_db_host: str = "localhost"
    bankapp_db_port: int = 5433
    bankapp_db_name: str = "bankapp"
    bankapp_db_user: str = "bankapp"
    bankapp_db_password: SecretStr = SecretStr("")

    # infra/.env first then backend/.env which wins when both set a value
    model_config = SettingsConfigDict(
        env_file=(ROOT / "infra" / ".env", ROOT / "backend" / ".env"),
        extra="ignore",
    )


# created once here and imported everywhere else
settings = Settings()

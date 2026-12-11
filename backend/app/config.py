# this file holds every setting in one place
# values come from environment variables or the .env file
# other files import settings from here so nothing is hardcoded elsewhere

from pydantic_settings import BaseSettings, SettingsConfigDict

# what the model is told before every chat in step 1
# it has no bank data yet so it must say it cannot see accounts
STEP1_SYSTEM_PROMPT = (
    "You are the customer support assistant for Fictional Bank. "
    "Answer general banking questions politely and briefly. "
    "In this version you cannot see any customer's accounts, balances or "
    "transactions. If asked for them, say you cannot see them yet. "
    "Never ask for passwords, PINs, OTPs or full card numbers."
)


# one object with every setting and its default value
class Settings(BaseSettings):
    # aws keys are not read here and boto3 finds them itself
    aws_region: str = "us-east-1"
    bedrock_model_id: str = "us.anthropic.claude-haiku-4-5-20251001-v1:0"
    max_output_tokens: int = 1024
    system_prompt: str = STEP1_SYSTEM_PROMPT
    # which web pages may call this api from a browser
    cors_origins: list[str] = ["http://localhost:5173", "http://127.0.0.1:5173"]

    # basic limits until the edge layer exists
    max_messages: int = 40
    max_message_chars: int = 4000

    # read the .env file and ignore keys we do not use
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


# created once here and imported everywhere else
settings = Settings()

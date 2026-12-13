# the settings the bank layer needs
# the addresses are plain and every process may load them
# the logins are secrets and only local mode loads them
# so an agent that uses the mcp servers never reads a bank password into its settings

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[3]
ENV_FILES = (ROOT / "infra" / ".env", ROOT / "backend" / ".env")


# where the bank systems are and there is no secret in here
# the address is 127.0.0.1 and not localhost because localhost tries ipv6 first and waits about 2 seconds
class BankEndpoints(BaseSettings):
    fineract_url: str = "https://127.0.0.1:8443/fineract-provider/api/v1"
    # local fineract uses a self signed certificate
    fineract_verify_tls: bool = False
    bankapp_db_host: str = "127.0.0.1"
    bankapp_db_port: int = 5433
    bankapp_db_name: str = "bankapp"

    # no env file here on purpose so a server that only needs addresses never opens a file that holds passwords
    model_config = SettingsConfigDict(extra="ignore")


# the all powerful logins used by local mode
# each mcp server gets its own smaller login instead and never loads this class
class BankLogins(BaseSettings):
    fineract_api_user: str = "mifos"
    fineract_api_password: SecretStr = SecretStr("")
    bankapp_db_user: str = "bankapp"
    bankapp_db_password: SecretStr = SecretStr("")

    model_config = SettingsConfigDict(env_file=ENV_FILES, extra="ignore")


endpoints = BankEndpoints()

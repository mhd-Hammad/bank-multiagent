# the private key that signs every token
# the api uses it for the login token and the agent uses it for the short token it sends to each mcp server
# it is loaded once and only the api process reads the file

from functools import lru_cache

from . import tokens
from .config import settings


# stops with a clear message when the key has not been made yet
@lru_cache
def signing_key():
    if not settings.auth_private_key_file.exists():
        raise RuntimeError("the signing key is missing. run scripts/auth_setup.py first")
    return tokens.load_private_key(settings.auth_private_key_file)

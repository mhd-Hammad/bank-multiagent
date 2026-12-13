# the signed tokens
# a token is a jwt signed with es256 which is ecdsa on the p-256 curve with sha-256
# only the api holds the private key and signs and every mcp server holds only the public key and can only check
# it imports no settings so a server can use it without ever reading the agent's files
# two kinds of token exist and the audience says which
# the login token has the audience bank-api and the browser sends it to the api
# the server token has the url of one mcp server as its audience and it lives for about a minute

import time
import uuid
from pathlib import Path

import jwt
from cryptography.hazmat.primitives import serialization

ISSUER = "bank-api"
API_AUDIENCE = "bank-api"
# the only algorithm accepted so a token cannot pick a weaker one or none at all
ALGORITHM = "ES256"
# a few seconds of clock difference between processes on one machine is not an error
LEEWAY_SECONDS = 5


# the private key that signs and only the api process reads it
def load_private_key(path: Path):
    return serialization.load_pem_private_key(Path(path).read_bytes(), password=None)


# the public key that checks and it cannot sign
def load_public_key(path: Path):
    return serialization.load_pem_public_key(Path(path).read_bytes())


# makes one signed token
# sub is who it is about and aud is who may accept it and extra claims like sid ride along
def sign(private_key, sub: str, audience: str, ttl_seconds: int, **extra) -> str:
    now = int(time.time())
    claims = {"iss": ISSUER, "sub": sub, "aud": audience, "iat": now, "exp": now + ttl_seconds, "jti": uuid.uuid4().hex, **extra}
    return jwt.encode(claims, private_key, algorithm=ALGORITHM)


# checks signature expiry issuer and audience and returns the claims
# any failure raises a jwt error and the caller treats every one of them as not signed in
def verify(token: str, public_key, audience: str) -> dict:
    return jwt.decode(
        token,
        public_key,
        algorithms=[ALGORITHM],
        audience=audience,
        issuer=ISSUER,
        leeway=LEEWAY_SECONDS,
        options={"require": ["exp", "iat", "iss", "aud", "sub"]},
    )

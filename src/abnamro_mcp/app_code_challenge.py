"""Encode a response to the bank's documented app-code challenge."""

from cryptography.hazmat.primitives.asymmetric import padding, rsa
from pydantic import BaseModel, Field

from .models.soft_token import SoftTokenCredentials
from .statements import StatementError


class LoginChallenge(BaseModel):
    challenge: str = Field(max_length=8192, repr=False)
    user_id: str = Field(alias="userId", max_length=128, repr=False)
    handle: str = Field(alias="challengeHandle", max_length=128, repr=False)
    details: str = Field(alias="challengeDeviceDetails", max_length=128)


class ChallengeResponse(BaseModel):
    login: LoginChallenge = Field(alias="loginChallenge", repr=False)


def _read_fields(data: bytes) -> dict[int, bytes]:
    fields = {}
    offset = 0
    while offset < len(data):
        if len(data) - offset < 3:
            raise ValueError("Invalid field header")
        tag = data[offset]
        size = int.from_bytes(data[offset + 1 : offset + 3], "big")
        start = offset + 3
        offset = start + size
        if offset > len(data) or tag in fields:
            raise ValueError("Invalid field")
        if tag == 0:
            if size or offset != len(data):
                raise ValueError("Invalid end marker")
            break
        fields[tag] = data[start:offset]
    return fields


def make_response(challenge: LoginChallenge, credentials: SoftTokenCredentials) -> str:
    try:
        received = _read_fields(bytes.fromhex(challenge.challenge))
        modulus = int.from_bytes(received[4], "big")
        exponent = int.from_bytes(received[5], "big")
        if not (2048 <= modulus.bit_length() <= 4096 and exponent == 65537):
            raise ValueError("Unsupported bank key")
        key = rsa.RSAPublicNumbers(exponent, modulus).public_key()
        fields = (
            (1, b"1"),
            (2, received[2]),
            (3, received[3]),
            (8, challenge.user_id.encode("ascii")),
            (9, credentials.pin.get_secret_value().encode("ascii")),
        )
        encoded = b"".join(
            bytes([tag]) + len(value).to_bytes(2, "big") + value for tag, value in fields
        )
        return key.encrypt(encoded + b"\x00\x00\x00", padding.PKCS1v15()).hex()
    except (ValueError, KeyError):
        raise StatementError("ABN AMRO returned an unsupported app-code challenge.") from None

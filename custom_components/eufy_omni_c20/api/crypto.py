"""Eufy mega (Anker AIoT) algo_ecdh cryptography helpers."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import time
from dataclasses import dataclass

from cryptography.hazmat.primitives import padding, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

EUFY_MEGA_LOCAL_KEY_HEX = "2500a7d5617812f9d52515b2c8f20a3d"
SERVER_STATIC_PUBLIC_KEY_HEX = (
    "04c5c00c4f8d1197cc7c3167c52bf7acb054d722f0ef08dcd7e0883236e0d72a"
    "3868d9750cb47fa4619248f3d83f0f662671dadc6e2d31c2f41db0161651c7c076"
)


def gen_id() -> str:
    """Return a 32-char lowercase hex nonce/identifier."""
    return secrets.token_hex(16)


def now_sec() -> str:
    """Return current Unix timestamp in seconds as a string."""
    return str(int(time.time()))


def md5_hex(value: str) -> str:
    """Return lowercase hex MD5 digest of a UTF-8 string."""
    return hashlib.md5(value.encode("utf-8"), usedforsecurity=False).hexdigest()


def gtoken(user_id: str) -> str:
    """Return the gateway gtoken header value: md5(user_id)."""
    return md5_hex(user_id)


def _aes_cbc_encrypt(key: bytes, iv: bytes, plaintext: bytes) -> bytes:
    padder = padding.PKCS7(128).padder()
    padded = padder.update(plaintext) + padder.finalize()
    encryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).encryptor()
    return encryptor.update(padded) + encryptor.finalize()


def _aes_cbc_decrypt(key: bytes, iv: bytes, ciphertext: bytes) -> bytes:
    decryptor = Cipher(algorithms.AES(key), modes.CBC(iv)).decryptor()
    padded = decryptor.update(ciphertext) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    return unpadder.update(padded) + unpadder.finalize()


def aes_key(share_key_hex: str) -> bytes:
    """Return the 16-byte AES key from the first half of share_key_hex."""
    return bytes.fromhex(share_key_hex)[:16]


def sign_key(share_key_hex: str) -> bytes:
    """Return the HMAC signing key (first 32 hex chars as UTF-8 bytes)."""
    return share_key_hex[:32].encode("utf-8")


def encrypt_body(plaintext: str | bytes, share_key_hex: str) -> str:
    """Encrypt a request body as base64(IV || AES-128-CBC-PKCS7(plaintext))."""
    raw = plaintext.encode("utf-8") if isinstance(plaintext, str) else plaintext
    iv = secrets.token_bytes(16)
    ct = _aes_cbc_encrypt(aes_key(share_key_hex), iv, raw)
    return base64.b64encode(iv + ct).decode("ascii")


def decrypt_body(b64_payload: str, share_key_hex: str) -> bytes:
    """Decrypt a base64(IV || AES-128-CBC-PKCS7) response body."""
    raw = base64.b64decode(b64_payload)
    if len(raw) < 32:
        raise ValueError("Encrypted payload is too short")
    return _aes_cbc_decrypt(aes_key(share_key_hex), raw[:16], raw[16:])


def sign_request(
    share_key_hex: str,
    ts: str,
    once: str,
    enc_body_b64: str | None = None,
) -> str:
    """Compute x-signature = HMAC-SHA256(sign_key, ts+once[+encBody])."""
    parts = [ts, once]
    if enc_body_b64:
        parts.append(enc_body_b64)
    return hmac.new(
        sign_key(share_key_hex),
        "+".join(parts).encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


@dataclass
class SessionKey:
    """Negotiated ECDH session key bound to an X-Key-Ident."""

    key_ident: str
    share_key: str
    created_at: float


@dataclass
class KeyExchangePrep:
    """In-flight ephemeral ECDH key exchange state."""

    private_key: ec.EllipticCurvePrivateKey
    local_key: bytes
    key_ident: str
    encrypted_client_public_key: str
    headers: dict[str, str]


def prepare_key_exchange(
    local_key_hex: str = EUFY_MEGA_LOCAL_KEY_HEX,
) -> KeyExchangePrep:
    """Build an ephemeral P-256 key-exchange request and signed headers."""
    local_key = bytes.fromhex(local_key_hex)
    private_key = ec.generate_private_key(ec.SECP256R1())
    client_pub_hex = (
        private_key.public_key()
        .public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        .hex()
    )

    iv = secrets.token_bytes(16)
    ct = _aes_cbc_encrypt(local_key, iv, client_pub_hex.encode("utf-8"))
    enc_pub = base64.b64encode(iv + ct).decode("ascii")

    ts = now_sec()
    once = gen_id()
    key_ident = gen_id()
    sig = hmac.new(
        local_key_hex.encode("utf-8"),
        f"{ts}+{once}+{enc_pub}".encode(),
        hashlib.sha256,
    ).hexdigest()

    return KeyExchangePrep(
        private_key=private_key,
        local_key=local_key,
        key_ident=key_ident,
        encrypted_client_public_key=enc_pub,
        headers={
            "x-encryption-info": "algo_ecdh",
            "x-replay-info": "replay",
            "x-key-ident": key_ident,
            "x-request-ts": ts,
            "x-request-once": once,
            "x-signature": sig,
        },
    )


def finish_key_exchange(
    prep: KeyExchangePrep, server_public_key_b64: str
) -> SessionKey:
    """Decrypt the server's public key and derive the 32-hex-char shareKey."""
    blob = base64.b64decode(server_public_key_b64)
    server_pub_hex = _aes_cbc_decrypt(prep.local_key, blob[:16], blob[16:]).decode(
        "utf-8"
    )
    server_pub = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), bytes.fromhex(server_pub_hex)
    )
    shared = prep.private_key.exchange(ec.ECDH(), server_pub)
    share_key = shared.hex().rjust(64, "0")[:32]
    return SessionKey(
        key_ident=prep.key_ident,
        share_key=share_key,
        created_at=time.time(),
    )


def encrypt_login_password(password: str) -> tuple[str, str]:
    """Encrypt login password via one-shot P-256 ECDH against server static key.

    Returns (client_public_key_hex, base64_ciphertext).
    """
    private_key = ec.generate_private_key(ec.SECP256R1())
    client_pub_hex = (
        private_key.public_key()
        .public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        .hex()
    )
    server_pub = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), bytes.fromhex(SERVER_STATIC_PUBLIC_KEY_HEX)
    )
    shared = private_key.exchange(ec.ECDH(), server_pub)
    ct = _aes_cbc_encrypt(shared, shared[:16], password.encode("utf-8"))
    return client_pub_hex, base64.b64encode(ct).decode("ascii")

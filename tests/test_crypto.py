"""Tests for Eufy algo_ecdh crypto helpers."""

from __future__ import annotations

import base64
import secrets

from cryptography.hazmat.primitives import padding, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes

from custom_components.eufy_omni_c20.api.crypto import (
    EUFY_MEGA_LOCAL_KEY_HEX,
    decrypt_body,
    encrypt_body,
    encrypt_login_password,
    finish_key_exchange,
    gtoken,
    prepare_key_exchange,
    sign_request,
)


def test_body_encrypt_decrypt_roundtrip() -> None:
    share_key = "0123456789abcdef0123456789abcdef"
    plaintext = '{"device_sn":"fixture-device-serial"}'
    enc = encrypt_body(plaintext, share_key)
    assert enc != plaintext
    assert decrypt_body(enc, share_key).decode("utf-8") == plaintext


def test_sign_request_deterministic() -> None:
    share_key = "0123456789abcdef0123456789abcdef"
    sig1 = sign_request(share_key, "1700000000", "nonce123", "YWJj")
    sig2 = sign_request(share_key, "1700000000", "nonce123", "YWJj")
    assert sig1 == sig2
    assert len(sig1) == 64


def test_gtoken_md5() -> None:
    assert gtoken("user-123") == "bc17c97c3d897d43b7e07ca0266eafa8"


def test_ecdh_key_exchange_roundtrip() -> None:
    prep = prepare_key_exchange(EUFY_MEGA_LOCAL_KEY_HEX)
    assert prep.headers["x-encryption-info"] == "algo_ecdh"
    assert prep.headers["x-key-ident"] == prep.key_ident

    # Simulate server side with its own ephemeral P-256 keypair
    server_priv = ec.generate_private_key(ec.SECP256R1())
    server_pub_hex = (
        server_priv.public_key()
        .public_bytes(
            serialization.Encoding.X962,
            serialization.PublicFormat.UncompressedPoint,
        )
        .hex()
    )
    local_key = bytes.fromhex(EUFY_MEGA_LOCAL_KEY_HEX)
    iv = secrets.token_bytes(16)
    padder = padding.PKCS7(128).padder()
    padded = padder.update(server_pub_hex.encode("utf-8")) + padder.finalize()
    ct = Cipher(algorithms.AES(local_key), modes.CBC(iv)).encryptor()
    wrapped = base64.b64encode(iv + ct.update(padded) + ct.finalize()).decode("ascii")

    session_key = finish_key_exchange(prep, wrapped)
    assert session_key.key_ident == prep.key_ident
    assert len(session_key.share_key) == 32

    # Verify client and server derive the same shared secret prefix
    client_blob = base64.b64decode(prep.encrypted_client_public_key)
    dec = Cipher(algorithms.AES(local_key), modes.CBC(client_blob[:16])).decryptor()
    unpadder = padding.PKCS7(128).unpadder()
    client_pub_hex = (
        unpadder.update(dec.update(client_blob[16:]) + dec.finalize())
        + unpadder.finalize()
    ).decode("utf-8")
    client_pub = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), bytes.fromhex(client_pub_hex)
    )
    expected = server_priv.exchange(ec.ECDH(), client_pub).hex().rjust(64, "0")[:32]
    assert session_key.share_key == expected


def test_encrypt_login_password_shape() -> None:
    pub_hex, enc_pw = encrypt_login_password("super-secret")
    assert pub_hex.startswith("04")
    assert len(pub_hex) == 130
    assert len(base64.b64decode(enc_pw)) >= 16

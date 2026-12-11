"""Tests for Eufy algo_ecdh crypto helpers."""

from __future__ import annotations

import base64
import importlib
import secrets

import pytest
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


def test_sign_request_matches_reference_vectors() -> None:
    share_key = "0123456789abcdef0123456789abcdef"
    # OpenSSL HMAC-SHA256 over the canonical fields, with and without a body.
    assert (
        sign_request(share_key, "1700000000", "fixture-nonce", "YWJj")
        == "0a3d8ccfd1bbb73688da9ef9db396f5cac450a00ea8040390264e8cf3975866a"
    )
    assert (
        sign_request(share_key, "1700000000", "fixture-nonce")
        == "40bbdcb47d503ae5db071baefd5c3fcc82f7abb3605c63dac83e223b30fe66d1"
    )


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


def test_encrypt_login_password_can_be_decrypted_by_synthetic_server(monkeypatch: pytest.MonkeyPatch) -> None:
    server_key = ec.derive_private_key(42, ec.SECP256R1())
    server_public_hex = server_key.public_key().public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    ).hex()
    crypto = importlib.import_module("custom_components.eufy_omni_c20.api.crypto")
    monkeypatch.setattr(crypto, "SERVER_STATIC_PUBLIC_KEY_HEX", server_public_hex)
    client_public_hex, ciphertext = encrypt_login_password("fixture-login-password")

    client_public = ec.EllipticCurvePublicKey.from_encoded_point(
        ec.SECP256R1(), bytes.fromhex(client_public_hex)
    )
    shared = server_key.exchange(ec.ECDH(), client_public)
    decryptor = Cipher(algorithms.AES(shared), modes.CBC(shared[:16])).decryptor()
    padded = decryptor.update(base64.b64decode(ciphertext, validate=True)) + decryptor.finalize()
    unpadder = padding.PKCS7(128).unpadder()
    assert unpadder.update(padded) + unpadder.finalize() == b"fixture-login-password"

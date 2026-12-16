"""Lightweight, zero-dependency password hashing and session token helpers for personal accounts."""

from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from typing import Literal, Optional


PBKDF2_ITERATIONS = 260_000
LOGIN_PATTERN = re.compile(r"^[a-z0-9._@+-]{3,64}$")

AccountGenderProfile = Literal["male", "female", "individual"]

GENDER_PROFILE_LABELS_RU: dict[str, str] = {
    "male": "Мужской",
    "female": "Женский",
    "individual": "Индивидуальный",
}

GENDER_PROFILE_TO_USER_GENDER: dict[str, str] = {
    "male": "male",
    "female": "female",
    "individual": "unspecified",
}

GENDER_PROFILE_STARTER_DOMAINS: dict[str, list[str]] = {
    "male": ["skincare", "haircare", "bodycare", "hands_lips", "grooming"],
    "female": ["skincare", "haircare", "bodycare", "hands_lips"],
    "individual": ["skincare", "haircare", "bodycare", "hands_lips"],
}


def normalize_login(raw: str) -> str:
    return (raw or "").strip().lower()


def validate_login(raw: str) -> str:
    login = normalize_login(raw)
    if not LOGIN_PATTERN.match(login):
        raise ValueError(
            "Логин или email должен содержать от 3 до 64 символов (латиница, цифры, ., _, -, +, @)."
        )
    return login


def validate_password(password: str) -> str:
    if not password or len(password) < 6:
        raise ValueError("Пароль должен содержать минимум 6 символов.")
    if len(password) > 128:
        raise ValueError("Пароль слишком длинный (максимум 128 символов).")
    return password


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac(
        "sha256",
        password.encode("utf-8"),
        bytes.fromhex(salt),
        PBKDF2_ITERATIONS,
    )
    return f"pbkdf2_sha256${PBKDF2_ITERATIONS}${salt}${dk.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    try:
        scheme, iter_str, salt_hex, expected_hex = stored_hash.split("$", 3)
        if scheme != "pbkdf2_sha256":
            return False
        iterations = int(iter_str)
        dk = hashlib.pbkdf2_hmac(
            "sha256",
            password.encode("utf-8"),
            bytes.fromhex(salt_hex),
            iterations,
        )
        return hmac.compare_digest(dk.hex(), expected_hex)
    except Exception:
        return False


def generate_session_token() -> tuple[str, str]:
    """Return (raw_token_for_client, sha256_hash_for_db)."""
    raw = f"rm_{secrets.token_urlsafe(32)}"
    return raw, hash_session_token(raw)


def hash_session_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def extract_bearer_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer" and parts[1].strip():
        return parts[1].strip()
    return None

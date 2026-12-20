"""Read a product photo: first its barcode, then the package with a vision model if one is installed.

Nothing is saved here. The result is only a name that the user checks before adding the product.
"""

from __future__ import annotations

import base64
import binascii
import io
import json
import re
from typing import Any, Optional

import httpx

from app.config import settings

OBF_URL = "https://world.openbeautyfacts.org/api/v2/product/{code}.json"
USER_AGENT = "MySelfCare/1.0 (https://github.com/Bekw69/routinematch-ai)"
MAX_PIXELS = 40_000_000  # a small file can unpack into gigabytes; phone photos shrunk by the page are far below
VISION_HINT = "ollama pull qwen2.5vl:3b"
PROMPT = (
    "This is a photo of one cosmetic or hygiene product. Read the text on the package. "
    'Reply with JSON only: {"brand": "...", "name": "..."}. '
    "Copy the words as printed. Use empty strings when the text cannot be read. Do not guess."
)


class ScanError(ValueError):
    """A photo that cannot be used; the message is shown to the user."""


def decode_image(data_url: str) -> bytes:
    match = re.fullmatch(r"data:image/(?:jpeg|png|webp);base64,([A-Za-z0-9+/=]+)", data_url)
    if not match:
        raise ScanError("Нужна фотография в формате JPEG, PNG или WebP.")
    try:
        return base64.b64decode(match[1], validate=True)
    except binascii.Error as exc:
        raise ScanError("Не удалось прочитать фото.") from exc


def valid_barcode(code: str) -> bool:
    """EAN-8, UPC-A and EAN-13 end with a check digit, so most typing mistakes are caught."""
    if not re.fullmatch(r"\d{8}|\d{12,13}", code):
        return False
    digits = [int(c) for c in reversed(code)]
    return (sum(digits[0::2]) + 3 * sum(digits[1::2])) % 10 == 0


def read_barcode(image: bytes) -> Optional[str]:
    try:
        import zxingcpp
        from PIL import Image
    except ImportError:  # optional packages, see requirements.txt
        return None
    try:
        picture = Image.open(io.BytesIO(image))
        if picture.width * picture.height > MAX_PIXELS:
            raise ScanError("Фото слишком большое. Уменьшите его и попробуйте снова.")
        picture.draft("RGB", (2000, 2000))
        picture = picture.convert("L")
    except ScanError:
        raise
    except (OSError, ValueError, Image.DecompressionBombError):
        raise ScanError("Не удалось прочитать фото.") from None
    for found in zxingcpp.read_barcodes(picture):
        if valid_barcode(found.text):
            return found.text
    return None


def lookup_barcode(code: str) -> Optional[dict[str, str]]:
    """Open Beauty Facts is filled in by volunteers, so many local products are missing there."""
    try:
        with httpx.Client(timeout=6.0, headers={"User-Agent": USER_AGENT}) as client:
            response = client.get(OBF_URL.format(code=code), params={"fields": "product_name,brands,ingredients_text"})
        product = response.json().get("product") or {}
    except (httpx.HTTPError, ValueError, AttributeError):
        return None
    name, brand = (product.get("product_name") or "").strip(), (product.get("brands") or "").split(",")[0].strip()
    if not name:
        return None
    if brand and brand.lower() not in name.lower():
        name = f"{brand} {name}"
    return {"name": name[:120], "ingredients": (product.get("ingredients_text") or "").strip()[:4000]}


def read_package(image: bytes, model: str) -> Optional[str]:
    body = {
        "model": model, "stream": False, "format": "json", "options": {"temperature": 0, "num_predict": 120},
        "messages": [{"role": "user", "content": PROMPT, "images": [base64.b64encode(image).decode()]}],
    }
    with httpx.Client(timeout=settings.ollama_vision_timeout_seconds) as client:
        response = client.post(settings.ollama_base_url.rstrip("/") + "/api/chat", json=body)
        response.raise_for_status()
    try:
        answer = json.loads(response.json()["message"]["content"])
        parts = [str(answer.get(key) or "").strip() for key in ("brand", "name")]
    except (ValueError, KeyError, TypeError, AttributeError):
        return None
    brand, name = parts
    text = name if brand.lower() in name.lower() else f"{brand} {name}"
    text = " ".join(re.sub(r"[^\w\s%+&'.-]", " ", text).split())[:120]
    return text if len(text) > 2 else None


def scan(data_url: Optional[str], code: Optional[str]) -> dict[str, Any]:
    image = decode_image(data_url) if data_url else None
    code = re.sub(r"\D", "", code or "") or (read_barcode(image) if image else None)
    if code and not valid_barcode(code):
        raise ScanError("В штрихкоде ошибка. Проверьте цифры под полосками.")
    if code:
        product = lookup_barcode(code)
        if product:
            return {"found": True, "source": "barcode", "code": code, **product}
    model = settings.detect_vision_model() if image else None
    if model:
        try:
            name = read_package(image, model)
        except httpx.HTTPError:
            name = None
        if name:
            return {"found": True, "source": "vision", "code": code, "name": name, "ingredients": ""}
    message = (
        f"Штрихкод {code} прочитан, но такого средства нет в открытой базе." if code
        else "Название прочитать не удалось. Снимите ближе и при хорошем свете." if model
        else "Штрихкод на фото не найден. Снимите его крупно."
    )
    return {"found": False, "code": code, "message": message, "vision_hint": "" if model or not image else VISION_HINT}

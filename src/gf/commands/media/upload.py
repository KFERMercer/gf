"""Upload images under a dedicated media budget.

Only a complete image receipt confirmed by the server is returned.
"""

from __future__ import annotations

import mimetypes
from io import BytesIO
from pathlib import Path
from typing import Any, BinaryIO
from urllib.parse import urlsplit

from loguru import logger

from gf.core import Session, Strategy, command
from gf.core.errors import GoofishError, RiskControlError
from gf.core.session import USER_AGENT
from gf.core.write_operation import write_operation

UPLOAD_URL = "https://stream-upload.goofish.com/api/upload.api"


def orient_jpeg(content: bytes) -> bytes:
    """Orient a JPEG by its EXIF rotation before upload.

    Without Pillow, or for a non-JPEG, unrotated, or unreadable image, return the
    input bytes unchanged.
    """
    stream = BytesIO(content)
    result = _oriented_stream(stream)
    return content if result is stream else result.read()


def _oriented_stream(stream: BinaryIO) -> BinaryIO:
    signature = stream.read(2)
    stream.seek(0)
    if signature != b"\xff\xd8":
        return stream
    try:
        from PIL import Image, ImageOps  # type: ignore[import-not-found]

        with Image.open(stream) as image:
            if image.format != "JPEG" or image.getexif().get(274) not in range(2, 9):
                return stream
            oriented = ImageOps.exif_transpose(image)
            output = BytesIO()
            oriented.save(
                output,
                format="JPEG",
                quality=95,
                exif=oriented.getexif().tobytes(),
                icc_profile=image.info.get("icc_profile"),
            )
            output.seek(0)
            return output
    except (ImportError, OSError, ValueError, SyntaxError):
        logger.debug("EXIF auto-orientation unavailable; uploading original image bytes")
        return stream
    finally:
        stream.seek(0)


def validate_image_path(path: str) -> Path:
    """Resolve and validate a local image path.

    Raises when the file is missing, empty, or not recognizable as an image by its
    extension.
    """
    source = Path(path).expanduser()
    if not source.is_file() or source.stat().st_size == 0:
        raise GoofishError("Image file does not exist or is empty")
    mime = mimetypes.guess_type(str(source))[0]
    if not mime or not mime.startswith("image/"):
        raise GoofishError(
            "Cannot recognize the image format; use an image with the correct extension"
        )
    return source


def validate_image_receipt(value: Any) -> dict[str, Any]:
    """Validate an uploaded image receipt.

    Accepts only HTTPS CDN URLs on `alicdn.com` or `goofish.com` hosts, and returns
    `width` and `height` as positive ints.
    """
    if not isinstance(value, dict):
        raise GoofishError("An uploaded image receipt must include url, width, and height")
    url = value.get("url")
    parsed = urlsplit(url) if isinstance(url, str) else None
    host = parsed.hostname if parsed else ""
    if (
        not parsed
        or parsed.scheme != "https"
        or parsed.username
        or not host
        or not (
            host == "alicdn.com"
            or host.endswith(".alicdn.com")
            or host == "goofish.com"
            or host.endswith(".goofish.com")
        )
    ):
        raise GoofishError("Image URL must be the HTTPS CDN address returned by Goofish upload")
    dimensions = []
    for key in ("width", "height"):
        v = value.get(key)
        if (
            isinstance(v, bool)
            or not isinstance(v, (int, str))
            or not str(v).isdigit()
            or int(v) <= 0
        ):
            raise GoofishError("Image width and height must be positive integers")
        dimensions.append(int(v))
    return {"url": url, "width": dimensions[0], "height": dimensions[1]}


@command(
    namespace="media",
    name="upload",
    description=(
        "Upload an image under the separate media budget and return a reusable "
        "image receipt"
    ),
    strategy=Strategy.COOKIE,
    columns=["url", "width", "height", "size"],
    write=True,
)
def upload(path: str) -> dict[str, Any]:
    """Upload one image under the `media.write` budget.

    Applies EXIF auto-orientation when Pillow is available and returns a receipt
    only after the server confirms success. Risk-control markers raise
    `RiskControlError`; the command never retries automatically.
    """
    source = validate_image_path(path)
    session = Session.load()
    headers = {
        "accept": "*/*",
        "origin": "https://www.goofish.com",
        "referer": "https://www.goofish.com/",
        "user-agent": USER_AGENT,
    }
    params = {"floderId": "0", "appkey": "xy_chat", "_input_charset": "utf-8"}
    try:
        with (
            source.open("rb") as original,
            _oriented_stream(original) as stream,
            write_operation(session, "media.write"),
        ):
            resp = session.http.post(
                UPLOAD_URL,
                headers=headers,
                params=params,
                files={"file": (source.name, stream, mimetypes.guess_type(str(source))[0])},
                timeout=60,
            )
            resp.raise_for_status()
            raw = resp.json()
            if not isinstance(raw, dict):
                raise GoofishError(
                    "Upload response has an invalid structure; success not confirmed"
                )
            if raw.get("success") is not True:
                marker = str(raw.get("status", ""))
                if any(k in marker for k in ("RGV587", "USER_VALIDATE", "ILLEGAL_ACCESS")):
                    raise RiskControlError("Platform risk control rejected the image upload")
                raise GoofishError("The server did not confirm a successful image upload")
            obj = raw.get("object") or {}
            if not isinstance(obj, dict):
                raise GoofishError("Upload response is missing the image object")
            try:
                width, height = map(int, str(obj.get("pix", "")).split("x"))
            except (ValueError, TypeError):
                raise GoofishError("Upload response is missing valid image dimensions") from None
            receipt = validate_image_receipt(
                {"url": obj.get("url"), "width": width, "height": height}
            )
    except (OSError, ValueError):
        raise GoofishError(
            "Image upload failed to connect or read the response; success not confirmed, "
            "and the command does not retry"
        ) from None
    return {**receipt, "size": obj.get("size")}

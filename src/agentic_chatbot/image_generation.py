"""Cloudflare Workers AI image generation and per-response image capture."""

import base64
import binascii
import json
import os
from dataclasses import dataclass
from pathlib import Path
from threading import Lock
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from dotenv import load_dotenv


MODEL_ID = "@cf/black-forest-labs/flux-1-schnell"
MAX_IMAGE_BYTES = 10 * 1024 * 1024
REQUEST_TIMEOUT_SECONDS = 90

REALISM_PROMPT_GUIDANCE = (
    "Create a highly detailed, photorealistic image of the following subject. "
    "Use realistic proportions, natural materials and textures, physically "
    "plausible lighting, lifelike depth, a deliberate composition, and fine "
    "environmental detail. Avoid cartoon, anime, illustration, or toy-like "
    "rendering unless that style is explicitly requested. "
    "Subject and requested details: "
)

PROJECT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"
load_dotenv(dotenv_path=PROJECT_ENV_FILE)

_image_sinks: dict[str, list["GeneratedImage"]] = {}
_image_sinks_lock = Lock()


class ImageGenerationError(Exception):
    """A safe, user-facing image-generation failure."""


@dataclass(frozen=True)
class GeneratedImage:
    prompt: str
    data: bytes
    mime_type: str


def _image_mime_type(data: bytes) -> str:
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data.startswith(b"RIFF") and data[8:12] == b"WEBP":
        return "image/webp"
    raise ImageGenerationError("Cloudflare returned an unsupported image format.")


def _decode_cloudflare_image(response_body: bytes, content_type: str) -> tuple[bytes, str]:
    if content_type.startswith("image/"):
        image_data = response_body
    else:
        try:
            response_json = json.loads(response_body)
            encoded_image = response_json["result"]["image"]
            if not isinstance(encoded_image, str):
                raise TypeError("Image payload is not text.")
            image_data = base64.b64decode(encoded_image, validate=True)
        except (KeyError, TypeError, ValueError, binascii.Error) as exc:
            raise ImageGenerationError(
                "Cloudflare returned an invalid image response."
            ) from exc

    if not image_data or len(image_data) > MAX_IMAGE_BYTES:
        raise ImageGenerationError(
            "The generated image was empty or exceeded the 10 MB limit."
        )
    return image_data, _image_mime_type(image_data)


def generate_cloudflare_image(prompt: str) -> GeneratedImage:
    """Call Workers AI and return a validated image without writing it to disk."""
    account_id = os.getenv("CLOUDFLARE_ACCOUNT_ID", "").strip()
    api_token = os.getenv("CLOUDFLARE_API_TOKEN", "").strip()
    if not account_id or not api_token:
        raise ImageGenerationError(
            "Image generation requires CLOUDFLARE_ACCOUNT_ID and "
            "CLOUDFLARE_API_TOKEN in the environment."
        )

    request = Request(
        (
            "https://api.cloudflare.com/client/v4/accounts/"
            f"{account_id}/ai/run/{MODEL_ID}"
        ),
        data=json.dumps(
            {"prompt": f"{REALISM_PROMPT_GUIDANCE}{prompt}"}
        ).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
            "Accept": "application/json, image/*",
        },
        method="POST",
    )
    encoded_limit = ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 128 * 1024

    try:
        with urlopen(request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
            response_body = response.read(encoded_limit + 1)
            if len(response_body) > encoded_limit:
                raise ImageGenerationError(
                    "Cloudflare returned an image response that was too large."
                )
            image_data, mime_type = _decode_cloudflare_image(
                response_body,
                response.headers.get_content_type(),
            )
    except HTTPError as exc:
        if exc.code in (401, 403):
            message = (
                "Cloudflare rejected the image-generation credentials. Check "
                "CLOUDFLARE_ACCOUNT_ID and CLOUDFLARE_API_TOKEN."
            )
        elif exc.code == 404:
            message = "Cloudflare could not find the account or image model."
        elif exc.code == 429:
            message = "Cloudflare's image-generation rate limit was reached. Try again shortly."
        elif exc.code >= 500:
            message = "Cloudflare image generation is temporarily unavailable."
        else:
            message = f"Cloudflare image generation failed (HTTP {exc.code})."
        raise ImageGenerationError(message) from exc
    except (URLError, TimeoutError) as exc:
        raise ImageGenerationError(
            "Could not connect to Cloudflare image generation. Try again shortly."
        ) from exc

    return GeneratedImage(prompt=prompt, data=image_data, mime_type=mime_type)


def record_generated_image(
    image: GeneratedImage,
    sink_id: str | None,
) -> None:
    """Add an image to the current agent run's side channel."""
    if sink_id is None:
        raise ImageGenerationError("Image generation requires an active chat response.")
    with _image_sinks_lock:
        sink = _image_sinks.get(sink_id)
        if sink is None:
            raise ImageGenerationError("The image-generation request has expired.")
        sink.append(image)


def create_image_sink() -> tuple[str, list[GeneratedImage]]:
    """Create an in-memory sink and return its opaque key and backing list."""
    sink_id = uuid4().hex
    sink: list[GeneratedImage] = []
    with _image_sinks_lock:
        _image_sinks[sink_id] = sink
    return sink_id, sink


def release_image_sink(sink_id: str) -> None:
    """Release response-local image bytes after the stream ends."""
    with _image_sinks_lock:
        _image_sinks.pop(sink_id, None)

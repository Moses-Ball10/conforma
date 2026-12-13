"""The single gateway between this application and the local Ollama runtime.

Privacy guarantees enforced here (not just documented):
  * the Ollama base URL must be a loopback host (localhost / 127.0.0.1 / ::1);
  * cloud-backed Ollama models (``*:cloud`` tags or models whose manifest
    declares a ``remote_host``) are refused, because they forward prompts and
    images to a third-party server;
  * every call uses Structured Outputs (``format=<JSON schema>``) and
    ``temperature=0``;
  * prompts, images and responses are never logged, and exceptions raised from
    here never embed model output or document content.

The model has one job: read the page.  Its only callers are the extractor's
`extract` call and the one bounded `repair` re-read.  Validation, master-data
matching and routing never call a model.
"""
from __future__ import annotations

import io
import json
import logging
import threading
import time
from dataclasses import dataclass, field
from typing import Any, TypeVar

import httpx
from ollama import Client, ResponseError
from PIL import Image
from pydantic import BaseModel, ValidationError

from .config import Settings, get_settings

log = logging.getLogger("conforma.ollama")
logging.getLogger("httpx").setLevel(logging.WARNING)

T = TypeVar("T", bound=BaseModel)


class OllamaError(RuntimeError):
    """Base class; messages are safe to log (no document content)."""


class OllamaPrivacyError(OllamaError):
    pass


class OllamaUnavailableError(OllamaError):
    pass


class OllamaResponseError(OllamaError):
    pass


@dataclass
class ModelInfo:
    name: str
    capabilities: list[str] = field(default_factory=list)
    checked_at: float = 0.0

    @property
    def supports_thinking(self) -> bool:
        return "thinking" in self.capabilities

    @property
    def supports_vision(self) -> bool:
        return "vision" in self.capabilities


def is_cloud_model_name(name: str) -> bool:
    lowered = name.lower()
    return lowered.endswith(":cloud") or lowered.endswith("-cloud") or ":cloud-" in lowered


def downscale_png(image_bytes: bytes, max_side: int) -> bytes:
    """Return PNG bytes whose longest side is <= max_side."""
    with Image.open(io.BytesIO(image_bytes)) as im:
        im = im.convert("RGB")
        w, h = im.size
        scale = min(1.0, max_side / float(max(w, h)))
        if scale < 1.0:
            im = im.resize((max(1, int(w * scale)), max(1, int(h * scale))), Image.LANCZOS)
        out = io.BytesIO()
        im.save(out, format="PNG", optimize=False)
        return out.getvalue()


class OllamaAdapter:
    _model_cache: dict[str, ModelInfo] = {}
    _lock = threading.Lock()

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        if not self.settings.ollama_is_local:
            raise OllamaPrivacyError(
                "OLLAMA_BASE_URL must point to a loopback host (localhost/127.0.0.1/::1); "
                "remote inference endpoints are not allowed."
            )
        self.base_url = self.settings.ollama_base_url.rstrip("/")
        self.model = self.settings.ollama_model
        self._client = Client(host=self.base_url, timeout=self.settings.ollama_timeout_seconds)

    # ------------------------------------------------------------------ guards
    def _fetch_model_info(self, model: str) -> ModelInfo:
        if is_cloud_model_name(model):
            raise OllamaPrivacyError(f"model '{model}' is a cloud model; only local models are allowed")
        try:
            resp = httpx.post(f"{self.base_url}/api/show", json={"model": model}, timeout=15.0)
        except httpx.HTTPError as exc:
            raise OllamaUnavailableError(f"Ollama not reachable at {self.base_url}: {type(exc).__name__}") from None
        if resp.status_code == 404:
            raise OllamaUnavailableError(f"model '{model}' is not pulled; run: ollama pull {model}")
        if resp.status_code >= 400:
            raise OllamaUnavailableError(f"Ollama /api/show failed with HTTP {resp.status_code}")
        data = resp.json()
        if data.get("remote_host") or data.get("remote_model"):
            raise OllamaPrivacyError(f"model '{model}' is served by a remote host; refusing (zero egress)")
        return ModelInfo(name=model, capabilities=list(data.get("capabilities") or []), checked_at=time.time())

    def model_info(self, model: str | None = None) -> ModelInfo:
        model = model or self.model
        with self._lock:
            cached = self._model_cache.get(model)
            if cached and time.time() - cached.checked_at < 300:
                return cached
        info = self._fetch_model_info(model)
        with self._lock:
            self._model_cache[model] = info
        return info

    # ------------------------------------------------------------------ health
    def health(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "base_url": self.base_url,
            "local_only": self.settings.ollama_is_local,
            "model": self.model,
            "reachable": False,
            "version": None,
            "model_available": False,
            "capabilities": [],
            "cloud_models_blocked": [],
            "error": None,
        }
        try:
            out["version"] = httpx.get(f"{self.base_url}/api/version", timeout=5.0).json().get("version")
            out["reachable"] = True
            tags = httpx.get(f"{self.base_url}/api/tags", timeout=5.0).json().get("models", [])
            out["cloud_models_blocked"] = [
                m["name"] for m in tags if m.get("remote_host") or is_cloud_model_name(m.get("name", ""))
            ]
            info = self.model_info()
            out["model_available"] = True
            out["capabilities"] = info.capabilities
        except OllamaError as exc:
            out["error"] = str(exc)
        except (httpx.HTTPError, ValueError) as exc:
            out["error"] = f"Ollama not reachable: {type(exc).__name__}"
        return out

    # ------------------------------------------------------------------ calls
    def chat_structured(
        self,
        *,
        system: str,
        user: str,
        schema: type[T],
        images: list[bytes] | None = None,
        purpose: str,
        num_predict: int = 3072,
        validate: bool = True,
    ) -> Any:
        """Run one structured-output chat call; validate against `schema` (or return the raw dict).

        `purpose` is a short label (e.g. "extract") used only for latency logs.
        """
        info = self.model_info()
        if images and not info.supports_vision and info.capabilities:
            raise OllamaUnavailableError(f"model '{self.model}' has no vision capability")

        prepared = [downscale_png(img, self.settings.ollama_image_max_side) for img in (images or [])]
        message: dict[str, Any] = {"role": "user", "content": user}
        if prepared:
            message["images"] = prepared

        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, message],
            "format": schema.model_json_schema(),
            "options": {
                "temperature": 0,
                "num_ctx": self.settings.ollama_num_ctx,
                "num_predict": num_predict,
            },
            "keep_alive": self.settings.ollama_keep_alive,
        }
        if info.supports_thinking:
            kwargs["think"] = False

        started = time.perf_counter()
        try:
            response = self._client.chat(**kwargs)
        except ResponseError as exc:
            raise OllamaResponseError(f"Ollama returned HTTP {getattr(exc, 'status_code', '?')}") from None
        except (httpx.HTTPError, ConnectionError, OSError) as exc:
            raise OllamaUnavailableError(f"Ollama not reachable: {type(exc).__name__}") from None
        latency_ms = int((time.perf_counter() - started) * 1000)
        # Counters only (token counts / durations) — never prompt or output text.
        ns = 1_000_000
        log.info(
            "ollama_call purpose=%s latency_ms=%s images=%s prompt_tokens=%s prompt_ms=%s output_tokens=%s output_ms=%s done=%s",
            purpose, latency_ms, len(prepared), getattr(response, "prompt_eval_count", None),
            (getattr(response, "prompt_eval_duration", 0) or 0) // ns, getattr(response, "eval_count", None),
            (getattr(response, "eval_duration", 0) or 0) // ns, getattr(response, "done_reason", None),
        )

        content = (response.message.content or "").strip() if response and response.message else ""
        try:
            payload = json.loads(content)
        except json.JSONDecodeError:
            raise OllamaResponseError(f"model output for '{purpose}' was not valid JSON") from None
        if not validate:
            # Caller post-processes defensively (extraction coerces/clamps every field itself).
            if not isinstance(payload, dict):
                raise OllamaResponseError(f"model output for '{purpose}' was not a JSON object")
            return payload
        try:
            return schema.model_validate(payload)
        except ValidationError as exc:
            raise OllamaResponseError(
                f"model output for '{purpose}' failed schema validation ({exc.error_count()} errors)"
            ) from None


_adapter: OllamaAdapter | None = None


def get_ollama() -> OllamaAdapter:
    global _adapter
    if _adapter is None:
        _adapter = OllamaAdapter()
    return _adapter

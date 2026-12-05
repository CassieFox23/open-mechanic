from __future__ import annotations

# pyright: reportMissingTypeStubs=false
import dataclasses
import http.client
import json
import logging
import math
import os
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, replace
from datetime import datetime
from typing import IO, Any, Literal

import anthropic
from dotenv import load_dotenv
from pydantic import BaseModel, Field, ValidationError

from open_mechanic.ai.prompts import (
    DIAGNOSTIC_SYSTEM_PROMPT,
    format_diagnostic_prompt,
    format_mileage,
)
from open_mechanic.db.models import VehicleProfile
from open_mechanic.dtc import DTCCode
from open_mechanic.mode6 import MisfireSummary, Mode6TestResult

_ = load_dotenv()

logger = logging.getLogger(__name__)

DISCLAIMER = (
    "This diagnosis is informational only and does not constitute professional "
    "mechanical advice. Consult a qualified mechanic before making safety-critical repairs."
)

FALLBACK_BETA = "server-side-fallback-2026-07-01"
LOCAL_MAX_TOKENS = 4096

PROVIDER_ENV = "OPEN_MECHANIC_AI_PROVIDER"
DEFAULT_PROVIDER = "anthropic"
VALID_PROVIDERS = ("anthropic", "local", "offline")
OFFLINE_MODEL = "rules"
DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-5-5"
DEFAULT_LOCAL_TIMEOUT = 120.0

_UNSUPPORTED_SCHEMA_KEYS = frozenset(
    {
        "minimum",
        "maximum",
        "exclusiveMinimum",
        "exclusiveMaximum",
        "multipleOf",
        "minLength",
        "maxLength",
    }
)

DiagnosisSeverity = Literal["info", "warning", "critical", "do_not_drive"]
DiyDifficulty = Literal["easy", "moderate", "hard", "professional_only"]
Urgency = Literal["immediate", "soon", "next_service", "monitor"]


class EstimatedCostUsd(BaseModel):
    """US-dollar cost band returned by the diagnostic model."""

    low: int = Field(ge=0)
    high: int = Field(ge=0)


class DiagnosisAIOutput(BaseModel):
    """Structured Claude diagnosis payload (disclaimer is injected by the engine)."""

    severity: DiagnosisSeverity
    summary: str
    likely_causes: list[str]
    repair_steps: list[str]
    estimated_cost_usd: EstimatedCostUsd
    diy_feasible: bool
    diy_difficulty: DiyDifficulty
    urgency: Urgency


class DiagnosticError(Exception):
    pass


@dataclass
class DiagnosisResult:
    severity: str
    summary: str
    likely_causes: list[str]
    repair_steps: list[str]
    estimated_cost_usd: dict[str, int]
    diy_feasible: bool
    diy_difficulty: str
    urgency: str
    disclaimer: str
    dtc_codes: list[str]
    vehicle_str: str
    timestamp: datetime
    cached: bool = False


class _NoRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(
        self,
        req: urllib.request.Request,
        fp: IO[bytes],
        code: int,
        msg: str,
        headers: http.client.HTTPMessage,
        newurl: str,
    ) -> urllib.request.Request | None:
        return None


_LOCAL_OPENER = urllib.request.build_opener(_NoRedirectHandler())


def local_response_schema(schema: Any) -> Any:
    """Return a JSON schema with numeric and length keywords dropped and objects closed."""
    if isinstance(schema, dict):
        cleaned = {
            key: local_response_schema(value)
            for key, value in schema.items()
            if key not in _UNSUPPORTED_SCHEMA_KEYS
        }
        if cleaned.get("type") == "object":
            cleaned["additionalProperties"] = False
        return cleaned
    if isinstance(schema, list):
        return [local_response_schema(item) for item in schema]
    return schema


def _local_timeout_from_env() -> float:
    raw = (os.getenv("OPEN_MECHANIC_LOCAL_TIMEOUT") or "").strip()
    if not raw:
        return DEFAULT_LOCAL_TIMEOUT
    try:
        timeout = float(raw)
    except ValueError:
        timeout = 0.0
    if not math.isfinite(timeout) or timeout <= 0:
        msg = f"OPEN_MECHANIC_LOCAL_TIMEOUT must be a positive number of seconds, got {raw!r}"
        raise ValueError(msg)
    return timeout


def _fallback_result(*, dtc_codes: list[str], vehicle_str: str) -> DiagnosisResult:
    result = DiagnosisResult(
        severity="warning",
        summary="Diagnosis unavailable - could not parse AI response",
        likely_causes=[],
        repair_steps=[],
        estimated_cost_usd={"low": 0, "high": 0},
        diy_feasible=False,
        diy_difficulty="moderate",
        urgency="soon",
        disclaimer=DISCLAIMER,
        dtc_codes=dtc_codes,
        vehicle_str=vehicle_str,
        timestamp=datetime.now(),
    )
    result.disclaimer = DISCLAIMER
    return result


def _result_from_ai_output(
    output: DiagnosisAIOutput,
    *,
    dtc_codes: list[str],
    vehicle_str: str,
) -> DiagnosisResult:
    result = DiagnosisResult(
        severity=output.severity,
        summary=output.summary,
        likely_causes=list(output.likely_causes),
        repair_steps=list(output.repair_steps),
        estimated_cost_usd={
            "low": output.estimated_cost_usd.low,
            "high": output.estimated_cost_usd.high,
        },
        diy_feasible=output.diy_feasible,
        diy_difficulty=output.diy_difficulty,
        urgency=output.urgency,
        disclaimer=DISCLAIMER,
        dtc_codes=dtc_codes,
        vehicle_str=vehicle_str,
        timestamp=datetime.now(),
    )
    result.disclaimer = DISCLAIMER
    return result


_OFFLINE_SEVERITY_RANK = {"info": 0, "warning": 1, "critical": 2}
_OFFLINE_URGENCY: dict[str, Urgency] = {
    "critical": "immediate",
    "warning": "soon",
    "info": "monitor",
}
_OFFLINE_REPAIR_STEPS = [
    "Look up each code's common causes for your vehicle in its service manual or a repair database.",
    "Check for other codes and recent repairs; fix the first code that set before the others.",
    "Have a qualified mechanic confirm the cause before replacing parts.",
]
_OFFLINE_NO_CODES_STEPS = ["No action needed unless the car shows symptoms."]


def _offline_severity(value: str) -> str:
    return value if value in _OFFLINE_SEVERITY_RANK else "warning"


def _offline_result(
    dtcs: list[DTCCode],
    *,
    dtc_codes: list[str],
    vehicle_str: str,
) -> DiagnosisResult:
    """Build a cautious diagnosis from the offline code database alone."""
    if dtcs:
        severity = max(
            (_offline_severity(dtc.severity) for dtc in dtcs),
            key=_OFFLINE_SEVERITY_RANK.__getitem__,
        )
        noun = "fault code" if len(dtcs) == 1 else "fault codes"
        summary = (
            f"{len(dtcs)} {noun} from the offline database: {', '.join(dtc_codes)}. "
            "Basic rules only, no AI was used."
        )
        repair_steps = list(_OFFLINE_REPAIR_STEPS)
    else:
        severity = "info"
        summary = "No fault codes reported. Basic rules only, no AI was used."
        repair_steps = list(_OFFLINE_NO_CODES_STEPS)

    return DiagnosisResult(
        severity=severity,
        summary=summary,
        likely_causes=[f"{dtc.code}: {dtc.description}" for dtc in dtcs],
        repair_steps=repair_steps,
        estimated_cost_usd={"low": 0, "high": 0},
        diy_feasible=False,
        diy_difficulty="moderate",
        urgency=_OFFLINE_URGENCY[severity],
        disclaimer=DISCLAIMER,
        dtc_codes=dtc_codes,
        vehicle_str=vehicle_str,
        timestamp=datetime.now(),
    )


class DiagnosticEngine:
    def __init__(
        self,
        api_key: str | None = None,
        model: str | None = None,
        provider: str | None = None,
    ) -> None:
        resolved_provider = (provider or os.getenv(PROVIDER_ENV) or "").strip().lower()
        if not resolved_provider:
            has_key = bool((api_key or os.getenv("ANTHROPIC_API_KEY") or "").strip())
            resolved_provider = DEFAULT_PROVIDER if has_key else "offline"
        if resolved_provider not in VALID_PROVIDERS:
            msg = (
                f"Unknown AI provider {resolved_provider!r}; "
                f"valid values are: {', '.join(VALID_PROVIDERS)}"
            )
            raise ValueError(msg)

        self._provider: str = resolved_provider
        self._client: anthropic.Anthropic | None = None
        self._local_url: str = ""
        self._local_api_key: str | None = None
        self._local_timeout: float = DEFAULT_LOCAL_TIMEOUT
        self._cache: dict[str, tuple[DiagnosisResult, datetime]] = {}
        self._cache_ttl: float = 86400.0

        if resolved_provider == "local":
            self._model: str = self._configure_local(model)
        elif resolved_provider == "offline":
            self._model = OFFLINE_MODEL
        else:
            self._model = self._configure_anthropic(api_key, model)

    def _configure_anthropic(self, api_key: str | None, model: str | None) -> str:
        resolved_api_key = api_key or os.getenv("ANTHROPIC_API_KEY")
        if resolved_api_key is None:
            msg = "ANTHROPIC_API_KEY is required to initialize DiagnosticEngine"
            raise ValueError(msg)

        self._client = anthropic.Anthropic(api_key=resolved_api_key)
        return model or os.getenv("ANTHROPIC_MODEL") or DEFAULT_ANTHROPIC_MODEL

    def _configure_local(self, model: str | None) -> str:
        url = (os.getenv("OPEN_MECHANIC_LOCAL_URL") or "").strip().rstrip("/")
        if not url:
            msg = (
                "OPEN_MECHANIC_LOCAL_URL must be set to the local server's OpenAI-compatible "
                "base URL, for example http://127.0.0.1:8080/v1"
            )
            raise ValueError(msg)
        if not url.lower().startswith(("http://", "https://")):
            msg = f"OPEN_MECHANIC_LOCAL_URL must start with http:// or https://, got {url!r}"
            raise ValueError(msg)
        parts = urllib.parse.urlsplit(url)
        if parts.username is not None or parts.password is not None:
            msg = (
                "OPEN_MECHANIC_LOCAL_URL must not contain a user name or password; "
                "put the key in OPEN_MECHANIC_LOCAL_API_KEY instead"
            )
            raise ValueError(msg)

        resolved_model = (model or os.getenv("OPEN_MECHANIC_LOCAL_MODEL") or "").strip()
        if not resolved_model:
            msg = "OPEN_MECHANIC_LOCAL_MODEL must be set to the model name the local server expects"
            raise ValueError(msg)

        self._local_url = url
        self._local_api_key = os.getenv("OPEN_MECHANIC_LOCAL_API_KEY") or None
        self._local_timeout = _local_timeout_from_env()
        return resolved_model

    @property
    def provider(self) -> str:
        """Resolved provider name: anthropic, local or offline."""
        return self._provider

    @property
    def sends_data(self) -> bool:
        """Whether diagnosis data leaves this process for an AI server."""
        return self._provider != "offline"

    @property
    def destination(self) -> str:
        """Short label for where diagnosis requests are sent."""
        if self._provider == "offline":
            return "offline rules on this machine (no AI)"
        if self._provider == "local":
            return f"local server {self._local_url} ({self._model})"
        return f"Anthropic ({self._model})"

    def _cache_key(self, dtc_codes: list[str], vehicle_str: str) -> str:
        return f"{self._provider}|{self._model}|{vehicle_str}|{','.join(sorted(dtc_codes))}"

    def _request(self, user_message: str) -> DiagnosisAIOutput:
        if self._provider == "local":
            return self._request_local(user_message)
        return self._request_anthropic(user_message)

    def _request_anthropic(self, user_message: str) -> DiagnosisAIOutput:
        assert self._client is not None
        response = self._client.beta.messages.parse(
            model=self._model,
            max_tokens=4096,
            system=DIAGNOSTIC_SYSTEM_PROMPT,
            messages=[{"role": "user", "content": user_message}],
            output_format=DiagnosisAIOutput,
            betas=[FALLBACK_BETA],
            fallbacks="default",
        )
        parsed = response.parsed_output
        if parsed is None:
            raise ValueError("Claude structured output was empty")
        return parsed

    def _request_local(self, user_message: str) -> DiagnosisAIOutput:
        endpoint = f"{self._local_url}/chat/completions"
        headers = {"Content-Type": "application/json"}
        if self._local_api_key:
            headers["Authorization"] = f"Bearer {self._local_api_key}"
        body = {
            "model": self._model,
            "max_tokens": LOCAL_MAX_TOKENS,
            "messages": [
                {"role": "system", "content": DIAGNOSTIC_SYSTEM_PROMPT},
                {"role": "user", "content": user_message},
            ],
            "response_format": {
                "type": "json_schema",
                "json_schema": {
                    "name": "diagnosis",
                    "strict": True,
                    "schema": local_response_schema(DiagnosisAIOutput.model_json_schema()),
                },
            },
        }
        request = urllib.request.Request(
            endpoint,
            data=json.dumps(body).encode("utf-8"),
            headers=headers,
            method="POST",
        )
        try:
            with _LOCAL_OPENER.open(request, timeout=self._local_timeout) as response:
                raw = response.read()
        except (OSError, ValueError, http.client.HTTPException) as exc:
            logger.error("Local AI server error during diagnostic call: %s", exc)
            raise DiagnosticError(f"Could not get a reply from {endpoint}: {exc}") from exc

        try:
            content = json.loads(raw)["choices"][0]["message"]["content"]
        except (json.JSONDecodeError, KeyError, IndexError, TypeError) as exc:
            raise ValueError(f"Unexpected reply from local server: {exc!r}") from exc
        if not isinstance(content, str):
            raise ValueError("Local server reply content was not text")
        return DiagnosisAIOutput.model_validate_json(content)

    def _diagnostic_cache_key(
        self,
        dtc_codes: list[str],
        vehicle_str: str,
        diagnostic_context: dict[str, Any],
    ) -> str:
        snapshot_json = json.dumps(
            _normalize_for_cache(diagnostic_context), sort_keys=True, default=str
        )
        return f"{self._cache_key(dtc_codes, vehicle_str)}|{snapshot_json}"

    def _is_cache_valid(self, key: str) -> bool:
        if key not in self._cache:
            return False
        _, cached_at = self._cache[key]
        return (datetime.now() - cached_at).total_seconds() < self._cache_ttl

    def diagnose(
        self,
        vehicle: VehicleProfile,
        dtcs: list[DTCCode],
        snapshot: dict[str, Any],
        *,
        mode6_results: list[Mode6TestResult] | None = None,
        misfire_summary: MisfireSummary | None = None,
        bypass_cache: bool = False,
    ) -> DiagnosisResult:
        vehicle_str = (
            f"{vehicle.year} {vehicle.make} {vehicle.model} ({format_mileage(vehicle.mileage)})"
        )
        dtc_codes = [dtc.code for dtc in dtcs]
        diagnostic_context = {
            "snapshot": snapshot,
            "mode6_results": mode6_results or [],
            "misfire_summary": misfire_summary,
        }

        if self._provider == "offline":
            return _offline_result(dtcs, dtc_codes=dtc_codes, vehicle_str=vehicle_str)

        key = self._diagnostic_cache_key(dtc_codes, vehicle_str, diagnostic_context)
        if not bypass_cache and self._is_cache_valid(key):
            cached_result, _ = self._cache[key]
            return replace(cached_result, cached=True)

        user_message = format_diagnostic_prompt(
            vehicle,
            dtcs,
            snapshot,
            mode6_results=mode6_results,
            misfire_summary=misfire_summary,
        )

        try:
            output = self._request(user_message)
            result = _result_from_ai_output(
                output,
                dtc_codes=dtc_codes,
                vehicle_str=vehicle_str,
            )
            self._cache[key] = (result, datetime.now())
            return result
        except (ValidationError, ValueError) as exc:
            logger.error("Failed to parse structured diagnosis: %s", exc)
            fallback_result = _fallback_result(dtc_codes=dtc_codes, vehicle_str=vehicle_str)
            return fallback_result
        except anthropic.APIError as exc:
            logger.error("Claude API error during diagnostic call: %s", exc)
            raise DiagnosticError(str(exc)) from exc


def _normalize_for_cache(value: Any) -> Any:
    if hasattr(value, "supported") and hasattr(value, "value"):
        return {
            "supported": bool(value.supported),
            "value": str(value.value),
            "unit": getattr(value, "unit", None),
        }
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return _normalize_for_cache(dataclasses.asdict(value))
    if isinstance(value, dict):
        return {str(key): _normalize_for_cache(item) for key, item in value.items()}
    if isinstance(value, list | tuple):
        return [_normalize_for_cache(item) for item in value]
    return value

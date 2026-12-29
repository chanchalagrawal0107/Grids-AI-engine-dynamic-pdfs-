"""AWS Bedrock Converse API. boto3 is optional: install it (and configure AWS credentials) to enable this provider."""
import os
from typing import Any

from ..schemas import ErrorCategory as C, GatewayError
from .base import ProviderCall, ProviderHealth, ProviderReply, redact

_CODES = {
    "ThrottlingException": C.rate_limited,
    "ServiceQuotaExceededException": C.rate_limited,
    "AccessDeniedException": C.provider_auth,
    "UnrecognizedClientException": C.provider_auth,
    "ExpiredTokenException": C.provider_auth,
    "ResourceNotFoundException": C.model_not_found,
    "ValidationException": C.invalid_request,
    "ModelTimeoutException": C.timeout,
    "ModelNotReadyException": C.provider_unavailable,
    "ServiceUnavailableException": C.provider_unavailable,
    "InternalServerException": C.provider_unavailable,
    "ModelErrorException": C.provider_error,
}


class BedrockProvider:
    name = "bedrock"

    def __init__(self, region: str | None = None, client: Any = None):
        self.region = region or os.environ.get("AWS_REGION") or os.environ.get("AWS_DEFAULT_REGION") or ""
        self._client = client  # injected in tests; created lazily otherwise
        self._injected = client is not None
        self._timeout: float | None = None

    def configured(self) -> tuple[bool, str]:
        if self._injected:
            return True, "client injected"
        try:
            import boto3
        except ImportError:
            return False, "boto3 not installed (pip install boto3)"
        if not self.region:
            return False, "AWS_REGION not set"
        if boto3.Session().get_credentials() is None:
            return False, "no AWS credentials found"
        return True, f"credentials found, region {self.region}"

    def health(self) -> ProviderHealth:
        ok, detail = self.configured()
        return ProviderHealth(ok, detail if not ok else f"{detail} (not verified against the service)")

    def _get_client(self, timeout: float) -> Any:
        if self._client is None or self._timeout != timeout:
            import boto3
            from botocore.config import Config

            # Retries are owned by the gateway, so botocore's are disabled.
            cfg = Config(read_timeout=timeout, connect_timeout=10, retries={"max_attempts": 1, "mode": "standard"})
            self._client, self._timeout = boto3.client("bedrock-runtime", region_name=self.region, config=cfg), timeout
        return self._client

    def generate(self, call: ProviderCall, timeout: float) -> ProviderReply:
        system = [{"text": m.content} for m in call.messages if m.role == "system"]
        messages = [{"role": m.role, "content": [{"text": m.content}]} for m in call.messages if m.role != "system"]
        kwargs: dict[str, Any] = {"modelId": call.model, "messages": messages, "inferenceConfig": {"maxTokens": call.max_tokens}}
        if system:
            kwargs["system"] = system
        if call.temperature is not None:
            kwargs["inferenceConfig"]["temperature"] = call.temperature
        # Converse has no generic JSON mode; the gateway's JSON instruction + validation covers json_mode.

        try:
            client = self._client if self._injected else self._get_client(timeout)
            d = client.converse(**kwargs)
        except Exception as e:
            raise self._classify(e)
        try:
            text = "".join(part.get("text", "") for part in d["output"]["message"]["content"])
            usage = d.get("usage") or {}
            return ProviderReply(text, usage.get("inputTokens"), usage.get("outputTokens"), d.get("stopReason"))
        except (KeyError, TypeError):
            raise GatewayError(C.provider_error, "bedrock: unexpected response shape")

    @staticmethod
    def _classify(e: Exception, name: str = "bedrock") -> GatewayError:
        """botocore errors -> GatewayError (shared by every AWS adapter)."""
        code = getattr(e, "response", {}).get("Error", {}).get("Code") if hasattr(e, "response") else None
        if code:
            category = _CODES.get(code, C.provider_error)
            msg = f"{name}: {code}" if category == C.provider_auth else f"{name}: {code}: {redact(str(e), 200)}"
            return GatewayError(category, msg)
        if "Timeout" in type(e).__name__:
            return GatewayError(C.timeout, f"{name}: request timed out")
        if type(e).__name__ in ("EndpointConnectionError", "ConnectionClosedError", "ConnectTimeoutError"):
            return GatewayError(C.provider_unavailable, f"{name}: cannot connect ({type(e).__name__})")
        return GatewayError(C.provider_error, f"{name}: {type(e).__name__}")

"""AWS Polly neural TTS with word speech marks (Arabic voices Hala and Zayd). Needs boto3 + AWS credentials, like Bedrock."""
import json
from typing import Any

from ..schemas import ErrorCategory as C, GatewayError
from .base import ProviderCall, ProviderReply, SpeechReply
from .bedrock import BedrockProvider


class PollyProvider(BedrockProvider):  # same credential check and error mapping
    name = "polly"

    def generate(self, call: ProviderCall, timeout: float) -> ProviderReply:
        raise GatewayError(C.unsupported_capability, "polly: speech only")

    def _get_client(self, timeout: float) -> Any:
        if self._client is None or self._timeout != timeout:
            import boto3
            from botocore.config import Config

            cfg = Config(read_timeout=timeout, connect_timeout=10, retries={"max_attempts": 1, "mode": "standard"})
            self._client, self._timeout = boto3.client("polly", region_name=self.region, config=cfg), timeout
        return self._client

    def speak(self, model: str, text: str, lang: str, voice: str, options: dict, timeout: float) -> SpeechReply:
        voice_id = options.get("voices", {}).get(f"{voice}_{lang}")
        if not voice_id:
            raise GatewayError(C.unsupported_capability, f"polly: no '{voice}' voice for '{lang}'")
        args = {"Text": text, "VoiceId": voice_id, "Engine": model}
        if lang in options.get("language_codes", {}):
            args["LanguageCode"] = options["language_codes"][lang]
        try:
            client = self._client if self._injected else self._get_client(timeout)
            audio = client.synthesize_speech(OutputFormat="mp3", **args)["AudioStream"].read()
            raw = client.synthesize_speech(OutputFormat="json", SpeechMarkTypes=["word"], **args)["AudioStream"].read().decode("utf-8")
        except Exception as e:
            raise self._classify(e, "polly")
        # Speech marks give UTF-8 *byte* offsets into the input; convert them to character offsets.
        data = text.encode("utf-8")
        to_char = lambda b: len(data[:b].decode("utf-8", "ignore"))  # noqa: E731
        words = [json.loads(line) for line in raw.splitlines() if line.strip()]
        marks = [{"start_ms": w["time"], "end_ms": words[i + 1]["time"] if i + 1 < len(words) else None,
                  "char_start": to_char(w["start"]), "char_end": to_char(w["end"])} for i, w in enumerate(words)]
        return SpeechReply(audio, "mp3", None, marks)

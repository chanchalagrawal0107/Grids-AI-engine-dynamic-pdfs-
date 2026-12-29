import os
import tempfile

# Must run before app.main is imported: its module-level app would otherwise create <repo>/data.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="grids-test-")
os.environ["GATEWAY_WARMUP"] = "0"  # the module-level app must not call a local model during tests

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.config import Settings  # noqa: E402
from app.main import create_app  # noqa: E402


@pytest.fixture
def settings(tmp_path):
    s = Settings()
    s.data_dir, s.db_path = tmp_path, tmp_path / "grids.db"
    return s


@pytest.fixture
def client(settings):
    return TestClient(create_app(settings))


# ---------------------------------------------------------------- gateway fakes

from app.auth import create_tenant  # noqa: E402
from app.db import connect, migrate  # noqa: E402
from app.gateway.providers.base import ProviderHealth, ProviderReply  # noqa: E402
from app.gateway.registry import Registry  # noqa: E402
from app.gateway.service import Gateway  # noqa: E402


class FakeProvider:
    """Scriptable provider: script[model] is a list of ProviderReply | Exception consumed per call."""

    def __init__(self, name, configured=True, models=None):
        self.name, self._configured, self.models = name, configured, models
        self.script: dict[str, list] = {}
        self.calls = []

    def configured(self):
        return (self._configured, "fake")

    def health(self):
        return ProviderHealth(self._configured, "fake", self.models, 1)

    def generate(self, call, timeout):
        self.calls.append(call)
        queue = self.script.get(call.model) or [ProviderReply(f"echo:{call.messages[-1].content}", 10, 5, "stop")]
        item = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(item, Exception):
            raise item
        return item


def make_registry(**gateway) -> Registry:
    return Registry.model_validate({
        "gateway": {"max_retries": 1, "max_fallbacks": 2, "retry_backoff_s": 0, "circuit_failures": 3, "circuit_open_s": 30, **gateway},
        "providers": {"a": {"priority": 1, "timeout_s": 5}, "b": {"priority": 2, "timeout_s": 5}},
        "models": [
            {"id": "a/main", "provider": "a", "model": "main", "capabilities": ["chat", "reasoning", "json"], "languages": ["ar", "en"], "default": True, "context_tokens": 4000},
            {"id": "a/small", "provider": "a", "model": "small", "capabilities": ["chat", "json"], "languages": ["en"], "context_tokens": 4000},
            {"id": "a/off", "provider": "a", "model": "off", "capabilities": ["chat"], "languages": ["ar", "en"], "status": "disabled"},
            {"id": "b/backup", "provider": "b", "model": "backup", "capabilities": ["chat", "json"], "languages": ["ar", "en"],
             "price_input_per_mtok": 1.0, "price_output_per_mtok": 2.0},
        ],
    })


@pytest.fixture
def fakes():
    return {"a": FakeProvider("a"), "b": FakeProvider("b")}


@pytest.fixture
def gw(fakes, settings):
    return Gateway(make_registry(), fakes, settings.db_path, sleep=lambda s: None)


@pytest.fixture
def ai_client(settings, gw):
    return TestClient(create_app(settings, gateway=gw), raise_server_exceptions=False)


@pytest.fixture
def tenant(settings):
    """Factory: tenant(name, override=False, providers=None) -> (tenant_id, auth headers)."""
    def make(name, override=False, providers=None):
        conn = connect(settings.db_path)
        migrate(conn)
        tid, key = create_tenant(conn, name)
        with conn:
            conn.execute("UPDATE tenants SET ai_allow_override = ?, ai_providers = ? WHERE id = ?", (int(override), providers, tid))
        conn.close()
        return tid, {"Authorization": f"Bearer {key}"}
    return make

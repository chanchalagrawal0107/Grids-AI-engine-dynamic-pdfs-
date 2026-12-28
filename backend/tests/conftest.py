import os
import tempfile

# Must run before app.main is imported: its module-level app would otherwise create <repo>/data.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="grids-test-")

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

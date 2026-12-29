"""Backend for the Playwright end-to-end tests: the real app with deterministic fake models (no GPU, no network).

  python tests/e2e_server.py <data_dir> <port>

Before serving, it creates a tenant (key written to <data_dir>/e2e-key.txt) and processes the demo textbook
(activities + knowledge) and the demo regulation (audience general, knowledge with explainers).
"""
import os
import shutil
import sys
from pathlib import Path

DATA = Path(sys.argv[1]).resolve()
PORT = int(sys.argv[2])
shutil.rmtree(DATA, ignore_errors=True)
DATA.mkdir(parents=True)
os.environ["DATA_DIR"] = str(DATA)  # before the app is imported
sys.path[:0] = [str(Path(__file__).parent), str(Path(__file__).parents[1])]

import uvicorn  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.auth import create_tenant  # noqa: E402
from app.config import Settings  # noqa: E402
from app.db import connect, migrate  # noqa: E402
from test_documents import BOOK  # noqa: E402
from test_matn import REGULATION, MatnFake  # noqa: E402
from test_studio import FakeVoice, make_app  # noqa: E402

os.environ["DATA_DIR"] = str(DATA)  # again: importing the test helpers loads conftest, which points DATA_DIR at a temp folder
settings = Settings()
app = make_app(settings, MatnFake(), FakeVoice())
conn = connect(settings.db_path)
migrate(conn)
_, key = create_tenant(conn, "e2e")
(DATA / "e2e-key.txt").write_text(key)
c, h = TestClient(app), {"Authorization": f"Bearer {key}"}
for pdf, form in ((BOOK, {"audience": "student", "outputs": "activities,knowledge"}), (REGULATION, {"audience": "general", "outputs": "knowledge"})):
    r = c.post("/v1/documents", files={"file": (pdf.name, pdf.read_bytes(), "application/pdf")}, data=form, headers=h)
    assert r.status_code == 202, r.text
    app.state.jobs.drain(300)
print(f"e2e backend ready on :{PORT} with {len(c.get('/v1/documents', headers=h).json()['documents'])} documents", flush=True)
uvicorn.run(app, host="127.0.0.1", port=PORT, log_level="warning")

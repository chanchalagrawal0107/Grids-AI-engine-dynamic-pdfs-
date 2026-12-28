"""Settings from environment variables, optionally loaded from <repo>/.env."""
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
VERSION = "0.1.0"


def _load_dotenv(path: Path) -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


_load_dotenv(ROOT / ".env")


class Settings:
    def __init__(self) -> None:
        data_dir = Path(os.environ.get("DATA_DIR", "data"))
        self.data_dir = data_dir if data_dir.is_absolute() else ROOT / data_dir
        self.db_path = self.data_dir / "grids.db"
        self.cors_origins = [o.strip() for o in os.environ.get("CORS_ORIGINS", "http://localhost:5173").split(",") if o.strip()]

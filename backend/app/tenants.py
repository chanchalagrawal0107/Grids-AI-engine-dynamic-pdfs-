"""CLI: python -m app.tenants create <name> | list"""
import sys

from .auth import create_tenant
from .config import Settings
from .db import connect, migrate


def main(argv: list[str]) -> int:
    conn = connect(Settings().db_path)
    migrate(conn)
    if argv[:1] == ["create"] and len(argv) == 2:
        tenant_id, key = create_tenant(conn, argv[1])
        print(f"tenant_id={tenant_id}\napi_key={key}\n(store the key now; it is not shown again)")
    elif argv == ["list"]:
        for r in conn.execute("SELECT id, name, created_at FROM tenants ORDER BY created_at"):
            print(r["id"], r["name"], r["created_at"])
    else:
        print(__doc__)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

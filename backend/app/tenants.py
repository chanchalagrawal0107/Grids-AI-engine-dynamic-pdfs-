"""CLI:
  python -m app.tenants create <name>
  python -m app.tenants list
  python -m app.tenants override <name> on|off          allow request-level model/provider overrides
  python -m app.tenants providers <name> all|ollama,openai,...   provider allow-list for routing and overrides
  python -m app.tenants budget <name> <usd|none> [<tokens|none>]  monthly hard caps (priced spend, tokens)
"""
import sys

from .auth import create_tenant
from .config import Settings
from .db import connect, migrate


def main(argv: list[str]) -> int:
    conn = connect(Settings().db_path)
    migrate(conn)
    cmd, args = (argv[0], argv[1:]) if argv else ("", [])
    if cmd == "create" and len(args) == 1:
        tenant_id, key = create_tenant(conn, args[0])
        print(f"tenant_id={tenant_id}\napi_key={key}\n(store the key now; it is not shown again)")
    elif cmd == "list" and not args:
        for r in conn.execute("SELECT id, name, ai_allow_override, ai_providers, created_at FROM tenants ORDER BY created_at"):
            print(r["id"], r["name"], f"override={'on' if r['ai_allow_override'] else 'off'}", f"providers={r['ai_providers'] or 'all'}", r["created_at"])
    elif cmd == "override" and len(args) == 2 and args[1] in ("on", "off"):
        return _update(conn, args[0], "ai_allow_override", int(args[1] == "on"))
    elif cmd == "providers" and len(args) == 2:
        value = None if args[1] == "all" else ",".join(p.strip() for p in args[1].split(",") if p.strip())
        return _update(conn, args[0], "ai_providers", value)
    elif cmd == "budget" and len(args) in (2, 3):
        usd = None if args[1] == "none" else float(args[1])
        code = _update(conn, args[0], "monthly_budget_usd", usd)
        if len(args) == 3 and not code:
            code = _update(conn, args[0], "monthly_token_quota", None if args[2] == "none" else int(args[2]))
        return code
    else:
        print(__doc__)
        return 2
    return 0


def _update(conn, name: str, column: str, value) -> int:
    with conn:
        n = conn.execute(f"UPDATE tenants SET {column} = ? WHERE name = ?", (value, name)).rowcount  # column is from a fixed set above
    print("updated" if n else f"no tenant named {name!r}")
    return 0 if n else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

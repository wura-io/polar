"""Validate checked-in environment templates without reading any runtime secrets."""

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
CONFIG = REPO / "server" / "polar" / "config.py"


def read() -> set[str]:
    tree = ast.parse(CONFIG.read_text())
    settings = next(
        (
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.ClassDef) and node.name == "Settings"
        ),
        None,
    )
    if settings is None:
        raise RuntimeError(f"No Settings class in {CONFIG}")
    fields = {
        f"POLAR_{statement.target.id}"
        for statement in settings.body
        if isinstance(statement, ast.AnnAssign)
        and isinstance(statement.target, ast.Name)
    }
    return fields


def main() -> int:
    fields = read()
    invalid: set[str] = set()
    for path in (
        ".env.template",
        "server/.env.template",
        "clients/apps/web/.env.template",
    ):
        template = (REPO / path).read_text()
        for name in re.findall(r"^([A-Z][A-Z0-9_]+)\s*=", template, flags=re.MULTILINE):
            if (
                name.startswith("POLAR_")
                and name not in fields
                and name not in {"POLAR_MINIO_USER", "POLAR_MINIO_PWD"}
            ):
                invalid.add(name)
            if name.startswith("NEXT_PUBLIC_") and re.search(
                r"SECRET|PASSWORD|PRIVATE_KEY|ACCESS_TOKEN|KMS", name
            ):
                invalid.add(name)
    for name in sorted(invalid):
        print(f"Unsupported or unsafe environment variable: {name}")
    return int(bool(invalid))


if __name__ == "__main__":
    raise SystemExit(main())

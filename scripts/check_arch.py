"""Architecture gate (hexagonal). Prints `arch check: ok` or each violation, exit 1.

Rules:
1. domain imports only the standard library and other domain modules.
2. application imports only the standard library, domain and application modules.
3. an infrastructure adapter never imports another adapter (shared helper `atomic` excepted);
   it may import the standard library, domain, application.ports and the MCP SDK (server only).
4. only main reads the environment (`os.environ`, `os.getenv`, `os.putenv`).
5. persistence imports only the standard library, domain, application.ports, persistence
   and the ORM/migration libraries SQLModel, SQLAlchemy and Alembic.
"""

from __future__ import annotations

import ast
import sys
from pathlib import Path

PACKAGE = Path(__file__).resolve().parent.parent / "src" / "mcp_server_template"
STDLIB = sys.stdlib_module_names
HELPERS = {"atomic"}
ORM_LIBRARIES = {"sqlmodel", "sqlalchemy", "alembic"}


def imports(tree: ast.Module, layer: str) -> list[str]:
    """Absolute module names, with relative imports resolved inside the package."""
    found: list[str] = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            found.extend(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level == 0:
                found.append(node.module or "")
            else:
                base = ["mcp_server_template", layer][: 3 - node.level]
                found.append(".".join([*base, *([node.module] if node.module else [])]))
    return found


def violations(path: Path) -> list[str]:
    layer = path.relative_to(PACKAGE).parts[0] if path.parent != PACKAGE else ""
    source = path.read_text(encoding="utf-8")
    tree = ast.parse(source)
    problems: list[str] = []
    name = path.relative_to(PACKAGE.parent)
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom) and node.level:
            problems.append(f"{name}:{node.lineno}: relative import (use mcp_server_template.*)")
    if layer != "main" and ("os.environ" in source or "getenv" in source or "putenv" in source):
        problems.append(f"{name}: reads the environment outside main")
    for module in imports(tree, layer):
        top = module.split(".")[0]
        if top in STDLIB or module == "__future__":
            continue
        inside = module.startswith("mcp_server_template.")
        target = module.split(".")[1] if inside else ""
        if layer == "domain" and target != "domain":
            problems.append(f"{name}: domain imports {module}")
        elif layer == "application" and target not in ("domain", "application"):
            problems.append(f"{name}: application imports {module}")
        elif layer == "infrastructure":
            if inside and target == "infrastructure":
                adapter = module.split(".")[2] if module.count(".") >= 2 else ""
                if adapter not in HELPERS:
                    problems.append(f"{name}: adapter imports adapter {module}")
            elif (
                inside
                and target == "application"
                and module != "mcp_server_template.application.ports"
            ):
                if path.stem != "server":
                    problems.append(f"{name}: adapter imports {module}")
            elif not inside and (top != "mcp" or path.stem != "server"):
                problems.append(f"{name}: adapter imports third-party {module}")
        elif layer == "persistence":
            if inside:
                if target not in ("domain", "persistence") and module != (
                    "mcp_server_template.application.ports"
                ):
                    problems.append(f"{name}: persistence imports {module}")
            elif top not in ORM_LIBRARIES:
                problems.append(f"{name}: persistence imports third-party {module}")
    return problems


def main() -> int:
    problems = [p for path in sorted(PACKAGE.rglob("*.py")) for p in violations(path)]
    for problem in problems:
        print(problem)
    if problems:
        return 1
    print("arch check: ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())

#!/usr/bin/env bash
set -euo pipefail

BIN_DIR=""
if [[ -x ".venv/bin/python" ]]; then
  BIN_DIR=".venv/bin/"
fi

TARGETS=(
  app/shared
  app/features
  app/services/matching
  app/main.py
  tests/test_p1_health.py
  tests/test_p1_auth.py
  tests/test_p1_units.py
  tests/test_p1_quota.py
  tests/test_p1_admin_billing.py
  tests/test_p1_schema.py
)

"${BIN_DIR}ruff" check "${TARGETS[@]}"
"${BIN_DIR}python" -c '
import ast, pathlib, sys, tokenize
targets = [
    *pathlib.Path("app/shared").rglob("*.py"),
    *pathlib.Path("app/features").rglob("*.py"),
    pathlib.Path("app/main.py"),
    *sorted(pathlib.Path("tests").glob("test_p1_*.py")),
]
bad = []
for p in targets:
    with tokenize.open(p) as f:
        for tok in tokenize.generate_tokens(f.readline):
            if tok.type == tokenize.COMMENT:
                bad.append(f"{p}:{tok.start[0]} comment")
    tree = ast.parse(p.read_text(), filename=str(p))
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and ast.get_docstring(node, clean=False) is not None:
            bad.append(f"{p}:{node.lineno} docstring")
if bad:
    print("\n".join(bad))
    sys.exit(1)
'
"${BIN_DIR}mypy" --follow-imports=silent "${TARGETS[@]}"
"${BIN_DIR}pytest" -q

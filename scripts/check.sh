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
  app/services/universities
  app/main.py
  tests/test_p1_health.py
  tests/test_p1_reliability.py
  tests/test_p1_universities.py
  tests/test_p1_geocode_and_property_patch.py
  tests/test_p1_auth.py
  tests/test_p1_units.py
  tests/test_p1_quota.py
  tests/test_p1_admin_billing.py
  tests/test_p1_schema.py
)

"${BIN_DIR}ruff" check "${TARGETS[@]}"
"${BIN_DIR}mypy" --follow-imports=silent "${TARGETS[@]}"
"${BIN_DIR}pytest" -q

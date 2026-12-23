#!/usr/bin/env bash
set -euo pipefail

# Local quality gate to run before commit/push.
REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

ALLOW_REDUCED_COVERAGE="${BLUESKY_PREFLIGHT_ALLOW_REDUCED_COVERAGE:-false}"

fail_with_install_hint() {
  local dependency="$1"
  local install_hint="$2"
  echo "ERROR: Missing dependency: ${dependency}"
  echo "Install hint: ${install_hint}"
  exit 1
}

PYTHON_BIN="$REPO_ROOT/.venv/bin/python"
if [[ -x "$PYTHON_BIN" ]]; then
  PYTHON=("$PYTHON_BIN")
elif command -v python3 >/dev/null 2>&1; then
  PYTHON=(python3)
else
  fail_with_install_hint "python3" "brew install python"
fi

# Required modules for preflight. If these are missing, fail with a direct
# install hint so local validation is not silently weakened.
if ! "${PYTHON[@]}" -m ruff --version >/dev/null 2>&1; then
  fail_with_install_hint "ruff (Python module)" "${PYTHON[*]} -m pip install ruff"
fi

if ! "${PYTHON[@]}" -m pytest --version >/dev/null 2>&1; then
  fail_with_install_hint "pytest (Python module)" "${PYTHON[*]} -m pip install pytest"
fi

if ! "${PYTHON[@]}" -c "import thejokebot" >/dev/null 2>&1; then
  fail_with_install_hint \
    "editable thejokebot package" \
    "${PYTHON[*]} -m pip install --no-deps --no-build-isolation --editable ."
fi

echo "==> Ruff lint"
"${PYTHON[@]}" -m ruff check .

echo "==> Ruff format check"
"${PYTHON[@]}" -m ruff format --check .

"$REPO_ROOT/scripts/check-python-types.sh"

"$REPO_ROOT/scripts/lint-workflows.sh"

echo "==> Unit tests"
"${PYTHON[@]}" -m pytest tests/ -v --tb=short \
  --cov=. \
  --cov-report=term \
  --cov-report=xml:coverage.xml \
  --cov-fail-under=90

echo "==> Changed executable Python coverage"
"${PYTHON[@]}" scripts/check_changed_coverage.py \
  --base "${BLUESKY_COVERAGE_BASE:-HEAD}" \
  --minimum 95

if command -v codeql >/dev/null 2>&1; then
  CODEQL_TMP="$REPO_ROOT/.agent-tmp/codeql-local"
  CODEQL_SUITE="codeql/python-queries:codeql-suites/python-security-and-quality.qls"
  CODEQL_CONFIG="$REPO_ROOT/.github/codeql/codeql-config.yml"
  mkdir -p "$CODEQL_TMP"

  echo "==> CodeQL query pack check"
  if ! codeql resolve queries "$CODEQL_SUITE" >/dev/null 2>&1; then
    echo "CodeQL query pack missing locally; attempting download..."
    if ! codeql pack download codeql/python-queries; then
      fail_with_install_hint \
        "CodeQL Python query pack" \
        "codeql pack download codeql/python-queries"
    fi
  fi

  echo "==> CodeQL database create"
  codeql database create "$CODEQL_TMP/db" \
    --language=python \
    --source-root "$REPO_ROOT" \
    --codescanning-config "$CODEQL_CONFIG" \
    --overwrite

  echo "==> CodeQL analyse (python-security-and-quality)"
  codeql database analyze "$CODEQL_TMP/db" \
    "$CODEQL_SUITE" \
    --format=sarif-latest \
    --output "$CODEQL_TMP/results.sarif"

  echo "CodeQL SARIF written to: $CODEQL_TMP/results.sarif"
else
  if [[ "$ALLOW_REDUCED_COVERAGE" == "true" ]]; then
    echo "WARNING: Missing dependency: codeql"
    echo "Install hint: brew install codeql"
    echo "Continuing with reduced coverage because BLUESKY_PREFLIGHT_ALLOW_REDUCED_COVERAGE=true"
    echo "Local preflight checks passed with reduced coverage."
  else
    fail_with_install_hint \
      "codeql" \
      "brew install codeql (or set BLUESKY_PREFLIGHT_ALLOW_REDUCED_COVERAGE=true to bypass temporarily)"
  fi
fi

echo "==> SonarQube Cloud preflight"
"${PYTHON[@]}" scripts/preflight_sonar.py

if [[ "$ALLOW_REDUCED_COVERAGE" == "true" ]] && ! command -v codeql >/dev/null 2>&1; then
  echo "Reduced-coverage mode was used. Re-enable full coverage by installing CodeQL and unsetting BLUESKY_PREFLIGHT_ALLOW_REDUCED_COVERAGE."
else
  echo "Local preflight checks passed with full coverage."
fi

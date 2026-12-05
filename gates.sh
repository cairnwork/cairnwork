uv sync --locked -q
echo "== ruff"; uv run ruff check . | tail -1; uv run ruff format --check . | tail -1
echo "== lint-imports"; uv run lint-imports 2>&1 | tail -1
echo "== size"; uv run python scripts/check_size.py > size.out 2>&1; echo "size rc=$?"; tail -3 size.out
echo "== pyright"; uvx --from pyright==1.1.414 pyright --pythonpath .venv/bin/python src tests/test_stdlib_alias_2093_unresolved.py tests/test_stdlib_alias_2049_attack4.py 2>&1 | tail -1
echo "== pytest"; CAIRNWORK_REQUIRE_SANDBOX=1 uv run pytest -q -p no:cacheprovider -n 6 -m "not verifier_account" > pytest.log 2>&1; echo "pytest rc=$?"; grep -E '^FAILED|^ERROR' pytest.log | head -40; tail -1 pytest.log

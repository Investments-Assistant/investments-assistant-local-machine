#!/usr/bin/env bash
# A fresh container is the only selectable database. Ignore inherited application URLs.
set -euo pipefail
cd "$(dirname "$0")/.."
umask 077
export ENVIRONMENT=development LIVE_TRADING_ENABLED=false
export TEST_DATABASE_DISPOSABLE_TOKEN="$(openssl rand -hex 24)"
export LD_LIBRARY_PATH="$PWD/.qa/browser-libs/usr/lib/x86_64-linux-gnu:${LD_LIBRARY_PATH:-}"
export COVERAGE_FILE="$PWD/.qa/.coverage"
mkdir -p .qa
password=$(openssl rand -hex 20)
pg=$(docker run --pull never --rm -d -p 127.0.0.1::5432 -e POSTGRES_DB=test_goal \
    -e POSTGRES_PASSWORD="$password" postgres:16-alpine@sha256:721873c34ceb9f8d8fc265984940dc982404c105f19ad51be9fdc5970a6080ea)
trap 'docker rm -f "$pg" >/dev/null' EXIT
port=$(docker port "$pg" 5432/tcp | sed -n 's/^127\.0\.0\.1://p')
[[ $port =~ ^[0-9]+$ ]]
export TEST_DATABASE_URL="postgresql+asyncpg://postgres:$password@127.0.0.1:$port/test_goal"
export DATABASE_URL="$TEST_DATABASE_URL"
sql() { docker exec "$pg" psql -U postgres -d test_goal -At -v ON_ERROR_STOP=1 -c "$1"; }
for attempt in {1..100}; do
    if docker exec "$pg" pg_isready -h 127.0.0.1 -U postgres -d test_goal >/dev/null; then break; fi
    sleep .2
done
sql "CREATE TABLE ia_disposable_marker(token text NOT NULL); INSERT INTO ia_disposable_marker VALUES ('$TEST_DATABASE_DISPOSABLE_TOKEN')" >/dev/null
[[ $(sql "SELECT current_database() || '|' || token FROM public.ia_disposable_marker") == "test_goal|$TEST_DATABASE_DISPOSABLE_TOKEN" ]]
poetry run alembic upgrade head
if (($#)); then
    case "$1" in
      browser) poetry run python scripts/verify_browser.py ;;
      home-smoke|home-soak)
          out=$(mktemp -d .qa/home-observation.XXXXXXXX)
          printf 'Observation evidence in %s\n' "$out"
          if [[ "$1" == home-soak ]]; then
              args=(--hours 24 --interval 30 --restart-every 900 --model models/qwen2.5-1.5b-instruct-q4_k_m.gguf)
          else
              args=(--hours 0.01 --interval 4 --restart-every 15)
          fi
          cat /proc/sys/kernel/random/boot_id > "$out/boot-id"
          result=0
          poetry run python scripts/soak_acceptance.py --output "$out/run" "${args[@]}" \
              > "$out/runner.log" 2>&1 || result=$?
          printf '%d\n' "$result" > "$out/exit-code"
          tail -10 "$out/runner.log"
          exit "$result"
          ;;
      household) poetry run python scripts/measure_household.py ;;
      latency) poetry run python scripts/measure_events.py ;;
      shadow) shift; poetry run python scripts/shadow_observation.py "$@" ;;
      *) poetry run pytest -q "$@" ;;
    esac
    exit
fi
poetry run ruff check --no-fix src scripts tests migrations
poetry run pytest -q --cov=src --cov-branch --cov-report= --junitxml=.qa/pytest.xml
browser_coverage=$(mktemp -d .qa/browser.XXXXXX)
COVERAGE_FILE="$PWD/$browser_coverage/.coverage" poetry run coverage run --branch --rcfile=config/coverage-browser.ini scripts/verify_browser.py
poetry run coverage combine --append --keep "$browser_coverage"
poetry run coverage json -o .qa/coverage.json
poetry run python -c "import json; d=json.load(open('.qa/coverage.json'))['totals']; print(d); print('Line %.2f%%, branch %.2f%%' % (100*d['covered_lines']/d['num_statements'],100*d['covered_branches']/d['num_branches']))"

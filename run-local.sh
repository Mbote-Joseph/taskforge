#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
taskforge_root="$(pwd)"
taskforge_python="${PYTHON_BIN:-python3}"
taskforge_pids=()

cleanup() {
  if [ "${#taskforge_pids[@]}" -gt 0 ]; then
    kill "${taskforge_pids[@]}" 2>/dev/null || true
    wait "${taskforge_pids[@]}" 2>/dev/null || true
  fi
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

for dependency in "$taskforge_python" node npm pandoc; do
  if ! command -v "$dependency" >/dev/null 2>&1; then
    printf 'Missing prerequisite: %s\n' "$dependency" >&2
    exit 1
  fi
done

if [ ! -x backend/.venv/bin/python ]; then
  "$taskforge_python" -m venv backend/.venv
fi
backend/.venv/bin/python -m pip install --disable-pip-version-check -r backend/requirements.txt
if [ ! -x frontend/node_modules/.bin/ng ]; then
  npm --prefix frontend ci --no-audit --no-fund
fi

(
  cd "$taskforge_root/backend"
  .venv/bin/python manage.py migrate --noinput
)
(
  cd "$taskforge_root/backend"
  exec .venv/bin/python manage.py runserver 127.0.0.1:8000 --noreload
) &
taskforge_pids+=("$!")
(
  cd "$taskforge_root/backend"
  exec .venv/bin/python manage.py runworker --concurrency "${TASKFORGE_CONCURRENCY:-3}"
) &
taskforge_pids+=("$!")
(
  cd "$taskforge_root/frontend"
  exec ./node_modules/.bin/ng serve --host 127.0.0.1
) &
taskforge_pids+=("$!")

printf '\nOpen http://127.0.0.1:4200 when Angular is ready. Press Ctrl+C to stop.\n\n'
while kill -0 "${taskforge_pids[0]}" "${taskforge_pids[1]}" "${taskforge_pids[2]}" 2>/dev/null; do
  sleep 1
done
printf 'A Taskforge process exited. See its output above.\n' >&2
exit 1

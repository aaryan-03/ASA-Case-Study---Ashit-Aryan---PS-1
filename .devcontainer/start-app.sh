#!/usr/bin/env bash
set -euo pipefail

health_url=http://127.0.0.1:8501/_stcore/health
pid_file=/tmp/ap-intelligence-streamlit.pid

if [[ -f "$pid_file" ]]; then
  read -r app_pid < "$pid_file"
  if [[ "$app_pid" =~ ^[0-9]+$ ]] && kill -0 "$app_pid" 2>/dev/null; then
    process_args=$(ps -p "$app_pid" -o args= 2>/dev/null || true)
    if [[ "$process_args" == *".venv/bin/python -m streamlit run app.py"* ]]; then
      kill "$app_pid"
      for _ in $(seq 1 10); do
        if ! kill -0 "$app_pid" 2>/dev/null; then
          break
        fi
        sleep 1
      done
      for _ in $(seq 1 10); do
        if ! curl --fail --silent "$health_url" >/dev/null; then
          break
        fi
        sleep 1
      done
    fi
  fi
  rm -f "$pid_file"
fi

if curl --fail --silent "$health_url" >/dev/null; then
  exit 0
fi

nohup .venv/bin/python -m streamlit run app.py \
  --server.address=0.0.0.0 \
  --server.port=8501 \
  --server.headless=true \
  >/tmp/ap-intelligence-streamlit.log 2>&1 </dev/null &
echo "$!" > "$pid_file"

for _ in $(seq 1 30); do
  if curl --fail --silent "$health_url" >/dev/null; then
    echo "AP Intelligence is ready on port 8501."
    exit 0
  fi
  sleep 1
done

cat /tmp/ap-intelligence-streamlit.log
echo "AP Intelligence did not start successfully." >&2
exit 1

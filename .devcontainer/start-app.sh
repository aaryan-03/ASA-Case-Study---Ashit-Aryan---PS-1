#!/usr/bin/env bash
set -euo pipefail

if curl --fail --silent http://127.0.0.1:8501/_stcore/health >/dev/null; then
  exit 0
fi

nohup .venv/bin/python -m streamlit run app.py \
  --server.address=0.0.0.0 \
  --server.port=8501 \
  --server.headless=true \
  >/tmp/ap-intelligence-streamlit.log 2>&1 </dev/null &

for _ in $(seq 1 30); do
  if curl --fail --silent http://127.0.0.1:8501/_stcore/health >/dev/null; then
    echo "AP Intelligence is ready on port 8501."
    exit 0
  fi
  sleep 1
done

cat /tmp/ap-intelligence-streamlit.log
echo "AP Intelligence did not start successfully." >&2
exit 1

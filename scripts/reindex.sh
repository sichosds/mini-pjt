#!/usr/bin/env sh
# 지식 문서(사내 위키 .md)를 RAG 에 최신으로 반영합니다. 서버를 재시작하지 않아도 됩니다.
# 사용: sh scripts/reindex.sh   (실행 권한을 주면 ./scripts/reindex.sh)
cd "$(dirname "$0")/.." || exit 1
if [ -x ".venv/bin/python" ]; then
    PY=".venv/bin/python"
elif [ -x ".venv/Scripts/python.exe" ]; then
    PY=".venv/Scripts/python.exe"
else
    PY="python3"
fi
PYTHONIOENCODING=utf-8 exec "$PY" -X utf8 -W ignore scripts/reindex.py "$@"

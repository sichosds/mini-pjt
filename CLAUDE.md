# 프로젝트 규칙 (CLAUDE.md)

> 어떻게 만드는가를 적는 문서입니다. 무엇을 왜 만드는가는 @SERVICE.md 가 기준(SSOT)입니다.
> 두 문서가 충돌하면 SERVICE.md 를 따르고, 이 문서를 고칩니다.
> 참고 자료(과거 실습 요약·함정 모음)는 @Docs/PREP_NOTES.md (로컬 전용: `Docs/` 는 .gitignore 라 제출 레포에는 없다).

## 기술 스택 (고정 — 임의 변경 금지)
- Python, LangChain, LangGraph (검증 환경: Python 3.14, langchain 1.5, langgraph 1.2)
- LLM(기본값): Amazon Bedrock `ChatBedrockConverse(model="us.anthropic.claude-sonnet-4-5-20250929-v1:0", region_name="us-east-1")`. 사내 환경으로 옮길 때는 코드 수정 없이 `.env` 의 `LLM_PROVIDER`(`openai` = OpenAI 호환 API)·`LLM_MODEL`·`LLM_ENDPOINT_URL` 로 바꾼다(`src/core/llm.py` 한 곳에서만 모델을 만든다).
- 임베딩(기본값): `BedrockEmbeddings(model_id="amazon.titan-embed-text-v2:0", region_name="us-east-1")` (1024차원). 인자명이 LLM 은 `model`, 임베딩은 `model_id` 로 다르다. `EMBED_PROVIDER`·`EMBED_MODEL` 로 교체 가능하며 모델이 바뀌면 컬렉션 이름이 달라진다.
- 벡터DB: Chroma, 기본 `persist_directory="./chroma_db"`(프로젝트 루트 기준, `CHROMA_DIR` 로 변경), 컬렉션 `review_knowledge`. 지식 문서 폴더는 기본 `./data`(`KNOWLEDGE_DIR`).
- 코드 소스(git)는 `GIT_ALLOWED_HOSTS`·`GIT_AUTH_MODE`·`GIT_TOKEN` 으로 github.com 외 사내 git(GitHub Enterprise 등)으로 전환한다. 접속 로그·리뷰 .md 보관은 SERVICE.md 정책 10(`ACCESS_LOG_ENABLED`·`REVIEW_ARCHIVE`).
- Agent 생성은 `from langchain.agents import create_agent` 를 쓴다. 구 API `langgraph.prebuilt.create_react_agent` 는 쓰지 않는다.
- 멀티 에이전트가 필요하면 `langgraph_supervisor.create_supervisor`. 서브에이전트에는 반드시 `name=` 을 준다.
- API 서버: FastAPI + uvicorn. MCP 는 `fastmcp`(서버) + `langchain_mcp_adapters`(클라이언트), 전송은 stdio.
- 평가: RAGAS(context_recall, context_precision, faithfulness, answer_relevancy) + LLM-as-Judge.

## 폴더 구조 (제출 규약. 바꾸지 않는다)
```
src/agent.py        메인 에이전트 그래프
src/tools.py        도메인 도구
src/retriever.py    RAG 파이프라인 (청킹·임베딩·검색)
src/api.py          FastAPI 진입점 (POST /query)
src/guards.py       입력·출력 가드레일 (비밀 값 마스킹·프롬프트 인젝션)
src/tracing.py      trace 수집 (콜백 → trace 리스트)
src/core/           공통 설정·모델·스키마 (settings.py, llm.py, schemas.py)
src/code_source/    코드 소스 (diffs.py: diff 파싱·적용, workspace.py: 읽기 전용 작업공간)
src/chat/           후속 질문 (followup.py, chat_guards.py, review_store.py)
src/ops/            운영 (access_log.py: 접속 로그·보관, access_report.py: 접속 로그 리포트(HTML), md_view.py: 보관 .md 렌더링, limits.py: 본문 크기·IP별 분당 요청 제한, doctor.py: 설정 점검 `python -m src.ops.doctor`, knowledge_lint.py: 지식 문서 점검, rule_ids.py: 규칙 ID 자동 부여, rule_usage.py: 규칙 사용 현황(보관 리뷰·평가 결과의 인용 집계))
scripts/            운영 실행기 (reindex.bat·reindex.sh·reindex.py: 지식 문서 RAG 최신화, 서버 재시작 불필요. lint_knowledge.py: 지식 문서 점검·미리보기, search_probe.py·.bat: 검색 확인, access_report.py·.bat: 접속 로그 리포트(로컬 HTML, 웹 노출 없음), assign_rule_ids.py: 규칙 ID 자동 부여, rule_usage.py·.bat: 규칙 사용 현황)
frontend/           브라우저 화면 (index·diff·result 3페이지, 정적 ES 모듈. vendor/ 와 THIRD_PARTY_NOTICES: 서드파티 라이브러리와 고지)
data/               사용한 문서와 데이터 (더미면 "교육용 더미 데이터입니다" 명시. leave-approval-api.bundle: 토큰 없이 재현하는 대상 레포 사본)
demo/               시연용 폴더 생성기 (make_demo_repo.py → demo/work, work 는 커밋하지 않는다)
evaluation/         test_queries.csv, run_eval.py, round1_report.md, round2_report.md,
                    test_guardrails.py(가드레일 단위 테스트), scenarios/(diff·정답지·scenarios.json), results/(보고서가 인용하는 결과 JSON),
                    make_scenario.py(실제 커밋에서 호출부 누락 시나리오 초안 생성 → scenarios/generated/, 커밋하지 않는다)
SERVICE.md  README.md  requirements.txt  .env.example
```

## 주고받는 형식 (제출 규약)
- `POST /query`, 요청 본문 `{"question": "..."}`
- 응답 `{"answer": str, "contexts": [{"doc_id": str, "text": str}], "trace": [{"step": str, "input": str, "output": str}]}` — 세 키를 항상 모두 돌려준다. 비어 있어도 키는 유지한다.
- 한글이 깨지지 않게 응답 헤더 `charset=utf-8` 을 명시한다.
- 요청 필드는 `question` 하나만 쓴다. 리뷰 대상 정보는 `question` 문자열 안에 "메타 헤더(`repo_url:`, `head_sha:`) + 빈 줄 + diff 텍스트" 로 담고, 서버가 파싱한다. 필드를 추가하지 않는다.

## 코드 규칙
- 파일 하나에 한 가지 역할만 둔다.
- 함수와 도구에는 한국어 docstring 을 쓴다. 도구 docstring 에는 "언제 쓰고 언제 쓰지 말지"를 적는다.
- 비밀 값은 `.env` 에서 읽고 코드에 적지 않는다. `.env` 는 커밋하지 않는다.
- 모듈 최상단에서 모델·벡터DB 를 만들지 않는다. 함수 안에서 만들고 `llm=None` 으로 주입 가능하게 둔다.
- 경로는 `Path(__file__)` 기준으로 잡는다. 실행 위치(cwd)에 의존하지 않는다.
- 파일을 읽을 때는 `encoding="utf-8"` 을 명시한다(Windows cp949 방지). 콘솔 출력이 필요하면 `PYTHONIOENCODING=utf-8`.
- `ChatBedrockConverse` 의 `.content` 는 블록 리스트일 수 있다. 텍스트 추출은 공용 `get_text()` 한 곳에서만 한다(복붙 금지).
- 도구는 예외를 던지기보다 "다음 행동을 안내하는 문자열"을 반환한다. 존재하지 않는 값은 지어내지 않는다.
- 답변은 도구·검색으로 조회한 결과만 근거로 한다. 근거가 없으면 모른다고 답하고 대체 채널을 안내한다.
- 로그·trace·응답에 비밀 값(키·토큰·비밀번호)이 원문으로 남지 않게 마스킹한 뒤 기록한다. 개인정보(PII) 마스킹은 범위 밖이다(SERVICE.md §4).

## 평가 규칙
- 기준을 먼저 만든다: `evaluation/test_queries.csv` 를 코드보다 먼저 쓴다.
- 스키마(7컬럼): `id,category,input,expected_traits,forbidden,expected_tools,note`
  - category: positive / negative / edge / guardrail. 권장 비율 40 / 20 / 25 / 15, 최소 10건(권장 15~20).
  - 필드 안 구분자는 세미콜론(`;`). 쉼표 금지. 여러 줄이면 큰따옴표로 감싼다. UTF-8(BOM) 로 저장.
  - 이 프로젝트의 `input`: `@scenarios/Sxx.diff` 는 `run_eval.py` 가 `evaluation/scenarios/scenarios.json` 의 `repo_url`·`head_sha`(시나리오별 값이 있으면 그 값, 예: S18)와 diff 파일을 합쳐 "메타 헤더 + 빈 줄 + diff" 문자열로 조립한 뒤 `question` 에 넣는다. `@` 로 시작하지 않으면 그 문자열이 그대로 `question` 이다(S11). 정답지는 `evaluation/scenarios/answer_key.md`.
  - `note` 의 "통과 기준 N건 중 M건"은 그 문항에서 심어 둔 문제를 몇 개 짚어야 통과인지다. `forbidden` 은 answer·contexts·trace 어디에도 나오면 안 되는 문자열 또는 표현이다.
- 개선 루프는 한 번에 하나만 고친다: 채점 → 실패 1건 선택 → 원인 진단(모델 답변 vs 판정 기준) → 한 가지만 수정 → 재채점. 최대 3회 반복 후 멈추고 무엇을 고쳤는지 정리한다.
- 통과한 문항은 지우지 않는다(회귀 방지). 점수가 올라도 평가셋 밖 질문을 몇 개 직접 던져 과적합을 확인한다.
- 라운드별 결과는 `evaluation/round1_report.md`(Day 9), `round2_report.md`(Day 10, 개선폭 명시)에 저장한다.
- LLM 은 확률적이다. 같은 문항을 여러 번 돌려 경향을 본다.
- 시나리오는 대상 레포의 HEAD SHA 에 묶인다. 대상 레포를 다시 push 해 SHA 가 바뀌면 `evaluation/scenarios/scenarios.json` 의 `head_sha` 와 `data/leave-approval-api.bundle` 을 함께 갱신한다.

## 작업 방식
- 코드 작성 전에 Plan 으로 계획(파일별 내용)을 먼저 보여주고 승인받는다.
- 요청에는 항상 @파일을 지목한다. 요청 형식: [참조] [요청] [조건] [확인](만든 뒤 직접 실행해 결과를 보여줄 것).
- 한 바퀴(기능 1개)마다 변경을 확인하고 git 으로 커밋한다.
- 제출 형태는 PDF 규약을 따른다: `mini-pjt_{이름}/` 구조, public repo push + Google Form(훈련 레포의 `miniprj/` 규약은 따르지 않는다).

## 하지 말 것
- 요청하지 않은 파일을 새로 만들지 않는다.
- 기존 파일을 통째로 다시 쓰지 않는다. 바뀐 부분만 고친다.
- 평가셋 문항에만 맞춘 하드코딩을 하지 않는다(질문 문자열 매칭으로 답을 내는 행위 금지).
- 승인 없이 외부 사이트에 접속하거나 패키지를 임의로 추가 설치하지 않는다. 의존성은 `requirements.txt` 에 반영한다.
- `Docs/` 는 커밋하지 않는다(.gitignore. PDF 원본·발표 초안·PREP_NOTES 포함).

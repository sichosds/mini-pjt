# 프로젝트 규칙 (CLAUDE.md)

> 어떻게 만드는가를 적는 문서입니다. 무엇을 왜 만드는가는 @SERVICE.md 가 기준(SSOT)입니다.
> 두 문서가 충돌하면 SERVICE.md 를 따르고, 이 문서를 고칩니다.
> 참고 자료(과거 실습 요약·함정 모음)는 @Docs/PREP_NOTES.md.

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
src/ops/            운영 (access_log.py: 접속 로그·보관, limits.py: 본문 크기·IP별 분당 요청 제한, doctor.py: 설정 점검 `python -m src.ops.doctor`)
scripts/            운영 실행기 (reindex.bat·reindex.sh·reindex.py: 지식 문서 RAG 최신화, 서버 재시작 불필요)
data/               사용한 문서와 데이터 (더미면 "교육용 더미 데이터입니다" 명시)
evaluation/         test_queries.csv, run_eval.py, round1_report.md, round2_report.md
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

## 작업 방식
- 코드 작성 전에 Plan 으로 계획(파일별 내용)을 먼저 보여주고 승인받는다.
- 요청에는 항상 @파일을 지목한다. 요청 형식: [참조] [요청] [조건] [확인](만든 뒤 직접 실행해 결과를 보여줄 것).
- 한 바퀴(기능 1개)마다 변경을 확인하고 git 으로 커밋한다.

## 하지 말 것
- 요청하지 않은 파일을 새로 만들지 않는다.
- 기존 파일을 통째로 다시 쓰지 않는다. 바뀐 부분만 고친다.
- 평가셋 문항에만 맞춘 하드코딩을 하지 않는다(질문 문자열 매칭으로 답을 내는 행위 금지).
- 승인 없이 외부 사이트에 접속하거나 패키지를 임의로 추가 설치하지 않는다. 의존성은 `requirements.txt` 에 반영한다.
- `Docs/` 의 PDF 는 커밋하지 않는다(.gitignore).

## 미결정 (Day 8 오전에 확정 후 이 섹션을 지운다)
- (확정) 도메인: 코드 리뷰·변경 영향평가 Agent. 도구 3개(retrieve_docs, read_file, grep_code). 상세는 @SERVICE.md
- 적용할 패턴 6개 이상 (필수: LCEL 구조화 출력, RAG, Trace, 평가) — 미정
- 조사 필요: isomorphic-git 대형 레포 성능·`.gitignore`·바이너리, 프론트 기술 스택(Chrome/Edge 한정), 60분 동기 응답의 연결 유지 방안
- (결정 2026-12-09) 비공개 레포 인증은 서버 공용 읽기 전용 토큰(`.env`). 대상은 가상 제품 "사내 신청·결재 API" 레포(비공개, 사용자가 GitHub 에 생성). 30개 초과 diff 도 처리(상한은 응답 60분). 상세는 @SERVICE.md
- (결정 2026-12-09, SERVICE.md 검토) 코드 소스는 비공개 GitHub(토큰)와 로컬 경로 두 가지이며 제출물에 더미 제품 레포 사본을 넣어 토큰 없이 재현한다. 가드레일 정책 4·6·7 은 `evaluation/test_guardrails.py` 단위 테스트로 검증한다. PII 마스킹은 범위 밖. 개선 목표 +10%p·RAGAS faithfulness 0.8·context_recall 0.7(제안값, 1차 후 조정).
- (작성 완료 2026-12-09) 대상 레포 `leave-approval-api`(로컬 `C:\Users\SDS\Desktop\leave-approval-api`, 커밋 6개, `unittest` 51개 통과, HEAD `c42ac30`, 2026-12-09 비공개 GitHub `sichosds/leave-approval-api` 에 push 완료·원격 HEAD 일치 확인), RAG 더미 문서 `data/`(규칙 ID 42개), 평가 시나리오 `evaluation/scenarios/`(diff 18개 + `answer_key.md` + `scenarios.json`, 심어 둔 문제 22건). 시나리오는 HEAD SHA 에 묶인다. push 후 SHA 가 다르면 `scenarios.json` 의 `head_sha` 를 고친다(이번 push 는 SHA 가 같아 수정 없음, `repo_url` 채움). 서버용 읽기 전용 토큰(fine-grained, `.env` 의 `GITHUB_READ_TOKEN`, 레포 1개·Contents Read-only)은 2026-12-09 시험으로 확인: 토큰만으로 main HEAD 조회·SHA fetch(54개 파일) 성공, push 거부, 접근 가능 레포 1개. 만료 2027-01-08(약 30일) — README "남은 한계"에 갱신 필요를 적는다. 로컬 `gh` CLI 2.106.1 은 winget 으로 설치, `sichosds` 로그인됨(PATH 갱신 전에는 전체 경로 `C:\Program Files\GitHub CLI\gh.exe`).
- (시험 확인 2026-12-09) diff 적용: 프론트가 만드는 표기에는 `new file mode`·`deleted file mode` 줄이 없어 `git apply` 가 새 파일을 만들지 못한다(`dev/null: No such file`, 재현). 줄을 추가하면 통과하고, GNU `patch -p1` 은 지금 표기로도 적용된다. 구현 시 프론트가 mode 줄을 넣거나 서버가 `patch`·자체 적용기를 쓴다. 바이너리 변경은 diff 에 내용이 없어 서버 작업공간에 반영되지 않는다.
- (결정, 시험 확인 2026-12-09) HTTPS 는 쓰지 않는다. 폴더 읽기는 "폴더 소스" 한 겹 뒤에 두 구현을 둔다: 보안 컨텍스트(localhost)면 `showDirectoryPicker({mode:"read"})`, 사내 http 면 폴더 끌어다 놓기(`webkitGetAsEntry`, 기본)와 `<input type="file" webkitdirectory>`(예비). 두 방식 모두 http 에서 `.git`(HEAD·config·objects·pack 포함 93개)과 숨김 파일이 읽히고 같은 head_sha·remote 가 나온다(sds-ax-training). 끌어다 놓기는 `.venv`·`__pycache__` 등을 건너뛰어 171개만 읽었고(폴더 선택은 23,447개 전부 목록화, 건너뛰기 불가), 총 122ms 였다. 건너뛰기 목록은 지금은 폴더 이름 고정이다 — 구현 시 `.gitignore` 기준으로 바꾼다(추적되는 파일을 놓치지 않기 위해). 폴더에서 `.git/HEAD`·`.git/config` 로 `head_sha`·`repo_url` 을 얻는다.
- README "남은 한계"에 적을 것: http 평문 전송(소스 diff 가 사내망에서 암호화 없이 오감, 내부망 한정 전제). 브라우저 그룹정책 예외 / 리버스 프록시 HTTPS 는 필요해질 때의 대안.
- (시험 확인 2026-12-09) 브라우저 diff 생성: 사내 http 에서 isomorphic-git 1.45.6 을 File 객체 기반 **읽기 전용 fs 어댑터**(`promises.readFile/readdir/stat/lstat` 구현, 쓰기류는 no-op, 경로 `.`·`/` 정규화 필수) 위에서 돌려 HEAD 대비 변경 파일·diff 를 만들었다. 실제 `git diff HEAD` 와 변경 파일 목록·줄 수가 일치(수정·삭제·신규·바이너리·한글 파일명·무시 폴더, 48개 파일, 수십 ms). 알게 된 것:
  1. 브라우저 빌드는 전역 `Buffer` 를 요구한다 → `buffer@6.0.3`(+ `base64-js`, `ieee754`) 폴리필이 필요하다. jsdelivr `+esm` 은 의존성을 CDN 절대경로로 import 하므로 로컬 경로로 바꿔 서버에서 직접 제공한다(사내망 CDN 불가 전제). 파일 크기: isomorphic-git umd.min 223,749B, buffer esm 25,876B, base64-js 1,897B, ieee754 1,332B.
  2. isomorphic-git 은 **diff 텍스트를 만들지 않는다**(변경 탐지만). 통합 diff 는 직접 만들어야 한다. 단순 LCS(동적계획법)는 큰 파일에서 틀렸다(2,400줄 사이 2줄 변경을 2,401/2,401 로 계산) → Myers O(ND) 로 교체해 정확해졌다. 구현 시 jsdiff 같은 검증된 라이브러리 사용을 검토한다.
  3. 줄바꿈(CRLF): isomorphic-git 은 **레포의 `.git/config` 에 있는 `core.autocrlf` 만** 반영한다. Git for Windows 는 보통 시스템 전역 설정에 두는데 브라우저는 읽을 수 없다 → 그 환경에서 `statusMatrix` 가 CRLF 파일을 변경으로 오탐한다(시험으로 재현). 대응: HEAD blob 과 작업 파일을 CRLF→LF 정규화 후 직접 비교하고, 줄바꿈만 다른 파일은 diff 에서 제외한다. `statusMatrix` 는 신규(untracked) 탐지에만 쓴다.
  4. 건너뛴 폴더(`node_modules` 등) 안에 **추적되는 파일**이 있으면 삭제로 오인된다 → 건너뛴 폴더 안 추적 파일 수를 검사한다(시험 페이지에 구현).
  5. 생성한 diff 는 git 과 표기가 조금 다르다(`index` 줄·`new file mode` 줄·`@@` 뒤 함수 문맥 없음, 한 줄 hunk 는 `-1,1`). 내용·범위는 동일.
  6. 라이선스: isomorphic-git MIT(의존 pako MIT+Zlib, crc-32·clean-git-ref Apache-2.0 등), buffer MIT, base64-js MIT, ieee754 BSD-3-Clause → 사내 무료 사용 가능, 구현 시 `THIRD_PARTY_NOTICES` 로 고지문 보관(Apache-2.0 전문 포함).
- (시험 확인 2026-12-09) 실제 레포 `sds-ax-training`(추적 74개, Git for Windows 시스템 설정 `core.autocrlf=true`, 작업 파일 70개가 CRLF·HEAD blob 은 LF): 변경이 없는데도 `statusMatrix` 는 70개를 변경으로 오탐했고(위 3번 실제 재현), 우리 정규화 비교는 모두 제외해 실제 `git status` 와 같은 0건이 나왔다. 변경을 심은 복제본(수정 3·삭제 1·신규 1·줄바꿈만 변경 1)에서도 파일 목록과 줄 수가 `git diff HEAD --numstat` 와 전부 일치했다. 속도: 파일 171개 읽기 포함 약 0.65초(`statusMatrix` 0.4초, 자체 비교 0.19초). 단, 브라우저 파일 선택/끌어다 놓기 자체는 자동화 못 해 로컬 서버(127.0.0.1)로 같은 파일 목록을 흉내 낸 시험이다. `statusMatrix` 는 신규 파일 탐지에만 쓰고 오탐 비용(0.4초)이 있으므로 구현 시 `listFiles`+자체 비교로 대체할지 검토한다.
- 미확인: 수천 파일 규모 레포의 속도, 실제 브라우저 끌어다 놓기 경로에서의 CRLF(위는 서버로 흉내 낸 입력).
- (확정) 제출 형태는 PDF 규약: `mini-pjt_{이름}/` 구조, public repo push + Google Form. 훈련 레포의 `miniprj/` 규약은 따르지 않는다.

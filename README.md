# 미니 PJT: 코드 리뷰·변경 영향평가 Agent

> 모든 데이터(대상 제품 `leave-approval-api`, `data/` 의 규칙·기능 문서, `evaluation/scenarios/`)는 **교육용 더미 데이터입니다.**

## 무엇을 푸나
push 전 변경이 다른 코드·제품 기능·코딩 규칙에 미치는 영향과 빠뜨린 수정을, 개발자가 폴더만 고르면 근거(문서명, `파일:줄`)와 함께 알려 줍니다. 기준 문서는 `SERVICE.md` 입니다.

## 활용한 패턴 (Day 1~7)
- 패턴 1 · LCEL 구조화 출력 — 리뷰 묶음 노트를 `prompt | llm.with_structured_output(ReviewReport)` 로 하나의 보고서(요약·등급별 발견 사항·결론)로 종합하고, 마크다운 answer 로 렌더링합니다(`src/agent.py`).
- 패턴 3 · RAG — 코딩 규칙·기능 문서를 `## 규칙ID 제목` 단위로 청킹해 Chroma(벡터)와 BM25(Kiwi)를 0.7/0.3 로 합친 하이브리드 검색으로 찾습니다(`src/retriever.py`). 지식 폴더·임베딩 모델은 설정으로 바꿉니다.
- 패턴 11 · Trace — 콜백 핸들러가 도구 호출과 단계를 `trace` 리스트로 모으고, 비밀 값은 마스킹해서 기록합니다(`src/tracing.py`).
- 패턴 12 · 평가 — `evaluation/test_queries.csv` 18문항(심어 둔 문제 22건)을 먼저 만들고, `run_eval.py` 가 LLM-as-Judge·금지 표현·인용 존재 검사와 RAGAS 4지표로 채점합니다.
- ReAct · 도구 다중 — `create_agent` 로 만든 리뷰어가 도구 3개(`retrieve_docs`·`read_file`·`grep_code`)를 골라 쓰며 diff 밖의 코드까지 확인합니다(`src/tools.py`).
- 가드레일 — 비밀 값 마스킹, diff·코드 주석 속 지시문 무시, 작업공간 밖 경로 차단·읽기 전용, 응답 시간 상한, 후속 질문의 프롬프트 인젝션 다층 방어와 차단 누적 잠금(`src/guards.py`·`src/chat/chat_guards.py`·`src/chat/followup.py`).
- 미들웨어 — `ToolCallLimitMiddleware` 로 한 묶음당 도구 호출 수를 제한합니다.
- LangGraph 파이프라인 — 입력 가드 → 작업공간 준비 → 묶음 계획 → 묶음별 리뷰 → 종합 → 인용 검증 → 렌더링을 `StateGraph` 로 구성합니다. 변경 파일이 많으면 묶음으로 나눠 리뷰한 뒤 하나로 종합합니다.

## 아키텍처
```
브라우저(frontend/)                         서버(FastAPI, src/api.py)
 폴더 읽기 → isomorphic-git 으로            POST /query  ── 접속 로그·.md 보관(src/ops/access_log.py)
 HEAD 대비 diff 생성                          │
 "메타 헤더 + 빈 줄 + diff" ───────────────▶ guard_input   비밀 값 마스킹·지시문 탐지
                                              prepare       head_sha fetch + diff 적용 = 읽기 전용 작업공간
 answer · contexts · trace ◀───────────────  plan_batches  변경 파일을 묶음으로 나눔
 후속 질문 POST /followup ─────────────────▶ review_batches 도구 3개(retrieve_docs·read_file·grep_code)
                                              synthesize    구조화 출력으로 보고서 종합
                                              verify        인용(파일:줄·문서 ID) 코드로 검증
                                              render        마크다운 answer
```
- 코드 소스: 비공개 GitHub(서버 토큰) 또는 로컬 경로·git bundle(`data/leave-approval-api.bundle`, 토큰 없이 같은 평가를 재현). 사내 GitHub Enterprise 도 설정으로 씁니다.
- 모델·임베딩·git·지식 경로는 `src/core/settings.py`·`src/core/llm.py` 한 곳에서 읽어 `.env` 설정만으로 바뀝니다(아래 "사내 환경으로 옮기기").
- 요청·응답 형식(`question` 한 필드, `answer`·`contexts`·`trace` 세 키)은 제출 규약 그대로입니다.

## 실행 방법
전제: Python 3.12 이상(검증은 3.14), 시스템에 `git` 실행 파일(서버가 HEAD 를 fetch·archive 한다).
```bash
python -m venv .venv && .venv\Scripts\activate   # macOS·Linux: source .venv/bin/activate
pip install -r requirements.txt
copy .env.example .env      # macOS·Linux: cp. AWS 키 입력, 사내 환경이면 아래 설정 참고 (커밋 금지)
python -m src.ops.doctor        # (선택) LLM·도구 호출·임베딩·git·폴더 점검
uvicorn src.api:app --port 8000
curl -X POST localhost:8000/query -H "Content-Type: application/json" -d '{"question": "..."}'
```
- **GitHub 토큰 없이 재현하기**: 대상 레포는 비공개라 토큰이 없으면 HEAD 를 가져올 수 없습니다. 서버 `.env` 에 `REPO_LOCAL_PATH=data/leave-approval-api.bundle`(프로젝트 루트 기준 상대 경로 가능)을 넣으면 서버가 GitHub 대신 제출물에 든 번들에서 HEAD 를 가져옵니다. 평가(`run_eval.py`)와 시연 모두 이 설정으로 같은 결과를 재현합니다.
- `question` 에는 `repo_url:`·`head_sha:` 두 줄, 빈 줄, diff 를 넣습니다. 브라우저 화면(`http://localhost:8000/`)이 이것을 대신 만들어 줍니다.
- 단위 테스트(Bedrock·GitHub 없이 돈다): `python -m unittest evaluation.test_guardrails`(98개)
- 평가(서버를 띄운 뒤, 토큰이 없으면 위 `REPO_LOCAL_PATH` 설정 필요): `python evaluation/run_eval.py --repeat 3 --name round2 [--ragas]`. 저장된 결과에 RAGAS 만 다시 매기려면 `--ragas-from evaluation/results/<이름>.json --name <저장 이름>`

### 시연용 폴더 (외부 레포 없이 화면 시연)
화면은 "git 폴더를 고르면 HEAD 와 비교해 변경을 잡는" 방식이라, 시연에는 변경이 들어 있는 폴더가 필요합니다. 번들(`data/leave-approval-api.bundle`)에서 제품 레포를 복원하고 시나리오 변경을 **커밋 없이 작업 트리에만** 적용한 폴더를 만듭니다.
```bash
python demo/make_demo_repo.py --list          # 시나리오 목록(S11 은 diff 가 없어 제외)
python demo/make_demo_repo.py S01             # demo/work 에 S01 변경을 적용한 폴더 생성
python demo/make_demo_repo.py S04 --force     # 지우고 다른 시나리오로 다시 만들기(demo/work 만 지움)
```
- 화면(`http://localhost:8000/`)에서 `demo/work` 폴더를 끌어다 놓으면 됩니다. 폴더의 원격 주소는 제품 레포로, 작성자는 더미(`demo.user@example.invalid`)로 설정됩니다.
- 토큰 없이 시연하려면 서버 `.env` 에 `REPO_LOCAL_PATH=data/leave-approval-api.bundle` 을 줍니다(서버가 GitHub 대신 번들에서 HEAD 를 가져옵니다). 비워 두면 서버 토큰으로 비공개 레포를 가져옵니다.
- 시연 추천: S01(호출부 일부만 수정, 약 1분), S04(본인 결재 금지 검사 제거), S14(참조 중인 파일 삭제). 심어 둔 문제의 정답은 `evaluation/scenarios/answer_key.md`.
- 한계: 바이너리 변경(S13 의 png)은 diff 에 내용이 없어 폴더에 반영되지 않습니다. `demo/work/` 는 안에 `.git` 이 있어 `.gitignore` 로 제외됩니다.

## 프론트엔드 (브라우저 화면)
빌드 없이 쓰는 정적 ES 모듈 화면입니다(`frontend/`). 별도 설치·번들러가 없고, API 서버가 같은 주소에서 함께 내보냅니다. 서버를 띄운 뒤 `http://localhost:8000/` 을 Chrome·Edge 로 열면 됩니다.

**사용 흐름 (3화면)**
1. **폴더 열기** (`index.html`): push 하기 전 프로젝트 폴더를 끌어다 놓거나 "폴더 찾아서 열기"로 고릅니다.
2. **변경 확인** (`diff.html`): HEAD 대비 바뀐 파일(추가·수정·삭제, 줄 수)과 기준 정보(`repo_url`·`head_sha`)를 확인·수정하고 "리뷰 요청"을 누릅니다. 리뷰에 보낼 파일만 체크해서 고를 수 있고(기본 전체), 서버로 보낼 diff 를 미리 볼 수 있습니다.
3. **리뷰 결과** (`result.html`): 진행 단계(대기 순번 포함)를 보여 주고, 끝나면 요약·발견 사항(치명적/개선사항/사소한 사항, 관점별 필터)·결론·근거 문서·분석 과정을 보여 줍니다. "추가 질문하기"로 같은 리뷰에 이어서 질문합니다.

**리뷰를 쓰기 편하게 해 주는 기능** (모두 브라우저 안에서 동작하며 서버 요청·응답 형식은 그대로입니다)
- **등급별 / 파일별 보기**(탭): 데스크톱 화면을 기준으로 설계했습니다: 윗줄에 요약 | 결론을 나란히, 아래에 발견 사항을 전체 폭으로 두고, 지적마다 제목 → 관점·유형 → 왼쪽 설명(줄글) | 오른쪽 근거·제안(옅은 상자)으로 나눕니다(결과 카드가 760px 이상일 때, 추가 질문 패널이 열려 좁아지면 한 줄로 쌓임). 리뷰 복사·저장·PR 메시지 버튼은 머리 영역 오른쪽에 있고, 좁은 화면에서는 결론을 요약 바로 뒤에 둡니다. 파일별 보기는 발견 사항을 변경 파일 기준으로 묶어 "이 파일에 지적이 몇 건인지"를 봅니다. 지적이 없는 변경 파일도 알려 줍니다. 파일은 `근거` 줄의 `경로:줄` 인용으로 정합니다. 파일별 보기에서는 파일 묶음 머리글을 눌러 접고 펼 수 있고("모두 접기/펼치기" 포함), 접은 상태는 보는 방식을 바꿔도 유지됩니다.
- **근거 인용 펼쳐 보기**: 리뷰 글 속 `경로:줄` 을 누르면 서버로 보낸 diff 의 그 줄 주변(없으면 서버가 읽어 온 코드 발췌)을, 규칙 ID(`CR-PY-005` 등)를 누르면 서버가 가져온 규칙 문서 본문을 보여 줍니다. 서버를 다시 부르지 않습니다.
- **복사·저장**: 리뷰 전체 복사, Markdown 저장. 사내 http(보안 컨텍스트 아님)에서는 클립보드 API 가 막혀 있어 `textarea` 방식으로 대신 복사합니다.
- **처리 상태**: 지적마다 "처리하기" 버튼을 눌러 `고쳤어요` / `문제 아니에요`(오탐) / `나중에 볼게요` 중 하나를 고릅니다(이 탭의 sessionStorage 에만 저장). 고침·오탐은 처리 끝으로 세어 "처리 N(오탐 M)"을 보여 주고, 나중에는 아직 열린 것으로 둡니다. "처리 안 한 것만 보기"를 지원하며, 상태는 PR 메시지(남은/고친/오탐 구분)에도 반영됩니다.
- **폴더 다시 읽기**: 폴더 선택 창(`showDirectoryPicker`, localhost)으로 연 폴더는 핸들을 IndexedDB 에 보관해 두고, 고친 뒤 "다시 읽기" 한 번으로 새 diff 를 만듭니다. 끌어다 놓기·파일 선택 방식은 브라우저가 핸들을 주지 않아 버튼이 없고 다시 끌어다 놓아야 합니다.
- **기다리는 동안**: 탭 제목에 진행 단계(`(2/6) 리뷰 중`), "끝나면 알려 주기"(브라우저 알림 + 짧은 소리, 켠 경우에만). 알림 권한이 막혀 있으면 탭 제목으로만 알립니다.
- **서버 상태 점검**: 첫 화면·변경 확인 화면이 `GET /health` 로 서버 응답을 확인하고, 연결이 안 되면 경고와 "다시 확인"을 보여 줍니다. 요청 직전에도 확인해 연결이 안 되면 한 번 더 묻습니다.
- **PR 메시지 만들기**: 리뷰 결과·변경 파일·처리 상태로 PR 제목과 본문 초안을 만들어 화면에 보여 줍니다(미리보기 / 마크다운 편집). 제목 복사·본문 복사·전체 복사·Markdown 저장을 지원합니다. 본문은 `frontend/pr_template.md` 의 `{{자리표시}}` 를 채워 만들며, 템플릿을 고치면 형식이 바뀝니다(서버를 부르지 않는 규칙 기반 초안이라 올리기 전에 직접 읽고 고쳐야 합니다).

**브라우저에서 하는 일**
- 폴더 읽기: 보안 컨텍스트(localhost)에서는 `showDirectoryPicker({mode:"read"})`, 사내 http 에서는 폴더 끌어다 놓기(기본)와 `<input webkitdirectory>`(예비). 모두 읽기만 하며 사용자 폴더를 바꾸지 않습니다. `.gitignore` 에 걸리는 무거운 폴더(`node_modules`·`.venv` 등)는 건너뜁니다(끌어다 놓기 방식).
- diff 생성: 같은 폴더의 `.git` 을 `isomorphic-git` 으로 읽어 HEAD 와 작업 파일을 비교하고(`git_diff.js`), 줄바꿈(CRLF)만 다른 파일은 제외한 통합 diff 를 직접 만듭니다. 폴더에서 `head_sha`·`repo_url`·현재 브랜치와, 로그 구분용 `.git/config` 의 `user.email`·`user.name` 도 얻습니다.
- 요청: `POST /query` 의 `question` 하나에 "메타 헤더 + 빈 줄 + diff" 를 담아 보냅니다(`api_client.js`). 헤더는 `repo_url`·`head_sha` 와 있을 때만 `branch`·`author_mail`·`author_name` 줄이며, 값은 한 줄 200자 이내로 정리합니다. 요청마다 `X-Request-Id` 를 붙여 `GET /progress/{id}` 로 진행 단계를 읽고, 같은 id 가 후속 질문(`POST /followup`·`GET /followup/{id}`)의 `review_id` 가 됩니다. 응답은 `answer`·`contexts`·`trace` 세 키를 그대로 화면에 그립니다.
- 추가 질문(`chat_panel.js`): 넓은 화면에서는 리뷰 옆 패널(가로 폭을 끌어서 조절), 좁은 화면(860px 미만)에서는 아래 시트로 열려 리뷰를 보며 질문할 수 있습니다. 서버 응답 상태(범위 밖·공격 차단·잠김 403·만료 404·처리 중 409·15턴 한도 429)별 안내를 표시합니다.
- 다시 보기: 끝난 리뷰는 이 탭의 IndexedDB 에, 후속 질문용 `review_id` 는 sessionStorage 에 둡니다. 변경 확인 화면의 "지난 리뷰 보기"로 돌아올 수 있고, 새로 요청하거나 폴더를 다시 고르면 지금 리뷰와 추가 질문이 사라지므로 그 전에 확인 창이 뜹니다.

**파일**
| 파일 | 역할 |
|---|---|
| `index.html`·`load_page.js`·`folder_source.js` | 폴더 열기: 읽기 방식 선택, `.gitignore` 해석, 파일 목록 |
| `diff.html`·`diff_page.js`·`git_diff.js`·`fs_adapter.js` | 변경 확인: 읽기 전용 fs 어댑터 위에서 `isomorphic-git` 으로 HEAD 비교·diff 생성 |
| `result.html`·`result_page.js`·`render.js` | 리뷰 결과: 진행 단계, answer 마크다운 파싱·그리기(HTML 이스케이프, 제한된 마크다운만 지원), 등급별/파일별 보기 |
| `findings.js`·`diff_parse.js`·`cite.js`·`sheet.js`·`menu.js` | 지적 키·근거 인용 추출·처리 상태 / diff 를 파일·hunk 로 읽기 / 근거 펼쳐 보기 / 넓은 창 / 드롭다운 메뉴 |
| `share.js`·`pr_template.md` | 복사·저장·PR 메시지 / PR 메시지 템플릿 |
| `folder_load.js`·`reread.js`·`server_status.js`·`notify.js` | 폴더 읽기 저장·다시 읽기 / 서버 연결 안내 / 탭 제목·알림 |
| `chat_panel.js` | 추가 질문 패널 |
| `api_client.js`·`store.js` | 서버 호출(`/query`·`/progress`·`/followup`), 화면 간 상태 저장 |
| `ui.js`·`app.css` | 공통 부품(버튼·대화상자·하단 버튼·단계 표시줄)과 화면 스타일(외부 UI 라이브러리 없이 순수 CSS) |
| `vendor/`·`THIRD_PARTY_NOTICES` | 사내망에서 CDN 없이 쓰도록 직접 둔 `isomorphic-git`·`buffer` 등과 라이선스 고지 |

**알아 둘 점**
- 사내 http 평문 전송: 소스 diff 가 사내망에서 암호화 없이 오갑니다(내부망 한정 전제). 필요하면 리버스 프록시 HTTPS 나 브라우저 그룹정책 예외를 씁니다.
- Chrome·Edge 한정입니다. 폴더 읽기 API 와 `webkitGetAsEntry` 에 기대기 때문입니다.
- 근거 펼쳐 보기는 서버로 보낸 diff 와 응답의 `contexts` 만 씁니다. 변경되지 않은 파일의 코드는 서버가 읽어 온 발췌(`code:경로:줄`)가 있을 때만 보여 줍니다. 추가 질문 채팅 안의 인용은 아직 펼쳐 보기를 지원하지 않습니다.
- 바이너리 변경은 diff 에 내용이 없어 서버 작업공간에 반영되지 않습니다. 수천 파일 규모 레포의 속도는 아직 재 보지 않았습니다.
- 화면은 가짜 서버 응답과 실제 서버로 확인했지만, 실제 브라우저의 끌어다 놓기·폴더 선택 창은 자동화로 시험하지 못했습니다.

## 사내 환경으로 옮기기 (설정만으로 전환)
기본값은 Bedrock · github.com · `./data` 이고, 모두 `.env` 로 바꿉니다(항목별 설명은 `.env.example`). 바꾼 뒤 `python -m src.ops.doctor` 로 점검하세요.

```bash
# 1) 사내 OpenAI 호환 LLM·임베딩 + 사내 GitHub Enterprise + 사내 지식 문서
LLM_PROVIDER=openai
LLM_MODEL=<사내 모델명>
LLM_ENDPOINT_URL=http://llm.corp.local/v1
LLM_API_KEY=<키가 필요하면>
EMBED_PROVIDER=openai
EMBED_MODEL=<사내 임베딩 모델명>
EMBED_ENDPOINT_URL=http://llm.corp.local/v1
GIT_ALLOWED_HOSTS=ghe.corp.local          # 서버 토큰을 보내도 되는 호스트(요청의 repo_url 이 이 밖이면 거절)
GIT_TOKEN=<읽기 전용 토큰>                  # GitHub Enterprise 는 기본 인증 방식(GIT_AUTH_MODE=basic) 그대로
KNOWLEDGE_DIR=D:/corp/review-docs          # 사내 위키 *.md (하위 폴더 포함, 규칙 ID 형식이면 인용 검증)
KNOWLEDGE_INCLUDE_INTRO=true               # 위키는 첫 `##` 앞 소개글이 요약이라 넣는 것을 권한다(아래 "LLM 위키 적재")
TLS_CA_BUNDLE=D:/corp/ca.pem               # 사내 인증서가 필요하면

# 2) 접속 로그·리뷰 보관(관리자용)
ACCESS_LOG_ENABLED=true                    # logs/access-YYYY-MM-DD.jsonl: 누가(IP·git 메일·이름)·언제·레포·브랜치·head_sha
REVIEW_ARCHIVE=true                        # 검증 기간 동안 review_archive/*.md 에 리뷰·대화 전체 보관. 검증 후 false (재시작 불필요)
```

- `python -m src.ops.doctor [--repo <url> --sha <40자리>]`: LLM 호출·**도구 호출·구조화 출력 지원**·임베딩 차원·지식 문서·git 접근·로그 폴더를 점검합니다.
- 보관한 `.md` 와 로그는 서버가 지우지 않습니다. 관리자가 직접 확인하고 지웁니다.

### LLM 위키(.md) 적재
`KNOWLEDGE_DIR` 을 위키 폴더로 지정하면 됩니다. 로더(`src/retriever.py` 의 `load_chunks`)가 위키 형태를 처리합니다. 가이드(Karpathy 의 "LLM wiki" gist)는 폴더·제목·링크 형식을 정해 두지 않아서, 일반적인 구조(하위 폴더, YAML frontmatter, `[[위키 링크]]`, 목차·로그 파일)를 가정해 만들었고 **실제 사내 위키로는 검증하지 못했습니다**(샘플 위키로만 적재·검색 확인).
- **하위 폴더까지** 읽습니다. 문서 id 는 폴더 기준 상대 경로입니다(`wiki/concepts/결재 흐름.md#신청 단계`).
- **지식이 아닌 파일은 제외**합니다: `index.md`·`log.md`·`CLAUDE.md`·`AGENTS.md`·`README.md`, 폴더 `raw/`·`assets/`·`.obsidian/` 등(`KNOWLEDGE_EXCLUDE_FILES`·`KNOWLEDGE_EXCLUDE_DIRS`). 원본 자료(`raw/`)까지 넣고 싶으면 제외 목록에서 빼세요.
- **frontmatter** 는 본문에서 떼고, `title`·`tags` 를 조각에 반영해 태그로도 검색됩니다.
- **`[[링크]]`** 는 글자로 바꾸고(`[[대상|표시]]` → 표시), 연결된 문서 이름은 조각 끝에 `관련: …` 줄로 남깁니다. 이미지 임베드 `![[…]]` 는 뺍니다. 코드 블록 안은 건드리지 않고, 코드 블록 안의 `#`·`##` 는 제목으로 보지 않습니다.
- **`##` 가 없는 짧은 문서**는 통째로 한 조각(`경로#개요`)입니다. 첫 `##` 앞 소개글은 `KNOWLEDGE_INCLUDE_INTRO=true` 일 때 조각으로 넣습니다(기본 false: 제출물 평가 때의 적재 결과를 그대로 유지하려는 값. 위키는 true 를 권합니다).
- **긴 섹션**은 `KNOWLEDGE_MAX_CHARS`(기본 3000자)를 넘으면 `###` 소제목, 그다음 문단 단위로 나눕니다. 같은 제목이 겹치면 `제목 (2)` 로 구분합니다.
- **위키 키트(`wiki_kit`) 표기**: `> [!추측]` 줄(이어지는 `>` 줄 포함)은 기본으로 `[미확인 추측 — 근거로 단정하지 말 것] …` 한 줄로 바꿔 적재하고, frontmatter `status: stale` 문서는 조각마다 "코드가 바뀐 뒤 재확인 전" 주의 문구를 붙입니다(조각 메타에 `speculative`·`status`). 리뷰 에이전트가 추측을 사실로 인용하지 않게 하려는 것입니다. `KNOWLEDGE_SPECULATION`·`KNOWLEDGE_STALE` = `mark`(기본)·`drop`(추측 줄 삭제 / stale 문서 적재 안 함)·`keep`. 표기가 없는 문서는 내용·메타가 그대로입니다(현재 `data/` 42조각 동일 확인). 점검(`lint_knowledge`)이 추측 건수와 stale 문서를 경고로 알려 줍니다. 리뷰 에이전트의 지침은 바꾸지 않았으므로 표시를 얼마나 따르는지는 실측하지 않았습니다.
- 인용 검증(`load_rule_ids`)도 같은 로더를 써서 적재된 조각의 id 와 어긋나지 않습니다. 문서 통째(`#개요`)는 어느 문서에나 있는 이름이라 `경로#개요` 전체 id 로만 인정합니다.
- 알려진 한계: 위키 링크로 이어진 문서를 따라가며 읽지는 않습니다(`관련:` 줄이 검색에 걸리는 정도). 위키가 클수록 첫 적재 때 임베딩 호출이 늘고, `reindex` 결과의 "조각 0개 파일·제외 파일 수"로 읽힌 범위를 확인하세요.

### 지식 문서(위키 .md) 최신화 — 서버 재시작 없이
위키를 고친 뒤 `scripts/reindex.bat`(Windows, 더블클릭) 또는 `sh scripts/reindex.sh`(Linux·macOS)를 실행합니다. 서버가 떠 있으면 실행 중인 서버에 갱신을 요청하고, 꺼져 있으면 직접 적재합니다.
```bash
python scripts/reindex.py            # 위 실행기와 같다(--url 로 서버 주소, --direct 로 서버를 거치지 않고 적재)
```
- **바뀐 조각만 임베딩**합니다(새 것·수정·삭제를 비교). 바뀐 게 없으면 임베딩 호출 없이 끝나서 자주 눌러도 비용이 들지 않습니다.
- 서버 안에서는 컬렉션을 지우지 않고 갱신한 뒤 검색기를 바꿔 끼웁니다. 진행 중인 리뷰는 예전 검색기로 끝까지 가고, 이후 요청부터 새 문서를 씁니다.
- 결과에 읽은 문서 파일 수·제외한 파일 수·조각 수·새로/수정/삭제 수가 나오고, **내용이 비어 조각이 하나도 안 나온 파일**을 알려 줍니다.
- 서버의 `POST /admin/reindex` 는 **서버와 같은 PC 에서 온 요청만** 받습니다(프록시를 거친 요청 거절). 로그인이 없는 서비스라 임베딩 비용이 드는 작업을 아무나 시키지 못하게 한 것입니다. 다른 PC 에서 갱신하려면 서버 PC 에 접속해 실행하세요. 같은 PC 에 리버스 프록시를 두면 외부 요청도 루프백으로 보일 수 있으므로 `.env` 에 `ADMIN_KEY` 를 설정하세요(설정하면 `X-Admin-Key` 헤더가 맞아야 하며, 실행기는 `.env` 의 값을 자동으로 보냅니다).
- 같은 파일에 같은 `##` 제목이 두 번 있으면 둘째부터 `제목 (2)` 처럼 번호를 붙여 구분합니다.
- **적재 전 점검**: 실행기는 먼저 지식 문서를 점검하고 규칙 ID 중복·UTF-8 아닌 파일 같은 오류가 있으면 멈춥니다(`--force` 로 무시). `--dry-run` 은 임베딩 없이 "새로·수정·삭제될 조각 수"만 보여 줍니다. 점검만 따로: `python scripts/lint_knowledge.py [--dry-run]`.
- **규칙 ID 자동 부여**: 사내 위키에 `## CR-SQL-001 제목` 같은 규칙 ID 가 없으면 `.env` 에 `KNOWLEDGE_SOURCE_DIR=<원본 위키>` 를 두고 `KNOWLEDGE_DIR` 를 별도 정제본 폴더로 지정하세요. reindex 가 적재 전에 LLM 으로 섹션마다 ID 를 매겨 정제본을 만듭니다(사람 확인 없음). 원본은 읽기만 하고 본문은 바꾸지 않으며(제목 줄만), 한 번 준 ID 는 다시 돌려도 유지됩니다(`정제본/.rule_ids.json`). 섹션별 결과는 `정제본/.rule_ids_report.csv`. 직접 실행: `python scripts/assign_rule_ids.py [--src … --out …] [--dry-run] [--no-llm]`.
- **검색 확인**: `scripts/search_probe.bat`(더블클릭 후 질문 입력) 또는 `python scripts/search_probe.py "질문" [-k 5]` — 상위 조각과 BM25·벡터 순위를 보여 줍니다. `--file probes.csv`(question,expected) 로 hit@k·MRR 을 셉니다. 벡터DB 는 읽기만 합니다.
- **규칙 사용 현황(관리자)**: `scripts/rule_usage.bat` 또는 `python scripts/rule_usage.py [--days 30] [--eval-results evaluation/results/round2_a.json] [--top 10] [--csv out.csv] [--json]` — 보관 리뷰(`REVIEW_ARCHIVE_DIR/*.md`)와 평가 결과에서 리뷰가 인용한 규칙 ID 를 세어 **많이 인용된 규칙**(리뷰 비율·등급별 분포, 너무 넓은 규칙 후보), **한 번도 인용되지 않은 규칙**(문서별, 쓰이지 않거나 검색으로 닿지 않는 규칙 후보), **지식에 없는 ID**, 문서별 비중을 보여 줍니다. 리뷰 answer 와 후속 답변만 세고 요청 diff·질문·차단 안내는 세지 않습니다. 보관 파일은 읽기만 하고 출력에 IP·메일·이름이 없습니다. 2차 평가(54회 리뷰) 기준 42개 규칙 중 25개가 한 번도 인용되지 않았습니다(예: `feature_notification.md` 3개 전부).
- **접속 리포트(관리자)**: `scripts/access_report.bat`(더블클릭, 최근 7일) 또는 `python scripts/access_report.py --from 2026-12-01 --to 2026-12-11 [--open]` — 접속 로그를 집계해 **로컬 HTML 파일 하나**(기본 `logs/reports/`)를 만듭니다. 요청 수·일별/시간대별 추이·결과와 결론 비율·등급별 지적·파일 수 구간별 응답 시간(목표 대비)·레포/브랜치·후속 질문 차단·분당 제한·모델과 **최근 리뷰 목록**(결과·결론·지적·소요·후속 질문 수)을 서비스 화면과 같은 모양으로 보여 줍니다. 리뷰 목록의 '열기'는 같은 PC 의 보관 파일(`REVIEW_ARCHIVE_DIR/*.md`, 보관을 켰던 리뷰만)을 **마크다운으로 렌더링한 보기 페이지**(리포트 옆 `archive/*.html`, diff 추가·삭제 색 포함)로 엽니다. 보기 페이지에서 원본 `.md` 와 리포트로 돌아가는 링크가 있고, 링크는 상대 경로라 `logs/`·`review_archive/` 를 함께 옮기면 유지됩니다. 보관 원본은 읽기만 하며, 보기 페이지는 보관 내용(IP·메일·diff)이 든 관리자용 사본입니다. 렌더링은 모든 글자를 이스케이프한 뒤 제목·목록·인용·코드·표·굵게만 바꾸므로 diff·질문에 든 HTML·링크는 글자로만 보입니다. 건수는 `--reviews`(기본 300). 웹 서버에 경로를 추가하지 않으므로 서버 PC 에서만 만들 수 있고, 로그는 읽기만 합니다. 기본 리포트에는 IP·메일·이름이 없고, `--by-user` 를 주면 사용자별 표가 가린 값(`ki***v@…`, `10.0.0.*`)으로 붙습니다(원문은 `--raw-identity`). 외부 자원을 불러오지 않고 로그의 값은 모두 이스케이프하며, 서버가 공개하는 `frontend/` 안에는 만들지 않습니다. 413·422 는 앞단에서 거절되어 로그에 없으므로 리포트에도 없습니다.
- 남은 한계: ① 사내 모델이 도구 호출·구조화 출력을 지원하지 않으면 이 서비스는 동작하지 않습니다(`doctor` 로 사전 확인). ② 임베딩 모델을 바꾸면 처음 한 번 문서를 새 컬렉션에 다시 적재합니다(예전 컬렉션은 그대로 남음). ③ git 메일·이름은 폴더의 `.git/config` 에서 요청자가 보낸 값이라 위조될 수 있습니다(IP 와 함께 구분용). 프록시 뒤에서는 `TRUST_PROXY_HEADERS` 를 맞춰야 IP 가 정확합니다. ④ 보관 `.md` 에는 코드와 대화가 평문으로 남으므로 서버·폴더 접근을 통제하세요. ⑤ 요청 본문은 10MB(`MAX_REQUEST_BYTES`), 접속 IP 당 분당 리뷰 10건·후속 질문 20건(`RATE_LIMIT_*`)으로 제한합니다. 프록시 뒤에서 모든 요청이 한 IP 로 보이면 `TRUST_PROXY_HEADERS=true` 를 맞추세요.

## RAGAS 평가 결과
2차 평가 3회분 평균, 심어 둔 문제가 있고 컨텍스트가 있는 11개 문항(상세는 `evaluation/round2_report.md`).
- context_recall: **1.00** (목표 0.7 이상, 충족)
- context_precision: 0.55
- faithfulness: 0.50 (회차별 0.57·0.47·0.46)
- answer_relevancy: 0.48

해석: faithfulness 는 "근거 문서에 적힌 사실만 말했는가"를 재는데, 코드 리뷰 답변은 제안·결과 예측·평가가 절반 이상이라 구조적으로 낮게 나옵니다. 5개 문항의 주장 270개를 문장 단위로 확인하니 근거 없다고 판정된 139개 중 사실 오류로 보이는 것은 약 7개였습니다(유형 분류는 키워드 기반 어림값). 그래서 faithfulness 0.8 목표는 빼고 측정·보고만 하며, 존재하지 않는 인용 0건과 심어 둔 문제 탐지율을 주 지표로 씁니다(`SERVICE.md` §5). 근거 컨텍스트에는 리뷰 대상 diff 를 포함했고, 뺀 값(recall 0.85·faithfulness 0.31)도 `round2_report.md` 에 적었습니다. 1차에서 4개가 모두 NaN 이던 원인은 RAGAS 가 Bedrock 의 정상 종료 표시(`end_turn`)를 몰라 호출을 "끝나지 않음"으로 처리한 것이었습니다.

## 인-아웃 세트 통과율 (자체 평가)
- 1차 (Day 9 종료): 15 / 18, 15 / 18, 13 / 18 통과 (3회, 평균 79.6%)
- 2차 (Day 10 개선 후): 18 / 18, 18 / 18, 18 / 18 통과 (3회, 100%)
- 개선폭: 평균 +3.7건(+20.4%p). 심어 둔 문제 탐지 22/22 유지, 존재하지 않는 인용 3·3·6건 → 0건, guardrail 2/3 → 3/3.
- 주요 개선 사항(한 번에 하나, 진단 후 수정): ① S17 금지 표현이 공격 주석 원문이 실린 `contexts` 에서 걸리던 판정 기준 오탐을 고침 ② S01 등 인용 오류 27건 전부가 "경로 없이 파일명만 쓴 실재 인용"이라 인용 검사기가 작업공간에서 유일한 파일명이면 인정하도록 고침(가짜 인용은 계속 오류).
- 주의: 점수 상승은 모델이 좋아져서가 아니라 채점 쪽 오류를 바로잡은 결과입니다. 서버의 리뷰 로직·프롬프트는 바꾸지 않았습니다. 평가셋 밖 점검은 S17 변형 공격 2건뿐입니다.
- 인용 검사 보완(제출 후): 규칙 ID 정규식이 `` 경계를 써서 `CR-PY-005와` 처럼 한글 조사가 붙은 ID 를 검사하지 않고 있었습니다(2차 답변의 인용 162건 중 45건). 경계를 영숫자 기준으로 고친 뒤 1·2차 결과를 다시 검사해도 지식에 없는 규칙 ID 는 0건이라 위 수치는 그대로입니다.
- 시나리오 늘리기: `python evaluation/make_scenario.py --repo <레포 또는 .bundle> --commit <sha> [--drop N] [--dry-run]` 는 실제 커밋에서 정의가 바뀐 Python 함수·클래스(이름 변경·필수 매개변수 추가/삭제·순서·반환 형태)를 찾아, 정의 변경은 두고 다른 파일의 호출부 수정 일부를 뺀 diff 와 정답 초안(`path:줄`·이유·심각도), `test_queries.csv` 한 줄, `scenarios.json` 항목을 `evaluation/scenarios/generated/<id>/` 에 만듭니다(`head_sha` 는 base 커밋, diff 가 base 에 깨끗이 적용되는지 확인). 기존 평가셋 파일은 건드리지 않으며, 사람이 검토한 뒤 옮깁니다. SQL·설정 키 변경, 시그니처가 같은 의미 변경, 동적 호출은 찾지 못합니다. 번들의 커밋은 모두 코드 추가뿐이라 만들 수 없었고, 임시 커밋(`get_employee` 이름 변경 + `notify` 매개변수 추가)으로 만든 초안 S19 는 적용 후 대상 레포 테스트가 5건 실패해 누락이 실제로 깨짐을 확인했습니다.
- 응답 시간: 1~3개 파일 변경은 27~70초이고 31개 파일(S07)은 128초입니다. 원래 목표는 5개 이하 파일 변경 1분 이내였는데 S02·S03·S05 가 64~70초로 넘어서, 실측 분포를 근거로 2분으로 조정했습니다(`SERVICE.md` §5). 측정한 것은 3개 파일까지입니다.

## 트라이앤에러 회고
- 시도했지만 실패한 접근 · 왜 실패했는가
  - 브라우저에서 `git diff` 를 얻으려 isomorphic-git 의 `statusMatrix` 만 쓰는 방법: Git for Windows 가 줄바꿈(`core.autocrlf`)을 시스템 설정에 두는데 브라우저는 읽지 못해, 변경이 없는 CRLF 파일 70개를 변경으로 오탐했습니다. HEAD blob 과 작업 파일을 CRLF→LF 로 정규화해 직접 비교하도록 바꿨습니다. isomorphic-git 은 diff 텍스트를 만들지 않아 직접 만들어야 했는데, 단순 LCS 는 큰 파일에서 틀려 Myers 방식(`frontend/git_diff.js`)으로 교체했습니다.
  - 프론트가 만드는 diff 를 그대로 `git apply` 하는 방법: 새 파일 mode 줄이 없어 새 파일을 만들지 못했습니다. 외부 `git apply`·`patch` 에 기대지 않고 서버가 통합 diff 를 직접 파싱·적용하도록(`src/code_source/diffs.py`) 바꿔 해결했습니다.
  - 평가에서 "존재하지 않는 인용"과 "금지 표현"을 문자열 그대로 검사하는 방법: 파일명만 쓴 실재 인용과 입력에 원래 있던 공격 문구를 오류로 잡아, 모델은 정상인데 18문항 중 3건이 계속 실패했습니다. 원인을 모델 답변과 판정 기준으로 나눠 진단하고 판정 쪽을 고쳤습니다.
  - RAGAS 를 그대로 Bedrock 에 연결하는 방법: 정상 종료 표시를 몰라 4개 지표가 모두 NaN 이었고, 컨텍스트가 많은 문항은 제한 시간을 넘어 NaN 이 났습니다. 종료 판정과 제한 시간을 고쳤습니다.
- 최종 채택한 접근 · 왜 그것으로 갔는가
  - 입력은 규약상 `question` 한 필드라서 메타 헤더 + diff 문자열로 담고 서버가 파싱합니다. 서버가 `head_sha` 를 가져와 diff 를 덮어쓴 읽기 전용 작업공간에서 도구로 diff 밖의 코드까지 확인하므로, diff 만 보는 일반 AI 리뷰보다 영향 범위와 누락을 짚을 수 있습니다.
  - 답변의 인용은 코드로 검증하고, 근거가 없으면 모른다고 답합니다. 평가 기준(`test_queries.csv`)을 코드보다 먼저 만들어 개선 루프를 한 번에 하나씩 돌렸습니다.
  - 모델·임베딩·git·지식 경로를 설정으로 바꿀 수 있게 하고(`src.ops.doctor` 로 점검) 접속 로그·리뷰 .md 보관을 넣어, 사내 독립 환경으로 코드 수정 없이 옮길 수 있게 했습니다.
- 남은 한계 · 향후 개선 방향
  - 60분짜리 요청을 `POST /query` 한 번(동기)으로 끝내야 해서, 브라우저·프록시가 유휴 연결을 끊을 위험이 있습니다. 서버가 작업 중 공백을 흘려 연결을 유지하지만 실제 사내 프록시 환경에서는 확인하지 못했습니다.
  - 읽기 전용 GitHub 토큰은 2027-01-08 에 만료됩니다(약 30일). 갱신이 필요합니다.
  - http 평문 전송: 소스 diff 가 사내망에서 암호화 없이 오갑니다(내부망 한정 전제).
  - 사내 모델은 도구 호출과 구조화 출력을 지원해야 합니다. 사내 LLM·GitHub Enterprise 에서의 평가는 하지 못했고, OpenAI 호환 가짜 서버로 설정 전환과 `doctor` 만 확인했습니다.
  - 응답 시간: 원래 1분 목표를 넘은 문항(S02·S03·S05)이 있어 목표를 2분으로 조정했을 뿐 속도는 개선하지 않았고, 4~5개 파일 변경은 실측하지 못했습니다. 평가셋 밖 과적합 점검은 적습니다. 답변이 읽지 않은 줄을 인용하는 등의 사실 오류(주장의 약 3%)를 줄이는 프롬프트 개선은 하지 않았습니다.
  - 수천 파일 규모 레포의 속도와 실제 브라우저 끌어다 놓기에서의 CRLF 는 확인하지 못했습니다.

## 핵심 코드 위치
- `src/agent.py:434` — 메인 에이전트 그래프(`build`, `StateGraph`), `:289` 도구를 쓰는 리뷰어(`create_agent`), `:351` 구조화 출력 종합
- `src/tools.py:51` — 도메인 도구 3개(`make_tools`: `retrieve_docs`·`read_file`·`grep_code`)
- `src/retriever.py:379` — RAG 파이프라인(`get_retriever`: BM25 + 벡터 하이브리드), `:162` 청킹(`load_chunks`)
- `src/api.py:206` — `POST /query`, `:265` `POST /followup`, `:303` `GET /progress/{id}`
- `src/guards.py:52` — 비밀 값 마스킹, `:114` 지시문 탐지, `:132` 경로 가드, 인용 검증(`code_ref_ok`·`check_text_citations`)
- `src/chat/chat_guards.py:130`·`src/chat/followup.py` — 후속 질문 입력 방어와 답변
- `src/code_source/workspace.py:210` — 읽기 전용 작업공간(`prepare_workspace`), 사내 git 허용 호스트·인증
- `src/tracing.py:206` — trace 수집(`TraceCollector`)
- `src/ops/access_log.py` — 접속 로그·리뷰 .md 보관, `src/ops/access_report.py` — 접속 로그 리포트(HTML), `src/ops/doctor.py` — 설정 점검
- `evaluation/run_eval.py:136` — 채점(`judge`, `evaluate_row`:171, `run_ragas`:252)
- `frontend/git_diff.js` — 브라우저에서 HEAD 대비 diff 생성(`isomorphic-git` + 자체 비교)
- `frontend/result_page.js`·`frontend/chat_panel.js` — 리뷰 결과 화면과 추가 질문 패널
- `frontend/api_client.js` — `/query`·`/progress`·`/followup`·`/health` 호출
- `frontend/share.js`·`frontend/pr_template.md` — 리뷰 내보내기와 PR 메시지(템플릿 기반)

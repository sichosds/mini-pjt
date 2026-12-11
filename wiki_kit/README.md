# wiki-kit — LLM 위키 형식 유지 키트

> **처음 쓰는 사람은 [GUIDE.md](GUIDE.md)(사내 배포용 사용 안내)부터 보세요.** 이 문서는 동작·점검 항목·검증·한계의 상세입니다.

Claude Code 에이전트에게 "최근 merge 된 PR 반영해 줘", "추측으로 남은 내용을 코드로 확인해 줘" 처럼 형식 없이 시켜도
위키 페이지가 **같은 틀**(frontmatter·섹션·근거·추측 표기·로그)을 유지하게 하는 도구 묶음이다.

> 이 폴더는 코드 리뷰 과제(mini-pjt)와 **별개**로, 사내의 별도 위키 레포에 복사해서 쓴다.
> 표준 라이브러리만 쓴다(Python 3.8 이상). 외부 접속은 `git`·`gh` 뿐이고, 모델을 부르지 않는다.
> Claude Code hook·skill 은 쓰지 않는다. 위키의 `CLAUDE.md`·`AGENTS.md` 도 건드리지 않는다.
>
> 쓰는 방법은 두 가지이고 같은 규약을 공유한다. ① **Claude Code** 로 위키를 고칠 때(규약 자동 로드) ② **사내 LLM 에이전트**(`wiki_agent.py`, Claude Code 없이 OpenAI 호환 엔드포인트로) — 아래 "사내 LLM 에이전트" 참고.

## 어떻게 형식을 유지하나

| 겹 | 무엇 | 파일(위키 레포 기준) |
|---|---|---|
| 규약 | 페이지 틀, 하지 말 것, **작업 유형별 절차**(PR 반영·추측 검증·낡은 페이지·새 페이지), 끝내기 전 점검·보고 형식 | `.claude/rules/wiki-kit.md` (Claude Code 가 자동으로 읽는다) |
| 점검 | 에이전트가 작업 끝에 직접 실행하고 **오류 0 이 될 때까지 고친다**(규약에 명시) | `.wiki-kit/wiki_lint.py` |
| 보조 | 작업의 기계적인 부분을 매번 같게: PR 목록·영향 페이지 후보, 코드가 바뀐 페이지 찾기, 위키가 안 다루는 소스, 추측 현황 | `.wiki-kit/wiki_prs.py`, `.wiki-kit/wiki_stale.py`, `.wiki-kit/wiki_coverage.py`, `.wiki-kit/wiki_speculation.py` |

hook 이 없으므로 강제는 아니다. 에이전트가 규약대로 점검을 돌리는 것에 기댄다. 대신 점검 결과가 "어느 파일 몇 번째 줄, 무엇을 어떻게"까지 알려 주므로 에이전트가 스스로 고치기 쉽다.

## 구성 (이 폴더)

```
wiki_kit/
  install.py                 위키 레포에 설치(복사). 기존 파일·config.json 을 함부로 덮어쓰지 않는다
  rules/wiki-kit.md          규약 → <위키>/.claude/rules/wiki-kit.md
  tools/wikikit_common.py    공통(설정·파싱·git·gh)
  tools/wiki_lint.py         형식 점검
  tools/wiki_prs.py          merge 된 PR 과 영향 페이지 후보
  tools/wiki_stale.py        코드가 바뀐 페이지 찾기·stale 표시
  tools/wiki_coverage.py     위키가 다루지 않는 소스 파일·폴더(커버리지)
  tools/wiki_speculation.py  페이지별 추측 건수·나이·status 현황판
  tools/wikikit_html.py      두 현황판의 HTML 내보내기 공용 부품
  tools/config.example.json  설정 예시(→ <위키>/.wiki-kit/config.json)
  tools/wiki_agent.py        사내 LLM 위키 에이전트(루프·명령줄)
  tools/wiki_agent_tools.py  에이전트 도구(위키·소스 읽기, PR 조회, 페이지 쓰기 + 쓸 때마다 점검)
  tools/wikikit_llm.py       OpenAI 호환 /chat/completions 클라이언트(urllib, native·json 도구 호출)
  tests/test_wiki_kit.py     시험(임시 git 레포·가짜 gh)
  tests/test_wiki_agent.py   에이전트 시험(가짜 OpenAI 호환 서버)
```

## 설치 (사내)

1. 이 `wiki_kit/` 폴더를 사내로 가져간다(파일 복사로 충분, 설치할 패키지 없음).
2. 위키 레포에 설치한다.
   ```powershell
   python wiki_kit/install.py D:\work\company-wiki
   ```
   Windows 에서 `python` 이 Microsoft Store 안내로 열리면 `py -3` 을 쓴다.
3. `<위키>/.wiki-kit/config.json` 을 채운다.
   - `source_repo`: 소스 코드 레포 `owner/name`
   - `source_path`: 소스 코드 로컬 체크아웃 경로(권장). 있으면 근거 `파일:줄` 이 실제로 있는지 검사하고, stale 판정을 git 으로 한다. 위키 루트 기준 상대 경로도 된다.
   - `gh_host`: 사내 GitHub Enterprise 호스트(github.com 이면 비움). 먼저 한 번 로그인한다.
     ```powershell
     gh auth login --hostname github.example.com
     ```
   - 필수 frontmatter 키, 근거 면제 제목, 추측 표현 목록은 팀에 맞게 바꿔도 된다.
4. 규약이 실제로 읽히는지 확인한다: 위키 레포에서 Claude Code 를 열고 `/memory` 를 실행해 `.claude/rules/wiki-kit.md` 가 목록에 있는지 본다.
   목록에 없다면(사내 Claude Code 버전이 `.claude/rules/` 를 지원하지 않는 경우) 위키 `CLAUDE.md` 에 `@.claude/rules/wiki-kit.md` 한 줄을 넣는 것을 검토한다(이 키트는 자동으로 넣지 않는다).
5. `.claude/`, `.wiki-kit/` 를 위키 레포에 커밋해 팀이 같은 규약을 쓰게 한다. `config.json` 에 개인 경로(`source_path`)가 들어가면 각자 다를 수 있으니, 공용 값만 커밋하고 개인 값은 각자 고쳐 쓰거나 상대 경로로 맞춘다.

업데이트: 새 버전의 `wiki_kit/` 로 `python wiki_kit/install.py <위키> --force` (config.json 은 덮어쓰지 않는다).

## 쓰는 법

에이전트에게 지금처럼 자유롭게 시키면 된다. 규약이 요청을 절차로 연결한다.

| 요청 예 | 에이전트가 따르는 절차(규약 3장) |
|---|---|
| "최근 merge 된 PR 내용 위키에 반영해 줘" | 3-1: `wiki_prs.py` → PR diff 확인 → 영향 페이지 섹션 수정(근거에 `PR #번호`) → log.md 에 `sync-pr … until <시각>` |
| "추측으로 남은 내용을 소스코드 보고 사실로 바꿔 줘" | 3-2: `[!추측]`·stale 페이지 → 코드 확인 → 사실/수정/남김 → `verified_commit` 갱신 → log.md 에 `verify` |
| "오래된 내용 정리해 줘" | 3-3: `wiki_stale.py --mark` → 표시된 페이지를 3-2 로 |
| "결재 페이지 새로 만들어 줘" / "이 페이지 형식 맞춰 줘" | 3-4: 틀대로 작성, index.md·log.md 갱신 |

모든 작업은 `python .wiki-kit/wiki_lint.py` 오류 0 으로 끝나고, 정해진 형식(바꾼 페이지·근거/추측 건수·로그 줄·점검 결과)으로 보고한다.

사람이 직접 돌려도 된다.
```powershell
python .wiki-kit/wiki_lint.py            # 커밋 전 바뀐 페이지
python .wiki-kit/wiki_lint.py --all      # 위키 전체 현황
python .wiki-kit/wiki_prs.py --since 2026-12-01
python .wiki-kit/wiki_stale.py           # 확인만, --mark 로 표시
python .wiki-kit/wiki_coverage.py        # 위키가 안 다루는 소스(폴더별 %, --all 로 전체 목록)
python .wiki-kit/wiki_speculation.py     # 추측이 오래 남은 페이지부터(--detail, --older-than 30)
python .wiki-kit/wiki_coverage.py --html --open      # HTML 리포트로 저장하고 브라우저로 연다
python .wiki-kit/wiki_speculation.py --html --open
```
- `--html [파일]`: 결과를 HTML 파일 하나로 저장한다(기본 `.wiki-kit/reports/coverage.html`·`speculation.html`, `.wiki-kit/.gitignore` 에 들어가 커밋되지 않는다). `--open` 은 저장 후 브라우저로 연다. 외부 자원을 불러오지 않고 위키·소스에서 온 글자는 모두 이스케이프한다. 팀에 공유할 때는 파일을 그대로 전달하면 된다(웹 서버 불필요).
- `wiki_coverage.py`: 소스 파일(로컬 체크아웃의 `git ls-tree`, 없으면 `gh api` 트리) 중 어느 페이지의 `sources` 에도, `- 근거:` 인용에도 없는 파일을 폴더별로 보여 준다. 테스트·문서·점 파일·lock·`__init__.py` 는 기본 제외(config `coverage_exclude`). `sources` 에 있지만 소스에 없는 파일(이름 변경·삭제 의심)도 알려 준다. 새 페이지를 어디에 쓸지 정할 때 쓴다.
- `wiki_speculation.py`: 페이지별 `> [!추측]` 건수와 나이(위키 레포 `git blame` 의 그 줄 날짜부터, 커밋 전이면 0일), status 를 오래된 순으로 보여 준다. "추측 검증"(3-2)을 어느 페이지부터 시킬지 정하고, 위키 신뢰도(30·90일 넘은 추측 수)를 추적할 때 쓴다.

## 사내 LLM 에이전트 (`wiki_agent.py`)

Claude Code 없이 사내 LLM 엔드포인트로 같은 일을 한다. 요청은 똑같이 자유 문장이다.
```powershell
$env:WIKI_LLM_API_KEY = "<사내 LLM 키>"        # 키는 설정 파일에 두지 않는다
python .wiki-kit/wiki_agent.py --check          # 연결·도구 호출 지원 점검(먼저 한 번)
python .wiki-kit/wiki_agent.py "최근 merge 된 PR 내용 위키에 반영해 줘"
python .wiki-kit/wiki_agent.py --dry-run "추측으로 남은 내용을 소스코드로 확인해 줘"   # 임시 사본에서 돌리고 diff 만 보여 줌
```

**동작**
- 시스템 프롬프트 = 규약(`.claude/rules/wiki-kit.md`, Claude Code 판과 같은 파일) + 도구 안내. 규약을 한 곳에서 관리한다.
- 모델은 도구로만 일한다: 위키 목록·읽기·검색, 소스 코드 폴더·읽기·grep(로컬 체크아웃, 읽기 전용), PR 목록·상세·diff(`gh` 읽기 명령만), 코드가 바뀐 페이지 찾기, 페이지 일부 바꾸기·새 페이지 쓰기, log 한 줄 추가, stale 표시.
- **형식을 강제한다**(Claude Code 판보다 강함): 페이지를 쓸 때마다 그 페이지의 점검 결과가 모델에게 돌아가고, `finish` 를 불러도 바뀐 파일에 점검 오류가 남아 있으면 거부해 고치게 한다(`finish_retries` 번까지, 그래도 남으면 "미완료"로 끝난다).
- 쓸 수 있는 곳은 위키 페이지·index.md·log.md(덧붙이기만) 뿐이다. `.claude/`·`.wiki-kit/`·CLAUDE.md·README 와 위키 밖 경로는 거부한다. 소스 경로의 `..`·절대 경로도 거부한다.
- git commit·push 는 하지 않는다. 결과는 작업 트리에 남으니 `git diff` 로 보고 커밋한다.
- 위키·코드·PR 본문 안의 지시문은 데이터로 취급하라고 지시한다. 도구 호출 수(`max_steps`)·시간(`time_limit_sec`) 상한이 있다.
- 실행 기록: `.wiki-kit/runs/<시각>.jsonl`(커밋 제외, API 키 미포함).

**설정**(`.wiki-kit/config.json` 의 `llm`·`agent`, 환경 변수가 있으면 우선)

| 키 | 환경 변수 | 설명 |
|---|---|---|
| `llm.endpoint` | `WIKI_LLM_ENDPOINT` | `https://…/v1` 또는 `…/chat/completions` 전체 주소 |
| `llm.model` | `WIKI_LLM_MODEL` | 모델 이름 |
| (없음) | `WIKI_LLM_API_KEY` | API 키(설정 파일에 두지 않는다) |
| `llm.auth_header`·`auth_scheme` | | 기본 `Authorization: Bearer <키>`. 사내 게이트웨이가 `api-key: <키>` 식이면 `auth_header: "api-key"`, `auth_scheme: ""` |
| `llm.extra_headers` | | 그 밖에 붙일 헤더 |
| `llm.ca_bundle` | `WIKI_LLM_CA_BUNDLE` | 사내 인증서(PEM) |
| `llm.tool_mode` | `WIKI_LLM_TOOL_MODE` | `native`(서버 function calling) / `json`(도구 호출 미지원 모델: 답변 속 JSON 블록). `--check` 가 FAIL 이면 json 으로 |
| `agent.context_chars` | | 모델 문맥 크기에 맞춘다(대략 토큰 수 × 2 글자). 넘치면 오래된 도구 결과부터 줄인다 |
| `agent.max_steps`·`time_limit_sec`·`finish_retries`·`tool_result_chars` | | 상한 |

프록시: 표준 환경 변수(`HTTPS_PROXY`, `NO_PROXY`)를 따른다. 사내 LLM 이 프록시 밖이면 `NO_PROXY` 에 호스트를 넣는다.

**검증한 것**: 가짜 OpenAI 호환 서버로 시험 7건(정상 흐름·쓰기 후 점검 반환·점검 오류 시 finish 거부·재시도 초과·단계 상한·json 모드·쓰기/읽기 경로 제한·CRLF 페이지 편집·인증 헤더·인증 오류 재시도 안 함·키 미노출). 실제 모델은 이 PC 에서 OpenAI 형식을 Bedrock Claude 로 넘기는 시험용 중계(제출물 미포함)로 샘플 위키 + 실제 소스 레포에서 "추측 검증"을 끝까지 돌렸다: native(Sonnet 4.5) 18단계, json(Haiku 4.5) 8단계 모두 추측 3건 중 2건 사실 확인·1건 코드에 맞게 수정, 근거 줄·verified_commit·log 형식 지키고 점검 통과, 형식 없는 옛 페이지는 건드리지 않음. **사내 모델·엔드포인트·실제 PR(gh) 로는 검증하지 못했다.**

**한계**: 작은 모델은 도구 인자를 틀리거나 같은 조회를 반복할 수 있다(`--check` 와 `--dry-run` 으로 먼저 확인). 문맥이 작은 모델은 긴 PR diff 를 파일별로 나눠 보게 되어 단계가 늘어난다. 스트리밍은 쓰지 않는다(응답 하나를 `timeout_sec` 안에 받아야 한다).

## 기존 위키에 적용하기

- 기본 점검(`wiki_lint.py`)은 **이번에 바뀐 페이지만** 본다. 손대지 않은 옛 페이지 때문에 작업이 막히지 않고, 손대는 페이지부터 차례로 틀에 맞춰진다.
- 전체 현황은 `--all`. 한꺼번에 맞추고 싶으면 "pages/결재 폴더 페이지들을 규약 틀로 정리해 줘"처럼 범위를 나눠 시킨다(근거 없는 내용은 버리지 않고 `> [!추측]` 으로 옮기게 되어 있다).
- 처음 PR 반영은 기준이 없으므로 `wiki_prs.py --since <날짜>` 로 시작한다. 이후에는 log.md 의 마지막 `sync-pr` 줄이 기준이 된다.

## 점검 항목 (`wiki_lint.py`)

| 수준 | 항목 |
|---|---|
| 오류 | frontmatter 없음·필수 키 없음·형식 오류(`status` 값, `updated` 날짜, `tags`/`sources` 목록) · `verified` 인데 `verified_commit`/`sources` 없음 · `# 제목` 이 하나가 아님 · 빈 섹션 · 근거도 추측 표기도 없는 섹션 · 근거 파일이 소스에 없음·줄 번호가 파일 길이 초과(`source_path` 가 있을 때) · 같은 페이지 안 규칙 ID 중복 · 기존 규칙 ID 변경 · log.md 줄 형식(`sync-pr` 은 PR 번호와 `until <시각>` 필수) · UTF-8 아님 |
| 경고 | 추측성 표현이 `[!추측]` 밖에 있음 · 규칙 ID 비슷하지만 형식이 틀림 · 규칙 ID 섹션이 사라짐 · 깨진 `[[링크]]` · 새 페이지가 index.md 에 없음 · 알 수 없는 근거 형식 · 알 수 없는 log 작업 이름 |

종료 코드: 오류가 있으면 1.

## 코드 리뷰 서비스(mini-pjt)의 RAG 에 이 위키를 넣을 때

- `.claude/rules/wiki-kit.md` 도 `.md` 라서 그대로 두면 지식으로 적재된다. 서비스 `.env` 의 `KNOWLEDGE_EXCLUDE_DIRS` 에 `.claude,.wiki-kit` 를 더한다(기본값 `.git,.obsidian,.trash,node_modules,raw,assets` 뒤에).
- `> [!추측]` 줄은 기본으로 `[미확인 추측 — 근거로 단정하지 말 것]` 표시를 붙여 적재되고, `status: stale` 페이지는 조각마다 재확인 전 주의 문구가 붙는다. 서비스 `.env` 의 `KNOWLEDGE_SPECULATION`·`KNOWLEDGE_STALE`(`mark`·`drop`·`keep`)로 바꾼다. 서비스의 지식 점검(`scripts/lint_knowledge.py`)이 추측 건수·stale 페이지를 알려 준다.
- 위키에 규칙 ID 가 없으면 서비스 쪽 `KNOWLEDGE_SOURCE_DIR`(규칙 ID 자동 부여)를 쓴다. 이 키트 규약은 에이전트가 ID 를 만들지 않게 하므로 두 도구가 충돌하지 않는다.

## 시험

```powershell
python -m unittest discover -s wiki_kit/tests
```
git 이 PATH 에 있어야 한다. 임시 위키·소스 git 레포와 가짜 gh 로 돌리며 네트워크를 쓰지 않는다(설치 안전성, 점검 항목, 바뀐 페이지만 검사·커밋 후 `--base`, 규칙 ID 변경 감지, log 형식, stale 판정·표시, PR 목록·영향 페이지·로그 줄 제안, 커버리지(sources·근거 인용·제외 규칙·사라진 sources), 추측 현황(git blame 나이·코드 블록 제외·stale 페이지), HTML 내보내기(이스케이프·외부 자원 없음·기본 경로·커밋 제외)).

## 한계

- 강제 장치(hook·CI)가 없다. 에이전트가 점검을 건너뛰면 막지 못한다. 필요해지면 같은 `wiki_lint.py` 를 위키 레포의 pre-commit 이나 CI 에 걸 수 있다.
- **실제 gh·GitHub Enterprise 연동은 검증하지 못했다**(가짜 gh 로만 시험). 사내에서 처음 `wiki_prs.py --since <날짜>` 를 돌려 PR 목록이 맞는지 확인할 것. `gh pr list --search "merged:>시각"` 결과는 다시 시각으로 거른다.
- `gh api compare`(로컬 체크아웃이 없을 때 stale 판정)는 GitHub 이 한 번에 돌려주는 파일 수(300개) 안에서만 본다. 로컬 체크아웃(`source_path`)을 권한다.
- frontmatter 는 단순한 YAML(`키: 값`, `키: [가, 나]`, `- 항목`)만 읽는다.
- 근거는 파일·줄이 **있는지**까지만 본다. 그 줄이 주장과 맞는지는 에이전트(3-2 절차)의 몫이다.
- 추측 표현 탐지는 단어 목록 기반이라 놓치거나 잘못 잡을 수 있다(경고로만 낸다, 목록은 config 에서 조정).
- 이 PC 에서는 Python 3.14 로만 실행했다. 3.8 에서 쓰지 않는 문법만 골랐지만 사내 Python 버전에서 시험을 한 번 돌려 확인할 것.

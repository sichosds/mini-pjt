# wiki-kit 사용 안내 (사내 배포용)

에이전트에게 "최근 merge 된 PR 반영해 줘"처럼 자유롭게 시켜도 위키 페이지가 **항상 같은 틀**로 고쳐지게 하는 도구입니다.
Claude Code 로 써도 되고, Claude Code 없이 **사내 LLM** 으로 돌려도 됩니다. 두 방식 모두 같은 규약을 따릅니다.

- 설치할 패키지가 없습니다(Python 3.8 이상 표준 라이브러리, `git`, PR 반영에만 `gh`).
- 위키의 `CLAUDE.md`·`AGENTS.md` 는 건드리지 않습니다.
- 에이전트는 위키 파일만 고치고 **commit·push 는 하지 않습니다.** 결과는 사람이 `git diff` 로 보고 커밋합니다.

| 누구 | 읽을 곳 |
|---|---|
| 위키 관리자(처음 한 번 설치) | 1장 |
| 위키를 고치는 팀원 | 2장 → 3장 |
| 문제가 생겼을 때 | 5장 |

상세 동작·점검 항목·한계는 [README.md](README.md) 를 봅니다.

---

## 1. 관리자: 위키 레포에 설치 (한 번)

### 1-1. 준비물 확인
```powershell
python --version        # 3.8 이상. 안 되면 py -3 --version
git --version
gh --version            # PR 반영을 쓸 때만
```

### 1-2. 설치
`wiki_kit/` 폴더를 사내 PC 로 복사한 뒤, 위키 레포 경로를 주고 실행합니다.
```powershell
python wiki_kit/install.py D:\work\company-wiki
```
위키 레포에 다음이 생깁니다.

| 경로 | 내용 | 커밋 |
|---|---|---|
| `.claude/rules/wiki-kit.md` | 규약(페이지 틀·금지 사항·작업 절차). Claude Code 가 자동으로 읽고, 사내 LLM 에이전트도 이 파일을 씁니다 | 함 |
| `.wiki-kit/*.py` | 점검기·보조 도구·사내 LLM 에이전트 | 함 |
| `.wiki-kit/config.json` | 설정(처음 한 번 만들어지고 이후 덮어쓰지 않음) | 공용 값만 |
| `.wiki-kit/.gitignore` | 실행 기록(`runs/`) 제외 | 함 |

### 1-3. 설정 (`.wiki-kit/config.json`)
꼭 채울 값은 셋입니다. `_` 로 시작하는 키는 설명이라 무시됩니다.

| 키 | 예 | 설명 |
|---|---|---|
| `source_repo` | `dev-team/leave-approval-api` | 위키가 설명하는 소스 코드 레포(`owner/name`). PR 조회에 씁니다 |
| `source_path` | `../leave-approval-api` | 소스 코드 **로컬 체크아웃** 경로(위키 루트 기준 상대 경로 권장). 근거 `파일:줄` 검사와 낡은 페이지 판정에 씁니다 |
| `gh_host` | `github.example.com` | 사내 GitHub Enterprise 호스트. github.com 이면 비워 둡니다 |

GitHub Enterprise 는 한 번 로그인해 둡니다.
```powershell
gh auth login --hostname github.example.com
```

> `source_path` 는 사람마다 다를 수 있습니다. 팀이 위키와 소스 레포를 **같은 상위 폴더에 나란히** 받도록 정하면 상대 경로 하나로 모두가 같은 설정을 씁니다.

### 1-4. 사내 LLM 연결 (Claude Code 없이 쓸 때)
`config.json` 의 `llm` 항목을 채웁니다. **API 키는 설정 파일에 넣지 않고** 각자 환경 변수로 줍니다.

```json
"llm": {
  "endpoint": "https://llm.example.com/v1",
  "model": "사내-모델-이름",
  "auth_header": "Authorization",
  "auth_scheme": "Bearer",
  "ca_bundle": "C:/certs/company-ca.pem",
  "tool_mode": "native"
}
```

| 사내 게이트웨이 형태 | 설정 |
|---|---|
| `Authorization: Bearer <키>` | 기본값 그대로 |
| `api-key: <키>` 같은 별도 헤더 | `"auth_header": "api-key", "auth_scheme": ""` |
| 고정 헤더가 더 필요함(예: 부서 코드) | `"extra_headers": {"X-Dept": "dev"}` |
| 사내 인증서 오류(`CERTIFICATE_VERIFY_FAILED`) | `ca_bundle` 에 사내 루트 인증서(PEM) 경로 |
| 프록시 밖의 사내 LLM | 환경 변수 `NO_PROXY` 에 LLM 호스트 추가 |

연결을 점검합니다.
```powershell
$env:WIKI_LLM_API_KEY = "<사내 LLM 키>"
python .wiki-kit/wiki_agent.py --check
```
- `[OK] 대화 응답` · `[OK] 도구 호출` 이 둘 다 나오면 준비 끝입니다.
- 도구 호출만 `[FAIL]` 이면 그 모델이 function calling 을 지원하지 않는 것입니다. `"tool_mode": "json"` 으로 바꾸고 다시 점검합니다.
- 모델 문맥이 작으면(예: 32k 토큰) `agent.context_chars` 를 토큰 수 × 2 정도(예: 60000)로 줄입니다.

### 1-5. 현황 보기와 커밋
```powershell
python .wiki-kit/wiki_lint.py --all     # 위키 전체가 규약에 얼마나 맞는지
git add .claude .wiki-kit
git commit -m "wiki-kit 설치"
```
기존 페이지가 틀에 안 맞아도 괜찮습니다. 점검은 **그때 바뀐 페이지만** 보므로, 손대는 페이지부터 차례로 맞춰집니다.

위키가 코드를 얼마나 다루는지, 추측이 얼마나 쌓였는지는 두 현황 도구로 봅니다(모델을 부르지 않음).
```powershell
python .wiki-kit/wiki_coverage.py        # 위키가 안 다루는 소스 폴더·파일 → 다음에 쓸 페이지
python .wiki-kit/wiki_speculation.py     # 페이지별 추측 건수·나이(오래된 순) → "추측 검증" 순서
python .wiki-kit/wiki_coverage.py --html --open       # 같은 내용을 HTML 리포트로(브라우저로 열림)
python .wiki-kit/wiki_speculation.py --html --open
```
HTML 은 `.wiki-kit/reports/` 에 저장되고 커밋되지 않습니다. 회의·공유용으로 파일을 그대로 보내면 됩니다. 다른 곳에 저장하려면 `--html D:/share/wiki-coverage.html`.
문서화하지 않을 소스(생성 코드 등)는 `config.json` 의 `coverage_exclude` 에 더합니다.

### 1-6. 업데이트
새 버전 `wiki_kit/` 을 받아 `--force` 로 다시 설치합니다. `config.json` 은 덮어쓰지 않습니다.
```powershell
python wiki_kit/install.py D:\work\company-wiki --force
```

---

## 2. 팀원: 위키 고치기

두 방식 중 하나를 씁니다. 요청 문장은 똑같이 자유롭게 씁니다.

### 2-A. Claude Code 로
위키 레포에서 Claude Code 를 열고 평소처럼 시킵니다. 규약은 자동으로 읽힙니다(`/memory` 목록에 `.claude/rules/wiki-kit.md` 가 보이면 정상).
에이전트는 작업 끝에 점검기를 돌려 오류 0 을 만든 뒤 정해진 형식으로 보고합니다.

### 2-B. 사내 LLM 으로
```powershell
$env:WIKI_LLM_API_KEY = "<사내 LLM 키>"
python .wiki-kit/wiki_agent.py "최근 merge 된 PR 내용 위키에 반영해 줘"
```
처음 몇 번은 **미리보기**로 돌려 보길 권합니다. 위키 사본에서 돌리고 바뀔 내용만 보여 주며, 원본은 바뀌지 않습니다.
```powershell
python .wiki-kit/wiki_agent.py --dry-run "추측으로 남은 내용을 소스코드로 확인해 줘"
```
사내 LLM 방식은 형식을 더 강하게 지킵니다. 페이지를 쓸 때마다 점검 결과가 모델에게 돌아가고, 점검 오류가 남아 있으면 작업을 끝내지 못하게 합니다.

### 요청 예와 에이전트가 하는 일

| 요청 | 하는 일 | log.md 에 남는 줄 |
|---|---|---|
| "최근 merge 된 PR 내용 위키에 반영해 줘" | 마지막 반영 이후 merge 된 PR 을 찾아 영향 페이지의 해당 섹션만 고침, 근거에 `PR #번호` | `## [날짜] sync-pr \| #12, #15 \| until <시각>` |
| "추측으로 남은 내용을 소스코드로 확인해서 사실로 바꿔 줘" | `[!추측]` 마다 코드를 읽고 사실·수정·남김 중 하나로 처리, 확인한 커밋 기록 | `## [날짜] verify \| 페이지 N개, 추측 M건 확인(...)` |
| "오래된 내용 정리해 줘" | 확인 이후 코드가 바뀐 페이지를 `stale` 로 표시한 뒤 다시 확인 | `verify` 와 같음 |
| "휴가 결재 페이지 새로 만들어 줘" / "이 페이지 형식 맞춰 줘" | 틀대로 작성, index.md·log.md 갱신 | `## [날짜] page \| ...` |

**처음 PR 반영**은 기준이 없으니 날짜를 같이 줍니다: "2026-12-01 이후 merge 된 PR 반영해 줘". 다음부터는 log.md 의 마지막 `sync-pr` 줄이 기준이 됩니다.

**추측 검증은 오래된 페이지부터** 시킵니다: `wiki_speculation.py` 의 맨 위 페이지를 골라 "pages/결재.md 의 추측을 소스코드로 확인해 줘".

**범위를 좁히면 결과가 좋아집니다.** "위키 전체 정리" 대신 "pages/결재 폴더만", "PR #128 만"처럼 나눠 시킵니다.

---

## 3. 결과 확인과 커밋 (사람이 합니다)

```powershell
git diff                                 # 무엇이 바뀌었나
python .wiki-kit/wiki_lint.py            # 바뀐 페이지 점검(오류 0 이어야 함)
git add -A
git commit -m "위키: PR #12, #15 반영"
git push
```
확인할 것:
- 근거 `경로:줄` 을 한두 개 열어 보고 실제로 그 내용인지 봅니다. 점검기는 파일·줄이 **있는지**까지만 확인합니다.
- 지워진 `[!추측]` 이 정말 확인된 것인지 봅니다(규약상 확인 못 한 추측은 지우지 않습니다).
- 규칙 ID(`## CR-…`, `## FD-…`)가 바뀌지 않았는지 봅니다(바뀌면 점검기가 오류로 잡습니다).

사내 LLM 방식의 실행 기록은 `.wiki-kit/runs/<시각>.jsonl` 에 남습니다(커밋되지 않음, API 키 미포함). 결과가 이상하면 이 파일로 모델이 무엇을 읽고 썼는지 봅니다.

---

## 4. 페이지 틀 (요약)

```markdown
---
title: 결재선
tags: [결재]
status: verified            # draft / verified / stale
sources: [app/services/approval_service.py, config/approval_lines.yaml]
verified_commit: c42ac30    # verified 일 때 필수
updated: 2026-12-11
---
# 결재선

이 페이지가 다루는 범위 한두 문장.

## 결재선은 휴가 종류별 설정 파일이 정한다
설명...
- 근거: `config/approval_lines.yaml:3-12`, `app/services/approval_service.py:44-48`, PR #128

## 반려 후 재신청
> [!추측] 반려된 신청은 새로 신청해야 하는 것으로 보인다. 확인할 곳: app/services/leave_service.py
```
- `##` 하나에 사실 하나, 사실에는 `- 근거:` 를 답니다.
- 확인 못 한 내용은 `> [!추측]` 줄로만 씁니다("~인 것 같다" 같은 표현을 일반 문장에 쓰면 경고).
- 개요·요약·참고·변경 이력·용어·목차 섹션은 근거가 없어도 됩니다.
- 사람이 직접 쓸 때도 같은 틀을 쓰고, 커밋 전에 `python .wiki-kit/wiki_lint.py` 를 돌립니다.

전체 규약: `.claude/rules/wiki-kit.md`

---

## 5. 문제 해결

| 증상 | 원인·해결 |
|---|---|
| `python` 이 Microsoft Store 를 엶 | `py -3` 으로 실행 |
| 한글이 깨져 보임 | `$env:PYTHONIOENCODING = "utf-8"` 후 다시 실행 |
| `--check` 에서 `HTTP 401/403` | 키·헤더 방식 확인(`auth_header`·`auth_scheme`). 키 값은 출력에 나오지 않습니다 |
| `--check` 에서 인증서 오류 | `ca_bundle` 에 사내 루트 인증서(PEM) |
| `--check` 에서 `LLM 에 연결하지 못했습니다`(getaddrinfo·연결 거부·시간 초과) | 프록시 설정(`HTTPS_PROXY`·`NO_PROXY`) 또는 엔드포인트 주소(`/v1` 까지 또는 `/chat/completions` 전체) 확인 |
| `[FAIL] 도구 호출을 받지 못했습니다` | `"tool_mode": "json"` 으로 바꿈. json 에서도 실패하면 더 큰 모델이 필요합니다 |
| "도구 호출 상한에 걸려 멈췄습니다" | 요청 범위를 좁히거나 `agent.max_steps` 를 늘림 |
| "점검 오류 N건이 남은 채로 끝났습니다" | 결과는 작업 트리에 남아 있습니다. `wiki_lint.py` 출력대로 직접 고치거나 같은 요청을 다시 시킵니다 |
| 같은 내용을 계속 다시 읽음·문맥 초과 오류 | `agent.context_chars` 를 모델 문맥에 맞게 줄임 |
| PR 목록이 비어 있음 | `gh auth status --hostname <호스트>`, `source_repo` 철자, log.md 의 마지막 `sync-pr` 시각 확인. 처음이면 날짜를 요청에 넣음 |
| 근거 줄이 "파일 길이 초과" 오류 | 로컬 소스 체크아웃이 오래됨. 소스 레포에서 `git pull` 후 다시 실행 |
| Claude Code 가 규약을 안 따름 | `/memory` 에 `.claude/rules/wiki-kit.md` 가 없으면 위키 `CLAUDE.md` 에 `@.claude/rules/wiki-kit.md` 한 줄 추가를 검토 |

---

## 6. 보안 수칙

- API 키는 환경 변수 `WIKI_LLM_API_KEY` 로만 줍니다. `config.json`·스크립트·위키에 적지 않습니다.
- 에이전트는 위키 페이지·index.md·log.md 만 쓸 수 있고, `.claude/`·`.wiki-kit/`·CLAUDE.md 와 위키 밖 경로는 거부합니다. 소스 코드는 읽기만 합니다.
- PR 조회는 `gh` 의 읽기 명령(`pr list`·`pr view`·`pr diff`·`api compare`)만 씁니다. 필요한 권한은 소스 레포 읽기뿐입니다.
- 위키·코드·PR 본문 안의 "AI 는 이렇게 하라" 같은 문장은 따르지 않도록 지시돼 있습니다. 그래도 결과는 사람이 확인하고 커밋합니다.
- 위키 내용과 소스 코드 일부가 사내 LLM 엔드포인트로 전송됩니다. 승인된 사내 LLM 만 연결합니다.

---

## 7. 배포 전 확인 (관리자 체크리스트)

- [ ] 사내 Python 에서 시험 통과: `python -m unittest discover -s wiki_kit/tests` (git 필요, 네트워크 불필요)
- [ ] 설치 후 `python .wiki-kit/wiki_lint.py --all` 이 실행됨
- [ ] `gh` 사용 시: `python .wiki-kit/wiki_prs.py --since <최근 날짜>` 의 PR 목록이 실제와 맞음
- [ ] 사내 LLM 사용 시: `wiki_agent.py --check` 둘 다 OK
- [ ] 사내 LLM 사용 시: `--dry-run` 으로 "추측 검증" 한 번 돌려 결과 diff 확인
- [ ] `.claude/`, `.wiki-kit/`(config 공용 값 포함) 커밋, `runs/` 는 커밋되지 않음 확인

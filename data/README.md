# data/ — 업무지식 RAG 문서

> **교육용 더미 데이터입니다.** 가상 제품 "사내 신청·결재 API"(연차 신청·결재)의 코딩 규칙과 기능 문서이며, 실제 회사·제품과 무관합니다.

대상 코드는 별도 비공개 레포 `leave-approval-api` 입니다. 문서는 `##` 제목마다 고정 ID(예: `CR-SQL-001`)를 가지며, 파일 이름이 `doc_id` 입니다.

| 문서 | ID 접두사 | 내용 |
|---|---|---|
| `coding_rules_python.md` | CR-PY | 파이썬 코딩 규칙 |
| `coding_rules_sql.md` | CR-SQL | SQL·스키마 변경 규칙 |
| `coding_rules_security.md` | CR-SEC | 비밀 값·개인정보·입력 검증 |
| `api_conventions.md` | CR-API | API 응답·오류 규약 |
| `feature_leave_request.md` | FD-LR | 휴가 신청 기능 |
| `feature_approval_flow.md` | FD-AP | 결재 흐름 |
| `feature_leave_balance.md` | FD-BL | 연차 발생·이월·갱신 |
| `feature_notification.md` | FD-NT | 알림 |
| `feature_config_files.md` | FD-CF | 설정 파일을 바꿀 때 함께 고칠 곳 |

## 대상 레포 사본(`leave-approval-api.bundle`)

평가·시연을 GitHub 토큰 없이 재현하기 위한 대상 레포의 git bundle 입니다(HEAD `c42ac30`, `evaluation/scenarios/scenarios.json` 의 `head_sha` 와 같음). 서버 `.env` 에 `REPO_LOCAL_PATH=data/leave-approval-api.bundle` 을 주면 서버가 GitHub 대신 여기서 HEAD 를 가져옵니다. 지식 문서가 아니라 RAG 적재 대상이 아닙니다(`*.md` 만 적재).

# API 규약

> 교육용 더미 데이터입니다. 가상 제품 "사내 신청·결재 API"의 규약입니다.

## CR-API-001 응답은 항상 `{"data": ..., "error": ...}` 이다
- 규칙: 성공이면 `{"data": 결과, "error": null}`, 실패면 `{"data": null, "error": {"code": 코드, "message": 설명}}` 로 응답한다. 키는 항상 둘 다 둔다.
- 라우터는 이 형태의 dict 를 반환한다(`app/routers/`).

## CR-API-002 서비스 예외는 정해진 오류 코드로 바뀐다
- 규칙: 변환은 `app/main.py` 의 예외 처리기가 한다. 라우터와 서비스에서 직접 HTTP 상태를 만들지 않는다.

| 예외 | HTTP | error.code |
|---|---|---|
| `ValueError` | 400 | `INVALID_REQUEST` |
| `LookupError` | 404 | `NOT_FOUND` |
| `PermissionError` | 403 | `FORBIDDEN` |

## CR-API-003 요청·응답 필드 이름을 함부로 바꾸지 않는다
- 규칙: 이미 공개한 요청·응답의 필드 이름(예: `employee_id`, `approver_id`)을 바꾸면 이 API 를 쓰는 모든 클라이언트가 깨진다. 이름을 바꾸려면 새 이름과 옛 이름을 함께 지원하는 기간을 두고, 문서(`docs/API_EXAMPLES.md`)와 테스트를 함께 고친다.

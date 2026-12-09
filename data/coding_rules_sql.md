# SQL 코딩 규칙

> 교육용 더미 데이터입니다. 가상 제품 "사내 신청·결재 API"의 규칙입니다.

## CR-SQL-001 SQL 은 문자열 연결로 만들지 않고 파라미터로 바인딩한다
- 규칙: 사용자 입력을 f-string, `+`, `%`, `.format()` 으로 SQL 문장에 끼워 넣지 않는다. `:name` 형태의 이름 있는 파라미터에 값을 담아 `execute(sql, params)` 로 넘긴다.
- 나쁜 예: `conn.execute(f"SELECT ... WHERE employee_id = '{employee_id}'")`
- 좋은 예: `conn.execute("SELECT ... WHERE employee_id = :employee_id", {"employee_id": employee_id})`
- 이유: SQL 인젝션을 막는다. 위반은 심각도 상으로 본다.

## CR-SQL-002 스키마를 바꾸면 마이그레이션·스냅샷·쿼리를 함께 고친다
- 규칙: 테이블·열을 바꿀 때는 `sql/migrations/` 에 번호가 이어지는 새 파일을 추가하고, 같은 변경에서 `sql/schema.sql`(현재 스냅샷)과 그 열을 쓰는 `sql/queries/*.sql`, 코드의 인라인 SQL 도 함께 고친다.
- 이미 적용된 마이그레이션 파일은 고치지 않는다.
- 이유: 열 이름만 바꾸고 다른 쿼리를 두면 실행 시점에 `no such column` 오류가 난다.

## CR-SQL-003 `SELECT *` 를 쓰지 않는다
- 규칙: 필요한 열만 이름으로 적는다.
- 이유: 열이 추가·삭제될 때 호출부가 조용히 어긋나는 것을 막는다.

## CR-SQL-004 반복해서 쓰는 조회는 `sql/queries/` 에 둔다
- 규칙: 두 곳 이상에서 쓰거나 긴 조회는 `sql/queries/<이름>.sql` 에 두고 `app/db.py` 의 `load_query` 로 읽는다. 짧은 한 번짜리 문장은 코드 안에 둘 수 있다(바인딩은 CR-SQL-001 을 따른다).

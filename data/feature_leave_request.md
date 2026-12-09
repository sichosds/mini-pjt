# 기능: 휴가 신청

> 교육용 더미 데이터입니다. 가상 제품 "사내 신청·결재 API"의 기능 설명입니다.

구현: `app/services/leave_service.py` 의 `create_request`, `cancel_request`, `list_requests`. API 는 `app/routers/leave.py`.

## FD-LR-001 과거 날짜로는 신청할 수 없다
- 시작일이 오늘(한국 시간)보다 빠르면 거부한다. 병가(`sick`)만 `config/leave_types.yaml` 의 `allow_backdate_days`(7일)까지 소급을 허용한다.
- 구현: `leave_service.check_start_date`.

## FD-LR-002 기간이 겹치는 신청은 막는다
- 같은 직원의 진행 중(PENDING)·승인(APPROVED) 신청과 기간이 하루라도 겹치면 거부한다. 반려·취소된 신청은 무시한다.
- 구현: `leave_service.has_overlap`, 조회는 `sql/queries/overlap_check.sql`.

## FD-LR-003 반차는 하루만 신청하고 0.5일로 센다
- `half_day` 신청은 시작일과 종료일이 같아야 하며 0.5일이다. 여러 날에 반차를 걸면 거부한다.

## FD-LR-004 휴가 일수는 한 곳에서만 계산한다
- 주말과 `config/holidays.yaml` 의 공휴일을 뺀 업무일 수다. 계산은 `app/utils/dates.py` 의 `calculate_leave_days` 만 한다.
- 이 함수를 호출하는 곳: `leave_service.create_request`(신청 시), `approval_service.decide`(최종 승인 시 차감 일수 재계산), `report_service.monthly_report`(월별 구간 계산). 반환 형식을 바꾸면 세 곳을 모두 고쳐야 한다.
- 업무일이 하나도 없는 기간(주말·공휴일만)은 신청할 수 없다.

## FD-LR-005 연차는 잔여가 부족하면 신청할 수 없다
- 연차(`annual`)처럼 `deduct_balance: true` 인 종류는 신청 일수가 시작일 연도의 잔여 연차보다 크면 거부한다. 병가·경조휴가는 잔여를 보지 않는다.
- 구현: `balance_service.remaining`.

## FD-LR-006 신청 취소는 본인이 진행 중일 때만 한다
- 신청자 본인만, 상태가 PENDING 일 때만 취소할 수 있다. 취소하면 아직 대기 중인 결재 단계도 취소된다. 구현: `leave_service.cancel_request`.

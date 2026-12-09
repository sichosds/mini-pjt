# 설정 파일을 바꿀 때 함께 고칠 곳

> 교육용 더미 데이터입니다. 가상 제품 "사내 신청·결재 API"의 설정 설명입니다.

설정은 `config/` 아래 yaml 이며 `app/config.py` 의 `load_yaml`, `load_settings` 가 읽는다.

## FD-CF-001 새 휴가 종류를 추가할 때 고칠 곳
휴가 종류를 하나 추가하면 아래를 **모두** 같은 변경에서 고친다. 하나라도 빠지면 그 종류의 신청이 실패하거나 잘못 처리된다.
1. `app/models.py` 의 `LeaveType` 열거형에 값을 추가한다.
2. `config/leave_types.yaml` 에 같은 키로 항목(`label`, `deduct_balance`, `needs_document`)을 추가한다.
3. `config/approval_lines.yaml` 에 같은 키로 `short`·`long` 결재선을 추가한다. 없으면 `build_approval_line` 이 `KeyError` 를 던진다.
4. 연차를 차감하는 종류라면 `deduct_balance: true` 로 하고 FD-BL 규칙과 맞는지 확인한다.
5. `tests/` 에 새 종류의 신청·결재 테스트를 추가한다(CR-PY-007).

## FD-CF-002 공휴일은 해마다 갱신한다
- `config/holidays.yaml` 의 공휴일 목록은 매년 다음 해분을 추가한다. 목록에 없는 해의 공휴일은 업무일로 계산된다.

## FD-CF-003 이월·부여·재시도 설정을 바꿀 때
- `config/settings.yaml` 의 `max_carry_over`, `annual_grant_days`, `notify_max_retries` 를 바꾸면 `tests/test_balance_service.py`, `tests/test_notification_service.py` 의 기대값도 함께 고친다. 설정 이름을 바꾸면 `balance_service`, `notification_service` 의 참조도 고친다.

## FD-CF-004 결재선의 담당자 지정
- `config/approval_lines.yaml` 의 `role_overrides` 는 역할에 직원을 고정한다(예: `hr`). 직원이 바뀌면 이 값을 고친다. 비밀 값은 yaml 에 두지 않는다(CR-SEC-001).

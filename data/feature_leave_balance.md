# 기능: 연차 발생·이월·갱신

> 교육용 더미 데이터입니다. 가상 제품 "사내 신청·결재 API"의 기능 설명입니다.

구현: `app/services/balance_service.py` 의 `get_balance`, `remaining`, `deduct`, `should_renew`, `renew_year`. API 는 `app/routers/balance.py`. 테이블은 `leave_balances`.

## FD-BL-001 잔여 연차의 계산식
- 잔여 = 부여(`granted`) + 이월(`carried_over`) − 사용(`used`). 해당 연도 행이 없으면 모두 0 이다.

## FD-BL-002 연차는 매년 15일을 부여한다
- 부여 일수는 `config/settings.yaml` 의 `annual_grant_days`(15)다.

## FD-BL-003 갱신일은 매년 1월 1일(한국 시간)이다
- `should_renew` 는 한국 시간 기준 1월 1일에만 참이다. 현재 날짜는 `dates.today_kst()` 로 구하고 `date.today()` 나 `datetime.now()` 를 직접 쓰지 않는다(CR-PY-006).
- 갱신은 `renew_year(conn, year)` 가 한다. 갱신 시점이 1월 1일이 아닌 날이나 시간대가 다른 서버에서 실행되면 이월 계산이 틀어진다.

## FD-BL-004 이월은 최대 5일까지다
- 전년도 잔여(음수는 0)를 `settings.yaml` 의 `max_carry_over`(5) 까지만 새 해로 이월한다. 나머지는 소멸한다.
- 갱신된 해의 연차 행은 `INSERT OR REPLACE` 로 만들고 사용량은 0 에서 시작한다.

## FD-BL-005 차감은 잔여 범위 안에서만 한다
- `deduct` 는 0 이하 일수와 잔여보다 큰 일수를 거부한다(`ValueError`). 차감은 시작일이 속한 연도의 잔액에서 한다.

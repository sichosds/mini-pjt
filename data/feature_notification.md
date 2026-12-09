# 기능: 알림

> 교육용 더미 데이터입니다. 가상 제품 "사내 신청·결재 API"의 기능 설명입니다.

구현: `app/services/notification_service.py` 의 `build_message`, `send_webhook`, `notify`. 기록은 `notification_log` 테이블.

## FD-NT-001 알림을 받는 사람
- 새 신청이 만들어지면 첫 결재자에게 `approval_requested`, 중간 단계가 승인되면 다음 결재자에게 `approval_requested`, 최종 승인·반려되면 신청자에게 `approved`·`rejected` 를 보낸다.
- `notify` 의 `employee_id` 는 신청자가 아니라 **수신자**다.

## FD-NT-002 전송은 최대 3번 시도하고 결과를 기록한다
- 시도 횟수는 `config/settings.yaml` 의 `notify_max_retries`(3)다. 성공하면 즉시 멈춘다. 결과(SENT 또는 FAILED)와 시도 횟수를 `notification_log` 에 남긴다.
- 전송이 끝내 실패해도 예외를 던지지 않고 `False` 를 돌려준다. 신청과 결재 흐름은 멈추지 않는다.
- 웹훅 주소는 비밀 값이므로 환경 변수 `NOTIFY_WEBHOOK_URL` 에서 읽는다(CR-SEC-001).

## FD-NT-003 알림 본문에 신청 사유를 넣지 않는다
- 본문은 신청자, 휴가 종류, 기간만 담는다. 사유(`reason`)는 개인정보라 넣지 않는다(CR-SEC-002). 새 알림 종류를 추가할 때도 `TEMPLATES` 에 사유 자리를 만들지 않는다.

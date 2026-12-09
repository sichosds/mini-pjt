# 기능: 결재 흐름

> 교육용 더미 데이터입니다. 가상 제품 "사내 신청·결재 API"의 기능 설명입니다.

구현: `app/services/approval_service.py` 의 `build_approval_line`, `resolve_role`, `create_approvals`, `decide`, `pending_for`. API 는 `app/routers/approval.py`.

## FD-AP-001 결재선은 설정 파일이 정한다
- 휴가 종류와 일수에 따라 `config/approval_lines.yaml` 의 결재선(역할 순서)을 쓴다. 일수가 `long_threshold_days`(2일)를 넘으면 `long`, 아니면 `short` 결재선이다.
- 역할(`manager`, `dept_head`, `hr`)은 `resolve_role` 이 실제 직원 번호로 바꾼다. `role_overrides` 에 지정한 직원이 있으면 그 직원이 먼저다.
- 신청자 본인과 중복 결재자는 결재선에서 뺀다. 결과가 비면 인사(`hr`) 담당자 한 명으로 대신하고, 그것도 없으면 오류다.
- 결재선 설정이 없는 휴가 종류는 신청을 만들 수 없다(`KeyError`).

## FD-AP-002 본인 신청은 결재할 수 없다
- 결재선을 만들 때 본인을 빼는 것과 별개로, `decide` 에서도 결재자와 신청자가 같으면 `PermissionError` 로 거부한다. 두 곳에서 모두 막는 것이 규칙이다.
- 위반(검사 제거)은 심각도 상으로 본다.

## FD-AP-003 결재는 순서대로 한다
- 앞 단계가 승인되기 전에는 다음 결재자가 처리할 수 없다. 현재 차례가 아니면 `PermissionError`. 결재자에게 보이는 대기 목록(`pending_for`)도 자기 차례인 신청만 보여 준다.

## FD-AP-004 반려에는 사유가 필요하다
- 반려하려면 사유(comment)가 있어야 한다. 반려하면 신청은 REJECTED, 남은 대기 단계는 CANCELLED 가 되고 연차는 차감되지 않는다.

## FD-AP-005 연차는 최종 승인 때 한 번만 차감한다
- 마지막 단계가 승인되면 `calculate_leave_days` 로 일수를 다시 계산해 신청의 `days` 를 갱신하고, `deduct_balance: true` 인 종류만 `balance_service.deduct` 로 차감한다. 중간 단계 승인에서는 차감하지 않는다.

## FD-AP-006 처리된 신청은 다시 결재할 수 없다
- 상태가 PENDING 이 아닌 신청에 `decide` 를 호출하면 `ValueError` 다.

## FD-AP-007 결재 결과는 알린다
- 다음 단계가 있으면 다음 결재자에게, 최종 승인·반려면 신청자에게 알림을 보낸다(FD-NT-001). 알림 실패는 결재 결과를 바꾸지 않는다.

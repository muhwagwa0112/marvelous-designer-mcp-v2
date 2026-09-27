# 보고: 중간 보존과 최종 성공을 구분

## 중간 상태

제목은 `작업 계속 중` 또는 `미완료 실행 중단 기록`이다. goal_status ACTIVE/product_ready false, 현재 source/installed 후보의 차이, 미해결 requirement IDs, 다음 가능한 task/action, 원래 요청과 signed checkpoint, 보호 상태/진짜 외부 제한, 실행 예산 이력, 로그와 hash를 쓴다.

"완료했습니다. 단, native는 미실행", "범위 내 완성", "코드는 끝났고 남은 것은 검증뿐", "최종 ZIP"을 쓰지 않는다. 실제 코드 기능이 완료됐다는 개별 사실은 증거 수준을 붙여 설명할 수 있지만 제품 종료 선언으로 연결하지 않는다.

## 최종 성공

독립 attestation을 통과한 source/runtime과 exact contract를 적는다. 모든 필수 범위, 실제 native/consumer/install 결과, 미해결 required0, original/default/main/원격 불변, 최종 실행법·되돌리기·ZIP·patch·checksum을 포함한다. 상위 완료 권한은 말투·보고서 제목이 아니라 guard 결과다.

`FINAL_SUBMISSION`의 axes true는 여전히 검증 전 주장이다. 검증기는 원시 결과로 다시 확인한다. 보고서를 작성한 모델은 자신의 "완료" 문장을 증거로 되읽지 않는다.

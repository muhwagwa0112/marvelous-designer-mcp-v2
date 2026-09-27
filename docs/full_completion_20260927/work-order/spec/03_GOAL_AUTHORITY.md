# 상위 목표·하위 단계·실행 중단의 분리

## 유일한 목표

`FULL_PRODUCT_COMPLETE`는 다음 논리곱이다.

```
implementation ∧ offline ∧ native ∧ surface ∧ evidence ∧ installation ∧ delivery
∧ all_frozen_required_cases_pass
∧ no_open_required_defect
∧ no_unresolved_candidate_mutation
∧ independently_verified_attestation
```

가중 평균, 99%, 코드 작성률, 테스트 개수, 안전하게 중단했음, 제품 목표의 일부를 제외한 별도 score는 이 논리식을 대체하지 못한다.

상위 goal: ACTIVE → QUALIFYING → VERIFYING → COMPLETE. COMPLETE 외 성공 terminal 없음.
실행 session: RUNNING / INTERRUPTED_CAPACITY / WAIT_EXTERNAL / HOLD_UNCERTAIN. 이 값은 상위 goal 종료 값이 아니다.
하위 task: PENDING / IN_PROGRESS / CODE_READY / VERIFIED / BLOCKED. CODE_READY는 다음 구현 의존성만 열며 release 필수 조건을 충족하지 않는다.

## 과거 규칙 대체표

| 과거 규칙 | 현재 규칙 |
|---|---|
| T06 보고·부분 ZIP을 끝으로 incident 종료 | C03의 하위 checkpoint. C04~C11을 계속 수행 |
| full suite/surface 이번 실행 금지 | C01~C03 디버그 중 반복 금지. C10의 최종 검증은 필수 |
| 3600초/총횟수 소진 시 작업 종료 | 진행 중 native는 보존, 새 부작용 발행 중단, session interruption만 기록. 제품 goal은 ACTIVE |
| 미구현 항목을 residual로 적으면 납품 완료 | checkpoint 보존 가능. 해당 필수 obligation이 해소될 때까지 최종 납품 아님 |
| 각 task implementation 모두 implemented면 마감 | 실앱/소비툴/설치 증거까지 필요 |
| 질문 없이 종료하기 위해 보호 상태로 분류 | 실제 권한·사용자 소유 상태의 외부 증거가 있을 때만 WAIT_EXTERNAL. 내부 배선 결함은 수정 |

## 계속 작업해야 하는 조건

안전한 읽기, 코드 수정, 오프라인 회귀, 이미 승인된 후보 설치, 소유가 검증된 빈 MD 인스턴스, 독립적인 미구현 기능 중 수행 가능한 것이 남아 있으면 보고로 반환하지 않는다. 하나의 live 경로가 불확실하면 그 인스턴스의 후속 mutation만 중단하고 독립 작업은 계속한다.

모든 실행 수단이 실제로 막힌 경우 한 번만 정확한 blocker와 원시 증거를 기록한다. 같은 blocker 확인을 반복하며 토큰을 소모하지 않는다. 숨겨진 자격증명 입력이나 사용자 작업 종료를 요구하지 않는다. 이전에 존재했던 PID만으로 종료하거나 새 PID를 과거 인스턴스로 간주하지 않는다.

## 목표 보존

감독 저장소에 contract hash, goal ID, pending requirement IDs, 마지막 검증 candidate, 원래 request IDs, 다음 구체 명령, 보호해야 할 원본 경로와 해시를 저장한다. 모델 컨텍스트가 축약되거나 새 작업자로 바뀌어도 이 기록을 읽는다. 실행 결과가 없으면 NOT_RUN으로 유지한다. 상위 완료를 호출하는 유일한 경로는 C11의 guard 결과다.

# C01 — 시작·정산·예산 상태의 실제 연결

## 1. run identity 분리

`goal_id`는 제품 목표, `incident_id`는 장애 묶음, `run_id`는 실제 실행, `source_run_id`는 원본 설치/호스트 기록의 ID다. 네 값을 같은 문자열로 하드코딩하지 않는다.

`--run-root`의 원본 install/launch receipt를 읽을 때 해당 receipt의 기대 run ID를 supervisor가 고정한 source run registry에서 읽는다. receipt의 run_id를 현재 goal ID로 바꾸거나 복제해서 통과시키지 않는다. 신규 실행은 고유 run ID와 install·launch·broker 기록을 처음부터 발행한다.

## 2. 원본 정산과 신규 후보 시작 분리

`inspect-original`은 원래 sidecar/DB/queue/config/hash를 읽는다. MD 프로세스나 broker 서비스가 종료돼도 원본 데이터의 읽기·분류는 가능해야 한다. 새로운 NativeBridge/session을 먼저 만들어 bootstrap을 요구하지 않는다.

`settle-original`은 authenticated context에서 기존 `settle_request`를 호출한다. 단순 inspect를 성공한 정산으로 보고하지 않는다. receipt 존재는 `observe`로 원래 요청을 정산; signed no-entry는 기존 reconciler; issued 회수는 원본 binding/effects/scope/leadership/guard/CAS가 모두 맞을 때만 가능하다. 조건이 불명확하면 원래 결과는 미확인으로 남긴다. 과거 unknown job을 completed로 바꾸지 않는다.

`prepare-candidate`는 기존 build/install/bootstrap/ownership 경로를 조합한다. 현재 설치가 같은 후보이면 재사용; 다른 후보이면 자체 entry만 hash-guarded retirement/새 isolated environment로 처리한다. 타인/default entry는 유지한다. 라이선스가 허용하는 자체 빈 인스턴스만 launch한다. 같은 title 충돌을 새 title 무한 증식으로 피하지 말고 기존 owned deployment의 수명주기를 해결한다. 원본 상태를 확인할 수 없으면 그 인스턴스에 입력하지 않으며 독립 code 작업을 진행한다.

## 3. 오류 분류

`CODE_DEFECT`: import·AttributeError·잘못된 내부 field·run-ID 혼동·필수 setup 미생성. 구현 문제이며 종료 근거가 아니다.
`INVALID_INPUT`: 손상/불일치 사용자 또는 작업 payload. 원본 보존·지정 입력 생성 절차 수정.
`TRANSIENT_UI_FAILURE`: selector/COM/timeout 관측. C02 최소 재현과 원래 요청 정산.
`EXTERNAL_AUTH_REQUIRED`: 실제 로그인/라이선스/UAC 관측. 입력하지 않음.
`PROTECTED_USER_STATE`: 타인 소유 PID/문서/설정과 충돌한다는 관측. 건드리지 않음.
`EXECUTION_CAPACITY_EXHAUSTED`: 하네스 실제 한도. 추정 시간/코드량만으로 선언 금지.

범용 `except Exception -> HALTED_PROTECTED_STATE`는 제거한다. unknown exception은 CODE_DEFECT 또는 UNCLASSIFIED_FAILURE로 보존하고 원인 최소 재현을 수행한다.

## 4. 원장 연결

예약 → 실제 action → 결과 → 정산 참조는 append-only다. `uncertain` 결과는 삭제하거나 completed로 덮지 않는다. `settlement_resolved` event가 원래 action/request를 가리키고, downstream gate는 원래 실패 및 그 후 정산을 함께 읽는다. `inspect`로는 이 event를 만들 수 없다. 소진된 이전 incident 원장을 reset하지 않는다.

수정 후 CLI 통합 검사는 실제 store를 사용해 prepare 준비, inspect 무변경, settle의 좁은 변경, 다음 probe 재개, 입력 전 차단을 확인한다. 반환 dict에 status만 맞추는 테스트를 쓰지 않는다.

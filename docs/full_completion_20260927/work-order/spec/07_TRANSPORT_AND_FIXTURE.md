# C02–C03 — 공통 transport와 저장 경계 재개

## C02 진단 계약

정확한 `domain.read(workflows=['scene_info'], max_calls=1)` 한 건을 시작점으로 한다. setup의 bootstrap/runtime 호출은 별도 계수다. read가 암묵적으로 inspect 전체로 확장되지 않는지 commands_v4에서 확인한다.

같은 request_id에 다음 사건을 연결한다: 발행 시각, UI worker 시작, process/owner 검증, input lock, foreground, entry selector, nested selector, dispatcher input 시도/반환, native entry/return/receipt, broker 정산. 시간은 단조 시각의 상대 경과와 UTC 상관값을 분리한다. UI 진단은 비권위 evidence이며 SDK 진입을 증명하지 않는다.

현재 8초 UI·120초 call 예산을 원인 진단 없이 올리지 않는다. generic COM 예외를 삼키지 않되 민감한 window 내용·경로·locals·credential는 로그에서 제외한다. 원인 class/HRESULT/승인된 basename·line·function, 최대4 causes/32 frames, bounded selector metadata를 보존한다. 원래 error를 진단 getter가 덮지 않게 한다.

| 실제 관측 | 수정 방향 | 금지 |
|---|---|---|
| nested item 미게시 | 같은 owned popup에서 남은 deadline 내 passive reacquire | 시간 budget 초기화·무제한 전체 desktop walk |
| stale wrapper/COM element unavailable | 실패한 UIA 객체 폐기, 현재 owned root 재취득 | 다른 process/popup의 같은 label 클릭 |
| ambiguous target | wrapper/bundle/owner identity와 정확 label 확인 | 첫 항목·좌표 강제 선택 |
| foreground 손실 | scoped focus 획득·검증, 안 되면 입력 중단 | 활성창 추측 입력 |
| 입력 전 거부/issued | 원본 CAS 정산 후 새 진단 action | 같은 mutation blind resend |
| input/entry 불확실 | 원래 request settlement, 후속 mutation 중단 | 로그 없음으로 no-entry 선언 |

원인이 밝혀졌다고 주장하려면 실패 타임라인과 그 원인에 대응하는 수정/회귀가 있어야 한다. 우연한 한 번 성공은 원인 해결이 아니다. C02에서 동일 후보 5회 smoke, C10에서 고정 30회(10/10/10) 전체 결과를 기록한다. 한 번 실패하면 그 sequence는 실패이며 성공 표본만 보충하지 않는다.

## C03 단계 모델

`create_and_save → SAVED → raw_observe → RAW_OBSERVED → restore_catalog → RESTORED → verify → VERIFIED`.

SAVED의 의미는 원래 Save가 서명된 artifact bytes를 만들었고, 원단 sidecar/capture·checkpoint·생성 이력이 같은 소유 실행에 연결돼 있다는 것이다. **추가 scene read 전에** 이 경계를 원자적으로 저장한다. RAW_OBSERVED는 보충 전 실제 import 결과, RESTORED는 빠진 원단을 명시 asset으로 복원한 결과, VERIFIED는 모든 필수 비교가 끝난 결과다. 어떤 경계도 제품 전체 COMPLETE가 아니다.

### 실제 관측자 분리

제출자 A를 별도 프로세스로 실행한다. A는 job_id와 submit receipt를 영속화한 후 종료한다. broker와 MD는 계속 실행된다. 감독자 B는 SAVED 경계의 원래 request/파일을 읽는다. 관측자 C는 동일 fixture_execution_id의 다음 단계만 resume한다. A exit 시각, broker PID/creation, SAVED 생성 시각, C의 새 process/session과 실행 결과를 기록한다. 변수를 `detached=True`로 넣거나 budget만 차감하는 것은 검사 실패다.

### 중복 방지

각 native mutation은 `(fixture_execution_id,stage,logical_substep,target_identity)`에 원래 request_id를 publish 이전에 저장한다. 그 요청이 성공했으면 결과를 재관측해 사용한다. receipt가 없으면 기존 정산을 하고, 효과가 불명확하면 그 substep은 HOLD다. Import·AddFabric·Rename·Save에 대해 동일 원래 request를 다시 발행하지 않는다. 원래 request 없는 primitive intent도 실패를 숨기지 않고 별도 미발행 상태로 분류한다.

### 현재 구현의 검토 지점

`FixtureStages.complete/existing/load/admit/primitive/substep`, `FixtureRunner.run_stage/resume_stages`, `FabricCatalogCheckpoint.restore_missing`, `NativeSession._fixture_request_anchor`의 실제 호출 순서와 identity를 검사한다. signed file의 존재만으로 stage의 의미가 충족됐다고 하지 않는다. 동일 후보/instance라는 제약을 피해 이름을 바꾸지 않는다.

프로세스가 달라지는 cold start는 같은 live resume가 아니다. 이미 저장된 ZPRJ+sidecar를 새 owned instance에 안전하게 가져오고 새 document generation/ref를 만드는 별도 로딩 여정으로 구분한다. 이전 미확인 mutation을 자동 재실행해서 cold start를 흉내내지 않는다.

최종 live 증거: 생성·Save의 원래 request count 증가0, native-entry 재진입0, 원본 파일 hash 불변, 정확한2개 패턴·100×150mm·이름·원단할당·미할당3번째원단 복원, raw/restored 구분. 실패 시 인과가 있는 최소 지점에서 재개한다.

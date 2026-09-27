# 현재 진행 — MD-MCP-IMPLEMENTATION-FIRST-20260927-r3

제품 상태: **NOT_READY**. 전체 필수 기능과 최종 설치 가능한 산출물 검증은 미완료다.
활성 규칙은 `docs/AUTONOMOUS_EXECUTION_AUTHORITY.md` 상단의 사용자 r3 지시다.
기준 `34e8024faf653e9ac34c7796016aec0849e11b83`은 현재 브랜치의 조상이며 reset하지 않았다.
작업 브랜치: `codex/md-mcp-full-completion-20260927`, 소스 HEAD `efb86cc`.
과거 상세 기록은 Git 이력과 `PROGRESS_HISTORY_20260926.md`에 남아 있다.

## 현재 후보와 실제 실행본

- 설치 후보: `D:\mdfc-r3m-76db6a7`, 빌드 소스 `76db6a7`.
- 실행 루트: `D:\mdfc-r3m-76db6a7\native\runs\mdfc-r3m-76db6a7`.
- 설치 Python: `D:\MarvD-full-environments\MarvD-v3-final-9a427759-fdb57b7147\Scripts\python.exe`.
- 마지막 소유 MD pid 30904, 생성시각 `2026-09-27T13:52:54.162044+00:00`; broker pid 5504.
  현재 둘 다 기존 teardown으로 종료됐고 후보 등록은 exact-entry inverse로 복원됐다.
  저장 파일·원 응답·실패 기록은 그대로 보존됐다.
- 처음 bootstrap은 owner_wrapper UIA 조회에서 실패했다. 이후 같은 프로세스에서 Computer Use 접근성 조회,
  Python UIA 조회, 서명 bootstrap이 성공했다. 조기 UIA 접촉/호스트 고장이 원인이라는 과거 단정은 입증되지 않았다.
  별도 접근성 클라이언트 없이 cold startup이 안정적으로 되는지는 아직 미확인이다.
- campaign 1·2·3의 1+1+5 실제 scene_info 조회 완료. 원 서명과 같은 인스턴스 대응은 기존 경로로 검사했다.
- `efb86cc`: live bootstrap 인증 뒤 native 요청이 없는 과거 bootstrap timeout만 조회 진입 차단에서 제외한다.
  원 실패 이력과 미정산 native 요청은 보존한다. 직접 영향 집중 시험 2 passed.

## 현재 실제 기능 결과와 다음 동작

- 생성 job `332823d9-0de8-4f9a-9e83-a672d18d7782`가 SAVED 완료.
  원 Save `a9bafda7-5326-4b2a-816f-e7cf3630159f`.
  저장본: `execution-inputs\fixture-authority\outputs\fixtures\cdwo-source\staging\candidate-fixture.zprj`,
  47372 bytes, SHA256 `b8e1440f3213b60c29c1bf8ee2cafdd08739fc4b3ec9d2c8d59fa22b50ee4977`.
- 재개 job `4ce5489c-a7e2-4245-8819-09192b581442`가 RAW_OBSERVED → RESTORED → VERIFIED 완료.
  원 Import `dc092cd9-02b7-4ce2-9a96-64a5125d2272`. 2개 패턴의 100×150mm 경계 좌표/선 길이,
  이름/서로 다른 원단 할당, 미사용 원단 sidecar 복원, 원 파일 불변 조건이 모두 관측됐다.
  VERIFIED 참조는 같은 후보의 `fixture-stages/4577538e-02a3-4ec5-8739-a36b291a6359/a24c84687b4e80e7902ff16fcf6ddeca9c33685ab825c2458ed237c891511966.json`.
- 입력의 출력 fixture_ref에 cdwo-source를 사용한 충돌은 원 결과를 변경하지 않고 해결했다.
  서명 VERIFIED 결과와 원 grant/파일을 인증해 기존 record_owned_fixture로 `cdwo-owned`에 등록했다(native 호출 0).
  이후 생성 입력에서는 출력 참조 cdwo-owned와 소유 입력 참조 cdwo-source를 구분한다.
- 공개 stdio 계획 편집 job `f596d590-cc23-4160-924f-7c9308503dc0`은 bootstrap 만료로 호출 전 거부(native 요청 0).
  서명 bootstrap 갱신 후 job `8d129f7d-54b8-4606-aeae-3dbb4cb18335`가 completed로 끝났다.
  계획 `56fb38fa-a3fd-4f55-827f-57a62eb301c7`의 이름/원단 변경 step-1·step-2 완료.
  원 Save `b7a643f8-e8f7-49c6-b585-ddce2e7ef108`로 `edited-copy.zprj` 저장, 원 fixture SHA256 불변.
  요청은 후보 루트 `edit-request.json`; 성공한 요청은 재제출하지 않는다.
  현 obj_export 프로필은
  dependency_closure까지만 연결돼 consumer가 없다. 실제 fixture grant 출력 범위를 유지해야 한다.
  native 작업 전에 만료된 bootstrap은 기존 명시적 driver bootstrap으로 갱신한다.
- 편집본 재개방 job `4f71361c-9fa6-4ff0-867b-94541c4e5ddb`는 Import 성공 후 geometry getter에서
  `FABRIC_CHECKPOINT_NATIVE_OUTCOME_UNSETTLED`로 unknown 종료했다. 전체 재개방 성공으로 계산하지 않는다.
  원 getter `cb700992-1aaf-4017-8d8f-14f2dc323161`는 미진입 issued였고, 실제 원 서명·binding·CAS를
  검사해 ISSUED_REVOKED 정산(native 호출 0, future_entry_blocked=true)했다. 원 Import를 재발행하지 않았다.
- 수정된 생산 코드: API getter의 정확한 sealed scene_read binding도 기존 회수 경로가 처리한다.
  공통 returned() 오류가 요청 ID와 전달 실패 진단을 기존 broker 오류 투영으로 전달한다.
  UI worker가 검증된 25/30초 요청 기한을 내부에서 8초로 자르지 않는다(기본 8초·최대 30초는 유지).
  이 변경은 아직 r3m 설치본에 반영되지 않았다.
- 종료 경로는 native 요청 0건인 정확한 사전 bootstrap 거부를 구분한다. 일반 unknown 및 발행 요청은
  여전히 종료를 막고 원 job 결과는 변경하지 않는다. 직접 영향 시험: 정산/worker/오류 39, 종료 16 passed.
- **바로 다음 동작:** 수정 후보에서 작은 bootstrap/getter 호출로 전달 경로를 먼저 확인한다.
  같은 긴 fixture 생성 여정을 진단 없이 반복하지 않는다. 기존 자체 저장본과 실제 관측을 바탕으로
  편집본 관측 재개와 OBJ native export/consumer 연결을 구현한다.
- P02 남은 범위: 계획 경로의 치수 편집 통합, 편집 저장본 재개방,
  MD OBJ export와 실제 consumer 비교 및 나머지 기본 편집/재봉 기능.
- P03 실제 motion_loaded_v1 관측기 구현, P04 물리/기록/cache 관측, P05 고급 도메인,
  P06 같은 최종 후보 회귀·설치/복원/이동 재설치·최종 납품은 남아 있다.

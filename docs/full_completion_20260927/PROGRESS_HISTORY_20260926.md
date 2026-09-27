# 작업 계속 중 — MD-MCP-FULL-COMPLETION-20260927-r2

Root goal ACTIVE; product_ready=false. 이 문서는 제품 완료나 승인 영수증이 아니다.

## 명시적 추가 수정 승인 반영

사용자가 R1, C01/R4, R6 각각 추가 수정 1회를 승인했다. 원장의 원래 epoch·사용 이력을 유지한 채 별도 repair extension으로 기록하고 실행 전에 차감했다. transport 상한은 변경하지 않았다. 이 원장은 협력용 제어이며 제품 권한/승인 증거가 아니다.

- SAVED: 원 issued 순서로 생성·최종 이름/할당·Save를 검사한다. 같은 job의 Save 이전 관련 원 요청과 대조해 누락된 변경도 거부한다. geometry/catalog 원 응답 검증은 유지한다.
- Release: 기존 잠금과 exclusive 최초 파일 생성을 사용한다. 최초 생성자만 dispatch하고 경합자는 저장된 원 ID를 재인가·관측한다. receipt/archive/latest projection도 직렬화한다. 외부 controller는 연결하지 않았다.
- 후보 준비: 현재 등록을 읽기·대조하며, 앞으로의 새 run에서 실제 preflight와 prelaunch 연결 기록을 launch 전에 생성한다. 과거 launch가 있으면 누락된 preflight를 사후 생성하지 않는다.
- 새 owned-readonly 종료: 원 service·launcher identity를 보존하고 실제 OS 종료를 확인한다. 같은 증거를 등록 rollback 전에도 요구한다. 기존 다른 abort adapter의 discovery-only 경로는 유지했으며, 이를 실제 프로세스 종료 보장으로 승격하지 않는다.

집중 검증: R1/R6 신규·기존 관련 사례 9 passed. Lifecycle 배치 최초 13 passed / 8 failed(신규 11개와 기존 owner 2개 통과). 여덟 실패는 기존 시험의 acquisition 입력 대역 누락으로 보호 predicate 전에 발생했다. 독립 평가 후 원본을 보존하고 입력 두 문장만 보완했으며 전체 test 함수/decorator AST 불변을 확인했다. 실패 사례 delta는 7 passed, 별도 남은 1 passed다. 원 실패 이력은 보존한다. 서로 다른 배치 결과를 전체 suite 합격으로 합산하지 않는다.

현재 9190694 설치 후보의 과거 preflight 부재는 그대로다. 새 코드로 그 run을 종료하거나 등록을 복원하지 않았고 사용자의 정상 종료 확인을 기다린다. 새 immutable 후보의 fixture/SAVED 분리/resume과 C04–C11 실앱·전체 검증·승인은 여전히 미완료다.

## 4a14741 Pro delta 결과와 R2 후속 수정

Pro는 R3(BOM)·R5(빠른 제출자 종료)의 원 지적을 소스상 해결로 판단했다. R1의 SAVED 최종 이름/할당 순서, R4의 현재 plugin 등록 검사, release 동시 호출의 중복 dispatch, close-only의 실제 broker/launcher 종료 확인 및 prospective preflight 누락은 잔여다. 실앱/HMAC 승인은 발행되지 않았다. 기존 R1·lifecycle·R6 수정 원장은 각각 2/2이며 추가 수정 허가를 요청한 상태다. 이름을 바꿔 예산을 초기화하지 않았다.

R2는 기존 epoch의 마지막 수정으로 후속 action에 직전 action/job을 연결했다. 연결과 예약은 기존 원장 내 단일 transaction이며 직전 요청 전부의 정산, 같은 execution/deployment, 후속 하나만 허용하는 제약을 둔다. CLI는 전달된 parent보다 먼저 최신 연결 job을 관측한다. 과거 연결 없는 descendant는 추정해 이식하지 않고 거부한다. 중단된 probe는 campaign gate보다 먼저 기존 read job을 관측해 request 연결을 복구하며 미발행 read를 보충하지 않는다. 기존 uncertain 이력은 보존한다.

독립 작성 chain/CAS/CLI/probe 사례 및 기존 예약 회귀: 18 passed. SQLite 경합은 실제지만 native settlement 입력과 CLI storage observer는 명시적 시험 대역이다. 실제 broker/MD 재개, 전체 suite, 외부 release 승인 증거는 아니다.

## 추가 CLI 연결 및 집중 확인

기존 `settle` 이름이 조회만 하던 분기를 제거하고 `settle-original`과 같은 원본 인증·정산 경로로 연결했다. 두 명령 모두 `--source-run-id`, `--source-registry`, `--request-id`를 요구하며 live deployment/bootstrap을 요구하지 않는다. 조회만 필요하면 `inspect-original`을 사용한다. 기존 `settle --deployment ...` 호출은 원본 식별 인자를 갖춘 호출로 변경해야 한다. 실제 운영 요청을 이 변경으로 다시 정산하지 않았다.

- 독립 작성 CLI 분기/필수 입력 시험 12개 통과. 정산 facade는 대역이므로 DB/CAS 추가 검증이라는 뜻은 아니다.
- 독립 작성 StageEvidence 반례 7개 통과: 성공 Save의 geometry 오용, 대상/문서/세대/순서 불일치, catalog 저장 projection 변조. 정상 geometry 전체 경로는 미포함이다.
- 기존 실제 stdio subprocess 시험 1개 통과: offline source 서버의 initialize/list/status/disconnect. 설치 후보와 MD mutation 여정의 증거는 아니다.

후속 독립 geometry 사례 2개도 통과했다. 처음부터 일관된 합성 process identity와 서명된 runtime/getter 응답을 사용하며, 정상 사각형 검증 및 width-only 변조 거부를 확인한다. production parser·서명·단위 검증기는 대체하지 않았다. 이는 실제 MD geometry의 관측 증거가 아니다.

별도 readonly history 진단에서 기존 7개 command/receipt/permit/job 관계 인증이 통과했고 현재 kernel process identity도 일치했다. preflight가 없는 close 경로 자체는 재실행하지 않았고 종료·등록 rollback·trust 변경도 하지 않았다. 이 부분 진단은 close eligibility를 부여하지 않는다.

`raw_checkpoint_only`의 원단 한 개 제한은 원래 ReplaceFabric(index=0) 한 건의 전용 복구 계약과 함께 존재한다. zero-fabric 생성 지원만으로 이 복구 범위를 확장하지 않았다. 일반 SAVED 단계 재개와 구분하며 실앱 미확인은 유지한다. Pro는 4a14741 고정 SHA의 delta를 검토 중이므로 이 후속 CLI 변경은 해당 검토 범위에 포함되지 않는다.

## Pro 검토 후 수정 중간 기록

9190694에 대한 인앱 ChatGPT Pro 소스 검토는 Changes requested였다. 이번 변경은 원 영수증의 함수·대상·문서 세대/순서와 실제 응답 투영을 검증하고, action/job 바인딩을 제출 전에 저장하며, 관측자 재진입 시 원래 job을 조회한다. 공개 pluginSettings의 UTF-8 BOM을 처리하고 cached 설치/프로세스/bootstrap을 재검증한다. 짧게 실행된 제출자의 종료 기록을 보존하며 release intent는 외부 전송 전에 저장한다. 재조회 결과는 불변 event와 최신 projection으로 나뉜다. concurrent release 호출 정산은 아직 검증하지 않았다.

현재 소스에는 원단 0개인 실제 초기 장면을 위한 생성/체크포인트 처리와 읽기 전용 이력의 close-only 경로가 포함되어 있다. close-only는 document trust나 job 결과를 승격하지 않는다. 다만 실제 후보의 별도 preflight 영수증이 없어 사전 검사가 거부되었다. 종료·broker shutdown·등록 rollback은 실행하지 않았다. v3 이력의 owner/epoch 연결도 지원하지 않는다. 이 경로를 실제 해결로 표시하지 않는다.

실앱 결과는 이전 9190694 설치 후보에 한정된다. 같은 MD process/nonce에서 scene_info 1+1+5개 요청이 성공했고 원 서명 응답을 인증했다. 마지막 5개 성공은 안정성 통계나 전체 제품 합격이 아니다. 이 수정 소스의 fixture 생성/SAVED 분리/resume은 미실행이다.

집중 시험 기록은 서로 다른 수정 시점의 결과다. 최신 후보 전체 통과로 합산하지 않는다.

- C03-regression-3: 21 passed / 9 failed. 추가 checkpoint 검사로 기존 one-fabric 경로가 거부되었다.
- C03-zero-fabric-legacy-delta: 7 passed / 2 failed. pre-rename fabric 이름 조건을 발견했다.
- C03-zero-fabric-legacy-delta-2: 실패했던 2개가 수정 후 passed.
- ORCHESTRATION_1: 3 passed / 3 failed. release 재조회 파일 충돌 2개와 terminal-job 입력 누락 1개.
- ORCHESTRATION_R6_DELTA: 파일 충돌 수정 후 해당 2개 passed.
- ORCHESTRATION_SETTLEMENT_DELTA: 독립 시험 작성자가 h.fail_job() 준비 단계만 보완한 뒤 해당 1개 passed. assertions 불변, 원본 보존.

기존 SAVED baseline 입력 수정은 Pro가 독립 승인한 arrange-only 변경이다. 테스트 작성자가 원본을 보존하고 assertion/parameter 동등성을 확인했다. 제품 구현자가 기대값을 낮추지 않았다. 기존 native_calls 카운터만으로 no-native를 입증할 수 없는 한계는 유지한다.

아래 초기 기록은 9190694 당시 이력이다. C03 실제 분리/재개, C04–C11 필수 여정과 최종 독립 승인은 여전히 미완료다. 보호된 HMAC verifier/nonce 통합은 소스 검토로 대체되지 않는다.

기준: 709cc41f427513a9944178ffa561b624eb8299c3. work-order/는 사용자 제공 패키지의 변경 없는 사본이며, 같은 저장소에 있다는 사실로 보호된 외부 권위가 생기지 않는다.

## 현재 변경

- C00: checkpoint와 release dispatch 분리. 기존 evaluate_closeout은 수정하지 않았으며 제품 완료 권한이 아니다. 외부 controller/signing/nonce/goal hook 연결은 아직 미확립.
- C01: 원본 run/source registry와 새 run을 분리. inspect-original은 기존 v4 DB를 읽기 전용으로 사용한다. settle-original은 기존 정산 facade를 호출한다. 새 action ledger는 과거 실패를 덮지 않고 정산을 별도 연결한다. prepare-candidate는 기존 seal/install/launch/broker 경로를 조합한다. 이 준비 경로의 실앱 검증은 아직 진행 전이다.
- C03: 원본 Save 문서 바인딩 복구, 원 primitive 재발행 방지, 실제 생성/할당 이력과 raw/restored 의미 검사. 별도 fixture 제출자 프로세스가 제출 기록 후 종료하는 경로를 추가했으나 실앱 분리 시나리오는 아직 미실행.

## 이번에 실제 확인한 범위

- 기준 suite collection: 잠긴 dev+usd 환경에서 2004 nodeids. collection만 수행, full suite 실행 아님.
- 원래 attempt12 read request ba0344ab-7e25-4765-9296-cdf2aa3db4dc: 원 서명·binding/config·scope를 인증한 뒤 issued command/permit을 revoked로 전환. 원 job f57f606d-4f71-4e08-ab32-2491cbd8f30a의 unknown 및 결과 해시 유지. native/UI 호출0, native receipt 생성0.
- C03 첫 회귀: 14 failed / 16 passed. 원 로그 보존.
- C03 변경 영향 delta: 13 passed. 원래 요청 해시 재구성과 생성 이력 승인 결함 수정 후 검사. 전체 suite 또는 live 성공으로 합산하지 않음.
- 기존 tests/test_fixture_stage_resume.py의 최소 recipe/빈 생성 이력 기반 SAVED 입력 6개는 강화된 의미 계약에 거부됨. 기존 시험·기대값은 수정하지 않았으며 독립적인 시험 결함/동등성 검토가 필요하다. 최종 필수 분모에서 제외하지 않는다.

## 진행 중인 요구

C02 실앱 원인 진단·smoke, C03 실제 A/B/C 분리와 재개, C04–C09 전체 실제 기능 여정, C10 전체 suite/원래 인수시험/30-read/lock100/설치·rollback·이동 재설치·consumer, C11 독립 승인·최종 납품이 남아 있다.

사용자가 지정한 인앱 ChatGPT Pro에 푸시된 SHA의 소스 검토를 요청한다. 소스 검토는 그 자체로 MD native 실행 증명이나 보호된 HMAC attestation이 아니다. 원본 tests/검증기/threshold/고정 요구는 구현자가 성공을 얻기 위해 바꾸지 않는다.

실제 원 로그는 로컬 D:/MarvD/artifacts/full-completion-20260927-r2/에 있으며, 이 경로는 원격에서 다운로드 가능한 링크가 아니다. 키·원본 실행 DB·사용자 문서는 저장소에 추가하지 않는다.

# 작업 중간 저장 및 미해결 사항 — 2026-09-27

이 문서는 사용자의 요청에 따라 현재 코드를 원격에 보존하기 위한 중간 보고다. 최종 납품·제품 준비 완료 보고가 아니다. **구현은 PARTIAL, 최종 후보 전체 검증은 미완료이며 product_ready=false다.** F00–F09, 원래 전체 suite, RW60, FC64, 동적으로 고정한 필수 surface, 실제 consumer/설치/rollback/이동 재설치, 100회 실제 lock stress 요구는 그대로 유지한다.

## 공개 코드와 실제 실행 버전

- 통합 기능 브랜치: `codex/md-mcp-final-close-20260926`, `7c24e0abf0fdfe960ea26fa7512d9a43dbc88434`.
- 최신 추가 수정: `codex/md-ui-exception-diagnostics`, 코드 커밋 `636a596065e1630ad0d7e3fba88fb8dcab2c0a48`. 위 통합 커밋을 조상으로 포함한다. 이 문서의 커밋은 그 위에 추가된다.
- 현재 실제 설치·실행 후보는 **7c24e0a**다. **636a596 진단 수정은 현재 설치에 적용하지 않았다.** 실제 실행용 소스 경로와 버전은 보존했다.
- 기준 `d85605c` 이후 636a596까지 78개 커밋, 233개 파일 변경이다. 이 숫자는 작업량이며 기능 완료나 검증 범위를 뜻하지 않는다.

## 구현·증거의 현재 범위

기존 v4 경로에서 source manifest 전체 파일 복사·검증, wheel resource closure, 설치 runtime tuple, native read 실패 진단, fixture 원단 할당 순서, 실제 저장본/체크포인트 및 서명 이력을 통한 제한된 정산·정상 종료, 서명된 OBJ/cloth XYZ 관측, 상대 export 좌표 비교, OBJ UV/face-corner/material 관측, animation UI 조회, read-only mesh count 도구 등을 구현했다.

여러 후보에서 실제 build·clean/relocated install·bootstrap·runtime fingerprint·읽기·준비와 일부 native journey를 실행했다. 과거 후보의 성공, 합성 IO를 사용한 집중 검사, 서명 검증 성공은 최신 후보의 전체 native 기능 성공으로 승격하지 않는다.

최신 636a596은 일반 UI 예외의 원인 정보가 사라지던 경로를 수정한다. 예외 class, 실제 정수 HRESULT, 승인된 코드 basename/line/function만 최대 4개 원인·총 32 frames까지 보존한다. 예외 메시지·전체 경로·locals는 제외한다. 입력 순서, 재시도, 8초 UI budget, 불확실성 판정은 변경하지 않았다. 집중 검사 **11개 통과 / 1회 실행**이며 scripted UI IO 범위다. **실제 메뉴 실패 해결이나 live 검증 완료를 의미하지 않는다.**

## 최근 실패와 현재 보존 상태

실행 root: `D:\mdf-27eb3a45` (attempt 12).

- fixture job: `f57f606d-4f71-4e08-ab32-2491cbd8f30a`.
- driver 관측은 300.437초에 만료됐지만 같은 job은 계속 진행했다. 재제출하지 않았다.
- 최종 job은 `unknown / REQUEST_UNCERTAIN`. **131 commands / 130 MD receipts**.
- 미확인 요청: `ba0344ab-7e25-4765-9296-cdf2aa3db4dc`, `workflow.scene_info`. command/permit은 issued, entered 기록 없음, deadline `2026-09-27 02:03:02.824373 UTC` 만료. 마지막 조사에서 late receipt·entry marker·kernel fault는 없었다. 입력 또는 SDK 진입이 없었다고 단정하지 않는다.
- 같은 job 안의 Save(ordinal 95)와 Import(104)는 성공한 native 서명 기록이 있다. 마지막 signed 문서는 자체 생성 `cdwo-owned.zprj`, 패턴 2개·원단 2개다. 이것은 전체 fixture 검증 성공이 아니다.
- UI 진단은 wake 1회, `UI_TRIGGER_UNCERTAIN`, `entry_selector → nested_selector`에서 끝난다. `entry_input` 기록은 없고, 원래 예외 stack·selector 관측·단계별 시간은 유실됐다. **정확한 UI 원인은 UNKNOWN이다.**
- 입력 없는 현재 UI audit는 정상 조회됐지만 상위 플러그인 메뉴만 보였다. 이 결과로 과거 provider/COM/selector 오류를 배제할 수 없다.
- HOLD 당시 작업 소유 MD PID 39236과 broker PID 9432는 모두 생존·Responding, active job 0, native idle, trust unknown이었다. **push 준비 시 OS 재조회에서는 broker 9432만 확인됐고 MD 39236은 조회되지 않았다. 종료 원인·정상 종료 여부는 미확인이다.** 실행 driver 3051과 observer 29915는 종료됐다. 이번 publication 작업에서는 취소·복구·종료·native 호출을 하지 않았다. PID는 재사용될 수 있으므로 후속 작업 전에 생성시각·exe·기존 ownership 기록을 다시 확인해야 한다.

비교 가능한 최근 공통 실패 경로:

| 구간 | 조회 | 남은 UI 진단 | 발행부터 unknown까지 |
|---|---|---|---|
| RW049 | list_fabrics | 상세 유실 | 약 120초 |
| edit-copy 재개방 | scene_info | 상세 유실 | 약 120초 |
| attempt 11 fixture | list_patterns | UI_TARGET_NOT_FOUND / entry_selector | 약 120초 |
| attempt 12 fixture | scene_info | UI_TRIGGER_UNCERTAIN / nested_selector | 약 120초 |

이 시간은 SDK 수행시간이 아니다. 서로 다른 조회에서 공통 메뉴 wake 경로가 실패했다는 증거이며, 같은 세부 원인이라는 증명은 아니다. Windows audit argv 비교와 authority-root 누락은 별도 caller 결함이다. 300초 driver 관측 제한도 UI 오류와 구분한다.

## 작업 방식 변경 — 적용 상태와 다음 단계

사용자는 긴 전체 실행 → 중간 실패 → 개별 복구 특례 → 다시 긴 실행의 반복을 중단하도록 지시했다. **새 장시간 실행·fixture 재생성·복구 특례 구현을 중단했고, 작업자와 live 실행을 HOLD했다.** 목표 자체를 완료·축소·중단한 것은 아니다.

1. **transport 최소 재현 우선.** 기존 설치에서 fixture 생성 없이 `domain.read(workflows=['scene_info'])` 한 요청을 사용하는 경로를 확보한다. 먼저 현재 만료된 미진입 요청의 공통 정산 계약을 확정한다. 동일 request ID에 UI 예외 class/HRESULT·제한된 stack·selector/시간과 native receipt를 연결한다. 이 최소 재현은 아직 실행하지 않았다.
2. **단계별 재개.** 생성/저장 → raw 재개방 → 원단 보충 → 최종 비교를 독립 단계로 나눈다. 현재 `FixtureRunner.create()`는 저장 후 `_finish_create()`까지 한 job으로 묶이고, `reconcile_late_fixture()`는 job 전체 completed를 요구한다. 따라서 저장 성공 이후 실패해도 후속 단계만 재개하기 어렵다. 성공한 저장본·원단 sidecar·선행 native 서명·소유권·후보 identity를 검증해 재사용하는 공통 저장 경계를 구현해야 한다. 부분 단계는 부분 성공으로 남기고 전체 fixture 판정은 필수 비교가 모두 끝난 뒤에만 한다. **이 재개 기능은 아직 구현하지 않았다.**
3. **최소 확인 범위.** 진단 변경은 진단 전달 검사, UI 동작 변경은 최소 transport 재현, 재개 변경은 해당 경계와 거부 조건을 확인한다. 변경 없는 전체 suite나 긴 fixture를 반복하지 않는다. 최종 통합 후 원래 전체 검증은 그대로 수행한다.
4. **재시도·중단.** mutation 자동 재제출 0회. 불확실한 호출 발생 즉시 후속 mutation 중단·원래 요청 정산. 같은 원인 수정 2회·회귀 3회 상한을 유지한다. 단순 관측 timeout으로 실행을 재시작하지 않는다. 한 번의 성공은 간헐적 transport 안정성이나 최종 100회 stress를 대체하지 않는다.
5. **특례 증설 중단.** 기존 복구 코드는 과거 보존·종료 증거로 남기되, 다음 실패 형태마다 새 close/recovery adapter를 만들지 않는다. 공통 요청 정산과 단계 재개가 실제 반복 비용을 줄이는지 우선 판단한다. 최신 fixture-create close/resume 특례 조사는 코드·테스트·커밋 없이 중단됐다.

## 남은 필수 요구

- 실행 경로: 간헐적 메뉴 wake 실패의 정확한 원인과 수정, 공통 정산·단계 재개, 최종 후보에서 실제 stdio 단절과 mutation 이후 장애 정산.
- 기능: 전체 dimension/sewing/material/avatar/arrangement journey의 최종 후보 증거. 물리 단위·시계열 정점 대응·충돌·settling/continuity, 실제 로드된 avatar/pose identity가 부족하다. 원시 XYZ/OBJ 또는 상대 export 비교만으로 완료 판정하지 않는다.
- 애니메이션: 실제 motion/초기 pose 로딩 연결, sampling 계약, 관측 가능한 recording-stop 완료 조건, fresh native cache 및 연속성. 현재 SetAnimationRecording의 void 반환과 UI armed toggle만으로 정산된 stop을 만들 수 없어 cache observer 연결 구현은 중단됐다. 생성 BVH 파일은 native motion import 증거가 아니다.
- 리토폴로지: public read-only mesh getter는 구현됐으나 실제 호출·raw map 관측이 아직 없다. copy/mesh-type 값이나 개수만으로 적용된 retopology를 주장하지 않는다.
- 검증: 최신 최종 소스의 원래 full suite, RW60, FC64, 전체 필수 surface, 실제 OBJ/FBX/USD consumer·geometry/units/UV/material/frame, 100회 실제 lock stress, 최종 설치·rollback·이동 재설치.
- 납품: 최종 소스와 일치하는 patch/후보 ZIP/checksum 및 source/runtime/execution/evidence manifests, 최종 축별 보고. 과거 납품 ZIP은 최신 소스를 대표하지 않는다.

## 증거 위치와 publication 경계

로컬 원본:

- `D:\mdf-27eb3a45\EXECUTION_HANDOFF.json`
- `D:\mdf-27eb3a45\HOST_FAILURE_DIAGNOSTIC.json`
- `D:\mdf-27eb3a45\PENDING_NESTED_SELECTOR_DIAGNOSIS.json`
- `D:\mdf-27eb3a45\NESTED_SELECTOR_MINIMAL_REPRO.json`
- `D:\mdf-27eb3a45\owned-ui-readonly-current\RESULT.json`
- `C:\Users\lufth\.codex\worktrees\md-source-snapshot-closure\MarvD\artifacts\ui-exception-diagnostics\HANDOFF.md` 및 `initial.log`

이 push는 추적 중인 코드·문서와 이 요약을 보존한다. 로컬 ignored 증거·실행 DB·credential/config·설치 디렉터리·대형 native 산출물을 일괄 업로드하지 않는다. 위 로컬 경로는 저장 위치이며 원격 독자가 파일을 열 수 있다는 뜻이 아니다. 기존 실패·원본 backup·복사본은 로컬에 보존한다. 사용자 dirty `D:\MarvD`, main, 기존 MD 문서, 모델/effort 설정은 변경하지 않는다. force push·main merge·default 전환·PR 생성은 이 요청 범위에 포함하지 않는다.

> [!WARNING]
> **SUPERSEDED (2026-12-03):** 이 2026-10-03 진행 기록은 역사 아카이브입니다. 현재 MD `2026.1.263.59265` 기준 단일 코드 수준 구현 계획(`WP-0`~`WP-10`)은 [`docs/MASTER_IMPLEMENTATION_PLAN.md`](../MASTER_IMPLEMENTATION_PLAN.md) 및 [`docs/MASTER_TASKS.json`](../MASTER_TASKS.json)을 참조하십시오.

# 현재 작업 — Final Candidate Work Order, 2026-10-03

기준 소스는 `f5d1c9b7f36c4bbe8dfe56d5a54d551096748b62`이다. T01 consumer 입력
정규화와 자동 발견 경계를 수정했고, 직접 검사 13건 및 consumer 생략 실제 설치가 통과했다.
T02 외부 모션 전체 경로는 아직 완료로 판정하지 않는다.

현재 native 설치: `background-goal\deployments\712dda37-3ffe-454e-90bf-ba895510fd48\deployment.json`.
T01 consumer 생략 설치는 `c6e0d659-fd1e-4eec-bb53-18a84375c1e8`에서 실행했고,
Blender 4.5.8/OpenUSD 0.25.11 발견 결과를 후속 옵션 수정 설치에 재사용했다.
각 anchor의 `policy-inventory.json`은 설치 구성과 누락을 나타내며 native 검증은 아니다.

사용자 제공 `Downloads\11_clean_final_v8.fbx`의 SHA-256은
`ba7ffb0ce8b42d30213d5762552618111570954965f19fb7282c9ff39e28d7c3`이다.
실제 DTO의 `bCreateAvatarJointAnimation`은 bool/기본 false였고, 이를 true로 설정한
import 요청 `2a26099d-6734-4dc9-bbbf-953cdce61cea`는 avatar 1개 생성 readback을 통과했다.
원 job `497d83a3-76b1-4d2d-9e2d-46b7087db764`는 이전 playback 범위 판정으로 unverified로
남아 있다. 동일 import를 재전송하지 않고 기존 서명 응답에서 관측만 재개했다.
`fixture-authority\outputs\motion-observation\2a26099d-6734-4dc9-bbbf-953cdce61cea\comparison.json`
및 실제 pose FBX 3개에서 source 116 bones/rest pose/동작이 MD 결과와 일치했다(matches=true).
source 1/494/986 frames는 native layer 0/493/985, 30fps로 대응했고 최대 pose rotation delta는
4.0531158447265625e-06이었다. playback 범위 0–12는 clip 범위 0–985를 대신하지 않는다.
이것은 외부 모션 로딩/관측 근거이며, 아직 의복 배치·record/cache 전체 여정 근거는 아니다.

`simulation/settle_current`, `external_motion_preview`, `animation/external_motion`의
factory/profile 연결과 실제 OBJ 배치 관측 및 기존 USD cache reader 연결을 구현했다.
남은 항목은 맞는 의복 시작 배치에서 외부 모션 녹화/캐시 여정 실증과 최종 패키징이다.
solver-state continuity와 의복 피팅은 아직 검증되지 않았다.
모션 관측은 더 이상 식별 전에 RunAnimationRecording을 실행하지 않는다.

실제 224단계 job `4f8c4c24-9835-450f-80d7-f690d6e4420c`는 모든 native chunk와
16개 OBJ export를 완료했다. 원 broker 결과는 postcondition 전달 누락으로 unknown이며
수정하지 않았다. 반환 형식을 잘못 사용한 면적 계산과 native receipt 전달을 수정했다.
수정 후 관련 직접 검사 명령은
`python -m pytest tests/test_simulation_export_geometry.py tests/test_settling_observation.py tests/test_background_install_consumers.py -q --tb=short`이며 55 passed다.
이 검사는 native convergence 또는 외부 모션 전체 성공을 뜻하지 않는다.

사용자 승인에 따라 `fixture-authority\outputs\fixtures\external-skirt-v8\staging\skirt-draft.zpac`
치마형 초안을 만들었다. export 요청 `3193c48b-9deb-4921-bfaa-8a32bfb04726`이 성공했다.
의복 높이는 조정했으나 아바타에 맞는 깊이 배치와 충돌 해소는 미완료다.
이 입력의 모션 load job `5c598ee9-f316-49c2-838d-c3c1f3fe33b0`는
`loaded_verified=true`, native effect applied였다. 원 broker 상태는 기존 `imported`
상태 전달 누락으로 unknown이며 보존했다. factory에서 실제 확인된 import receipt를
completed 결과로 전달하도록 수정했으며, 이 수정 때문에 native import를 반복하지 않았다.
설치 가능한 wheel은 `background-goal\packages\candidate-20261003-skirt`에 있다.

후속 입력 `external-skirt-start-v8/staging/source.zprj`는 아바타 첫 자세에 맞춰
의복 깊이를 -145mm 이동한 결과다. 원본 ZPRJ 교체와 garment-only append의
active path 의미를 구분하도록 native readback을 수정했다. 실제 append 요청
`7c711af4-8a49-4f67-b154-7d1a92a39808`은 2패턴/0아바타를 관측했다.
OBJ `export-8bae97c5-fe40-4630-925c-962534466855`와 원 아바타 메시 비교에서
2,042 정점 모두 외부, thin surface intersection 없음이 확인됐다. 의복 패키지는
`fixture-authority/outputs/fixtures/external-skirt-start-v8/staging/garment.zpac`다.

외부 job `924cfe50-6c10-4d21-bad5-e775b1656af8`는 모션 비교와 초기 배치 검사를 통과했다.
하지만 cadence 요청 0–2의 USD에는 time 0 샘플 1개만 있었고 전체 여정은 중단됐다.
`export-17142727-cf21-4064-816c-e204966c83c4/current_animation.usd` 및 원 응답을
보존했으며 녹화를 재전송하지 않았다. 기존 avatar layer 0–985가 새 cloth layer
0–0.99999의 완료 증거로 오인되던 native/host 판정을 수정했다.
직접 검사: `tests/test_project_append_observation.py` 8 passed,
`tests/test_animation_layer_readback.py` 3 passed. 전체 회귀는 실행하지 않았다.

이후 simulation jobs `3bffac3e-d198-4eac-87a4-7531e1408c48`과
`c092b240-aa0c-4759-bc9b-201e947ef218`은 각각 224단계 및 native OBJ 관측을
완료했고 broker state도 completed다. 실제 면적 기준은 430,000 mm²이며 OBJ 단위 m을
식별했다. 두 번째 결과의 마지막 16단계 변위는 L∞ 0.044mm이고 기존 정착 기준에는
미달한다(settled=false). 연속성, 최종 충돌/피팅, 외부 모션 전체 녹화/캐시는 미완료다.

세 번째 simulation job `63cff532-8dfd-4fc5-969e-5b0808cff949`도 224단계를 완료했다.
누적 672단계 뒤 마지막 구간 변위는 L∞ 0.008mm로 정착 기준 미달이며 같은 시도는 멈췄다.
첫 프레임으로 이동하면 기존 기록 캐시가 의복 형상을 다시 적용하므로, 이후 분리한
`external-skirt-fitted-v8`라는 개발 입력 이름은 최종 피팅/672단계 형상 보존의 증명이 아니다.

외부 경로에 기존 16단계 시뮬레이션 준비를 cadence 녹화 앞에 연결했다.
job `ffb32e39-3456-4ca0-9508-0e581c6c53f3`의 로딩/준비/3프레임 녹화는 완료됐고,
`export-9aa3b943-33bc-46d0-bd8e-d72c2c3f3ac4/current_animation.usd`에서 실제 샘플 3개를 확인했다.
그러나 호출자가 현재 의복 runner의 외부 여정 플래그 `animation_complete=false`를 실패로
처리해 남은 전체 구간을 실행하지 않았다. 현재 소스는 cadence의 실제 보장인
`recording_complete`, `native_recording_verified`, `exported_cache_geometry_verified`를
확인하며, 전체 외부 완료는 별도로 판정한다. 기존 결과를 읽은 직접 검사에서 이 성공을
인정하고 세 보장 중 하나라도 없는 경우를 거부했다. native 호출은 재전송하지 않았다.
전체 성공 응답의 broker carrier와 중간 실패 응답의 준비/배치 결과 보존도 수정했다.
미저장 프로젝트의 NULL 경로는 원본 파일로 해석하지 않으며 기존 저장 전 보호 경계를 유지한다.

현재 설치는 v3라 worker 종료 후 Save As alias/문서 generation 연결이 영속되지 않는다.
동일 native instance와 기존 세 서명 응답은 확인됐으나 새 세션의 document id/generation은
원 job과 달랐다. 이를 덮어쓰거나 가짜 이어가기로 처리하지 않았다. 성공 호출 반복 금지
조건 때문에 수정 후보의 새 전체 여정 1회 실행을 요청했고 사용자가 승인했다.

승인 후 native 시작 API의 Qt 상태 불일치를 확인했다. 해당 응답은 보존하고 판정을
완화하지 않았다. 기존 record_range가 있는 경우 동기 구간 녹화를 사용하도록 기존
AnimationRunner/NativeRecordingContext를 연결했다. 기존 녹화 모드 방식도 유지한다.
실제 샘플 3개의 서명 응답과 USD를 확인한 host_cadence를 기존 설치 형식으로 재사용했다.

job `65e42130-41fb-4629-88f5-e56e76436f27`에서 모션 import
`756a7927-dd44-4f1a-9b25-44a9eeac5f57`, 구간 녹화
`cf72cf70-7f7d-4dee-8236-3f51787d274d`, USD export
`143dea2d-d4e1-427c-8a87-20879912142a`의 서명을 확인했다. 동일 native session이며,
녹화와 export는 동일한 import 이후 document id를 갖는다. 원 모션 comparison은
matches=true/world_unit_class_verified=true다.
`fixture-authority/outputs/animation-cache-n9cprtmi/current_animation.usd`의 SHA-256은
`d10509d0a57c9739b743f199f2919b8958c99aa3eeb6f019b345fa38cc286c45`로 native 응답과 일치한다.
실제 authored grid 0–985, 30fps, 986샘플을 확인했다. 두 패널은 각각 1,021정점과
986개의 다른 위치 샘플을 갖고, 고정 토폴로지와 유한 좌표 판독을 통과했다.

이 native 성공과 달리 broker PID 2852는 최종 job 저장 전에 종료됐고, 재시작 복구는
원 job을 LEADER_LOST/unknown으로 남겼다. 종료 원인은 미확정이며 cache 판독은 별도
메인/작업 스레드에서 모두 성공했다. 전체 녹화/내보내기는 반복하지 않았다.
후속 코드에서 기존 job result에 완료 phase를 보존하고 leader loss 때 지우지 않게 했으며,
native cache 파일 보존과 기존 broker 로그의 fatal thread trace를 추가했다.
이 복구 보강은 원 job의 결과를 성공으로 바꾸지 않는다. 최종 broker 응답 실증과
정착/숨겨진 solver 상태 연속성은 여전히 미완료다.
직접 검사: 변경된 녹화/시뮬레이션 18 passed, USD 판독 5+2 passed,
phase 보존/leader loss 2 passed, broker worker 9 passed. 전체 회귀는 미실행이다.

기존 결과를 2026-10-03 로컬에서 다시 읽었다. 배포 anchor는
`C:\Users\lufth\AppData\Local\MarvD\MCP\background-goal\deployments\c1508d81-f7b2-4fb1-b0d7-7cccc2f2144d\deployment.json`,
원래 broker job은 `69c60593-d1fb-4e23-98e1-2c925aa3ef11`이며 `completed`다.
이 결과는 기존 candidate의 생성·편집·128 step 시뮬레이션·현재 의복 녹화·OBJ/FBX/ZPRJ
내보내기와 결과 유지의 근거다. 녹화 및 캐시 검증은 true지만 `loaded_motion_verified=false`,
`SIMULATION_SETTLING_NOT_OBSERVED`가 명시되어 있다. 따라서 외부 모션 로딩과 물리 정착의
완료 근거로 재사용하지 않는다. 이 과거 bundle에는 `animation/motion_load`, `record_current`가
있지만 simulation 도메인 profile은 비어 있으며 external full lifecycle profile도 없다.
원본 DB·서명·instance·request는 수정하지 않았다. 아래 9월 29일 내용은 과거 이력이다.

# 과거 r4 잔여 작업 상태 (MD-MCP-REMAINING-IMPLEMENTATION-20260928-r4, 2026-09-29)

제품 상태: **NOT_READY**. 브랜치 `claude/md-mcp-r4-remaining-20260928`(기준 2c7cb93 이후).
- 완료(커밋): R00 실행기 가드(같은 run 재launch·unknown fixture 재생성·후속 제출 차단, bootstrap 미준비 시 native stage 거부,
  MD detached/job-breakaway 실행, 소유 인스턴스 discard teardown), R01 관측 의미 분리(원시 배열 차이 vs calibrate_settling),
  GetClothPositions가 Python에 빈 값을 돌려주는 사실(r40 실측) → garment OBJ export 샘플러로 교체, 선언형 유한 chunk recipe,
  R02 FBX 경로의 Alembic 의존 제거·source→host 물리 시각 매핑, 읽기 전용 실패의 unknown 오분류 수정, 포커스 진단 보존·
  좁은 재wake, 시나리오 precondition 선언 보정, LF 고정(.gitattributes)·테스트 자립화.
- 마지막 실측 성공: r41 settle(16 steps, 4x4) 156 정점·전 샘플 동일 faces·단위 m(면적비 1.0000)·no-op 0 →
  chunk 6.9/15.0/10.6/10.9 mm, net 24.9 mm, 16 step 후에도 움직임(settling_verified=false).
- 현재 결함/차단: 2026-09-29 07:57 이후 이 Windows 세션에서 MD의 UIA/MSAA provider가 응답하지 않음(다른 앱 정상,
  MD GUI 스레드·WM_GETOBJECT 정상, ElementFromHandle은 타임아웃). bootstrap 불가 → 모든 live 단계 차단(r42–r44).
- 다음 실행: 세션 재시작 후 r45(현 HEAD, r44 live manifest 필요 시 bindings 재봉인) → 224 steps(14x16) settle, 이후 R02/R03(UI export/import
  대화상자 경로 필요: 이 설치 SDK에 bExportAnimation·USD 캐시 옵션 없음), R04, R05(ruff 정리 포함).

# 현재 진행 — MD-MCP-IMPLEMENTATION-FIRST-20260927-r3

제품 상태: **NOT_READY**. 전체 필수 기능과 최종 설치 가능한 산출물 검증은 미완료다.
활성 규칙은 `docs/AUTONOMOUS_EXECUTION_AUTHORITY.md` 상단의 사용자 r3 지시다.
기준 `34e8024faf653e9ac34c7796016aec0849e11b83`은 현재 브랜치의 조상이며 reset하지 않았다.
작업 브랜치: `codex/md-mcp-full-completion-20260927`, 생산 코드 HEAD `80b48c7`.
과거 상세 기록은 Git 이력과 `PROGRESS_HISTORY_20260926.md`에 남아 있다.

## 현재 후보와 실제 실행본

- 최신 설치 후보: `D:\mdfc-r3p-33a9588`(빌드 소스 `33a9588`, 실행 루트
  `D:\mdfc-r3p-33a9588\native\runs\mdfc-r3p-33a9588`). 설치 Python:
  `D:\MarvD-full-environments\MarvD-v3-final-48dbbca9-a5b64abc47\Scripts\python.exe`.
- r3p 단계: build→install→preflight→launch까지 성공(`status=owned`). bootstrap은 세 번 시도 모두
  `BOOTSTRAP_NOT_VERIFIED` / worker `UI_WORKER_TIMEOUT`로 끝났다. trace는
  `owner_resolution` 직후 `owner_wrapper`에서 멈췄고 `top_menu_input_attempted=false`다.
  실패한 MD(pid 13392)는 세션 없는 소유 인스턴스로 teardown(`status=torn_down`,
  `termination=owned_instance_no_session`)했다.
- 같은 호스트에서 UIA 경로는 MD에 대해 응답하지 않는다. 측정값: pywinauto
  `Desktop(backend='uia').window(handle=MD).wrapper_object()`는 45초 안에 반환하지 않고,
  원인 hresult는 `0x80040201`(UIA_E_ELEMENTNOTAVAILABLE)이며, 같은 창에 MSAA
  `AccessibleObjectFromWindow`는 0.02초에 IAccessible을 돌려준다. `WM_GETOBJECT`는 즉시 응답하고
  MD UI 스레드는 hung이 아니다. 다른 앱(ChatGPT/Discord/PowerShell)의 UIA는 이 세션에서 정상이다.
  재실행(pid 5132, 13392)과 `QT_ACCESSIBILITY=1` 실행(pid 12116)에서도 같았다.
  계층 분리 재측정(2026-09-28 08:44, pid 21456): 창은 `WM_GETOBJECT`에 UIA-root(-25)와
  MSAA OBJID_CLIENT(-4) 모두 0.0초에 응답하고, MSAA `accState`는 S_OK를 반환한다.
  그런데 같은 창에 대한 `IUIAutomation.ElementFromHandle`은 45초 넘게 반환하지 않는다.
  즉 MD 메시지 처리·MSAA provider는 살아 있고 UIA client가 provider를 연결하는 단계가
  이 Windows 세션에서 막혀 있다(MD 재실행으로 회복되지 않음).
  재측정(2026-09-28 08:56, pid 15928, session 2 유지): 같은 창에서 `ElementFromHandle`이
  30초 안에 반환하지 않아 동일 조건이 5회 연속 확인됐다. 프로브 인스턴스는 모두 닫았다.
  즉 지금 Windows 세션에서 MD의 UIA provider만 응답하지 않아 reviewed click 경로 전체
  (bootstrap·read·plan·export)를 진행할 수 없다. 두 프로브 인스턴스는 모두 닫았다.
  복구는 세션 수준 조치(로그오프/재부팅)가 필요하며, 이는 사용자 승인 없이는 수행하지 않는다.
- 후보 등록: r3p 번들이 `C:\Users\Public\Documents\MarvelousDesigner\Plugins\pluginSettings.json`에
  추가되어 있다(add-only, 제목 `MarvD MCP Final Candidate`). exact-entry inverse로 되돌릴 수 있다.
  → 2026-09-28 08:5x 퇴역 완료: `retire-registered-candidate`가 `exact_post_hash_restore`로
  `f9e59d6165e04265a7839019975126ae25857d18134a9b58037ca45faf69d71d`를 복원했다(native 호출 0,
  번들·증거 보존). 이제 등록 항목은 원래 2개뿐이므로 다음 사이클은 새 후보로 시작한다.
- 설치본 stdio 확인(2026-09-28 08:49): 설치 환경 python으로 `scripts/mcp_invoke.py md_status`가
  실제 설치 wheel(`D:\MarvD-full-environments\MarvD-v3-final-48dbbca9-a5b64abc47\Lib\site-packages\marvd_mcp`,
  `marvd_mcp 3.0.0a1`, 242 files)에서 ok를 반환하고 실행 중 MD 인스턴스(pid 26784, responsive),
  의존성(MD 2026.1.149.58486, Blender 4.5.8, ZBrush input_required, scanner unavailable)과 coverage를 보고했다.
  native 작업은 포함하지 않는다.
- r3o(`D:\mdfc-r3o-4e88e01`, 소스 4e88e01)는 이번 턴에 정리했다. 미진입 getter
  `c253eb4b-3564-486a-80e9-22315a247f87`를 원 서명·permit·CAS로 `ISSUED_REVOKED` 정산했고
  (native 호출 0, `future_entry_blocked=true`), 등록은 `exact_post_hash_restore`로
  `f9e59d6165e04265a7839019975126ae25857d18134a9b58037ca45faf69d71d`로 복원했다.
- 이전 근거(보존): r3n `D:\mdfc-r3n-d9614a3`에서 최소 scene_info job
  `63745300-4521-45e3-b17c-fc7c4ec7031b`, OBJ export(원 `ExportOBJW` 613ce939-b616-4120-9d2d-6c011e79eaea)로
  `garment.obj` SHA256 `b4ff0f21f478227ec27c067abc22096d9fef706e49eef6b6e5f932163463a19a` 생성.
  r3m `D:\mdfc-r3m-76db6a7`에서 생성 job `332823d9` SAVED
  (`candidate-fixture.zprj`, SHA256 `b8e1440f3213b60c29c1bf8ee2cafdd08739fc4b3ec9d2c8d59fa22b50ee4977`),
  재개 job `4ce5489c`가 RAW_OBSERVED→RESTORED→VERIFIED 완료(2패턴 100×150mm 경계·이름·원단 할당·
  원 파일 불변), 공개 stdio 계획 편집 job `8d129f7d`로 `edited-copy.zprj` 저장.

## 현재 실제 기능 결과

- 원 r3o dimension 여정은 설치 후보에서 rename 1건 + MovePatternPoint 1건을 실제 receipt와
  readback으로 완료했고(step-1·step-2), step-3의 관측 getter가 위 UIA 실패로 진입하지 못해 job이
  `FABRIC_CHECKPOINT_NATIVE_OUTCOME_UNSETTLED`로 끝났다. 원 요청은 정산했고 재발행하지 않았다.
- `33a9588`: reviewed click이 메뉴를 열지 못한 경우(팝업 미관측)를 entry 입력 전 거부로 기록해
  예산 안에서 한 번만 다시 깨우게 했다. 관측된 팝업에 entry가 없으면 기존대로 uncertain이며
  재클릭하지 않는다. trace에 `menu_popup_open`/`menu_popup_absent`가 남는다.
  집중 시험: UI menu phase·menu roots·wake 전달·read/exception diagnostics·bootstrap authority·
  plugin entry 등 92+10+16+8+21+9 passed. 공유 테스트 clock에 `monotonic_ns`를 추가했다.
  재전달 안전성 확인: 커널의 exact-binding CAS(`enter_native`)가 `issued→entering`만 허용하므로
  같은 요청에 대한 두 번째 click은 native 호출 전에 거부된다(entered 상태 → `COMMAND_ALREADY_ENTERED`,
  receipt 뒤 → `COMMAND_TERMINAL`). 이 성질을 이제 시험이 고정한다:
  `tests/test_native_fence_v4.py::test_cd047/test_cd048` (16 passed).
- `93d4134` OBJ group consumer와 `4e88e01` 계획 경로 치수 편집은 커밋되어 있고 집중 시험이 통과한다.
  이 코드를 설치한 r3p에서 여정을 끝내는 것은 UIA 복구 후에 가능하다.

## P03 소스 관측(오프라인 완료분)

- `1fdc1be`: FBX 소스를 실제로 읽는 고정 Blender reader를 추가했다.
  `src/marvd_mcp/artifacts/motion_source_sampler.py`(+ Blender script
  `motion_source_measure.py`)는 nonce와 source hash에 묶인 응답만 받아들이고, 본 이름
  정렬·rest 행렬·action frame range·fps·표본 frame/초·표본 pose 행렬을 측정값으로 돌려준다.
  armature 없음·action 없음·정지 clip은 각각 고유 reason code로 거부한다.
- 자체 fixture `scripts/make_motion_fixture_fbx.py`(root/mid/tip, 24fps, `--static`/`--constant`).
  Blender 4.5.8 실측:
  - keyed `D:\MarvD\.intake\motion_fixture.fbx`: passed, bones `['mid','root','tip']`,
    range 1..25, fps 24/1, frames [1,13,25], seconds [0.0417,0.5417,1.0417],
    rest `fb6e1ebc…`, sample `d4af1247…`.
  - constant → `MOTION_SOURCE_CLIP_IS_STATIC`, unkeyed → `MOTION_SOURCE_NO_ACTION`,
    mesh-only → `MOTION_SOURCE_NO_ARMATURE`.
  - 같은 파일 재측정은 rest/sample digest가 동일(결정적).
- 측정된 한계: 같은 rig을 24/36 frame으로 각각 내보낸 두 FBX의 rest 행렬 최대 차이가
  **6.37e-3**이다(digest 동일성 불성립, 본 이름은 동일). 따라서 digest는 read별 증거일 뿐이고
  rig/clip identity는 값 비교(허용 오차 + 대상 매핑)로만 판정한다. 이 의미를
  `digest_scope`로 코드에 고정했다.
- 집중 시험: `tests/test_motion_source_sampler.py` 8, motion observer 5 → 13 passed.
  P03 남은 부분은 MD 쪽 표본화(프레임 이동·export 관측)와 source↔loaded 비교 구현이며,
  이는 라이브 관측이 필요해 UIA 복구 뒤에 수행한다.

## P05 export consumer 상태(오프라인 완료분)

- r3p 정책의 미해결 필수 항목 중 `usd_export_consumer`는 코드 부재가 아니라 **준비 환경에
  OpenUSD가 없어서** 생긴 것이었다(정책 준비는 `sys.executable` 환경의 consumer discovery를 쓴다).
  문서화된 준비 명령 `uv sync --frozen --extra dev --extra usd`로 worktree에 usd-core 25.11을
  설치한 뒤, 같은 discovery가 `{"blender": "found", "openusd": "found"}`를 보고하고
  `build_policy`를 r3p runtime/inputs로 다시 계산하면 `usd_export_consumer` 미해결 항목이 사라진다
  (남는 것은 simulation/animation lifecycle observer 미해결뿐).
- r3p 후보의 봉인 정책은 그대로 유효하다: `load_sealed_policy`는 봉인된
  `consumer-identities.json`으로 재계산하지 라이브 discovery를 쓰지 않는다.
  따라서 다음 후보 빌드가 이 해결된 export 정책을 싣는다.
- 그동안 skip되던 USD consumer 시험이 실제로 실행된다(`tests/test_consumer_observation.py`,
  `tests/test_m05_fixture_clients.py` → 15 passed).
- 실제 아티팩트 판독: `validate_usda_cache`가 r3p의 `cache-validator.usda`를 reopened/validated로
  읽었다(frames 61, sample당 vertex 4, triangle 2, meters_per_unit 0.001, up_axis Y,
  default prim `Cloth`, mesh `/Cloth/Proxy`). 같은 파일에 `UsdMeshConsumer`는
  `CONSUMER_MESH_POINTS_MISSING`으로 거부한다(이 consumer는 mesh export 전용이며 point cache는
  대상이 아님) — 실제 USD mesh export 판독은 다음 후보의 export 여정에서 수행한다.

## P06 설치·이동 재설치(오프라인 완료분)

- `verify_final_installation.py --execute`가 r3p 빌드(wheel sha256 `655b5aab…`, source `33a9588`)에 대해
  `status=passed`를 냈다. clean 설치와 relocated path 설치가 모두 passed이고, 두 설치의 identity
  key(`server_bundle_sha256 302abe95…`, `runtime_fingerprint 0e0de139…`, native/installed bindings,
  domain profiles, `bundle_files`)가 일치했다.
- 그 보고는 스스로를 `artifact_installation_and_non_native_stdio_only`로 제한한다:
  `registration_performed=false`, `production_unchanged=true`
  (`pluginSettings.json f9e59d61…`, `~/.codex/config.toml bb3b89fb…` 불변),
  `rollback_scope=sandbox_only_no_production_registration`, residue 보존(0이 아님을 명시),
  `runtime_observation=provided_existing_manifest_not_live_MD`,
  `native_read/native_plan_job=NOT_RUN(ARTIFACT_INSTALL_CHECK_DOES_NOT_RUN_MD)`.
- portable bundle `candidate-bundle.zip` sha256 `940911768abae8a1840d4341311262de131b3d45414237e1cbf47c2a78ed655e`.
  증거 파일: `D:\mdfc-r3p-33a9588\execution-inputs\fixture-authority\outputs\install-check-20260928\relocated-reinstall.json`.
  최종 후보에서 같은 명령을 다시 실행해야 P06의 동일 후보 증거가 된다.

## 감사와 집중 회귀(오프라인 완료분)

- 02_SUPERSESSION 항목이 실제로 개발 경로를 막고 있지 않음을 확인했다:
  `presets/`·`adapters/`에 5/20mm/s·3/10mm·quad≥0.9 같은 고정 수치 게이트가 없고,
  `scripts/`·`tests/`에 test-setup 보수를 조건으로 하는 AST 동일성 요구가 없으며,
  `final_closeout.py release`는 `--external-dispatch`/주입 controller가 없으면 로컬 납품을 기본으로 하고,
  외부 승인 코드는 외부 서비스 도메인(`external_runtime.py`, local explicit-operator grant)에만 남아 있다.
  incident ledger도 저장소 원장을 읽어 과거 패키지 승인 파일 없이 진행한다(P00 요구 충족).
- 이번 목표에서 만진 모듈의 집중 회귀: `test_motion_source_sampler`, `test_animation_motion_observer`,
  UI menu/wake 4종, bootstrap authority, plugin entry, read failure diagnostics, native fence v4 →
  **121 passed**.

## 차단 선언(2026-09-28 08:57)

**정정: 이 선언은 틀렸다.** 2026-09-28 10:0x에 MD 창을 실제로 캡처해 보니 MD는
"Autosave Recovery"(자동 저장된 파일을 불러오시겠습니까? 예/아니오) 모달에 멈춰 있었다.
접근성 호출이 멈춘 것은 host UIA 고장이 아니라 **앱이 시작 모달에서 대기 중**이었기 때문이다.
모달을 실제 클릭(아니오, 창 좌표 452,613 + 300,146)으로 닫은 뒤에는
`ElementFromHandle` 0.0초, control_type 50032(Window)로 정상 동작했다.
아래 기록은 역사로 보존한다.

- 같은 호스트 조건(MD에 대한 UIA client 연결 불가)이 **5회 연속** 확인됐다
  (pid 13392 → 5132 → 12116(QT_ACCESSIBILITY=1) → 21456 → 15928). MD 재실행으로 회복되지 않는다.
- 오프라인에서 진전시킬 수 있는 필수 항목은 모두 소진됐다: P00 지시 분리, 이번 목표의 코드 수정
  (wake 재전달·motion source 관측·정확히 한 번 진입 시험), P03 소스 관측기와 측정 근거,
  USD consumer 해결, 설치 stdio·rollback·이동 재설치 검증, 감사와 121개 집중 회귀.
- 남은 필수 기능(P01 소유 확인 여정, P02 저장·재개·export, P03 MD 쪽 표본화·비교·관측기 등록,
  P04 기록/물리/cache, P05 native, P06 동일 후보 여정)은 모두 라이브 MD 실행을 요구하며,
  재개 조건은 이 Windows 세션의 UIA 복구(로그아웃 또는 재부팅) 하나다.
- 재개 절차: 최소 probe로 연결 확인 → 위 "바로 다음 동작"의 새 후보 사이클.

## r3r 실제 여정(2026-09-28 10:20~10:44, 모달 해소 후)

- 후보 `D:\mdfc-r3r-98f2921`(소스 `98f2921`, 설치 환경
  `D:\MarvD-full-environments\MarvD-v3-final-e72e5fcb-d70fa40ae3`).
  `prepare-candidate`가 build→install→preflight→launch(pid 31176)→**bootstrap**→broker-service까지
  returncode 0으로 끝났다(이전 후보 r3q는 bootstrap이 `UI_MENU_ROOT_REQUIRED`로 실패해 퇴역했다).
- P01 `read` 단계 completed(scene_info·runtime_manifest·list_patterns·list_fabrics, broker 경유 실제 v4 요청).
- P02 생성 여정: `fixture` job `a9107aa0`가 **completed**(원 170 command 전부 receipted).
  드라이버 관측 한도(300초)가 짧아 stage는 `OWNED_FIXTURE_NOT_COMPLETED`로 끝났고,
  설계된 경로 `reconcile_late_fixture`가 이를 인증해 `late_completed_authenticated` continuation
  `stages/fixture-continuation/e8d6d166-…/receipt.json`(sha256 `7bbf589c…`)을 만들었다.
  (드라이버 기본 관측 한도는 실측에 맞춰 900초로 고쳤다.)
- P02 편집 여정: `edit` 단계가 `rw-049-journey` completed + checkpoint/restore 권위 pin +
  `rw-050-restore` completed로 끝났다. domain.plan job `ec146098`·`19790899` 모두 completed.
- P02 재개방 검증: `readback`의 reopen job `ce3efd7e`가 `unknown`으로 끝났다.
  원 기록: `{"classification": "exception_after_submission", "error": "ValueError",
  "error_message": "FABRIC_RESTORE_PROPERTIES_MISMATCH"}`.
  위치는 `src/marvd_mcp/fabric_checkpoint.py`의 fabric catalog 보충 검사다
  (`material_properties(returned(GetFabricInfo)) != entry['properties']`).
  **미진단**: checkpoint의 `entry['properties']`와 현재 문서의 `GetFabricInfo` 값 중 어느 필드가
  다른지 확인하지 않았다. 현재 r3r 상태 DB는 command 282개 전부 receipted라 미정산 요청은 없다.

## 바로 다음 동작

## r4 실제 여정(2026-09-28 11:39~, 같은 날 후보 재구축)

- 후보 `D:\mdfc-r4-7874f52`(소스 `7874f52`, 설치 환경
  `D:\MarvD-full-environments\MarvD-v3-final-0bcb54b3-dbe1afebb7`).
  `prepare-candidate`가 launch(pid 6988)→**bootstrap**→broker-service까지 returncode 0.
- P01 `read` completed. `prepare`(fixture 선언/등록) prepared.
- **fixture 생성 여정이 stage 안에서 completed**로 끝났다(지난 r3r은 관측 한도에 걸려
  late-continuation이 필요했지만, 드라이버 한도를 900초로 올린 뒤 처음으로 한 번에 끝났다).
  생성·서명 Save·재개방·readback·catalog가 같은 job 안에서 검증됐다.
- `edit` 단계: `rw-049-journey` completed + checkpoint 권위 pin + `rw-050-restore` completed.
- `readback`(편집본 재개방 검증) **completed** — 커밋 `7874f52`의 fabric restore 수정이
  라이브에서 검증됐다. 수정 내용: record의 exported .zfab을 재추가하면 이 런타임에서는
  `styleChipList`가 빈 채로 돌아오므로(원본 asset으로 만든 기록과 다름), 빈 slot은
  `material_unverified`로 기록하고 `hidden_properties_verified=false`를 유지하며,
  채워진 값이 실제로 다른 경우에만 `FABRIC_RESTORE_PROPERTIES_MISMATCH`로 거부한다.
- 치수 편집 계획 여정: `dimension-request.json`(rename `front-bodice-renamed`→
  `front-bodice-dimensioned`, resize 110×160mm, 출력 `staging/dimension-result.zprj`)을
  `submit-detached --kind domain.plan`으로 제출했다. job `0b07d71c-53bb-4492-93c8-5cc0b8b06e79`는
  **진행 중**이다(마지막 관측 415 command: 414 receipted, 1 in flight, 실패 없음).
  **다음 동작: 이 job을 계속 관측해 완료/실패를 판정하고, 같은 요청을 재발행하지 않는다.**
  완료되면 계획의 step·resize postcondition과 저장된 `dimension-result.zprj`를 확인하고,
  이어서 OBJ export + Blender consumer 여정을 같은 후보에서 수행한다.

### r4 결과(이어서, 2026-09-28 12:0x)

- 치수 편집 계획 job `0b07d71c-53bb-4492-93c8-5cc0b8b06e79`가 **completed**로 정산됐다
  (plan_status completed, effect_state applied, checkpoint_recorded true, command 440 전부 receipted).
  계획 `ce111748`의 step-1~4 readback이 요청값과 일치한다:
  step-1 rename → `front-bodice-dimensioned`(area 15000.0039),
  step-2 points `[[0,0],[110,0],[100,150],[0,150]]`,
  step-3 `[[0,0],[110,0],[110,160],[0,150]]`,
  step-4 `[[0,0],[110,0],[110,160],[0,160]]` = 요청한 110×160mm 사각형.
  저장 결과 `dimension-result.zprj` 46388 bytes, sha256
  `fbd25c4d38a65e6a67dec5bcf317dafa87cf8c01b41f8094d96666edce761cce`(기록값과 파일 실측 일치),
  Save api_outcome success / effect applied / postcondition passed.
- OBJ export + Blender consumer 여정(profile `obj_export`, job `c840ea0f-938d-441d-8f4d-65f8ed113137`)이
  **completed**. verification levels는 presence·dependency_closure·structure·**consumer 모두 passed**
  (required_level=consumer), `original_protection=passed`, issues 없음.
  consumer 비교는 두 패턴 모두 dimensions/materials/polygons/uv/vertices=true이고
  `back-bodice` 오차 [0, 1.64e-08, 1.47e-08], `front-bodice-dimensioned` 오차 [0, 1.43e-08, 6.04e-09]다.
  산출물: `export-13e8aa94-4bd3-4fe8-87d3-82335affec89/garment.obj`
  (24601 bytes, sha256 `49c1b3cdda2653e03205d6b734a4f9cef57cc07302179f577987feb94f045110`),
  `garment.mtl` sha256 `c1c8e4e2658bf666504dcd38dc304eb43a336ad3f057821894ec1522cc6533ae`.
  절대 축 방향은 `absolute_axes_verified=false`로 주장하지 않는다.
- 따라서 P02 필수 여정(생성·이름/치수 확인·서로 다른 원단 할당·계획 경로 이름/치수 편집·자체 파일 Save·
  분리 재개방·원단 sidecar 복원·OBJ export와 실제 consumer 대조)이 **같은 후보 r4에서** 끝났다.
  다음은 P03 `motion_loaded_v1` MD 쪽 관측기·비교·등록(이제 라이브 가능), 이어서 P04·P05·P06.

### P03 착수: 설치 runtime 관측 표면 확정(2026-09-28 12:1x)

- r4 sealed runtime/정책에서 확인한 실제 표면:
  - import: `ImportFBXW(path, ImportExportOption) -> bool`(motion profile의 capability, **bound**),
    `ImportFBX`, `ImportAvatar`, `ImportPose`/`ImportPoseW`.
  - frame/time: `GetStartAnimationFrame`·`GetEndAnimationFrame`·`GetTotalEndAnimationFrame`·
    `GetCurrentAnimationFrame`·`GetAnimationLayerFrameRange(int)`(**bound**, getter는 사전조건 관측 필요),
    setter `SetCurrentAnimationFrame`·`MoveAnimationFrame`·`SetStartAnimationFrame`·`SetEndAnimationFrame`.
  - 기록: `SetAnimationRecording(bool)`·`RunAnimationRecording(float,float)`.
  - 관측/export: `ExportPoseW(path) -> str`·`ExportPose`(설치 runtime에 **존재하지만 sealed binding에는 없음**),
    `ExportAVT(W)`, `ExportFBXW(path, option) -> List[str]`, `ExportAnimationVideoW`, `GetAvatarCount`(export_api).
- 발견 실험에서 확인한 제약(문서 변경 없음):
  - 직접 `session.call`은 `PRECONDITION_UNOBSERVED`(frame getter) 또는 `JOB_CONTEXT_REQUIRED`
    (`GetAnimationLayerFrameRange`)로 **게시 전에 거부**됐고, `ImportFBXW`도 같은 사전조건 거부로
    native 요청을 만들지 않았다. r4 상태 DB에 새 command가 없어 문서는 그대로다(거부 규율 확인).
  - 따라서 관측 호출은 제품 경로(`call_with_frame_observation`, job context/policy grant)로만 유효하다.
- 구현 계획(다음 동작):
  1. `animation_bindings`에 pose 관측 binding(`api.export_api.ExportPoseW`, 필요 시 `GetAvatarCount`)을
     runtime manifest 서명으로 추가하고, motion profile이 그 이름을 요구하게 한다(현재는 미바인딩이라
     관측기가 쓸 수 없다).
  2. `motion_loaded_v1` 관측기를 구현: 프레임 getter로 timebase 대응 → 표본 3프레임으로 이동
     (선언된 효과 + 현재 프레임 복원 계획) → `ExportPoseW`로 pose 증거 파일/해시 → 세 표본의 구별성과
     소스 표본(이미 구현한 `motion_source_sampler`) 비교 → `LoadedMotionObservation`에
     `identity_kind=semantic_signature`와 대응 근거를 담는다(엔진 ID를 가장하지 않는다).
  3. `bridge.observation_adapters`에 등록하고 `required_bindings`를 선언한 뒤,
     새 후보에서 `domain.animation` 모션 로딩 여정을 실행한다(양성 + 소스 변경/다른 rest pose/
     다른 skeleton/정지 clip 거부).
- 기존 도구: `scripts/live_animation_probe_v3.py`가 checkpoint→owned avatar/garment import→frame
  getter/setter→기록 토글→복원까지 수행하는 제한적 발견 프로브로 이미 존재한다(다음 발견 실험 도구).

### P03 구현 착수(2026-09-28 12:2x)

- 확정: 직접 session 호출은 어떤 capability든 **job context가 없으면 게시 전에 거부**된다
  (`JOB_CONTEXT_REQUIRED`; `session.checkpoint`도 내부 inspect→read 경로로 같은 거부를 받는다).
  따라서 모션 관측은 반드시 broker job 경로에서 수행한다. 발견 실험도 job 안에서 한다.
- 바인딩된(bound) 관측 표면(78개 capability, profile final-candidate):
  `ImportFBXW`·`ImportAvatar`, frame getter 4종 + `GetAnimationLayerFrameRange`, setter 4종,
  기록 2종, `GetAvatarCount`/`GetAvatarNameList`/`GetAvatarProperties`,
  **`ExportFBXW(path, ImportExportOption) -> List[str]`**.
  미바인딩: `ExportPoseW`/`ExportAVTW`(runtime에는 존재).
- 새 코드 `src/marvd_mcp/motion_comparison.py`: 같은 pinned Blender reader(소스 샘플러)로 읽은
  두 측정값(소스 vs MD가 로드/내보낸 것)을 비교한다 — 본 이름 일치, rest pose/표본 pose의 최대
  편차와 허용치 근거(실측 재수출 잡음 6.37e-3), 표본 수/이름 불일치, 정지 clip 거부,
  그리고 `identity_kind=semantic_signature`인 파생 clip/skeleton identity(엔진 ID를 가장하지 않음).
  시험 `tests/test_motion_comparison.py` 7개 포함 모션 관련 20 passed.
- 다음 동작: `load_motion`이 요구하는 관측기 `motion_loaded_v1`을 job 경로로 구현한다 —
  (1) frame getter로 timebase, (2) 표본 3프레임 이동(선언된 scene_write + 현재 프레임 복원),
  (3) 각 프레임에서 `ExportFBXW`로 MD가 실제로 로드한 모션의 증거 확보(파일 해시·구별성),
  (4) `MotionSourceSampler`로 소스와 MD export를 같은 reader로 읽어 `compare_motion` 비교,
  (5) `bridge.observation_adapters`에 등록 + `required_bindings` 선언 → 새 후보에서
  `domain.animation` 모션 로딩 여정(양성 + 소스 변경/다른 rest pose/다른 skeleton/정지 clip 거부).
  MD export가 프레임에 따라 달라지지 않으면 그 자체가 측정된 거부 사유가 된다
  (`MOTION_OBSERVED_CLIP_IS_STATIC`/`MOTION_SAMPLE_POSE_DIFFERS`) — 성공으로 계산하지 않는다.

### P03 pose 판독기(2026-09-28 12:3x)

- MD가 내보낸 FBX는 action 없이 pose만 담을 수 있으므로, 같은 pinned Blender reader에
  **pose 모드**를 추가했다(`motion_source_measure.py`의 `mode='pose'`, `MotionSourceSampler(mode='pose')`,
  `evaluate_pose_response`). 실측 검증(Blender 4.5.8):
  - `motion_static.fbx`(action 없음): clip 모드는 `MOTION_SOURCE_NO_ACTION`으로 거부(기존 계약 유지),
    pose 모드는 **passed**(mode=pose, action=None, bones `['mid','root','tip']`, frame [1],
    pose_digest `bfd3a65b…`).
  - `motion_fixture.fbx`(키프레임): 두 모드 모두 passed, pose 모드는 frame [1,13,25]를 읽고
    정지 파일과 다른 digest를 냈다.
- 집중 시험: 모션 배터리 **18 passed**(pose 판독·모드 전달·비교 계층 포함).
- 이로써 관측기의 비교 한쪽(MD export 판독)이 실제로 준비됐다. 다음은 `motion_loaded_v1` 구현이다.

### P03 `motion_loaded_v1` 관측기 구현(2026-09-28 12:4x)

- 새 코드 `src/marvd_mcp/motion_observation.py`: job 요청(broker의 `JobStore`)에서 선언된 source/rest
  해시를 읽고, 소스 파일 해시를 재검증한 뒤, frame getter(`call_with_frame_observation`)로 범위를 읽고,
  표본 3프레임으로 `SetCurrentAnimationFrame`(선언된 scene_write) → 각 프레임에서 `ExportFBXW`(sealed
  `fbx_export.profile.options`, 미기재 필드 없음) → 원래 프레임 복원·검증까지 수행한다. 이어서 같은
  pinned Blender reader로 소스(clip 모드)와 MD export(pose 모드)를 읽어 `compare_motion`으로 비교하고,
  일치할 때만 `semantic_identity`로 파생 clip/skeleton identity와 evidence(export 파일 해시, reader
  response 경로, 원 request id들)를 담아 `LoadedMotionObservation`을 반환한다.
  불일치·정지 clip·export 판독 실패·프레임 복원 미검증은 전부 측정된 거부 사유로 `ValueError`가 된다.
- `required_bindings`를 선언하고 `native_runtime`이 `observation_adapters['motion_loaded_v1']`에 등록한다
  (`resolve_motion_observer`가 import 전에 binding 누락을 거부). `LoadedMotionObservation`에
  `observation` 필드를 추가하고 `load_motion`이 그 관측 기록을 job 결과에 담는다.
- 거부 경로·registry 계약·선언 binding 누락·변경된 소스 파일에 대한 집중 시험을 추가했고,
  모션 배터리 **28 passed**.
- 다음 동작: 이 코드로 **새 후보(r5)**를 빌드해 `domain.animation` 모션 로딩 여정을 실제로 실행한다
  (양성 + 소스 변경/다른 rest pose/다른 skeleton/정지 clip 거부). MD의 FBX export가 skeleton 없이
  garment만 담으면 reader가 `MOTION_SOURCE_NO_ARMATURE`로 거부하고 그 이유가 관측 기록에 남는다 —
  성공으로 계산하지 않고, 그때는 정책의 export 옵션(bExportAvatar 등)을 실측 근거로 조정한다.

1. `FABRIC_RESTORE_PROPERTIES_MISMATCH` 원인 규명: r3r checkpoint의 fabric entry `properties`와
   재개방 시점 `GetFabricInfo` 실측값을 필드별로 비교한다. 코드가 휘발성 필드(예: id/thumbnail)를
   함께 비교하는 결함이면 `material_properties`의 비교 범위를 실측 의미에 맞게 고친다.
   그 뒤 readback을 다시 실행한다(현재 미정산 요청 없음, 같은 reopen 요청은 재발행 전에 원 결과를 먼저 확인).
2. 이어서 `dimension-request.json` 계획 여정(rename + resize)과 저장/재개·OBJ consumer 비교를
   같은 r3r 후보에서 끝낸다.
3. 사이클 끝에는 r3o/r3p/r3q와 같이 등록을 hash-guarded inverse로 복원한다.
2. P02 남은 범위: 편집 저장본 재개방, MD OBJ export와 실제 consumer 비교, 나머지 기본 편집/재봉 기능.
3. P03 `motion_loaded_v1` 관측기(설치 runtime의 ImportFBXW·utility_api frame getter·export 경로 기반),
   P04 물리/기록/cache 관측, P05 고급 도메인, P06 같은 최종 후보 회귀·설치/복원·이동 재설치·최종 납품.

### P03 관측기 교정 + r6 사이클(2026-09-28 13:xx)

- 커밋 `6429726` "Observe the loaded motion from the host avatar pose, not from a garment export":
  - `motion_comparison.py`를 **단위 정규화 비교**로 바꿨다. rest pose에 맞춘 전역 배율 하나(unit factor)만
    추정해 exported 쪽 모든 translation에 적용하고, rotation은 그대로 비교하며 translation은 source의
    rest RMS 길이로 나눈다. Blender 소스와 MD export의 단위 관례가 달라도 같은 동작이면 일치로 읽고,
    비율이 다른 골격·다른 rest pose·다른 표본 자세는 그대로 거부한다. 실측 잡음 6.37e-3은 tolerance 근거로 유지.
  - `motion_observation.py`: export 옵션을 garment용 `export.fbx_export`가 아니라 motion 프로필의
    `animation.motion_load.export_options`에서 읽고, `bExportAvatar is True`를 요구한다(아바타 자세를
    내보내야 MD가 실제로 로드한 것을 관측할 수 있다).
  - `animation_motion.py`: plugin은 mutation을 스스로 인증하지 않으므로(모든 변경 명령의 receipt는
    effect_state=unknown) ImportFBXW가 transport responded/success/native_started/true이면 **이 프로필의
    의미 관측기**가 import를 정산하도록 진행하고 `import_settlement='semantic_observation_required'`를
    기록한다. 그 외(unsettled transport/실패/boolean false)는 그대로 recovery_required로 남긴다.
    avatar 재고(before/after)도 read-only로 기록한다. `resolve_motion_observer`가 사이드 이펙트 전에
    export 옵션·observer·binding을 검사한다.
  - `prepare_final_policy.py`/`register_candidate.py`: 리뷰된 avatar export 옵션 세트(`bExportAvatar=True`,
    `bExportGarment=False`, FBX 보정 scale 0.1)를 `motion_export` 프로파일로 만들고
    `animation.motion_load.export_options`에 넣는다. r6 후보의 domain-profiles.json에서 확인했다.
- 집중 시험: `tests/test_motion_comparison.py` 9 passed(단위 100배 동일 동작 일치 포함),
  `tests/test_motion_observation.py`+`tests/test_animation_motion_observer.py` 11 passed.
  광역 배터리에서 `test_final_policy.py::test_advanced_owned_assets_are_sealed_external_inputs`와
  `test_final_advanced_primitives.py` 1건은 **변경 전 HEAD에서도 동일하게 실패**(stash 대조)하는 기존 잔여다.

- r6 후보(`D:\mdfc-r6-6429726`, 소스 `6429726`, env `D:\MarvD-full-environments\MarvD-v3-final-f526acd6-831f9bb41a`):
  build/install/preflight/launch/bootstrap/broker/candidate-ready 전부 성공. r5 등록은 hash-guarded inverse로
  퇴역시켰고(설정 sha `f9e59d61…`), 그 뒤 r6가 등록됐다.
- 첫 fixture 시도에서 reviewed wake가 `UI_TARGET_NOT_FOUND`로 실패해 read 1건이 미정산
  (`9ac82c1c…`, command/permit = issued)이 됐다. 제품 경로로 확인·정산했다:
  `inspect-original` → `ISSUED_REVOCABLE`, `settle` → `ISSUED_REVOKED`(future_entry_blocked=true,
  native_receipt_generated=false). 문서가 부분 생성 상태라 MD를 저장 없이 닫고 **재launch + 재bootstrap**했다.
- 두 번째 bootstrap이 `UI_WORKER_TIMEOUT`(owner_resolution, menu_bar_host 해석 실패)로 막혔는데, 원인은
  **포그라운드 잠금**이었다: Codex 터미널이 포그라운드를 쥐고 있어 드라이버의 SetForegroundWindow가
  조용히 실패했고(`GetForegroundWindow()`가 터미널 그대로), MD가 전면에 있지 않으면 pywinauto의 UIA
  메뉴바 해석이 시간 안에 끝나지 않는다. ALT 키 트릭으로 MD를 전면에 올린 뒤 bootstrap이 **ready**로 성공했다
  (`D:\MarvD\.intake\_r6_focus_md2.py`). 이후 read/prepare도 성공.
- 진행 중: r6 fixture 여정(`qualification.fixture` create). 성공하면 같은 후보에서
  `domain.animation` 모션 로딩 여정을 실행하고, 관측된 프레임/수출 자세를 Blender reader로 다시 읽어
  비교 계층의 실제 값을 확인한다.


### r7 사이클: fixture 성공, 모션 job이 ABI 검사 오탐으로 거부(2026-09-28 14:xx)

- r6는 상태 DB에 이전 인스턴스 명령이 남아 fixture가 `RECOVERY_OTHER_INSTANCE`로 거부됐다
  (`checkpoint_authority.authenticated_history`는 한 물리 인스턴스의 큐만 인정한다). 그래서 r6 등록을
  퇴역시키고 깨끗한 r7 런을 새로 준비했다. r7에서 `launch→bootstrap→read→prepare→fixture`가 **모두 성공**
  했다(fixture create/save/reopen/readback/registration 완료).
- 두 번째 launch의 bootstrap은 `UI_WORKER_TIMEOUT`(menu_bar_host 해석 실패)이었고, 원인은 포그라운드 잠금이었다
  (Codex 터미널이 포그라운드). ALT 키 트릭(`_r6_focus_md2.py`)으로 MD를 전면에 올린 뒤 성공했다.
- 모션 job `5640ce24…`는 `MOTION_IMPORT_RUNTIME_OR_OPTIONS_CHANGED`로 즉시 거부됐다. receipt·bundle·
  domain-profiles·sealed runtime을 모두 대조한 결과 fingerprint/signature/필드 스키마는 동일했고,
  **라이브 옵션 기본값 하나가 달랐다**: `bSaveColorWaysSingleFile`이 봉인 시점 True, job 시점 False.
  MD의 내보내기 옵션 기본값은 세션 상태(내보내기 이력)에 따라 변한다 — 즉 그 검사는 ABI가 아니라 상태를
  비교하고 있었다. 수정: `_same_option_schema`가 필드 집합과 관측된 각 필드 타입을 ABI로 보고, 값은
  봉인된 리뷰 값(전송되는 값)을 그대로 쓴다. 미션 프로필의 observer 요구/거부 조건은 그대로다.
- 같은 사이클에서 관측 창을 고쳤다: `motion_observation._layer_range`가 `GetAnimationLayerFrameRange(0)`로
  **애니메이션 레이어의 자체 범위**를 먼저 읽고(유효·증가 구간일 때), 없으면 문서 범위로 폴백한다.
  어느 쪽을 썼는지 `observation.frame_range`에 둘 다 기록한다. 결측 레이어는 문서화된 sentinel이 태그로
  도착하므로 프레임 숫자로 읽지 않는다.
- 집중 시험: 모션 배터리 22 passed(스키마 동일/기본값 변경/타입 변경/필드 누락, 레이어 범위 우선·sentinel·미바인딩).
- 다음: r8 후보(소스 커밋 + 위 수정)로 read→prepare→fixture→모션 로딩 여정을 다시 실행한다.


### r8 사이클: ABI 검사 통과, 정산 경로 결함 발견(2026-09-28 15:xx)

- r8(`D:\mdfc-r8-036717b`, 소스 `036717b`)에서 read→prepare→fixture(완료)→모션 job까지 진행했다.
  스키마 검사 수정으로 `MOTION_IMPORT_RUNTIME_OR_OPTIONS_CHANGED`는 사라졌고, 체크포인트·`GetAvatarCount`(0)·
  `ImportFBXW`(receipted)까지 실제로 실행됐다.
- 그러나 결과는 다시 `MOTION_IMPORT_UNSETTLED`였다. 원인은 정산 코드의 결함: mutating receipt의 축이
  unsettled(effect_state=unknown)라 공용 settled reader(`returned`)가 ValueError를 내고, 그 예외를
  acceptance 미확인으로 처리해 관측으로 진행하지 못했다. 수정: `_native_boolean`이 네이티브 반환값만
  디코드해 acceptance로 읽고(축 요구 없음), 그 다음은 이 프로필의 의미 관측기가 정산한다.
- 함께 고친 것: `load_motion`의 프레임 증거 루프가 sentinel 태그로 예외를 내면 관측 자체가 막히던 문제
  (이제 항목별 `unreadable_reason`으로 기록), 관측 비교 결과를 `comparison.json`으로 남겨 실패가
  수치(delta·bone 이름·범위)로 읽히게 함.
- 집중 시험 27 passed.
- 다음: r9 후보로 같은 여정 재실행.


### r9 사이클: 관측 경로가 끝까지 실행됨, 사전조건 선언 누락(2026-09-28 16:xx)

- r9 fixture는 reviewed wake가 다시 `UI_TRIGGER_UNCERTAIN`(click_input 예외)으로 실패했고, 미정산 read 1건은
  제품 경로(`inspect-original`→`settle`)로 `ISSUED_REVOKED` 처리했다.
- 대신 **이미 정책에 등록된 `cdwo-source` 픽스처**로 모션 job을 제출해(정책 리졸버가 grant 발급) fixture
  여정 없이 같은 후보에서 관측 경로를 시험했다. 결과:
  - `MOTION_IMPORT_RUNTIME_OR_OPTIONS_CHANGED` 해소(스키마 검사 수정 확인),
  - `import_settlement='semantic_observation_required'`로 진행, `ImportFBXW` 수용,
  - **`GetAvatarCount` 0 → 1**: MD가 실제로 아바타를 로드했다(이전 시도에서는 없었음),
  - 문서 애니메이션 범위 getter 4종 + `GetAnimationLayerFrameRange` 판독까지 실행,
  - 마지막에 `PRECONDITION_UNOBSERVED`로 멈춤: 관측기가 `SetCurrentAnimationFrame`(owned_fixture_checkpoint)과
    `ExportFBXW`(calibration_options_explicit, fresh_output_approved)의 사전조건 라벨을 선언하지 않았다.
    P02의 dimension/fabric-checkpoint 경로도 같은 라벨을 같은 방식으로 선언한다.
- 수정: `FRAME_SET_PRECONDITIONS`/`EXPORT_PRECONDITIONS`를 관측기 호출에 전달. 집중 시험 24 passed.
- 교훈: fixture 여정 없이도 `cdwo-source` ref로 모션 여정을 반복 검증할 수 있다(사이클 ~6분).
  최종 후보 검증에서는 계획대로 `cdwo-owned`와 fixture 여정을 함께 쓴다.


### r10 사이클: 관측 export가 reviewed compiler를 거치도록 수정(2026-09-28 17:xx)

- r10(`cdwo-source` ref로 fixture 여정 생략)에서 setter/export 사전조건은 통과했고, export 호출이
  `DISPATCH_PRECONDITION_FAILED`(`native_started=false`)로 거부됐다. 원인: 관측기가 옵션을 **평범한 dict**로
  넘겼는데 `ExportFBXW`의 arg1은 리뷰된 native DTO envelope이어야 한다(export 여정은
  `compile_export_options`/`export_operation`으로 만든다).
- 수정: `animation.motion_load.export_profile`에 avatar export 프로파일 전체(options+coordinates+binding)를
  선언하고, 관측기는 `_export_operation`에서 **같은 reviewed compiler**(profile_from_mapping +
  ReviewedExportBinding + compile_export_options + export_operation)로 호출을 만든다. 옵션 누락·대상 불일치는
  관측기 자체 코드가 아니라 그 컴파일러가 거부한다. 집중 시험 25 passed(컴파일러 경로 포함).
- 다음: 같은 방식(r11)으로 여정 재실행.


### r11 사이클: 관측 end-to-end 실행, 클립 위상 정렬 수정(2026-09-28 18:xx)

- r11에서 `domain.animation` 여정이 **끝까지** 실행됐다: import 수용(아바타 0→1), 프레임 getter 4종,
  `ExportFBXW` 3회(모두 receipted, 실제 파일 생성), 프레임 복원 검증, 소스/호스트 Blender 판독,
  비교까지. 결과는 `MOTION_OBSERVE_COMPARISON_FAILED:MOTION_SAMPLE_POSE_DIFFERS`였고 남긴
  `comparison.json`이 원인을 수치로 보여줬다:
  - 본 이름 `['mid','root','tip']` 양쪽 동일, rest pose 회전/평행이동 delta **0.0**(단위 정규화 후 완전 일치),
  - `unit_factor=10.0`(MD export가 1/10 축척), 표본 delta `[0.0116, 0.5530, 0.0116]` — 시작/끝은 맞고 중간만 불일치,
  - `GetTotalEndAnimationFrame` = `-inf`(애니메이션 목록 비어 있음), `GetAnimationLayerFrameRange` = sentinel(무효),
    문서 범위는 0..100인데 클립은 앞부분에 놓여 있었고, 0/50/100 표본의 중간값이 클립 밖(끝 자세 고정)이었다.
- 수정: 호스트에 클립 범위 getter가 없으므로 **소스 클립의 자체 표본 프레임**(1/13/25)을 위상 기준으로 호스트를
  샘플링한다(`_sample_frames`). 문서 범위를 벗어난 소스 프레임은 측정된 거부다. 레이어 범위는 증거로만 기록.
- 집중 시험 26 passed.


### r12 + 결정적 측정: MD export는 프레임과 무관한 자세를 쓴다(2026-09-28 19:xx)

- r12에서 소스 클립 프레임(1/13/25)으로 호스트를 샘플링했는데 r11(0/50/100)과 **동일한 delta**
  (`[0.0116, 0.5530, 0.0116]`)가 나왔다. 원인을 직접 측정했다: 두 후보의 export 6개
  (r11 0/50/100, r12 1/13/25)를 pinned Blender reader로 다시 읽어 pose signature를 계산한 결과
  **전부 `f44b2ea2ebcc6df5`로 동일**했다. 즉 `SetCurrentAnimationFrame`은 getter 기준으로 프레임을
  옮기고(각 명령 postcondition passed) receipt도 정상인데, `ExportFBXW`가 쓰는 아바타 자세는
  프레임에 따라 변하지 않는다(바인드/현재 자세 고정). 파일 해시는 서로 다르지만(헤더/메타 차이) 자세는 같다.
- 결론(측정): 이 런타임에서 로드된 *모션*은 `ExportFBXW + 프레임 이동` 경로로 관측할 수 없다.
  관측기가 확인한 것은 (a) import가 아바타를 실제로 만든다(0→1), (b) export된 자세가 단위 정규화 후
  소스의 첫 자세와 일치(rest delta 0.0, 시작 자세 delta 0.0116 ≤ 0.02), (c) 프레임별 자세는 관측 불가.
- 그래서 관측기에 이름 있는 거부를 추가했다: 표본 자세 서명이 모두 같으면
  `MOTION_OBSERVE_HOST_POSE_FRAME_INDEPENDENT`로 거부한다(하나의 자세를 세 표본처럼 비교하지 않는다).
- 다음 관측 경로(구현 필요): MD의 **녹화(recording)** 경로 — `SetAnimationRecording(true)` +
  `RunAnimationRecording(start,end)` 후 `GetAnimationLayerFrameRange(0)`로 레이어 범위를 네이티브로 읽고,
  모션의 영향을 받는 **의복(cloth)** 상태(`GetClothPositions`)를 프레임별로 관측한다. 이는 P04의
  recording/cache 관측 범위와 맞물린다. 이 경로는 아직 구현/측정 전이다.


### r13: MoveAnimationFrame도 같은 자세 — export 경로는 모션을 관측하지 못함(2026-09-28 20:xx)

- `MoveAnimationFrame`(애니메이션 이동)으로 샘플링해도 결과는 동일했다: r13의 export 3개(프레임 1/13/25)가
  **모두 동일한 pose signature `f44b2ea2ebcc6df5`**, 관측기는 `MOTION_OBSERVE_HOST_POSE_FRAME_INDEPENDENT`로
  거부했다. r11(0/50/100), r12(1/13/25, SetCurrentAnimationFrame), r13(1/13/25, MoveAnimationFrame)을 합쳐
  서로 다른 9개 프레임의 export가 하나의 자세를 보였다.
- 따라서 이 런타임에서 `ImportFBXW` + 프레임 이동 + `ExportFBXW` 경로로는 **로드된 모션의 프레임별 자세를
  관측할 수 없다**는 것이 측정으로 확정됐다. 관측 가능한 것은 (a) 아바타 생성(0→1), (b) export 자세가
  소스의 첫/rest 자세와 단위 정규화 후 일치(rest delta 0.0)다.
- 남은 관측 경로(구현 필요, 아직 측정 전): MD의 **녹화**(`SetAnimationRecording`+`RunAnimationRecording`)로
  애니메이션 레이어를 만들고 `GetAnimationLayerFrameRange(0)`로 범위를 네이티브로 읽기, 의복 시뮬레이션을
  동반한 `GetClothPositions` 프레임 비교, 3D 스냅샷 렌더 비교. 이들은 P04의 recording/cache 범위와 겹친다.
- 현재 상태: r13 후보(`D:\mdfc-r13-cf99058`)와 MD/브로커는 다음 단계를 위해 살아 있다(등록 유지).
  제품 상태는 여전히 **NOT_READY**이며, P03의 양성 여정은 위 관측 공백 때문에 완료로 계산하지 않는다.


### r14 준비: 녹화 경로를 관측기에 연결(2026-09-28 21:xx)

- export 경로가 프레임 무관임을 스켈레톤(**9개 export 동일 서명**)과 **메시** 양쪽에서 확인했다: 소스
  `walk-mesh.fbx`의 스킨 메시는 프레임 1/13/25에서 서로 다른 digests(`cb40bda3…`→`821a97b6…`→`cb40bda3…`)를
  내지만, MD export의 메시는 pose-13/pose-25가 **같은 digest `d24a1e24…`**(정점 81개 동일, centroid는 1/10 축척).
- 그래서 다음 관측 경로를 구현했다: `RunAnimationRecording(start,end)`만 호출한다(사전 측정 2026-09-22:
  `SetAnimationRecording`은 이 빌드에 readback이 없어 writer를 격리시키므로 **호출하지 않는다**). 이 호출은
  binding이 같은 호출에서 레이어 범위(0..15) before/after를 되읽고 요청 구간을 덮는 레이어가 생겼는지
  판정하는 postcondition(`animation_layer_recorded`)을 가지므로, settled receipt는 **호스트가 요청 구간을
  녹화했다는 네이티브 관측**이다. 관측기는 그 receipt·레이어 범위·요청 구간을 관측 기록에 남기고,
  미정산이면 `MOTION_OBSERVE_RECORDING_UNSETTLED`로 거부한다. REQUIRED_BINDINGS에
  `RunAnimationRecording`/`GetAnimationLayerFrameRange` 추가.
- 집중 시험 26+2 passed(녹화 settled/미정산, 레이어 범위, 사전조건 전달).
- 다음: r14 후보로 같은 여정을 실행해 (a) 녹화가 실제로 레이어 범위를 만드는지, (b) 녹화 후 export가
  프레임 의존적이 되는지 측정한다. (b)가 참이면 모션 내용 비교가 성립하고, 거짓이면 내용 관측 불가를
  이름 있는 거부로 남긴다.


### r14: 녹화도 레이어를 만들지 않음 — export/recording 경로 모두 측정으로 닫힘(2026-09-28 22:xx)

- r14(`D:\mdfc-r14-3531493`, 소스 `3531493`)에서 `RunAnimationRecording(1,25)`를 실행했다. 같은 호출에서
  레이어 범위를 되읽는 postcondition이 **실패**했다: `layer_ranges_before`/`after` 모두 16개 레이어가
  `-FLT_MAX` sentinel 그대로였다. 즉 이 런타임에서 녹화 호출은 **애니메이션 레이어를 만들지 않는다**.
- 같은 후보에서 두 번째 모션 job을 실행해 "녹화가 나중에(비동기로) 반영됐는지"까지 확인했다: 두 번째 job의
  녹화 **이전** 레이어 판독도 전부 sentinel이었고, 문서 범위는 0..100, `GetTotalEndAnimationFrame`은 `-inf`
  (애니메이션 목록 비어 있음) 그대로였다. 인스턴스와 writer는 살아 있었다(read job completed).
- 함께 확정한 것: export된 **메시**도 프레임 무관이다(소스 스킨 메시는 프레임 1/13/25에서 서로 다른 digest,
  MD export는 pose-13/pose-25가 동일 digest, 정점 81개 동일·centroid 1/10 축척). 스켈레톤은 9개 export 동일 서명.
- `SetAnimationRecording`(녹화 토글)은 사전 측정(2026-09-22)에서 readback이 없는 unknown-effect mutation이라
  기본 경로에서 호출하지 않는다(호출하면 job 정산이 미정산으로 남는다). 따라서 "토글로 녹화를 켠 뒤" 경로는
  이 호스트의 settle 규칙과 충돌한다.
- 결론: 현재 바인딩된 표면(FBX import/export + frame getter/setter + recording)으로는 **로드된 모션의 프레임별
  내용을 관측할 수 없다**. 관측기는 이를 `MOTION_OBSERVE_RECORDING_UNSETTLED` /
  `MOTION_OBSERVE_HOST_POSE_FRAME_INDEPENDENT`로 이름 있게 거부한다.
- 다음 관측 후보(런타임에 존재하나 아직 바인딩/측정 전):
  1. `ExportAlembicW`(런타임에 존재, 바인딩 없음) — Alembic은 애니메이션 샘플을 담는 형식이므로, 리뷰된
     Alembic export 프로파일 + Blender Alembic consumer를 만들어 프레임별 변환을 소스와 비교한다. 새 export
     프로파일·consumer가 필요하다(P05 형식별 consumer 범위와 겹침).
  2. `ImportAlembic`/`ImportFileW`(런타임에 존재) — 애니메이션을 담은 Alembic을 MD의 애니메이션 목록/캐시로
     들여보내 `GetTotalEndAnimationFrame`/`GetAnimationLayerFrameRange`가 실제 값을 내는지 측정한다.
  3. `GetClothPositions`(바인딩 존재) — 의복 시뮬레이션이 있는 문서에서 프레임별 cloth 정점으로 모션의
     *영향*을 관측한다(소스와의 내용 동일성은 아님).
  4. `ExportSnapshot3DW` — 문서상 모달 다이얼로그를 띄우므로 리뷰된 UI 경로가 필요하다(현재 바인딩 없음).


### r15 준비: Alembic 내보내기로 "모션이 존재하는가"를 측정(2026-09-28 23:xx)

- `ExportAlembicW`(런타임에 존재, 서명 `ExportAlembicW(arg0: str, arg1: Marvelous::ImportExportOption) -> List[str]`)를
  export 프로파일로 바인딩했다: `register_candidate._general_mesh_profiles`에 `alembic_export`(아바타 스코프,
  `.abc`) 엔트리를 추가하고, `prepare_final_policy`가 런타임 manifest에서 서명을 해석해
  `build_calibration_binding`으로 바인딩하며(서명 미관측 시 unresolved로 기록), 프로파일 전체를
  `animation.motion_load.alembic_export_profile`로 motion 프로필에 싣는다. `FORMATS`에 alembic 추가.
- 관측기는 녹화 직후 **Alembic 내보내기 증거 단계**를 수행한다: 문서 범위로 `.abc` 한 파일을 내보내고
  receipt 축·파일 sha/크기·문서 범위를 `alembic-export.json`과 관측 기록에 남긴다. 이 단계는 **성공 게이트가
  아니다**(한 프레임만 담는 형식을 모션으로 읽지 않기 위해). 파일 내용은 pinned Blender reader로 사후 판독한다.
- 집중 시험 29 passed(컴파일러 경로, alembic 증거 기록, 프로파일 부재 시 None, FORMATS).
- 다음: r15 후보로 여정을 실행해 (a) `ExportAlembicW`가 실제로 `.abc`를 쓰는지, (b) 그 안에 프레임별
  아바타 변환이 담겨 있는지(즉 MD에 모션이 존재하는지)를 측정한다. 참이면 모션 내용 비교 경로가 열린다.


### r17: Alembic 내보내기 측정 — 아바타 계층은 보존, 애니메이션은 없음(2026-09-29 01:xx)

- r17(소스 60c716c, 라이브 manifest로 재봉인)에서 관측기가 Alembic 증거 단계를 먼저 실행했다:
  api.export_api.ExportAlembicW receipted, postcondition passed, effect applied, motion.abc 7003 bytes
  (sha 5a81f2b4...)가 실제로 생성됐다 — Alembic export 경로는 동작한다.
- 그 파일을 pinned Blender 4.5.8로 읽은 결과: 아카이브에 아바타 계층이 그대로 들어 있다 —
  Avatar1355 / walk-mesh1350(원 FBX 이름) / MotionRig1343(원 리그 이름) / 뼈 root1344·mid1345·tip1346,
  메시 MotionSheet1348 81정점, 1/10 축척(centroid -1.0 = 소스 -0.1 x 10). 그러나 프레임 0/25/50/75/100에서
  메시 digest가 동일(6147cd9f7e6f)하고 오브젝트에 animation_data가 없다 → 문서에 애니메이션이 없다
  (animation list 비어 있음, layer sentinel, export pose 정적, recording 무효와 일치).
- 즉 이 런타임에서 MD의 ImportFBXW는 FBX의 메시+리그를 우리 이름 그대로 아바타로 로드하고,
  애니메이션은 문서에 남기지 않는다(또는 어떤 getter/export에도 나타나지 않는다).
- 다음 경로(구현 필요): 문서에 존재하는 ImportAlembic(런타임에 존재, 바인딩 없음)으로 애니메이션 .abc를
  들여보내는 것. (a) 플러그인 옵션 프로브에 ImportAlembicOption 추가(현재는 ImportZPRJOption/
  ImportExportOption 두 타입만 구성) → 문서화 필드로 구성/관측, (b) 그 관측 스키마로 ImportAlembic 바인딩
  프로필 구성, (c) Blender로 애니메이션 .abc fixture 생성, (d) import 후 animation list/layer 범위와
  프레임별 export를 관측한다. (a)는 플러그인측 변경이므로 라이브 manifest 재봉인 절차를 다시 밟는다.


### r20/r21: Alembic import는 디스패치·성공하지만 모달(A/T 포즈)이 자동 경로를 막는다(2026-09-29 02:xx)

- r20(소스 4953a3d, r19 라이브 manifest로 재봉인, bindings=captured)에서 .abc fixture로 모션 job을 실행했다.
  첫 시도는 ImportAlembic이 entering 상태로 110초 이상 멈췄고 job은 unknown이 됐다. MD 창을 캡처하니 모달이
  있었다: "배치포인트를 아바타에 맞출 수 없습니다. A 또는 T 포즈에서만 정상 작동됩니다."
- 모달을 확인으로 닫자 늦은 receipt가 도착했다: api.import_api.ImportAlembic → transport responded, api success,
  native_entry_state returned, result true (총 164.8초). 즉 시그니처/별칭 수정으로 Alembic import 호출 자체는
  실제로 실행되고 성공한다.
- 두 번째 job(같은 후보, 같은 요청)은 다시 모달에 막혀(자동 해제 1회 시도) runtime_manifest read가
  REQUEST_UNCERTAIN으로 끝났고, MD는 임포트 후 Python Editor 패널을 띄운 상태였다.
- 결론(측정): MD의 ImportAlembic은 (a) 아바타 컨텍스트를 요구하고(humanoid가 아닌 메시/리그 아카이브에는
  arrangement point fitting 경고 모달), (b) 그 모달이 네이티브 호출을 블록해 자동 경로로는 완료할 수 없다
  (호스트는 다이얼로그를 자동 수락하지 않는다). Alembic을 모션 경로로 쓰려면 A/T 포즈 humanoid 아바타가 있는
  문서와 리뷰된 다이얼로그 처리 경로가 필요하다.
- 정리: r21 job의 미정산 read 1건은 제품 경로(inspect-original→settle)로 ISSUED_REVOKED 처리했고, MD 종료·
  브로커 정지·r20 등록 퇴역(설정 sha f9e59d61…)까지 마쳤다. 제품 상태는 여전히 NOT_READY.

### r23: 아바타 import 도메인 구현·실증(2026-09-29 03:xx)

- 결손 확인: 리뷰된 ImportAvatar 바인딩(avatar_import_profile)은 있었지만 domain factory·job kind·profile이
  모두 없어 아바타 기능에 job 경로 자체가 없었다(DOMAINS에도 avatar 없음).
- 구현: src/marvd_mcp/avatar_import.py(빈 아바타 사전조건을 스스로 관측 → 체크포인트 → ImportAvatar 호출
  (checkpoint_valid, empty_avatar_scene_observed 선언) → plugin의 settled readback 요구 → 별도 재판독으로
  count/names 확인 → 문서 전이 기록), domain_runtime에 avatar_factory 추가, policy JOB_KINDS에 domain.avatar,
  prepare_final_policy에 profiles["avatar"]["import"] + DOMAINS에 avatar.
- r23 실행 결과(소유 아바타 자산 23.8MB .avt): GetAvatarCount 0 → ImportAvatar receipt
  (api success, effect applied, postcondition passed, adapter avatar_import_observed, avatar_count 1,
  patterns 0→0, native_return true, 8.5s) → 별도 GetAvatarCount == 1. 즉 **아바타 import 기능이 실제로 동작하고
  호스트 자신의 인벤토리로 검증**됐다. 남은 결함은 이름 목록 읽기가 요구하는 scene_observed 라벨 미선언이었고
  (PRECONDITION_UNOBSERVED), 리뷰된 call_with_frame_observation 헬퍼로 고쳤다(커밋 469295b).
- 같은 문서에서 Alembic(.abc) 모션 job을 시도했으나 import *전* 목록 읽기(wake)에서 멈춰 job이 uncertain이
  됐다(kernel fault 0건, MD는 Python Editor 패널을 띄운 상태). 미정산 요청은 제품 경로로 ISSUED_REVOKED 정산했고
  MD 종료·브로커 정지·r23 등록 퇴역까지 마쳤다.
- 집중 시험: tests/test_avatar_import.py 5 passed(정상/비어있지않음/그랜트없음/미정산/인벤토리불일치).

### r24: 아바타 재실행과 Alembic 재시도, 이름 읽기 사전조건 정정(2026-09-29 04:xx)

- r24에서 아바타 job을 다시 실행했다: ImportAvatar는 다시 정상 수용(receipted)됐고, 그 뒤 이름 목록 읽기가
  또 PRECONDITION_UNOBSERVED로 거부됐다. 원인: 공용 call_with_frame_observation 헬퍼는 프레임 getter
  집합만 처리하고 GetAvatarNameList는 그대로 통과시킨다. 정정: 인벤토리 읽기가 이 세션에서 scene을
  inspect해 그 라벨을 실제로 세우고, 바인딩이 요구하는 라벨 중 관측할 수 없는 것은
  AVATAR_INVENTORY_PRECONDITION_UNSUPPORTED로 거부한다(커밋 2263787, 집중 시험 7 passed).
- 같은 문서(아바타 임포트됨)에서 Alembic .abc 모션 job을 다시 시도했으나 또 import 이전 read의 wake가
  전달되지 않아 job이 REQUEST_UNCERTAIN이 됐다(자동 모달 해제 2회, MD는 Python Editor 패널 표시).
  즉 현재 MD 인스턴스에서 아바타 임포트 이후에는 wake가 자주 실패한다 — 다음 사이클에서는 아바타 여정과
  Alembic 여정을 같은 인스턴스에서 연속 실행하지 말고, 아바타 임포트 성공 후 새 인스턴스(재launch)에서
  Alembic을 시도하거나 아바타+모션을 한 job/한 문서 시퀀스로 묶는 편이 낫다(측정 근거: r23·r24 모두 같은 지점 정지).
- 정리: 미정산 요청 ISSUED_REVOKED 정산, MD 종료·브로커 정지·r24 등록 퇴역(설정 f9e59d61…).

### r25: 아바타 여정 완전 실증, Alembic은 MD의 USER_INPUT_REQUIRED로 차단(2026-09-29 05:xx)

- r25에서 아바타 job이 **완전히** 통과했다: avatar_count_before 0 → ImportAvatar settled(plugin 자체 readback
  avatar_import_observed: 1, patterns 0→0) → 별도 GetAvatarCount 1 → GetAvatarNameList 성공,
  report status="imported", imported_verified=true, avatar_names_after=["Mara_09_eye_Joint"], reason_code null.
  (이름 읽기 사전조건 수정 2263787이 실제 실행에서 확인됨.)
- 같은 문서에서 Alembic .abc 모션 job을 다시 시도했으나 첫 read(scene_info)에서 job이 uncertain이 됐고,
  그 원인 코드는 **USER_INPUT_REQUIRED**였다(ui_worker가 MD의 다이얼로그를 사용자 입력 필요로 분류 → 호스트가
  wake를 거부). 모달을 닫은 뒤의 read job도 같은 코드로 실패해, 그 시점 MD 인스턴스는 자동 wake가 불가한
  상태였다. 즉 r23·r24·r25 모두 "아바타 임포트 후 MD가 사용자 입력이 필요한 다이얼로그를 띄운다"는 같은 원인이다.
- 다음 동작(구체적): 아바타 임포트가 끝난 뒤 (a) MD를 정상 종료하고 같은 문서를 다시 열어(소유 문서 재개방)
  깨끗한 인스턴스에서 Alembic을 시도하거나, (b) 아바타 임포트 직후 남는 다이얼로그를 리뷰된 UI 경로로 처리하는
  기능을 추가한다(현재는 USER_INPUT_REQUIRED로 거부 — 제품 설계상 자동 수락 안 함).
- 정리: 미정산 요청 ISSUED_REVOKED, MD 종료·브로커 정지·r25 퇴역(설정 f9e59d61…).

### r27/r28: 아바타 옵션 스키마 수정 + Alembic은 A/T 포즈 아바타를 요구(2026-09-29 06:xx)

- r27에서 아바타 job이 AVATAR_IMPORT_RUNTIME_OR_OPTIONS_CHANGED로 거부됐다. 원인은 모션에서 이미 고친 것과 같은
  결함(옵션 *값* 비교; 같은 런타임이 실행마다 ImportExportOption 기본값 하나를 다르게 보고). 수정: 아바타 경로도
  _same_option_schema로 스키마만 비교하고 봉인된 값을 전송(커밋 304da61, 집중 시험 8 passed).
- r28에서 수정 확인 + 아바타 여정 3번째 성공: domain.avatar job report status="imported",
  imported_verified=true, count 0→1, names ["Mara_09_eye_Joint"] (effect applied).
- 같은 문서에서 **베이크된 메시 캐시(.abc, 리그 없음)** 로 ImportAlembic을 시도했으나 또 entering → unknown
  (약 120초). MD 창 캡처로 확인한 모달은 동일: "배치포인트를 아바타에 맞출 수 없습니다. A 또는 T 포즈에서만
  정상 작동됩니다." 즉 MD의 Alembic import는 **문서 아바타가 A/T 포즈**여야 진행되고, 우리가 소유 자산(.avt)으로
  임포트한 아바타 상태에서는 arrangement fitting이 거부된다(리그 포함/메시 전용 아카이브 모두 동일).
- 분류/정산: 명령은 ENTERED_UNRESOLVED(진입 후 미응답)로 기록됐고(사후 영수증 없음), MD 종료·브로커 정지·r28
  퇴역까지 마쳤다(설정 f9e59d61…). 제품 상태는 **NOT_READY**.
- 다음 관측 경로 재정렬: 외부 fixture/포즈 요구가 없는 **MD 자체 녹화·캐시** 경로(P04 범위)가 더 유망하다 —
  소유 의복 문서에서 시뮬레이션/녹화 후 ExportAlembicW 캐시의 프레임 샘플과 GetClothPositions로 모션 영향을
  관측한다. Alembic import 경로는 A/T 포즈 상태를 만들 수단(포즈 파일 또는 적절한 아바타)이 확보될 때 재개한다.

### r29: fixture(의복)+아바타 문서에서도 Alembic import는 같은 모달(2026-09-29 07:xx)

- r29에서 P02 fixture 여정을 다시 완주했다(qualification.fixture completed, cdwo-owned.zprj sha f4a08c6d… 등록)
  위에 아바타를 임포트했고(domain.avatar imported, count 0→1, names ["Mara_09_eye_Joint"]) — 즉 **의복+아바타**
  문서 상태에서도 mesh-only .abc 캐시 임포트가 또 entering→unknown(모달: "배치포인트를 아바타에 맞출 수
  없습니다. A 또는 T 포즈에서만 정상 작동됩니다.").
- 결론(측정 누적): MD의 ImportAlembic은 (i) 빈 문서, (ii) 아바타만 있는 문서, (iii) 의복+아바타 문서 모두에서 같은
  fitting 모달로 막혔고, (iv) 리그 포함 archive와 (v) 리그 없는 베이크 메시 캐시 모두 동일했다. 즉 이 런타임에서
  Alembic 캐시를 *짝이 되는 대상*(같은 이름/구조의 의복 또는 A/T 포즈 아바타) 없이 넣는 경로는 자동화할 수 없다.
- 다음 경로(구체적): **MD 자신이 만든 캐시의 왕복** — fixture 문서에서 ExportAlembicW로 의복 캐시를 내보내고,
  그 파일을 같은 문서에서 ImportAlembic으로 다시 들여보낸다(이름/구조가 같으므로 fitting이 성립할 가능성이 높다).
  이 경로는 P04의 cache 관측(시뮬레이션/녹화 → 캐시 export → 프레임 샘플 판독)과 자연스럽게 이어진다. 필요 작업:
  export 도메인에 alembic 프로파일 등록(profiles["export"]["alembic_export"])과 ExportAlembicW 호출 경로.
- 정리: ImportAlembic은 ENTERED_UNRESOLVED(진입 후 미응답)로 기록, MD 종료·브로커 정지·r29 퇴역(설정 f9e59d61…).

### r30: P02 재실증, 아바타 4번째 성공, 알렘빅 export 검사기 공백 수정, FBX 모션 관측 2회(2026-09-28 17:xx)

- r30(`D:\mdfc-r30-0ee9c65`, 소스 0ee9c65)에서 P02 fixture 여정을 다시 완주했다(qualification.fixture completed).
  같은 인스턴스에서 아바타 임포트가 4번째로 성공했다(status="imported", imported_verified=true,
  count 0→1, names ["Mara_09_eye_Joint"], document_transition generation 3).
- **export 도메인 알렘빅 공백**: 소유 문서에서 `domain.export`/`alembic_export` 잡을 제출하면 ExportRunner가
  `FORMAT_INSPECTOR_UNAVAILABLE: alembic`으로 거부했다(네이티브 호출 전, 문서 불변). 원인은
  `format_inspectors`가 비어 structure 검사기가 없다는 것. 수정: `artifacts/alembic_format.py`의
  `AlembicContainerInspector`(측정된 컨테이너 매직: Ogawa `4f 67 61 77 61 ff 00 01`, HDF5 시그니처)를
  `native_runtime.format_inspectors`에 `alembic`·`abc` 두 키로 등록했다(커밋 85853c4, 집중 시험 4 passed).
  같은 파일을 판독해 실측한 매직이 근거이며, 장면 내용·프레임은 이 검사기가 해석하지 않는다.
- **FBX 모션 관측 2회**: `domain.animation`/`motion_load`로 keyed FBX fixture(24fps, root/mid/tip, frames 1..25)를
  임포트했다. 두 번 모두 같은 결과였다.
  - `ImportFBXW` 어셉트(responded/success/native_started/returned true), 문서 전이 기록(generation 3→4,
    topology_epoch 2), 아바타 수 1→1.
  - `RunAnimationRecording(1.0, 25.0)`이 settled: 동일 호출 readback `adapter=animation_layer_recorded`,
    `layer_ranges_before` 16개 전부 -FLT_MAX → `layer_ranges_after` layer 0 = **[1.0, 25.0]**.
    즉 이 런타임에서 녹화는 실제로 레이어를 만들고 그 범위를 스스로 보고한다.
  - 그런데도 관측기는 `MOTION_OBSERVE_HOST_POSE_FRAME_INDEPENDENT`로 거부했다: `MoveAnimationFrame`으로
    프레임(1/13/25)을 옮기고 `ExportFBXW`(아바타 스코프)로 받은 자세 3개가 동일 서명이었다.
  - `GetTotalEndAnimationFrame`은 `{"state": "non_finite", "raw": "-inf"}`, 문서 범위는 0..100이다.
- **호스트 자체 알렘빅 판독**(Blender 4.5.8 `_alembic_probe.py`, 프레임 0/1/13/25/50): 두 런의
  `ExportAlembicW` 산출물(7016/7017 bytes)에 애니메이션 데이터가 없다 — 모든 객체 `animation_data: false`,
  `modifiers: []`, 메시(MotionSheet, 81정점) digest가 모든 프레임에서 `6147cd9f…`로 동일하다.
  두 번째 export는 문서에 이미 녹화 레이어 [1,25]가 있는 상태에서 수행했는데도 같았다.
  즉 MD 2026.1 Personal의 `ExportFBXW`·`ExportAlembicW`는 이 런타임에서 프레임 표본을 담지 않는다.
- 결론(측정 누적): 로드된 클립의 프레임 내용은 호스트 표면으로 관측할 수 없다. 녹화 자체(레이어 범위 생성)는
  영수증 readback으로 관측 가능하지만 클립 신원/모션 비교는 불가능하므로 `loaded_verified=true` 경로가 없고
  관측기는 설계대로 거부한다. 성공 판정을 약화하지 않는다. 다음 후보는 이 사실을 근거로 P04 캐시 경로
  (시뮬레이션 → 녹화 → 내보낸 캐시의 시간 표본 판독)에 집중한다.
- 새 코드: `settling_observation.py`(커밋 c8e4253) — 같은 크기 청크 사이에 호스트 cloth XYZ를 읽어 이동과
  정지점을 측정한다(무단계 대조 2회 읽기 + 청크별 변위, 임의 임계값 없음). `final.simulation`/`bounded_native`에
  연결했고 집중 시험 21 passed. 아직 실제 문서에서 실행하지 않았다(다음 사이클의 첫 측정).
- 정리: r30 MD 종료·브로커 정지·등록 퇴역 완료(`f9e59d6165e04265a7839019975126ae25857d18134a9b58037ca45faf69d71d`,
  native 호출 0). 미정산 요청 없음(모든 잡이 completed/unknown으로 정산됐고 자동 재생은 만들지 않았다).

### r31: 시뮬레이션 입력 판독 성공, 정착 잡은 기하 되읽기에서 거부(2026-09-28 18:5x)

- r31(`D:\mdfc-r31-2a02b60`, 소스 2a02b60)에서 fixture 여정은 completed였다
  (`cdwo-owned.zprj` sha `05ab99ed99dc930a27c3929869318c4026ce9b83d5714ee9e3a62c83d9911620`).
  다만 이번에는 드라이버 read/bindings 단계가 `UI_FOCUS_MISMATCH`(BootstrapMismatch)로 멈췄다 —
  증거 단계만 실패했고 mutation(fixture)은 정상 진행했다. prepare-candidate 출력에는 attempt 분류
  한 줄(`CODE_DEFECT`/`RuntimeError`)이 함께 찍혔지만 빌드·설치·launch는 모두 성공했다(빌드 산출물 확인).
- `domain.read`/`{"inspection": "simulation"}`이 실제 관측을 돌려줬다: avatar_count 0,
  **배치 포인트 라이브러리 목록(`arrangement_points`)이 비어 있음**, 그러나 각 패턴의
  `GetArrangementOfPattern` 값은 `{"ArrangementName": "Arrangement Point", Offset 50/50/50, Curved}`로
  이미 채워져 있다. 즉 이 런타임의 fixture 패턴은 이름 있는 카탈로그 배치가 아니라 기본 Arrangement Point를
  갖는다 → `final.simulation`의 `placements`는 이 문서에서 불필요하다(스키마상 선택 항목).
- 정착 잡(`domain.recipe`/`final.simulation`, `bounded_native`, steps=16, `avatar_source`=소유 .avt)은
  `SEAM_JSON_PATTERN_IDENTITY_INVALID`(GeometryError)로 실패했다. 실패 지점은 `observe("before_lifecycle")`의
  봉제 되읽기이며 **Simulate 이전**이다(`settling_observations=[]`, native 호출 3건: checkpoint·
  GetAvatarCount·ImportAvatar). 원인은 결함이 아니라 **문서가 비어 있었기 때문**이다: 그 잡의 체크포인트
  스냅샷은 `patterns_count=0`(fabrics 1)이고 document_id가 재기동 후의 새 문서(b659b8f1…)였다.
  즉 MD를 재기동하면 소유 fixture 문서가 아니라 빈 문서가 열리며, 그 상태의 기하/봉제 되읽기는
  `SEAM_JSON_PATTERN_IDENTITY_INVALID`(패턴 목록이 빈 경우의 문서화된 거부)로 멈춘다.
  교훈: 한 사이클 = 한 MD 세션. 세션이 끊기면 fixture를 다시 만들거나 소유 문서를 다시 연 뒤에 mutation을
  제출한다. (fixture↔파서 신원 결함은 아니다 — 그 가설은 위 스냅샷으로 반증됐다.)
- 재기동 중 확인한 운영 사실: 체인 프로세스 세션에 Ctrl+C를 보내면 같은 콘솔 프로세스 그룹의 MD까지 종료된다.
  드라이버 `launch` 단계로 재기동했고(pid가 달라져 요청 신원도 갱신됨) 정착 잡을 다시 제출했다.
  MD가 죽은 상태에서 제출된 잡 `c37477e1`은 `LookupError: PID 28000 is not running`으로 unknown 정산됐다(자동 재생 없음).
- 정리: r31 MD 종료·브로커 정지·등록 퇴역(설정 f9e59d61…, native 호출 0). 모든 잡 terminal
  (fixture completed / read completed / read unknown / recipe unknown / recipe failed).
- 다음 동작(구체적): (1) 한 세션에서 fixture → 시뮬레이션 판독 → 정착 잡을 연속 실행해
  `settling_observations`의 실제 변위/정지점을 얻는다(재기동 금지; 끊기면 fixture부터 다시).
  (2) P04 캐시 경로는 USD `m_bExportSimulationData`처럼 시뮬레이션 데이터를 담는 표면을 후보 프로파일에
  추가해 측정한다. (3) read/bindings 증거 단계의 `UI_FOCUS_MISMATCH`는 재시도로만 해소된다(제품 결함 아님).

### r32: 같은 세션에서 정착 잡까지 시도, fixture가 포커스로 미정산(2026-09-28 19:5x)

- r32(`D:\mdfc-r32-80b48c7`, 소스 80b48c7)에서 read=completed·bindings=captured·prepare=prepared까지 정상이었다.
- fixture 시도 1: `unknown`/`FABRIC_CHECKPOINT_NATIVE_OUTCOME_UNSETTLED`, host 진단의 wake는
  `UI_FOCUS_MISMATCH`(attempts 1, trigger_attempted true) — 즉 검토 클릭 경로가 MD 창 전면 상태를 잃었다.
  제품 결함이 아니라 이 Windows 세션의 포커스 경합이다(같은 코드가 r29·r30·r31에서 fixture를 완주했다).
- fixture 시도 2(같은 인스턴스, 오염된 문서): `FIXTURE_EMPTY_DOCUMENT_WITH_ZERO_OR_ONE_FABRIC_REQUIRED`.
  실패한 fixture는 문서에 패턴/원단을 남기므로 같은 인스턴스에서 그대로 재시도할 수 없다(설계된 거부).
- fixture 시도 3(MD 종료 후 드라이버 `launch`로 재기동한 새 인스턴스): `RECOVERY_OTHER_INSTANCE`.
  **fixture 잡은 그 run이 기록한 인스턴스에 묶여 있어 재기동한 인스턴스에서는 실행되지 않는다(중요).**
  즉 "한 사이클 = 한 MD 인스턴스"가 규칙이고, 끊기면 새 run을 시작해야 한다.
- 정착 잡 3회는 모두 `phase=policy`/`FIXTURE_NOT_OWNED`로 즉시 거부됐다: `installation_policy.json`의
  `fixtures`에 `cdwo-owned`는 **fixture 잡이 완주할 때만** 등록된다(r32 정책에는 `cdwo-source`만 있다).
  정책 검증은 네이티브 호출 전이라 문서는 변하지 않았다.
- 재확인(측정 2회: r31·r32): 이 런타임의 fixture 패턴은 `GetArrangementOfPattern` = `Arrangement Point`
  (Offset 50/50/50, Curved)이고 `GetArrangementList` 카탈로그는 비어 있다. `final.simulation`은 placements 없이
  성립한다(패널 배치가 이미 채워져 있으므로).
- 정리: r32 MD 종료·브로커 정지·등록 퇴역(설정 f9e59d61…, native 호출 0). 모든 잡 terminal.
- 다음 동작(구체적): 새 run에서 fixture를 **재기동 없이** 완주시킨 뒤(포커스 경합 회피: fixture 동안 다른 명령을
  실행하지 않는다) 같은 세션에서 시뮬레이션 판독 → 정착 잡을 이어서 돌려 `settling_observations`를 얻는다.
  fixture가 완주하면 정책이 `cdwo-owned`를 등록하므로 정착 잡의 `FIXTURE_NOT_OWNED`도 사라진다.

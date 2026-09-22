# R7 지원 환경 인수·단계 승격 기록 (2026-09-22)

> **대체 범위 안내 (CDWO-20260922-r1)**: 'cutover는 사용자 승인 대기' 표현은 후속 패키지에서
> out-of-scope로 확정되었고, host 시험 종결도 `NOT_RUN_PROTECTED_STATE`/`NOT_RUN_AUTH` 같은 종결 코드로
> 처리합니다. 현재 권위는 [AUTONOMOUS_EXECUTION_AUTHORITY.md](AUTONOMOUS_EXECUTION_AUTHORITY.md)입니다.

`05_IMPLEMENTATION_TASKS.json` R7의 진행 상황입니다. cutover/kernel 전환/legacy producer 중단/기본 MCP
cutover는 **out-of-scope (사용자 미요청)** 로 기록하며, 이 항목에 대한 승인 요청은 하지 않습니다.
승격 판단에 필요한 **자격 스크립트와 사다리 상태**를 만들었습니다.

## 완료

1. **자격 스크립트** (`scripts/qualify_release.py`): 지원 환경(현재 Python 3.12.10)에서 오프라인/윈도우
   호스트 테스트 부분집합을 1회 실행하고, 저장된 증거를 현재 작업 트리에 대해 R4 적용성으로 판정한 뒤
   `evidence.PROFILE_CASES`(프로필별 필수 케이스) 기준으로 그룹별 상태를 계산합니다.
   각 케이스는 `evidence_ready` / `required_retest` / `blocked` / `not_recorded` / `host_required`로 나뉘고,
   그룹 `ready`는 **필수 케이스 전부가 적용 가능한 증거를 갖고, 재시험이나 미해결 blocker, host 세션이
   없을 때만** true입니다. `cutover_performed: false`를 항상 기록합니다.
2. **사다리 실측** (`docs/verification/qualify-release-20260922T124325Z.json`, closure 기반 적용성 반영):

   | capability | 필수 | 증거 적용 가능 | host 필요 | 미기록 | 재시험 | ready |
   |---|---|---|---|---|---|---|
   | package | 3 | 3 | 0 | 0 | 0 | **true** |
   | core_readonly | 24 | 23 | 4 | 1 | 0 | false |
   | first_edit | 66 | 58 | 11 | 8 | 0 | false |
   | static_export | 11 | 8 | 3 | 3 | 0 | false |
   | pattern_sewing | 8 | 6 | 2 | 2 | 0 | false |
   | simulation | 8 | 6 | 2 | 2 | 0 | false |
   | animation | 14 | 8 | 6 | 6 | 0 | false |
   | advanced_external | 12 | 8 | 4 | 4 | 0 | false |

   - 테스트: `3 failed, 694 passed` — 실패 3건은 이전 HEAD에서 재현된 기존 실패입니다(스크립트가 종료
     코드 1로 알리며 숨기지 않습니다).
   - `required_retest 0`: 작업 트리가 clean이고, 각 증거의 정적 import closure가 현재 코드와 일치합니다.
     후보 변경이 closure 안에 들어오면 그 케이스만 `required_retest`가 되고(예: coordinator 변경 → 33건),
     wire/kernel 계약 표면(`shared/`, `plugin/`)은 종전대로 그룹 재검증 대상입니다(R4 문서의 2차 실측).
   - 열린 observation 조건 5건(AC-073/081/082/083/086)은 케이스 판정이 아니라 **조건**으로만 남고, 해당
     케이스의 `execution_state`는 `not_run`입니다(`blocked` 아님). AC-079는 설치된 consumer 실측으로 해소되어
     조건 목록에서 빠졌습니다. 각 조건의 owner/resolve_with/block_scope는 `docs/R6_OBSERVATION_PROGRESS.md` 참조.
3. **클라이언트 종료·broker 재시작 관측**(R7 인수 조건 일부): R1 라이브(LR01, 클라이언트 kill 후 같은
   broker가 완료)와 R5의 리더 재시작 정산(`leader_lost` → job `unknown`, 재시도·삭제 없음)으로 확인했습니다.
4. **MD 재시작이 복구의 기본 수단이 아님**: writer quarantine은 R2의 `scripts/recover_instance.py`로
   같은 MD 프로세스에서 복구됩니다(2026-09-22 라이브 적용, resolution `0b7d4cd4-…`).
5. **rollback 규율**: 구 package로 되돌려도 unknown 문서 상태를 성공으로 바꾸지 않는다는 규칙은
   R0 권위 문서와 R2 분류(`effect_unresolved` 유지, 성공 전환 코드 없음)로 고정되어 있습니다.
   `tests/test_broker_recovery.py::test_an_unknown_effect_cannot_be_unlocked_by_release_or_rollback`가
   그 규율을 실행 가능한 형태로 고정합니다: unknown 요청은 owner-token release(승인 id 포함)도,
   토큰 없는 `retire_orphan`도 풀지 못하고, broker 소유권 게이트는 evidence 없는 `trusted` 승격을
   거부하며, evidence를 붙인 뒤에도 요청 행 자체는 `unknown`으로 남습니다.
6. **control plane 라이브 확인(LR10)**: `scripts/verify_control_plane_readonly.py`가 정지 유지 상태의
   라이브 broker root에서 기존 job을 읽기 전용으로 응답(최대 4.76 ms)했고, broker 기동·신규 프로세스·
   store 변경이 모두 0임을 확인했습니다(`docs/verification/lr10-control-plane-live-20260922T124640Z.json`).

## 아직 하지 않은 것(out-of-scope / host 필요)

1. **cutover·kernel 재등록**: `out-of-scope (사용자 미요청)` — **영구 보류**. 현재 MD에는 이전 bundle
   (`cbc02478…`)이 그대로 등록되어 있고, `plan_kernel_switch` dry-run도 수행하지 않았습니다(blocked로 기록).
   이 항목은 승인 대기가 아니라 범위 밖입니다.
2. **고급 capability 승격**: R6의 조건부 blocker가 해소되기 전에는 animation/advanced_external 승격이
   불가합니다(모션 fixture·consumer 세션 필요).
3. **live 편집 단면**: `domain.plan`(rename→fabric→save)은 코드·오프라인 통합까지 검증했지만, 라이브에서는
   MD 쪽 dispatch loop가 요청을 소비하지 않아(요청이 inbox에 남고 `REQUEST_UNCERTAIN`) 아직 실행되지
   않았습니다. 이 해소가 R5/R7의 남은 핵심 전제입니다.

## 관련 테스트만 우선 실행 (R7 step 1, 2차)

`scripts/qualify_release.py --scope-changed`가 작업 트리 변경(또는 `--changed-path`로 지정한 후보)에 대해
**관련 테스트만** 골라 실행합니다.

- 선택 규칙: 각 테스트의 깊이 제한(2) import closure와 변경 경로의 교집합. wire/kernel 계약 표면
  (`src/marvd_mcp/shared/`, `plugin/`, `ipc_v3.py`, `bundle.py`, `results.py`) 변경은 독립을 증명할 수
  없으므로 **전체 테스트**를 선택합니다(적용성 엔진의 보수 규칙과 동일).
- 실측: `--changed-path src/marvd_mcp/broker/store.py` → 17개 테스트 선택, **108 passed in 9.98s**
  (`docs/verification/qualify-release-scoped-20260922.json`). 전체 실행(727 passed, ~20s)보다 좁고,
  어떤 테스트가 선택됐는지 보고서에 그대로 남습니다.
- 기본값은 여전히 전체 실행이며, `--scope-changed`는 명시적으로 요청할 때만 쓰입니다.
- 테스트: `tests/test_qualify_release_selection.py`(4) — 소스 변경 선택, 무관/빈 변경 0건, 계약 표면 전체 선택,
  선택 상한.

## tasks 제안 파일 ↔ 실제 구현 파일 매핑 (R7 산출물)

| `05_IMPLEMENTATION_TASKS.json` 제안 | 실제 |
|---|---|
| `scripts/qualify_release.py` | 동일 |
| `tests/test_broker_recovery.py` | 동일(R2에서 작성) |
| `tests/test_evidence_applicability.py` | `tests/test_qualification_applicability.py` + `tests/test_dependency_closure.py` |

## N01 정정 (CDWO-20260922-r1, 2026-09-22)

R7 단계의 게이트/선택 구현에서 확인된 결함을 아래와 같이 수정했습니다(과거 기록은 위에 보존).

- **F01 게이트**: `host_required`를 계층만 보고 증가시키던 계산을 폐기하고
  `qualification/gates.py:evaluate_gate`로 분리했습니다. layer는 시험 장소, verdict는 충족 여부이며
  유효한 host 증거는 `reusable_verified/current_passed`로 fulfilled 처리됩니다. `host_case_count`와
  `missing_host_evidence_count`를 분리하고, profile aggregate도 각자 계산합니다(D056, CD-005/006/007).
- **F02 선택 절단**: `MAX_SELECTED_TESTS=60` 의미 상한을 제거했습니다. 선택된 모든 테스트를
  `execution_batch_size=20` 물리 batch로 나눠 실행하고 `union(batches) == selected`를 보고서에 남깁니다(D057, CD-008).
- **closure(D058)**: 기본 `depth=8/files=2000`, `truncated/unresolved_dynamic/import_error` flag를
  결과에 보존하며 flag가 있으면 독립을 증명하지 않고 관련 group을 선택합니다. cache key는
  `path + source blob hash + dependency manifest hash + parser version`입니다(CD-009).
- **변경 집합(D059)**: `compute_candidate_changes()`가 `startSHA...HEAD` + staged + unstaged +
  untracked + 명시 경로의 **동일 union**을 만들고, selection과 적용성 판정에 같은 dict를 전달합니다(CD-010/011).
- **legacy provenance(D060)**: 기록된 closure를 현재 소스 hash로 보충하지 않습니다. 현재 closure는
  영향 탐색에만 쓰고, 그것만 걸리면 `PROVENANCE_GAP`으로 재시험합니다(CD-012).
- **영구 ignore 제거(D061)**: `IGNORED=(tests/test_advanced_runtime.py,)`를 삭제하고 collection smoke를
  먼저 수행합니다. collection 오류(`ReviewedMenuExecutor` 이름 불일치)는 import 교정으로 수정했고(CD-013),
  기준 실패 3건도 수정했습니다 — `test_engine_guard` 2건은 제거된 `marvd_mcp.engine.UIAutomation` 대신
  runtime-context `ui_factory`/`dependencies` seam을 patch하도록 고쳤고, `test_pattern_drafts` 1건은
  확인(confirmation) 해석을 preview 재검증보다 먼저 수행하도록 guard 순서를 바로잡았습니다.
- **실측**: `pytest -q` 전체 **762 passed**(기준 실패 3건 포함 전부 green), 신규/수정 테스트
  `test_qualification_gates.py`(8), `test_qualify_release_selection.py`(8), `test_dependency_closure.py`(10).
  scoped 자격 실행은 29개 테스트·2 batch·`union_ok=true`·collection 오류 0으로 기록되었습니다
  (`artifacts/cdwo-20260922-r1/run-20260922T232001Z/qualify-n01-scoped.json`).

## N02 완료 (CDWO-20260922-r1, 2026-09-22)

v4 wire·journal·receipt를 실제 기존 진입 경로에 연결했습니다. 운영 v3 계약과 기존 bundle bytes는 그대로
보존하고, candidate profile에서만 새 경로가 기본입니다.

- **wire 분리(CD-014/015/016)**: `shared/command_v4.py`의 `ParsedCommand`가 raw signed envelope와
  unsigned `request_view`를 분리하고, `command_sha256`은 canonical unsigned outer envelope 해시입니다.
  v4 view를 v3 `validate_request(secret)`에 다시 통과시키지 않으며, candidate `accepted_command_versions=[4]`
  에서 v3 파일은 `LEGACY_COMMAND_VERSION_REJECTED`로 native 이전에 거부·quarantine됩니다.
- **authority·strictness(CD-017/019)**: `broker_root`는 서명돼 있어도 설치 profile record의
  `authority_root`와 일치해야 하고, v4 outer field 집합·fence 필드·duplicate key/NaN/size 초과는
  native 이전에 거부됩니다.
- **물리 guard·execution 표**: `shared/fence.py`에 ctypes 전용 Win32 mutex(`InstanceGuard`)와
  `execution_guard_name`/`guard_state`를 추가했고(`Local\MarvDExecV4.<sid12>.<process32>`),
  `state/migrations.py`가 `PRAGMA user_version` 3→4를 backup과 함께 순차 등록해
  `commands_v4`/`permits_v4`/`execution_events_v4`/`receipts_v4`/`document_sessions_v4`/
  `automatic_decisions_v1`을 만듭니다. 기존 jobs/ownership/state-v3 표와 행은 변환·삭제하지 않습니다.
- **transport(04.C-E)**: `ipc_files.py`로 publish/read/quarantine 공통부만 분리(v3 계약 불변)하고,
  `ipc_v4.py`의 `DispatcherClientV4`/`DispatcherPortV4`가 게시 1회·wakeup 1회·guard 안 issued→entered
  CAS 1회·signed receipt 파일 우선 기록·DB 반영 순서를 담당합니다. 동일 바이트 재게시는 native를 다시
  호출하지 않고 기존 receipt를 반환합니다(CD-020). 다른 request/permit/job의 receipt는 검증 실패로
  원문 격리되고 command는 unknown으로 남습니다(CD-018).
- **client timeout 의미 정정**: permit 만료는 서명된 request deadline으로 고정하고(ack/wakeup 예산과 분리),
  client timeout은 `mark_unknown`으로 이벤트만 남기며 미소비 permit의 진입 권리를 소비하지 않습니다.
  진입 후 receipt가 없을 때만 command가 `unknown`이 됩니다(04.C.6).
- **profile 분기와 bundle 포함(04.F)**: `bundle.py`가 candidate bundle에 `ipc_v4.py`/`ipc_files.py`와
  설치 profile record(`version=4`, `accepted_command_versions=[4]`, `authority_root`, title
  `MarvD MCP Candidate CDWO`)를 함께 서명·manifest에 넣고, `plugin/marvd_mcp_v3.py`의 dispatcher는
  `bundle_profile()`으로 profile version을 명시 분기합니다. candidate entry는 v3 inbox를 스캔하지 않고
  이 instance의 v4 command만 claim하며, legacy bundle은 manifest key 추가 없이 이전과 동일합니다.
- **실측**: 전체 `pytest -q` **781 passed in 73.87s**(통합 1회), 관련 subset
  `test_command_v4.py`(8), `test_state_migration.py`(4), `test_fence.py`(6), `test_ipc_v4.py`(7),
  `test_candidate_profile_v4.py`(6), `test_v3_bundle.py`(26). native 호출 0, 등록/키/MD 접촉 없음.
- **다음(N03)**: `native_runtime.NativeSession.call`의 broker job context → v4 issuer 연결과 guard key의
  physical identity 적용은 N03 수정 목록(`src/marvd_mcp/native_runtime.py`, N03 심볼
  `new:enter_native_v4`/`new:validate_policy_grant`)에서 이어서 수행합니다.

## N03 완료 (CDWO-20260922-r1, 2026-09-23)

물리 실행 guard·단회 permit·권한 proof를 실제 진입 경로에 연결했습니다.

- **물리 guard identity(CD-021)**: `shared/fence.py`에 `physical_instance_key`(SID + Windows session +
  PID + creation + executable digest, nonce 제외)와 `InstanceGuard.for_instance`를 추가했습니다. guard
  이름은 `Local\\MarvDExecV4.<sid_sha256_12>.<process_key_sha256_32>`이고, 같은 MD 프로세스의 다른
  `plugin_session_nonce`는 **같은 mutex**를 씁니다(다른 프로세스 identity는 다른 mutex). kernel(v4 port,
  v3 fence scope)과 broker(recovery guard) 모두 이 이름을 씁니다.
- **ctypes 유지(CD-026)**: 공통 경로는 pywin32 없이 import·mutex 획득이 가능함을 subprocess 시험으로
  확인했습니다(win32/pythoncom import 차단 상태에서 `shared/fence`, `shared/command_v4`, `ipc_v4` import).
- **epoch/authority(CD-022)**: `FenceAuthority.leadership/check_v4`가 broker store(`authority_root/jobs.sqlite3`)
  의 현재 leadership과 fence의 epoch/broker를 대조하고, v4 port는 guard 안에서 **CAS 이전에** 거부합니다
  (`FENCE_EPOCH_STALE`/`FENCE_BROKER_MISMATCH`/`FENCE_OWNERSHIP_UNRECORDED`/`FENCE_AUTHORITY_UNAVAILABLE`).
  `NativeBridge.verify_authority_root`는 설치 profile의 authority root와 실제 broker root가 다르면 v4
  명령을 만들지 않습니다.
- **exact permit(CD-023)**: 다른 request의 permit으로는 `permits_v4`의 exact-binding CAS가
  `PERMIT_NOT_FOUND`/scope mismatch로 거부합니다(native 0회, command는 issued 유지).
- **entry와 return 분리(CD-024/025)**: `OwnershipStore.enter_native_v4`가 커널의 entered CAS를 관측한
  뒤에만 native slot을 executing으로 기록하고, 반환은 `finish_native`가 receipt로만 닫습니다. 제출 시
  consumed/native_started를 미리 설정하지 않으므로 client timeout은 진입 권리를 소비하지 않습니다
  (issued + permit issued + receipt 부재 → uncertain/not_entered; CAS 후 crash → entry_committed/effect
  unknown, 완료 주장 없음).
- **abandoned(CD-027)**: 소유 프로세스가 mutex를 쥔 채 종료하면 `WAIT_ABANDONED`로 관측되며 v4 port는
  `CONSISTENCY_UNPROVEN`으로 일반 mutation을 거부합니다(상속 handle은 증거가 아님).
- **DB tx(CD-028)**: native 호출 동안 열린 SQL transaction이 없음을 확인했습니다(claim 내부에서 별도
  connection으로 command/ownership 조회가 응답).
- **typed proof(CD-029)**: `VerifiedResolutionProof`를 도입하고 `set_document_trust("trusted")`가 기록된
  resolution(동일 kind/detail classification/guard_abandoned, 미결 요청 집합, native event·untrusted
  이후 기록)을 검증하도록 했습니다. nonempty dict, 미지 resolution, abandoned 증거는 거부됩니다.
  `broker/recovery.py`는 이 typed proof를 사용합니다.
- **runtime 연결(04.F)**: `NativeBridge`가 설치 profile을 읽고(`bundled_profile`), `bridge.job(...)`가
  broker job context를 job 단위로 바인딩합니다. `NativeSession.call`은 candidate profile에서 v4 issuer
  (`DispatcherClientV4`)로 명령을 게시하고 entry/return을 분리 기록하며, `broker/worker.py`의
  default/plan runner가 그 context를 바인딩합니다. legacy profile은 기존 v3 경로를 그대로 사용합니다.
- **실측**: 전체 `pytest -q` **797 passed in 86.04s**(통합 1회), `tests/test_native_fence_v4.py`(14),
  `tests/test_command_v4.py`(10, N03 2건 추가), `tests/test_broker_ownership.py`+recovery+fence+plan+worker
  관련 subset 84 passed. native 호출 0, MD·등록·키 접촉 없음.

## N04 완료 (CDWO-20260922-r1, 2026-09-23)

요청별 복구·legacy 봉인·own fixture 복원을 구현했습니다.

- **요청별 근거(CD-030/031)**: `classify_request_evidence`가 요청 하나의 journal 상태·receipt·marker·
  v4 command/permit(정확 `request_id` join)만으로 `settled / reconciled / unknown_effect / no_effect /
  legacy_unknown`을 분류합니다. plan의 `native_started`는 **unsettled와의 교집합**이라 과거 완료 native가
  현재 요청을 unknown으로 만들지 못하고, 다른 요청의 permit은 이 요청의 미실행 근거가 되지 못합니다.
- **guard 안 재분류(CD-032)**: `apply_recovery`는 물리 guard(`InstanceGuard.for_instance`)를 잡고 나서
  원본 version/owner/requests/receipts를 다시 읽어 plan과 다르면 `EVIDENCE_CHANGED_UNDER_GUARD`로
  중단합니다. 반복해 읽는 done 판정을 하지 않습니다.
- **late receipt(CD-033)**: 최종 receipt가 있는 요청만 reconcile하고 native를 다시 호출하지 않습니다.
- **stale executing(CD-034)**: ownership이 executing인데 guard가 free면 그 job의 정확한 receipt 존재 여부를
  확인해 증거가 있을 때만 `finish_native(completed)`로 행을 닫고, 기록된 프로세스가 살아 있거나 receipt가
  없으면 takeover하지 않습니다(`OLD_PROCESS_NOT_PROVEN_ENDED` / `STALE_EXECUTING_WITHOUT_RECEIPT`).
- **legacy 봉인(CD-035)**: unfenced unknown은 cancelled/no-effect로 **승격하지 않고** 보존합니다. operator
  decision은 resolution·`recovery_required`·writer 미해제로 "sealed"만 기록하며 qualification 근거가 되지
  않습니다. 정확 join이 없는 v3 permit도 같은 규칙으로 봉인됩니다.
- **own 복원(CD-037/038)**: `state/recovery.py`의 `RecoveryGrant`/`issue_recovery_grant`/
  `restore_owned_fixture`가 own checkpoint 1건·owned staging root만 허용하고, 단 1회 시도·readback 검증
  이후에만 trust 승격 자격을 줍니다. guard busy/무효 checkpoint는 재시도 없이 원본을 보존한 채 quarantine
  이동하며, `OwnershipStore.validate_resolution_proof`가 승격 전에 기록된 resolution을 검증합니다.
- **실측**: 전체 `pytest -q` **807 passed in 87.35s**(통합 1회), 신규 `tests/test_recovery_proof_v4.py`(10),
  recovery·broker·fence·ipc·candidate subset 94 passed. native 호출 0, 사용자 MD 미접촉.
- **다음(N05)**: broker 업무 수명·상태·입력 policy와 결과 분류표(06 §1-3)를 실제 job 경로에 연결합니다.

## N05 완료 (CDWO-20260922-r1, 2026-09-23)

broker 업무 수명·상태·입력 policy를 일원화했습니다.

- **결과 분류(CD-040/041/042)**: `classify_job_result`가 runner 결과를 job 상태 하나로만 매핑합니다.
  알 수 없는 status·비객체 결과·미충족 postcondition은 completed가 될 수 없고(unknown), runner 예외는
  제출 이후이므로 journal 확인 전까지 unknown입니다. 취소는 `cancelled` + 이전에 land한 step의
  `partial` 효과를 보존하며(plan_runner가 status cancelled/partial/completed_steps를 반환), 부분 관측은
  `ok + partial=false`로 승격되지 않습니다.
- **job context(04.F 연동)**: `JobExecutionContext`(job/step/broker epoch/broker instance/grant)를
  worker가 만들어 runner와 runtime에 전달하고, runner는 `bridge.job(context.as_binding())`으로 v4 issuer에
  넘깁니다.
- **입력 권한(CD-044)**: runner는 request의 `allow_local_edits`/`allow_local_restore`를 더 이상 읽지 않고
  broker-owned grant(`mutation` + `owned_fixture_ref`)만 사용합니다. client가 flag를 주입하면 policy
  단계에서 `DEPRECATED_AUTHORITY_FIELD`로 실패하며 권한이 늘지 않습니다.
- **read batch(CD-043)**: transport uncertain/authority/signature/recovery-required 실패는 batch를 즉시
  끝내고(`READ_STOPPED_AFTER_TRANSPORT_FAILURE`) 남은 read를 `not_attempted_after_transport_failure`로
  보고합니다. 확인된 zero-effect 값 오류만 계속하며, 반환에 requested/completed/failed/not_attempted
  count와 원인 reason code + class를 함께 남깁니다.
- **control/수명(CD-039/045)**: control plane은 계속 store-only이고(`test_broker_control_plane`의
  purity 시험 유지), client 종료·client 소실에도 broker와 job이 지속되는 시험이 그대로 통과합니다.
- **실측**: 전체 `pytest -q` **810 passed in 95.77s**(통합 1회), broker worker/plan/service/control
  subset 46 passed(신규 CD-040/043/044 포함). native 호출 0, 사용자 MD 미접촉.
- **다음(N06)**: bootstrap과 ticket-free dispatch를 실제 broker 경로에 연결합니다.

## N06 완료 (CDWO-20260922-r1, 2026-09-23)

bootstrap 권한·ticket-free dispatch·shadow entry를 연결했습니다.

- **단일 bootstrap gate(CD-046/050/051)**: `ensure_candidate_ready`가 `BootstrapAuthority` 위에서
  `trigger_bootstrap → ready(wakeup_allowed) / wait_user(NOT_RUN_AUTH) / stop(SIGNATURE_INVALID→
  NOT_RUN_PROTECTED_STATE, retry_exhausted→INCONCLUSIVE)`를 명시적으로 돌려줍니다. 동일 fingerprint 2회·
  instance 4회 상한은 그대로이고, 소진 후에는 추가 trigger가 없습니다. bootstrap-only 반환은 ordinary
  command를 소비하지 않으며(`bootstrap_only_consumed_commands`), modal/auth는 자격증명 요구 없이 그 scope만
  종결합니다.
- **ticket-free wakeup(CD-046)**: `wakeup_command_once`가 정확한 registered entry를 1회만 호출하고
  `bootstrap_payload=None`, `repeat_allowed=False`를 반환합니다. timeout은 재전송 사유가 아니라 관측
  대상입니다.
- **registry 정확성(CD-048/049)**: `shadow_entry_identity`가 UTF-8 BOM 허용·128개 상한, m_SourcePath 우선·
  절대 m_PlugInFileName 대체·두 값 불일치 거부, title 일치, source suffix(single `dispatch_v3.py`/
  `dispatch_v4.py`), digest 검증을 수행합니다. 동일 candidate title 2개는 `HOST_REGISTRY_AMBIGUOUS`로
  종결하고 invocation은 0회입니다(질문 없음). `registered_entries`도 m_SourcePath를 우선 사용합니다.
- **watcher drain 폐기(CD-047)**: `--drain-pending`은 deprecated이며 `watcher_drain_allowed`가 항상
  drain 금지를 돌려줍니다(`DRAIN_DEPRECATED_BROKER_OWNS_WAKEUPS`). watcher는 native 큐를 독자적으로
  비우지 않고, legacy 큐 원문은 그대로 둡니다.
- **기준 flake 2건 수정**: `test_v3_state`의 AC-039/040·AC-043/044 시험은 20/50ms 안에 SQLite 등록까지
  끝나야 통과하는 scheduling race였습니다(같은 커밋에서 3회 연속 실패 재현). timeout을 0.5s/1.0s로 올리고
  단조시간 상한을 유지해 "blocked trigger가 budget을 늘리지 않는다"는 원래 성질만 검증하도록 고쳤습니다.
  `test_broker_service`의 submit 직후 상태 단언도 broker가 이미 claim한 경우(running)를 허용하도록
  현실화했습니다.
- **실측**: 전체 `pytest -q` **814 passed in 266.54s**(통합 1회), `tests/test_plugin_entry.py`+`test_watcher_drain.py`
  12 passed, `tests/test_v3_state.py` 25 passed. native 호출 0, 사용자 MD 미접촉.
- **다음(N07)**: artifact root와 live 문서 세션 분리(06 §5)를 실제 경로에 연결합니다.

## N07 완료 (CDWO-20260922-r1, 2026-09-23)

경로 artifact와 live 문서 세션을 분리했습니다.

- **artifact 보존(step 1)**: 기존 path UUID를 `artifact_id`로 명시하고 `document_identity`는 그 alias로
  남겼습니다(hist 호출·기존 ref 그대로). 새 `document_artifacts` 표는 legacy `documents` 행을
  `legacy_document_id`와 함께 backfill하며, `DocumentRegistry`는 계속 같은 값을 돌려줍니다.
- **broker 발급 문서 세션(CD-052/053)**: `DocumentSessionRegistry`가 (nonce 없는 physical instance key,
  artifact)별로 document_id를 발급합니다. 같은 path라도 MD pid가 다르면 다른 document_id이고(artifact는
  동일), 확인된 재시작(same physical/plugin/nonce/generation)은 id를 재사용합니다. 확인되지 않은 세션은
  `renewed`로 새 id를 받습니다.
- **전이 관측(CD-054/055/056)**: `observe_document_transition`이 confirmed import/reopen에 generation+1·
  ref 무효화를, Save-As에 동일 document_id·alias 추가를, manual same-path reopen에 `detected=false`·
  `guard_scope=path_only`·관측 한계 문구를 돌려줍니다. `mark_transition`/`add_alias`/`aliases_for`가
  그 결과를 durable하게 기록합니다.
- **runtime 연결**: `NativeSession.bind_document_path`가 candidate profile에서 registry로 document_id를
  받고(cd052 시험), fresh snapshot 후 `expected_state`(document_id/generation/topology_epoch/
  snapshot_digest)를 갱신하며 `document_observation`에 `manual_reopen_detected=false`와 guard scope를
  명시합니다. `broker/snapshots.py`의 ReadBatch는 `sequence`와 `expected_state`를 함께 반환합니다.
- **경로 정규화(step 6)**: `normalize_path`는 Windows path를 비-Windows host에서 문법만 normalize하고
  파일 존재를 판정하지 않습니다(`windows_syntax_path`). `Path.resolve()`를 foreign path에 적용하지
  않습니다.
- **실측**: 전체 `pytest -q` **821 passed in 246.45s**(통합 1회), 신규 `tests/test_document_session_v4.py`(6)
  + `tests/test_broker_documents.py`(5) 통과. 기준 flake 1건(offline hardening의 0.5s 예산)은 동일 커밋에서
  격리 실행 시 통과·부하 시 5건 실패로 재현되어 예산만 현실화했습니다(판정 성질 유지). native 호출 0, MD 미접촉.
- **다음(N08)**: 기존 제작 workflow 단일 경로(06 §5-6)를 실제 job 경로에 연결합니다.

## N08 완료 (CDWO-20260922-r1, 2026-09-23)

기존 제작 workflow를 단일 broker 경로로 통일했습니다.

- **public tool 단일 경로(CD-057)**: `domain_services.submit_domain_job`가 유일한 제출 경로이고,
  `md_domain_run`의 mutation domain(export/simulation/animation/advanced)과 `as_job` 호출, 그리고
  `md_plan_apply`가 항상 broker job으로 갑니다. in-process thread 실행 우회는 제거했고, 설치된
  deployment anchor가 없으면 직접 실행 대신 `DEPLOYMENT_ANCHOR_REQUIRED`로 거부합니다. grant
  (`execution_policy_id`/`owned_fixture_ref`)는 선택 입력이며 broker-owned policy가 판정합니다.
- **같은 context의 plan 실행(step 2)**: `plan_runner`가 `plan_id`를 받으면 이미 seal된 plan을 같은
  session/context에서 apply하고, 아니면 seal→apply를 수행합니다. 상태 매핑은 `_plan_outcome` 한 곳으로
  모아 cancelled/partial/completed_steps 규칙을 유지합니다.
- **순차 expected state(CD-058)**: rename 뒤 같은 pattern의 fabric 변경 step은 새 이름과 그때의
  fabric_index를 expectation으로 사용합니다(실측: 1단계 expected_before={name:Front}, 2단계
  expected_before={name:Bodice, fabric_index:0}).
- **checkpoint 1회(CD-059)**: 3-step workflow도 workflow당 초기 checkpoint 1개만 남습니다(실측
  checkpoints=1, calls=3). scripted backend가 ref별 pattern을 해석하도록 보강했습니다.
- **원단 보존(CD-060)**: `FabricCatalogCheckpoint.capture`가 사용 여부와 무관하게 catalog 전체(미사용
  원단 포함)를 각각 ZFab asset + GetFabricInfo properties로 보존함을 실측했고, 원본 catalog는 변형되지
  않습니다.
- **이름 독립(CD-061)**: sewing_bindings는 manifest 능력(pattern_sewing)으로만 결정하며 prefix/표시명으로
  기능을 만들지 않습니다. `ProfileManifest`의 selection/policy digest는 display_name 변경에 불변이고,
  installer(register_candidate.py)는 `--capabilities`로 능력을 선언합니다.
- **static 분리(CD-062)**: 고정 자격 그룹에서 static_export의 reuse/retest 결정은 animation의
  not_run/blocked와 무관함을 실측했습니다.
- **실측**: 전체 `pytest -q` **827 passed in 83.50s**(통합 1회), 신규 `tests/test_workflow_v4_e2e.py`(6) +
  `tests/test_broker_plan_job.py`(19) 통과. native 호출 0, MD 미접촉.
- **다음(N09)**: 자체 fixture·모션·geometry 관측 대체 구현.

## N09 완료 (CDWO-20260922-r1, 2026-09-23)

자체 fixture·모션·geometry 관측 대체를 구현했습니다.

- **deterministic 생성(CD-063/064)**: `qualification/fixtures.py`가 work-order seed(20260922)로 두 개의
  100×150mm 패턴(원단 배정·properties 보존 명세 포함), 4 joint·30fps·61 frame(2.0s) BVH, 61 time sample
  synthetic USD ascii cache를 생성합니다. 같은 seed는 바이트 단위로 같은 결과를 냅니다(3개 파일 digest 일치
  확인). `scripts/generate_cdwo_fixtures.py`가 owned root에만 쓰고 manifest를 출력합니다.
- **질문 없는 fixture 해석(step 1)**: `resolve_fixture_automatically`가 manifest를 상한(depth 4/files 200)
  안에서 찾고, 없으면 "generate"로 종결합니다(사용자 질문 없음). 상한 초과는 `FIXTURE_SEARCH_LIMIT_REACHED`/
  `NOT_RUN`으로 남깁니다.
- **native 분리(CD-065)**: manifest의 `native_scope`에 solver_quality=not_claimed,
  avatar_mapping=NOT_RUN_ENVIRONMENT, bvh_mapping=synthetic_only를 기록해 native BVH mapping과 자체 생성을
  분리했습니다. native 호출 0.
- **consumer/proxy(CD-066~068)**: `observe_export_proxy`가 OBJ/USD ascii proxy의 구조 수치(정점/면/시간
  샘플)와 digest만 보고하고 `quality_claim=none`, `native_fit=not_claimed`,
  `collision_accuracy=not_claimed`를 유지합니다. consumer가 없으면 `structure_only=true`이고, 알려진
  proxy 수치로 solver 품질을 주장하지 않습니다.
- **condition scope 종결(step 7)**: `scoped_outcome`/`proof_scope_outcome`이 owner=user·AUTH 경계를
  `NOT_RUN_AUTH`, native host 의존을 `NOT_RUN_ENVIRONMENT`, 증명 미비를 `INCONCLUSIVE`로 종결하며
  "사용자 대기"로 남기지 않습니다. `scripts/seed_conditions.py`는 U07을 결정적 자체 모션 생성으로
  재기술하고(owner는 work-order 값 유지), `scope_outcomes()`가 open condition의 종결 상태를 노출합니다.
- **원본 보존(CD-069)**: 재생성은 기존 파일을 덮어쓰지 않고 `preserved`로 보고하며, overwrite를 켜도
  내용은 바이트 동일합니다. 원본 hash 불변을 실측했습니다.
- **실측**: 전체 `pytest -q` **834 passed in 109.77s**(통합 2회: 리팩터 전/후 각 1회, 후자는 바이트 동일
  확인), 신규 `tests/test_fixture_generation.py`(4)+`tests/test_consumer_observation.py`(6) 통과.
  native 호출 0, MD 미접촉.
- **다음(N10)**: 환경 분기에 따른 host 경계 정확 종결, 그 다음 N11 전달 패키지.

## N10 완료 (CDWO-20260922-r1, 2026-09-23)

지원 환경·격리 native·장애 인수 결과를 정확히 종결했습니다.

- **own host 보호(CD-070)**: `select_owned_host`는 candidate가 소유한 인스턴스만 고릅니다. 이 호스트에서
  관측된 MD는 사용자 인스턴스(pid 16860) 하나뿐이라 `NOT_RUN_PROTECTED_STATE`/`UNOWNED_RUNNING_MD`로
  종결했고, kill/reopen/mutation은 0입니다. `native_calls=0`, `user_instances_touched=0`.
- **add-only shadow(CD-071/072)**: `shadow_install(register=True)`가 기존 pluginSettings 항목을 그대로 둔 채
  새 항목 1개만 추가하고 두 target을 pre_sha256과 함께 backup한 뒤에만 `mcp add`를 호출합니다(remove/replace
  없음). 등록 후 제3자 config 변경이 있으면 `rollback_shadow`가 `CONFIG_CHANGED_SINCE_INSTALL`로
  거부하고 원본 바이트를 덮지 않습니다.
- **환경 부재(CD-073)**: `qualify_cdwo_candidate.py`의 ladder가 code/offline gate를 실제로 수행하고
  host(없음/미소유)·consumer(미설치) gate만 scope outcome으로 기록합니다. 질문 문구·승인 대기 문구가
  산출물에 없음을 시험으로 확인했습니다.
- **failure budget(CD-075)**: 같은 fingerprint 2회 후 3번째 접근은 `retry_exhausted`/`stop`으로 종결되고
  추가 trigger(native)가 0입니다.
- **own-process 장애 인수(step 4)**: `verify_broker_crash_recovery.py`가 own broker를 띄워 client를 죽인 뒤
  새 leader(epoch 2)에서 job이 unknown으로 남고 native가 재실행되지 않음(started 이벤트 1회)을 확인했고,
  `verify_control_plane_readonly.py`가 status/events/cancel을 반복 조회해 새 프로세스 0·store 불변·응답
  지연 4ms대임을 확인했습니다.
- **검증 원장**: `docs/CLOSED_DECISIONS_VERIFICATION.json`에 code/offline/host/consumer gate 상태를
  기록했습니다(offline `841 passed in 91.14s`, host는 NOT_RUN_PROTECTED_STATE).
- **CD-074(native rename/fabric/save/restore)**: own native instance가 없어 수행하지 않았고, 그 사실을
  host gate에 그대로 남겼습니다(통과 주장 없음). CD-076은 기준 실패 3건(N01) 수정 + 이번 세션의 timing
  flake 3건 수정으로 처리했고, 남은 residual은 N11 영수증에 기록합니다.
- **실측**: offline suite **841 passed in 91.14s**(N10 통합 1회), 신규 `tests/test_candidate_install.py`(7),
  control-plane `failures: []`, broker crash `replayed: false`.
- **다음(N11)**: 통합 문서·patch·ZIP·실행 영수증 종결.


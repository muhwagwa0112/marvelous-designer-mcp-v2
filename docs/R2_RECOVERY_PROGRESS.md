# R2 native fence·orphan adoption 진행 기록 (2026-09-22)

`05_IMPLEMENTATION_TASKS.json` R2의 진행 상황입니다. 오프라인 실측은
`docs/verification/recovery-qualification-20260922T120514Z.json`(원본
`artifacts/recovery-qualification/20260922T120514Z/`)에 남겼습니다.

## 완료

1. **OS guard** (`src/marvd_mcp/shared/fence.py`): instance별 named mutex. native 호출 동안만
   kernel이 보유하고, 이전 보유자가 죽으면 `abandoned`로 보고한다(성공으로 해석하지 않음, LR18).
2. **fence 값** (`Fence`): `epoch + broker_instance_id + permit_id(+job/step)`. `validate_fence`가
   `fence_epoch_stale`/`fence_broker_mismatch`/`fence_missing`을 돌려준다.
3. **kernel용 판정** (`FenceAuthority.check`): broker store를 read-only로 읽어 epoch·broker 일치,
   native slot 예약(`executing`), permit 소비 여부를 native 진입 직전에 확인한다(LR03).
4. **소유권 상태 분리** (`src/marvd_mcp/broker/ownership.py`): leadership / native_execution
   (`idle|executing|unknown`) / document_trust(`trusted|recovery_required|unknown`) / workflow 예약을
   각각 저장하고 append-only `ownership_events`·`permits`·`resolutions`를 남긴다.
   - takeover는 `executing` 관측을 지우지 않는다(복구로 분류한 뒤에만 leadership 변경).
   - `document_trust=trusted`는 evidence 없이는 거부되고, permit 발급은 `trusted`에서만 가능하다
     (문서 trust 불명 상태의 일반 mutation 차단).
5. **증거 기반 복구** (`src/marvd_mcp/broker/recovery.py`): 분류 → guard 하 epoch 증가 → Resolution 기록
   → (필요 시) 요청 정산 → identity retirement → trust 설정.
   - `empty_orphan`: 미정산 요청 없음 → 그대로 복구.
   - `no_native_permit`: 소비되지 않은 fenced permit → native 미진입으로 정산(`cancelled`).
   - `late_receipt`: 최종 영수증만 reconcile, native 재호출 0.
   - `effect_unresolved`: native 시작 흔적 + 영수증 없음 → 원본 유지, `recovery_required`, writer 잠금 유지.
   - `legacy_effect_unknown`: unfenced 미정산 → marker 부재만으로 결론내지 않고 operator decision 필요.
   - `native_in_progress`: guard 점유 또는 `executing` → takeover 없음.
6. **관리 복구 primitives** (`state/coordinator.py`): `settle_without_effect`(native_started=1이면 거부,
   journal에 resolution id 기록)와 `retire_orphan`(미정산 존재 시 거부, `retired_instances`에 resolution
   id와 함께 기록 후 writer만 해제). 요청/journal/영수증 행은 삭제하지 않는다.
7. **값 실패 vs 문서 실패 분류** (`classify_outcome`): 검토된 zero-effect getter 디코딩 실패는 값 실패,
   mutation postcondition 실패/effect unknown은 문서 trust 복구 대상(LR07/LR08 규칙).
8. **kernel 진입 훅** (`plugin/marvd_mcp_v3.py`): native 진입 직전 `_command_fence_scope`가 guard를 잡고
   fence를 검증한 뒤, native 호출이 끝날 때까지 guard를 보유한다. fence가 없는 legacy 명령은 거부하지
   않고 guard를 갖지 않는다(전환 창을 명시).

## 오프라인 실측 결과

| 케이스 | 수준 | 결과 |
|---|---|---|
| LR02 (orphan adoption) | offline_integration | 요청/journal 바이트 보존, identity만 retired, epoch 증가, 재개 확인 |
| LR03 (stale epoch/foreign broker) | offline_integration | native 진입 직전 거부, mutation 0 |
| LR05 (late receipt) | offline_integration | trigger가 replay 시 실패하게 둔 상태에서 reconcile 성공 |
| LR06 (marker 경계) | offline_integration | effect_unresolved는 원본 유지·차단, unfenced는 operator decision 필요 |
| LR07 (getter 값 실패) | offline_unit | 문서 trust 승격 없음 |
| LR18 (abandoned mutex) | windows_host_local_scope | 실제 named mutex 인수 후에도 `trusted`로 승격 불가 |

## 남음(host-required)

1. **fenced kernel 설치·실측**: `plugin/marvd_mcp_v3.py` 변경은 코드 경로까지만 확인했다. MD에 새 kernel을
   등록하는 것은 cutover이므로 사용자 승인 단계(R7)에서 수행하고, 그때 LR03/LR04/LR08의 live 판정을 한다.
2. **MD fixture 판정**: LR02/03/04/05/06/08은 실제 fixture 문서에서 재측정해야 한다. 특히 LR04(실행 중 takeover
   거부)는 guard를 실제 native 호출 동안 보유해야 확정된다.
3. **workflow DB 단일 writer 전환**: 현재 broker는 아직 workflow DB의 writer가 아니다. MCP 편집 경로를
   broker job으로 옮기고 kernel을 fence+append-only receipt 계약으로 축소하는 일은 R5와 함께 진행한다.
4. **legacy 동시 실행 차단**: fence 없는 명령은 여전히 허용된다(전환 창). cutover 시점에 거부로 바꾼다.

## 경계(현재 주장하지 않는 것)

- broker가 MD 문서를 실제로 편집하는 경로는 아직 이 계약을 통과하지 않는다. 지금 확정된 것은 “증거 분류와
  관리 복구가 행 삭제 없이 동작한다”까지다.
- `effect_unresolved`는 MD 측 관측 없이는 해소되지 않는다. 이 상태를 성공으로 바꾸는 코드는 없다.

## protocol v4 경계 (2026-09-22 2차)

v3 요청 검증기는 **정확한 필드 집합**만 허용하므로 fence를 v3 봉투에 끼워 넣을 수 없습니다
(`validate_request` → `V4_COMMAND_FIELDS_INVALID`로 거부). 그래서 fence는 별도 프로토콜 버전으로
정의했습니다: `src/marvd_mcp/shared/command_v4.py`.

- `envelope_v4(request, fence=…, broker_root=…, secret=…)`: v3 필드 + `fence` + `broker_root`를 하나의
  서명으로 묶습니다.
- `parse_command(value, secret, instance=…, now=…)`: v3면 `(request, None)`, v4면 `(request, Fence)`를
  돌려주는 **유일한 파싱 지점**입니다. v3-only 커널은 v4를 `UNSUPPORTED_PROTOCOL_VERSION`으로 거부하고
  (fail-closed), v3 봉투에 fence를 끼워 넣으면 필드 검증에서 거부됩니다.
- 테스트: `tests/test_command_v4.py`(6) — 왕복, 위조(서명 재검증), 필드 누락/과잉, 만료, malformed fence.

**남은 blocker(IPC 마이그레이션, out-of-scope kernel 설치에 묶임)**: 큐 파일과 IPC 계층이 아직 v3 봉투를
전제하므로, v4를 실제 흐름에 태우려면 `ipc_v3.py`(claim/result 경로), `plugin/marvd_mcp_v3.py`(dispatch_one
검증 지점), `native_runtime.py`(permit 발급·`begin_native`·fence 부착), bundle 재빌드가 함께 바뀌어야 합니다.
이 전환은 새 kernel 설치(=out-of-scope) 없이는 검증할 수 없어 수행하지 않았습니다. 서버가 fence를 붙이는
경로도 같은 이유로 기본 비활성입니다.

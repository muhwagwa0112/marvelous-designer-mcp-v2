# Current SDK의 sewing 관계 관측 공백: 실제 수집 경로와 구현 경계

상태: **적용 전 코드 제안**. 기준 저장소는 `muhwagwa0112/marvelous-designer-mcp-v2`, 기준 ref는 `026e31f`이다. 현재 MD에서 실행하거나 CPX를 해독했다고 주장하지 않는다. 조사 범위는 공개 API 목록·타입 문서·변경 기록과 아래 sewing 관측 호출부에 한정했다. 확인일은 2026-11-16이다.

## 1. 현재 가능한 일과 아직 불가능한 일

공개 문서의 `ExportPatternJSON`은 2026.1부터 `False`를 반환하고 파일을 쓰지 않는 API이다. **`ImportPatternJSON`도 2026.1에서 항상 `False`를 반환하므로 기존 JSON-only feature import를 실행할 수 없다.** 현재 제공되는 파일 경로는 `ExportPatternCPX(path) -> bool`이다. 다만 조사한 공개 문서에는 CPX의 binary sewing schema, CPX→JSON 역변환, endpoint·interval·direction을 반환하는 sewing getter가 없다. `ConvertPatternJSONToCPX`는 역변환이 아니며 변환 중 현재 장면을 교체한다. 이번 수집기는 이를 호출하지 않는다. [공식 API 목록](https://developer.marvelousdesigner.com/list.html), [공식 변경 기록](https://developer.marvelousdesigner.com/changelog.html)

따라서 이번에 완결할 수 있는 것은 **현재 실행 파일이 실제 반환한 관측 원본을 확보하고 재인증하는 경로**이다. CPX bytes나 mutation 입력을 실제 봉제 관계로 해석하는 기능은 구현 완료로 표시할 수 없다. 이 한계 때문에 임의의 current build에서 봉제가 포함된 완전 자동 납품이 된다고 말할 수 없다.

`GetSeamlinePairGroupCount`, `GetSeamlinePairGroupName[W]`, `GetSeamlinePairGroupListInPattern`으로 얻는 것은 개수·이름·패턴 소속이다. 같은 개수와 소속을 가진 봉제라도 edge와 방향이 다를 수 있으므로 이 값들로 endpoint/direction 검증을 대체하지 않는다. `GetAllStitchProperty() -> str`도 실제 반환 문자열을 수집하되, 공개 명세에 없는 sewing endpoint schema를 부여하지 않는다. [공식 API 목록](https://developer.marvelousdesigner.com/list.html)

## 2. 확인한 현재 코드와 정확한 연결 위치

| 현재 함수 | 확인된 동작 | 이후 실제 decoder가 생겼을 때 변경할 지점 |
|---|---|---|
| [`shared/native_semantic_sewing.inventory_backend`, L36–56](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f/src/marvd_mcp/shared/native_semantic_sewing.py#L36-L56) | 실행 파일/build/ABI와 일치하는 `seam_relation_pattern_json`만 선택한다. 현재 getter가 끝점·구간·방향을 증명하지 못함을 명시한다. | 새 **실측된** source 선택을 추가한다. CPX export 함수가 있다는 사실만으로 이 선택기를 통과시키지 않는다. |
| [`shared/native_semantic_sewing._inventory`, L138–144](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f/src/marvd_mcp/shared/native_semantic_sewing.py#L138-L144) | historical JSON parser로 진입한다. `execute`는 변경 전후 inventory를 사용한다. | 동일 native budget 안에서 실제 CPX export→native artifact 검증→명세가 확인된 decoder→현재 addressing 대조를 호출하도록 backend별로 분기한다. |
| [`geometry/seam_inventory.SeamInventoryObserver._backend`, L119](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f/src/marvd_mcp/geometry/seam_inventory.py#L119), [`observe_seams`, L377–444](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f/src/marvd_mcp/geometry/seam_inventory.py#L377-L444) | 실제 `GetPatternInputInformation` addressing과 JSON shape/line을 대응시킨 뒤 `NativeSeamEnd`/`NativeSeamObservation`을 만든다. | exporter/decoder 선택만 분기하며 실제 instance/document/topology, edge addressing, interval 변환 및 모호성 거절을 유지한다. |
| `generated_observation_provider._read_graph` / `_record_pattern_and_seam_proof` / `_equivalent_semantics` | 이전 적용 전 패키지의 생성 전후·ZPRJ 재개방 비교도 실제 JSON 관측에 의존한다. | 선택한 동일 decoder의 현재 shape/relation을 전달해야 한다. candidate baseline만 CPX로 바꾸고 reopen comparison은 JSON에 남겨 두면 완료 경로가 닫히지 않는다. |

위 마지막 행은 이미 푸시한 적용 전 패키지 `docs` 영역의 proposal을 가리킨다. 이번 파일은 그 패키지나 production source를 수정하지 않는다. 현재 source의 historical JSON parser인 [`geometry/seam_json.py`](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/blob/026e31f/src/marvd_mcp/geometry/seam_json.py)는 CPX decoder가 아니다.

## 3. 새 코드: 현재 SDK 원본 수집

새 파일의 적용 대상은 다음 두 내부 모듈이다. 공개 MCP tool이나 기존 schema를 지금 변경하지 않는다.

| 제안 파일 | 적용 시 대상 | 구체적 역할 |
|---|---|---|
| `proposals/seam_relation_fixtures.py` | `src/marvd_mcp/seam_relation_fixtures.py` | 한정된 fixture 요청 정의, 실제 edge addressing을 입력받는 documented outline sewing 인자 컴파일. SDK 실행·권한 발급은 하지 않는다. |
| `proposals/seam_source_capture.py` | `src/marvd_mcp/seam_source_capture.py` | 준비된 input plan 저장, 기존 ordinary authoring 1회 제출, 원본 request/response·journal 재인증, CPX 파일 보존 및 SDK 없는 재열람. |

### `prepare_capture`

입력: 실제 기존 `Engine`, 허용된 `capture_root`, **호출 전에 정한 UUID `intent_id`**, 대상 `pid`, 고정 `case_id`, `relation_phase` (`after_creation` 또는 `after_reopen`), 선택적인 fixture 생성 request ID들.

`observe_authoring(..., resident_only=True)`로 현재 instance/document/document epoch/runtime key를 읽는다. 실제 관측값 전체를 `prepared.json`에 남기고, 그 scope와 정해진 output path를 포함한 input plan을 기존 runtime secret으로 서명한다. 생성 request ID는 아직 검증하지 않은 참조라는 필드에만 보관한다. 이 값이 있다고 해서 장면이 fixture와 일치하거나 작업자가 소유한 장면이라고 판정하지 않는다.

plan은 다음 순서의 실제 SDK 호출을 고정한다.

1. 패턴 수, seam group 수, 각 패턴의 이름·입력 정보·group membership을 읽는다.
2. 새 `pattern.cpx` 경로로 `ExportPatternCPX`를 호출한다.
3. 같은 catalog를 다시 읽어 관측 사이의 차이를 남긴다.
4. 마지막으로 `GetAllStitchProperty`의 원문을 수집한다. 이 getter가 없는 실제 build이거나 마지막 호출이 실패해도 앞서 반환한 CPX 사건을 없애지 않는다.

fixture의 예상 패턴 수는 2이다. 수집 후 실제 패턴 수와 일치하는지 별도 결과로 남긴다. 이름·geometry·relation이 fixture 요청과 같다고 판정하는 것은 아니다. 모든 호출은 기존 `actual_native_calls_v1` budget(전체 256회)과 stage 간 잔여량 연결을 사용한다. `Engine.authoring_submission`이 각 실제 호출 앞에 기존 admission stage를 넣는다. 준비 단계 discovery는 이 예산에 포함되지 않는다는 기존 계약을 유지한다.

### `submit_capture`

입력: 같은 `prepared_path`, 필요하면 기존 승인 체계가 발급한 exact confirmation 값. 신규 capability descriptor는 `api.pattern_api.ExportPatternCPX`, `Risk.EXTERNAL`이며 **기존 승인 판단을 그대로 거친다**. production garment/full restore 관측을 요구하는 경로를 호출하지 않으므로, 아직 seam decoder가 없다는 사실이 이 진단용 파일 수집 자체의 순환 선행조건이 되지 않는다.

실행 직전 submission marker를 먼저 쓰고 `Engine.authoring_submission(..., kind='authoring.operation', checkpoint=None, as_job=True)`를 한 번 호출한다. 같은 intent가 durable store에 있으면 조회만 한다. marker는 있지만 durable job도 반환 결과도 없으면 `unknown_outcome`으로 남기며 재발행하지 않는다. 원본 결과가 `input_required`이고 `native_started=False`인 경우에만 exact confirmation으로 한 번 이어갈 수 있다. 이 승인 후 호출에도 별도 사전 marker가 있다.

이 함수는 seam을 생성하거나 프로젝트를 열지 않는다. fixture 생성·저장·재개방은 사용자가 승인한 disposable 작업에서 먼저 수행해야 한다. 이미 열린 사용자 문서를 disposable로 선언하거나 기존 checkpoint/restore 조건을 약화하지 않는다.

### `archive_capture`와 `_OriginalReader.authenticate`

입력: 실제 등록 broker의 `JobStore`, 실제 `runtime_root`, 같은 `prepared_path`. queued/running은 `pending`으로 반환한다. terminal 상태에 도달하면 원래 상태를 그대로 보존하면서 settled native 사건만 수집한다. unknown dispatch는 unresolved 목록으로 남긴다.

새 reader는 다음 기존 자료를 직접 연결한다.

- `authoring_dispatches`의 envelope/receipt/settlement와 원래 attempt/parent job.
- `authoring_sessions`의 grant 및 signed approval, exact intent/plan digest, 실제 입장 당시 expiry.
- signed envelope의 current document/owner generation/instance와 승인 scope.
- `resolve_operation`으로 계산한 실제 stage operation 및 기존 `authenticated_settlement`로 다시 계산한 native call budget/확정 prefix.
- runtime의 원본 `transport_requests/<request_id>.json` 및 `responses/<request_id>.json`과 DB 값의 일치.

원본 request/response bytes는 `originals/`에 복사한다. CPX는 actual native return이 정확한 `True`일 때 존재하는 파일만 bounded stable read하여 SHA-256·bytes·device/inode·mtime를 기록한다. 파일은 binary 그대로 남기고 header나 layout을 추측하지 않는다. CPX 한도는 이 소형 fixture에 대해 64 MiB이며 JSON 원본은 기존 wire 한도인 4 MiB를 따른다. 빈 파일·바뀐 파일·symlink/reparse file·hardlink는 해당 archive 단계에서 거절한다.

**이 CPX 파일 기록은 host가 관측한 bytes와 signed native bool-return의 연결이다. native가 반환 시점에 서명한 file hash가 아니다.** 따라서 `native_signed_file_hash=False`, `production_qualified=False`, `decoded_relations=None`을 남긴다. 기존 `OrdinaryArtifactAuthority`는 지정된 `export_api`의 path-return exporter만 인증하므로 CPX bool-return에 재사용하지 않는다. 파일이 진짜로 존재하고 서명된 export 요청이 있어도 이 차이를 없애지 않는다.

### `read_capture_archive`

실제 broker/runtime 원본을 다시 읽고, 저장된 archive signature·request/response copies·현재 CPX bytes를 비교한다. SDK를 호출하거나 writer를 획득하지 않는다. 기존 grant가 나중에 철회된 사실은 과거의 signed event를 새 권한으로 만들지 않으며, reader는 grant를 갱신하거나 실행에 사용하지 않는다. DB 또는 원본 receipt가 없어지면 재인증이 실패한다. 복사된 JSON만 받아 생산 source authority로 채택하는 경로는 제공하지 않는다.

호스트에서 적용 후 호출할 예시는 다음과 같다. 이번 환경에서 실행한 명령은 아니다.

```python
from marvd_mcp.broker.client import BrokerClient
from marvd_mcp.broker.store import JobStore
from marvd_mcp.seam_source_capture import (
    prepare_capture, submit_capture, archive_capture, read_capture_archive,
)

# engine은 기존 설치·인증된 ordinary Engine, pid는 실제 대상 PID이다.
# capture_intent_id는 호출 전에 한 번 정하여 영구 기록한 UUID이다.
prepared = prepare_capture(
    engine, capture_root=approved_output_root, intent_id=capture_intent_id,
    pid=pid, case_id="whole_tf", relation_phase="after_creation",
    fixture_request_ids=actual_fixture_request_ids,
)
answer = submit_capture(engine, prepared_path=prepared["prepared_path"])
# input_required이면 기존 exact approval 흐름의 token/arguments를 같은
# prepared_path에 전달한다. pending/unknown을 새 intent로 재전송하지 않는다.
store = JobStore(BrokerClient().root)
capture = archive_capture(store=store, runtime_root=engine.context.state_root,
                          prepared_path=prepared["prepared_path"])
# completed/failed/unknown 사건 archive가 만들어진 뒤 SDK 없는 재열람:
capture = read_capture_archive(store=store, runtime_root=engine.context.state_root,
                               prepared_path=prepared["prepared_path"])
```

## 4. 관계 fixture의 의미와 최소 수집 순서

`seam_relation_fixtures.CASES`에는 다음의 요청이 있다. 한 프로그램이 사용자 문서를 순서대로 지우며 돌리는 테스트 suite가 아니다. 실제 decoder가 어느 속성을 지원한다고 주장할지 구분하기 위한 작은 자료 정의이다.

| case | 바꾸는 값 | 소속/개수만으로 식별할 수 없는 점 |
|---|---|---|
| `none` | 봉제 요청 없음 | 빈 관계 원본의 기준 |
| `whole_tt`, `whole_tf`, `whole_ft`, `whole_ff` | 양쪽 direction 조합 | 방향 또는 native canonical equivalence |
| `other_edge` | 같은 두 패턴의 다른 edge | 실제 endpoint 주소 |
| `partial_mid` | 정규화 구간 0.2–0.8 | whole edge와 partial의 차이 |
| `partial_shift` | 같은 길이의 구간 0.1–0.7 | 부분 구간의 위치 |

`mutation_arguments`는 실제 생성 observer가 확정한 semantic edge→native pattern/segment mapping을 받아 공식 outline overload의 인자만 만든다. 입력 mapping 자체가 인증이라는 의미는 없다. 부분 봉제의 공식 성공 return은 **0**이며 group ID가 아니다. mutation 성공 return이나 입력 인자는 결과의 지속된 관계를 증명하지 않는다. [공식 API 목록](https://developer.marvelousdesigner.com/list.html), [공식 반환 타입 목록](https://developer.marvelousdesigner.com/optiontype.html)

가장 먼저 `none`과 `whole_tf`의 raw packet을 얻어 실제 CPX와 stitch string이 관계를 담는지 확인한다. 방향/endpoint/partial을 지원하는 decoder를 만들 자료가 있을 때 그 구별에 필요한 나머지 case를 수집한다. 단순 binary diff의 바이트 위치를 schema라고 채택하지 않는다. 방향을 모두 뒤집는 경우가 native에서 동등하게 canonicalize된다면 이를 오차나 임의 실패로 만들지 말고, 공급자의 명세와 실제 관측으로 동등성을 정의해야 한다.

각 필요한 case의 재개방 확인은 **실제 저장된 같은 프로젝트**를 기존 승인된 reopen 경로로 연 뒤 별도 관측 intent로 수행한다. `relation_phase='after_reopen'` 문자열만으로 재개방이 증명되지는 않는다. 원본 생성/저장/reopen request ID와 artifact digest를 함께 보관해 이후 decoder qualification 시 실제 원문을 대조한다. 내부선·multi-pair group·중복 relation·곡선은 이번 outline fixture에서 검증한 기능으로 승격하지 않는다.

## 5. 생산 decoder를 닫는 데 필요한 정확한 외부 입력과 적용 작업

현재 공개 자료만으로 비어 있는 것은 **CPX 관계를 해석할 실제 명세 또는 current build의 실제 getter schema**다. 다음 둘 중 하나가 확보되어야 한다.

1. `GetAllStitchProperty` 등 실제 current-build 반환값에 필요한 관계가 포함되어 있고, 공급자의 schema 또는 원본 fixture와의 명확한 관계 검증으로 field 의미를 확인할 수 있다. 그때 bounded JSON decoder를 작성한다. 함수 이름만으로 sewing data라고 판단하지 않는다.
2. 공급자가 CPX의 versioned pattern/seam schema나 실제 inverse/read API를 제공한다. 그 명세와 현재 실행 파일 자료에 맞춰 binary decoder 또는 공개된 실제 read API adapter를 구현한다. 존재하지 않는 CPX→JSON 함수를 만들어 호출하지 않는다.

공급자에게 필요한 최소 질문은 pattern identity와 child/edge identity, 각 seam side의 구간 기준(전체 path cumulative인지 local edge인지), direction 기준, multi-pair 및 duplicate의 표현, serialize/reopen 시 identity 보존 규칙이다. 전달할 자료는 해당 case의 `prepared.json`, `capture.json`, `pattern.cpx`, `originals/`이며 runtime secret은 포함하지 않는다. `preparation_observation`과 signed target instance는 그대로 보존한다. runtime에 Python ABI 또는 실제 함수 서명이 없다면 그것은 미수집 값이며 다른 build의 값을 채우지 않는다. 실제 설치가 제공하는 authenticated runtime manifest와 연결해 추가해야 한다.

자료가 생겼을 때의 코드 변경 순서는 고정한다.

1. **원본 파일 authority 연결:** 현재 dispatcher의 ordinary export artifact 수집은 `export_api` 중심이다. 기존 `pattern_api.ExportPatternJSON`용 별도 제안과 같은 위치에서 exact `ExportPatternCPX`에 대해 admission의 output root, fresh absolute path, actual bool return, bounded stable bytes/hash를 original signed response에 기록하는 collector를 추가한다. CPX binary를 JSON object로 parse하는 기존 JSON collector를 그대로 재사용하지 않는다. unknown/False를 성공으로 바꾸지 않는다. 이것은 raw capture module이 이미 제공한다고 주장하는 기능이 아니다.
2. **실제 decoder 구현:** 확인된 schema대로 원본 bytes/JSON→pattern/child/edge와 두 seam ends를 해석한다. 기존 `NativeSeamEnd`에 필요한 실제 pattern/child/segment, interval, direction, source identity를 만든다. 요청 spec의 관계를 출력에 복사하지 않는다. 주소가 모호하거나 구간 기준이 미확정이면 `SEAM_RELATION_BACKEND_UNAVAILABLE` 또는 더 구체적인 미지원 결과를 유지한다.
3. **한 source의 세 호출부 연결:** `native_semantic_sewing._inventory`, `SeamInventoryObserver.observe_seams`, generated finalizer의 graph/reopen 비교가 동일한 source 선택과 decoder를 사용하게 한다. 실제 native accounting과 original artifact receipt를 각 호출의 parent에 묶는다. read-only 재인증에서는 보관된 원본만 재해석하며 SDK export를 다시 호출하지 않는다.
4. **정확한 build binding 등록:** 실제 executable/build/ABI와 실제 서명, decoder source digest, 원본 fixture 및 serialize/reopen 자료로 입증한 범위만 설치한다. historical JSON source의 이름을 current CPX로 바꾸거나 빈 장면 자료를 임의 복합 장면의 완전성으로 확대하지 않는다.

이 네 단계 중 첫 번째의 **진단용 전 단계 수집 코드**와 fixture 정의가 이번 납품물이다. binary schema/getter가 없는 상태에서 나머지를 `qualified=True`로 선언하는 대체 구현은 포함하지 않는다. 기존 사용자 문서 보호 및 최종 모델링 품질 요구는 유지된다.

### 5.1. JSON-only notch/fold/material 입력 경로의 별도 이관

**seam decoder를 추가하는 것만으로 전체 feature 경로가 완성되지는 않는다.** 이전 적용 전 패키지의 `qualified_phase_program.execute_program`은 `ImportPatternJSON`을 특수 처리하고, `generated_feature_import.exact_import_scope`도 그 API와 인자 1개만 허용한다. notch/fold/material용 설치 프로그램이 이 경로를 사용한다면 current SDK에서는 import 자체가 실패한다. 여기서는 converter 실행기를 새로 만들지 않고, 아래 수정 위치와 호출 순서를 이관 설계로 고정한다.

문서에 있는 실제 대체 API는 `pattern_api.ConvertPatternJSONToCPX(_jsonPath: str, _cpxPath: str) -> bool`이다. **입력 JSON을 읽어 현재 장면을 교체하면서 CPX를 출력**하므로 단순 파일 변환으로 취급할 수 없다. 일반 사용자 문서나 finalizer에서 실행할 수 있는 read-only adapter가 아니다. 실제 반환과 실제 파일을 확인해야 하며, `False` 또는 예외가 곧 장면 변경 없음이라는 뜻이라고 가정하지 않는다. [공식 API 목록](https://developer.marvelousdesigner.com/list.html)

| 기존 함수 | 적용 시 필요한 정확한 변경 |
|---|---|
| `qualified_phase_program.qualify_program` | current-build 프로그램의 API 목록·실제 binding digest·program digest를 converter 경로로 새로 묶는다. historical `ImportPatternJSON` qualification을 가져오지 않는다. 문서 교체 관측과 post-conversion feature readback source가 없는 프로그램은 설치 source로 선택하지 않는다. |
| `qualified_phase_program.execute_program`의 `api` 분기 | exact `ConvertPatternJSONToCPX` operation을 generated replacement admission에 연결한다. 기존 input JSON provenance와 CPX output path를 동시에 고정하고, 실제 parent stage·writer·native budget으로 한 번 호출한다. 반환 이후에는 실제 document transition과 재바인딩이 끝날 때까지 후속 feature 단계를 실행하지 않는다. |
| `generated_feature_import.exact_import_scope` | 기존 `ImportPatternJSON`/인자 1개 검사에 **별도 exact converter 분기**를 추가한다. generated candidate의 실제 grant/lease/plan/job을 확인하고 입력 JSON의 현재 hash·원본 생성/편집 chain 및 출력 CPX의 새 경로·허용 root를 함께 묶는다. 인자 2개와 순서를 검증한다. JSON의 `formatVersion`만으로 current-build grammar를 인증하지 않는다. |
| `generated_feature_import.admit_generated_feature_import` | exact operation, 같은 session/context/budget/grant, 현재 input hash 및 fresh output 조건을 native 진입 직전에 재검사한다. 현재 `external` effect를 금지하는 JSON-import 조건을 무조건 삭제하지 않는다. 실제 converter binding의 destructive scene replacement와 파일 출력 effects를 함께 허용하는 **그 연산만의 승인 분기**로 이관한다. |
| `generated_feature_import.finish_import` | converter 분기에서는 `True` 반환 외에 원본 request/response와 native-signed CPX artifact를 확인한다. `session.inspect(stages=...)`의 실제 document/path/catalog를 사용한다. 기존의 무조건 same-path·same-document 가정은 converter에서 입증된 transition 규칙으로 대체한다. 관측과 불일치하면 client generation만 증가시켜 통과시키지 않는다. |
| `generated_feature_import.rebind_after_import` | 실제 변환 후 catalog/geometry에서 얻은 panel mapping을 사용하여 기존 `RecipeRunner.bind_patterns`를 호출한다. 이전 native index/ref를 재사용하지 않는다. 후속 seam/material/layer/grain/arrangement·rest/UV/measurement reference도 해당 generation에서 다시 관측·연결한다. contour 재바인딩만으로 이 나머지 상태가 복원됐다고 판정하지 않는다. |
| `generated_feature_import.validate_import_chain` | conversion의 exact operation, 입력 JSON hash와 그 provenance, 원본 결과 digest, 출력 CPX native artifact, 실제 before/after document transition, 재바인딩 receipt를 같은 parent chain에서 재인증한다. 마지막 current document가 session과 일치하는 기존 조건을 유지한다. |

다음은 **위 함수들을 이관한 뒤의 호출 순서 의사코드**이다. 현재 helper로 그대로 실행할 수 있는 코드가 아니며, 새 converter API나 실행기를 구현했다는 의미가 아니다.

```python
# 0. execute_program/qualify_program에서 진입 전 확인:
#    current-build JSON grammar + converter binding + replacement observation
#    + CPX/feature decoder/readback source가 모두 설치되어 있어야 한다.
#    생성 후보의 실제 destructive scope, parent job, writer, budget을 확인한다.

# 1. 기존 write_json 단계가 만든 실제 입력 파일을 고정한다.
#    native source -> edit_json -> write_json의 original receipt/hash chain이 필요하다.
#    per-pattern getter나 요청 spec을 완전한 scene JSON이라고 바꾸어 부르지 않는다.
operation = {
    "kind": "api", "module": "pattern_api",
    "function": "ConvertPatternJSONToCPX",
    "capability_id": "api.pattern_api.ConvertPatternJSONToCPX",
    "args": [exact_input_json_path, fresh_approved_cpx_path],
    "kwargs": {}, "workflow": None,
}

# 2. exact_import_scope/admit_generated_feature_import의 새 converter 분기:
#    input file identity/hash + output root/path + 실제 before document scope를
#    승인된 operation과 묶고, stage intent를 durable journal에 먼저 남긴다.
with exact_import_scope(context, plan, program, installed_record, operation) as active:
    result = context.stages.call(stage_key, operation, **actual_observed_options)
    # 3. 확정되지 않은 결과는 관측/복구만 한다. 같은 converter를 재호출하지 않는다.
    #    확정 성공이라면 native return + 원본 request/response + 실제 CPX artifact,
    #    session.inspect의 실제 document/path/catalog가 모두 필요하다.
    finish_import(context, plan, active, result)  # 이관된 converter 전용 분기

# 4. 위 finish_import 내부에서 입증된 transition만 record_document_transition에
#    기록한다. 기존 generated scope가 허용하지 않는 identity 변화는 승인하지 않는다.
#    그 완료 후 old bindings/ref/selection/measurement를 무효화하고 catalog를 대조한다.
rebind_after_import(parent, plan, context, actual_post_conversion_indices)

# 5. 현재 native getter/실제 CPX decoder로 요청한 feature와 유지해야 할 관계를
#    다시 관측한다. 원본 receipt와 file hash가 없는 projection은 증거가 아니다.
#    이 후에만 feature receipt, candidate seal, 이후 ZPRJ reopen 검증으로 진행한다.
validate_import_chain(context.session, initial_generated_scope, context.record)
```

변환 함수가 이미 현재 장면을 교체하므로, CPX를 출력했다는 이유만으로 `ImportPatternCPX`를 자동으로 추가 호출하지 않는다. 별도 worker/document로 CPX를 옮겨야 하는 설계라면 그 import 역시 별도 exact destructive 승인과 원본 artifact/document transition을 갖는 독립 단계여야 한다. 이번 설계에는 그런 추가 호출을 넣지 않는다.

입력 생성에도 현재 공백이 남아 있다. 기존 `edit_json`은 실제 native JSON을 바탕으로 변경한 뒤 `write_json`을 수행한다. deprecated exporter를 제거해도 그 바탕이 자동으로 생기지 않는다. native/current-build JSON grammar와 전체 생성 장면을 구성하는 검증된 producer, 또는 CPX에서 필요한 상태를 실제로 복원하는 decoder가 필요하다. **seam 관계만 읽는 decoder로 notch/fold/material 및 기존 장면의 나머지 상태까지 읽었다고 간주할 수 없다.**

생산 등록은 입력 grammar/provenance, 실제 conversion·CPX artifact, 입증된 document transition, 새 ref binding, 요구 feature 및 보존 관계의 native readback이 모두 있는 범위에만 허용한다. decoder가 없거나 current-build postcondition을 관측할 수 없으면 해당 feature 프로그램과 이를 요구하는 생성 route는 preflight에서 미지원으로 남겨야 한다. historical source 선택, 성공 bool 또는 CPX 파일 존재만으로 등록하지 않는다. 이 조건은 최종 모델 품질 요구를 삭제하는 대체 경로가 아니다.

## 6. 실행·검증 상태

이번 담당 범위에서는 공식 문서와 지정 source 호출부만 읽고 새 proposal 파일을 작성했다. MD/SDK 실행, fixture 생성, CPX export, decoder qualification, 테스트 또는 production 적용은 하지 않았다. 최종 패키지의 정적 Python 검사는 root가 한 번 수행한다. 현재 build의 실제 bytes와 schema를 아직 확보하지 않았으므로 current-build seam endpoint/direction 관측의 실행 성공은 미검증이며 decoder 구현도 남아 있다.

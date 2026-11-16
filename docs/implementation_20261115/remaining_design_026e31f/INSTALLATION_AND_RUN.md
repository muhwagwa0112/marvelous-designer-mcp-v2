# 소스 통합·실측 입력 설치·실행의 구체 계약

기준은 `026e31f8820a857d6b0e48cdf31cbda2c1ef10bd`다. 이전 [completion journey](../completion_journey_137431e/README.md)의 코드·patch 위에 적용하는 설계다. 아래 명령은 **호스트에서 명시적으로 수행할 명령**이며 이 패키지를 작성하면서 실행하지 않았다.

## 1. 확인한 설치 연결의 누락

이전 package의 `installed_observation_sources()`는 production용 `installed_generated_bundle`을 import한다. `build_installed_finalizer_sources()`가 profile이 없는 discovery/calibration runtime에서도 이를 호출하여, 그 bundle을 만들기 위한 최초 교정 전에 완성된 bundle을 요구할 수 있었다. bootstrap도 installed bundle이 있으면 profile 구성을 보지 않고 production route를 등록했다.

[08 patch](patches/08_generated_installation_and_discovery.patch)는 `generated_finalizer` profile이 없으면 source/route를 등록하지 않도록 수정한다. 실제 production profile이 있으면 installed bundle과 concrete provider를 그대로 요구한다. production source가 없는데 기능을 available로 표시하는 fallback은 없다.

또한 기존 `scripts/install_background_bridge.py`는 actual runtime의 기본 policy를 만들지만 이번 generated finalizer의 상세 profile을 입력받는 인자가 없다. `generated_installation_inputs.py`와 optional `--generated-inputs`를 연결하여 측정한 profile 데이터가 실제 `domain_profiles.json`에 포함되도록 한다. native binding compiler·MD 종료 조건·기존 설치 권한·source pairing 경로는 유지한다.

## 2. 소스 조립

[assemble_completion_source.py](assemble_completion_source.py)는 [integration_manifest.json](integration_manifest.json)의 정확한 파일만 다룬다.

```powershell
python docs/implementation_20261115/remaining_design_026e31f/assemble_completion_source.py --repository C:/work/marvelous-designer-mcp-v2 --destination C:/work/md-completion-candidate
```

동작은 다음과 같다.

1. 선택한 commit에서 patch가 변경할 기존 source의 Git blob SHA와 package 원본의 SHA-256을 확인한다. 실제 source가 바뀌었으면 해당 경로를 제시하고 적용하지 않는다.
2. `git worktree add --detach`로 새 source worktree를 만든다. network fetch·기존 branch 전환·commit·push를 수행하지 않는다.
3. manifest의 명시적 target으로 제안 module을 배치한다. `generated_acquisition_policy.py`는 `workorder/`, 두 실행 wrapper는 `scripts/`, 다른 runtime module은 `src/marvd_mcp/`에 둔다.
4. 이전 package의 번호 patch, UV patch, 이번 patch 순으로 한 번씩 적용한다.
5. `source_assembled`와 실제 commit/worktree/적용 경로를 반환한다. 이것은 설치·교정·모델 품질 판정이 아니다.

기존 target이 이미 있으면 복사로 덮어쓰지 않는다. 실패한 경우 이 새 worktree와 적용된 patch 목록을 보존하며 자동 reset/remove/retry를 하지 않는다. 이 script 자체는 dependency 설치, 전체 build/test 또는 CI 실행을 하지 않는다.

## 3. 최초 교정과 production 설치를 나누는 이유

| 순서 | 입력 | 실제 실행 함수·명령 | 다음에 소비하는 자료 |
|---|---|---|---|
| 1 | 실제 MD executable, 준비용 destination·registration | 기존 installer를 generated inputs 없이 실행 | discovery 배포 receipt와 실제 dispatcher |
| 2 | 실제 runtime 관측, owned disposable 준비 문서, 승인된 기준 asset | 기존 calibration/ref import 및 이전 `calibration_journey` | 원본 native request/receipt와 physical source candidate |
| 3 | 독립 단위·UV·grain·배치 관측 및 host asset 자료 | 이전 `semantic_calibration`, 이번 [host input producer](HOST_INPUTS.md) | 실제 typed field·geometry·rig·pose·operator·coordinate 자료 |
| 4 | 위 원본에 대한 기존 source 설치 승인 | 이전 `stage_generated_bundle()` 및 physical source staging | server/MD shared에 함께 설치할 실제 source bytes |
| 5 | 실제 profile mapping, bundle ID, runtime fingerprint | `build_generated_profile_inputs()` | `generated_installation_inputs_v1` JSON |
| 6 | 새 source worktree와 exact JSON | installer의 `--generated-inputs` | 해당 source/profile의 새 배포 receipt |
| 7 | 새 receipt와 같은 source checkout | `run_completion_server.py` | production route가 등록된 실제 runtime |

준비와 worker 배포의 output roots는 원래 설계대로 분리한다. 기존 승인에 포함된 owned disposable 준비 프로세스의 종료는 `retire_preparation_anchor()`가 담당한다. installer가 요구하는 MD 종료 조건을 우회하기 위해 임의 process를 종료하지 않는다.

`bundle.py`는 `src/marvd_mcp/shared/*.py`를 수집하므로 실제 생성한 `shared/installed_physical_calibration.py`도 같은 source worktree에 있어야 한다. server와 dispatcher가 서로 다른 registry/source를 사용하는 상태를 “설치 완료”로 취급하지 않는다.

구체 staging target은 다음과 같다. `calibration_journey.install_reviewed_calibration_bundle()`의 `server_staging_directory`를 새 worktree의 `src/marvd_mcp/shared`로, `native_staging_directory`를 별도 검토 staging directory로 지정한다. 실제 승인된 physical module bytes를 두 곳에 생성한 뒤 `installed_bundle_builder.stage_generated_bundle(..., server_staging_directory=<새 worktree>/src/marvd_mcp)`로 aggregate module을 만든다. 두 함수가 요구하는 review hash·source evidence·기존 승인은 실제 준비 자료를 전달한다. 앞의 discovery 배포가 현재 실행 중인 코드에 module 객체를 주입하는 것으로 대신하지 않으며, 새 source pair는 다음 설치와 fresh runtime에서 읽는다.

## 4. 설치 입력의 실제 형식과 검증 위치

`build_generated_profile_inputs(runtime, installed_bundle, domain_profiles, replacements=...)`가 생성하는 데이터는 다음 다섯 필드뿐이다.

| 필드 | 값의 출처 |
|---|---|
| `contract` | 코드에 고정된 `generated_installation_inputs_v1` |
| `runtime_fingerprint` | 실제 runtime manifest를 기존 `contracts.runtime_fingerprint()`로 계산 |
| `bundle_id` | 실제 staged/installed `GENERATED_BUNDLE.BUNDLE_ID` |
| `domain_profiles` | 준비한 recipe/export/garment/generated_finalizer profile의 원문 mapping |
| `replacements` | 이미 있는 profile을 바꾸는 경우에만 `domain/profile_id -> 원래 digest` |

profile 데이터에 native binding이나 executable Python callback을 넣을 수 없다. 각 supplied profile의 digest는 bundle의 `PROFILE_DIGESTS[domain][id]`에 이미 포함돼야 한다. source candidate를 최종 설치 자료로 검토하는 기존 과정에서 profile bytes도 함께 확정한다.

`merge_generated_profile_inputs()`는 다음 자료를 실제 비교한다.

- runtime fingerprint, bundle ID와 원래 profile digest;
- route의 recipe profile, 설치된 실제 native capability IDs, 같은 ID의 generated finalizer;
- 원래 output profile의 ID·format·skinning·consumer 요구;
- retopology/skinning/glTF 요청 시 모든 format의 `derived_profiles`;
- required consumer의 모든 format coverage;
- installer의 기존 output roots 안에 있는 실제 output root;
- final format을 읽는 관측 설정과 필수 asset/coordinate field.

로컬 데이터만으로 판정할 수 있는 누락은 한 오류의 `items` 목록에 해당 field path와 함께 모은다. 값의 존재나 hash 일치만으로 물리 의미·SDK source·최종 품질을 인증하지 않는다. 이후 실제 source 검증은 원래 실행 경로가 담당한다.

production 설치 명령은 다음과 같다. 실제 경로와 JSON은 위 생산 단계의 결과다.

```powershell
python scripts/install_background_bridge.py --destination C:/MD/worker --executable "C:/Program Files/Marvelous Designer Personal/MarvelousDesigner_Personal.exe" --registration C:/Users/Public/Documents/MarvelousDesigner/Plugins/pluginSettings.json --runtime C:/MD/inputs/runtime.json --generated-inputs C:/MD/inputs/generated-installation.json --plugin-title MDGeneratedWorker
```

Qt SDK·dependency·consumer 경로는 기존 installer 인자로 전달한다. 이 문서는 새 버전을 설치하거나 라이브러리를 바꾸라는 지시를 추가하지 않는다. `--runtime` 없이 `--generated-inputs`만 주면 실제 source가 없는 설치로 거절한다.

## 5. 같은 소스의 server와 승인된 batch 실행

MCP client가 이전 Python package를 계속 import하면 새 dispatcher만 설치해도 실행 코드가 일치하지 않는다. [run_completion_server.py](proposals/run_completion_server.py)는 조립된 checkout의 `src`를 선택한 뒤 기존 `server.main()`을 그대로 호출한다. 새 환경 설치나 MCP client 설정 파일 변경을 자동 수행하지 않는다.

```powershell
python C:/work/md-completion-candidate/scripts/run_completion_server.py --runtime qualified --deployment C:/MD/worker/deployment.json --tool-mode core
```

batch 준비·승인의 함수 순서는 이전 package와 같다. `prepare_candidate_designs → freeze_preparation_anchor → freeze_generated_batch → approve_generated_batch → retire_preparation_anchor`를 실제 자료와 기존 승인에 연결한다. `approve_generated_batch()`가 `input_required`를 반환한 경우에는 승인된 batch가 아니므로 실행기로 넘어가지 않는다.

그 다음 [run_completion_batch.py](proposals/run_completion_batch.py)가 같은 approved run을 끝까지 진행한다.

```powershell
python C:/work/md-completion-candidate/scripts/run_completion_batch.py --deployment C:/MD/worker/deployment.json --run-id APPROVED_RUN_UUID --profile-id APPROVED_PROFILE_ID --allow-local-edits
```

두 대문자 값은 원래 승인에 있는 실제 ID로 대체한다. 실행기는 새 batch·confirmation·quality profile·deadline·intent를 생성하지 않는다. 기본 대기 상한은 원래 승인 deadline이며, `--max-wait-seconds`로 더 짧게 제한할 수 있다. 제한 시간 후 작업이 아직 running이면 원래 run/action/job을 유지한다.

| 실제 상태 | 실행기의 행동 |
|---|---|
| accepted child가 queued/running | 기존 event/status를 기다리며 원래 run을 진행 |
| completed | 원래 coordinator의 최종 증거 판정을 반환 |
| quality_failed | 원래 모든 요구를 유지한 실패 결과 반환 |
| blocked / source missing | 원래 사유를 반환하며 새 승인·candidate를 만들지 않음 |
| native/consumer unknown, child 부재 | 관측 전용 결과 반환; 같은 effect 재실행 없음 |
| 로컬 대기 또는 승인 deadline 도달 | 현재 durable 결과 반환; 자동 시간 연장 없음 |

준비 프로세스 종료가 아직 완료되지 않았거나 source가 실제 설치되지 않았으면 그 조건을 먼저 해결해야 한다. wrapper가 이 사실을 숨기거나 사용자 문서의 scope를 생성 전용으로 바꾸지 않는다.

## 6. 적용 시 변경되는 인터페이스

이번 patch는 installer 함수의 optional `generated_inputs`와 CLI `--generated-inputs`를 추가한다. 새 internal JSON contract와 두 host script가 추가된다. 이번 설계 commit에서는 production source/config에 적용하지 않았다. 실제 통합 시에는 이 명시된 API/config 변경을 포함해 적용한다.

native binding의 risk/effect·기존 승인·source qualification·output 품질 threshold·required formats/consumer는 낮추지 않는다. 준비 단계의 정상 부팅과 production 기능의 승인/검증은 별도 조건이다.

# 증거·후보 동일성 계약

## Run identity

최종 검증 run에는 `run_id`, `started_at`, `finished_at`, `source_commit`, `source_content_manifest_sha256`, `execution_inputs_sha256`, `wheel_sha256`, `bundle_sha256`, `deployment_manifest_sha256`, `runtime_fingerprint`, `lockfile_sha256`, `host_observation`을 넣는다. 브로커와 plugin이 서로 다른 빌드라면 구성품 hash를 각각 기록하고 조합을 하나의 runtime tuple로 봉인한다.

source content manifest는 src/plugin/scripts/tests뿐 아니라 실행에 읽히는 docs JSON(ACCEPTANCE_CASES, DECISIONS, DEFAULTS, TASKS, profiles, bindings)까지 포함한다. 문서 디렉터리라는 이유로 제외하지 않는다. 테스트 자체의 변화도 기록한다. 자기 자신을 담는 commit hash의 순환을 피하려면 content manifest → 테스트 source commit → 결과/문서 delivery commit을 분리한다. final delivery가 같은 SHA일 필요는 없지만 executable 및 authority 입력 차이가 0임을 정확히 입증해야 한다.

## Immutable stage

`runs/<run_id>/stages/<stage>/<attempt_uuid>/receipt.json`을 exclusive-create한다. 기존 stage bytes를 수정하지 않는다. failed attempt도 manifest에 남긴다. `latest.json`만 원자적 pointer projection으로 갱신할 수 있다. stage dependencies는 경로명뿐 아니라 `sha256`, case/run/candidate identity를 포함한다. 다른 run을 같은 run으로 암묵적으로 섞지 않는다.

## Recorded evidence vs live execution

과거 native 기록 수용은 `execution_origin=recorded_replay`, `observed_run_id`, `replay_run_id`, `native_executed_now=false`로 보고한다. 검증기의 파일 읽기 실행과 MD 실행을 분리한다. 과거 `host.owned=true`를 현재 mutation 가능한 host selection으로 올리지 않는다. 기록의 소유권은 당시 launch receipt/OS observation의 결합에 한정한다.

최종 native gate는 `execution_origin=live`여야 한다. 같은 봉인 후보의 이미 실행한 결과를 재포장하는 경우 재실행으로 주장하지 않고, 검증된 동일성 projection만 허용한다. 한 run에서 일부 broker source 변경 후 과거 native 결과를 그대로 묶는 shortcut은 금지한다.

## Native run 수용

`passed`는 `type(value) is bool`만 허용한다. case ID 중복, JSON duplicate key, 알 수 없는 필수 case ID, required field 누락, NaN/Infinity, expected/actual 검증 실패를 거부한다. 필드가 있는 것과 관측이 맞는 것은 다르다. source SHA 또는 candidate/runtime binding이 없으면 historical/unqualified로 보존할 수는 있으나 최종 gate 통과는 안 된다.

각 evidence는 `{path, sha256, size, role, run_id, case_id, candidate_id}` 형태로 고정한다. path는 export-root 기준 POSIX 상대경로만 허용하며 절대경로, 드라이브, `..`, backslash, symlink/reparse escape, 모호한 basename fallback을 거부한다. JSONL/JSON 기록 원본과 signed native receipts를 보존하며 종속 graph를 순환 없이 전부 따라간다.

기존 원본에 D:/C: 경로가 있으면 자동 수입기가 명시적인 old-root→new-root map을 만든다. 원본 signed bytes는 고치지 않고 별도 index에서 해석한다. 동일 basename만으로 연결하지 않는다. 패키지 이동 뒤 접근 불가한 개인 절대경로를 필수 증거 경로로 남기지 않는다.

## Hash와 서명의 차이

SHA-256은 byte 동일성이지 native 발행자 증명이 아니다. 실제 host에서는 기존 verifier로 서명·request hash·instance·document/generation·broker/epoch·capability·deadline 의미를 검증한다. 만료된 entry ticket과 역사적 receipt authenticity는 기존 설계처럼 구분한다.

외부 ZIP에 비밀키·live token·auth database를 복사하지 않는다. 원본 receipt bytes와 현지 검증 결과를 해시로 연결하고, portable checker는 `integrity_verified`와 `authenticity_reverified_on_original_host`를 구분한다. 원래 비밀키 없는 다른 PC에서 HMAC를 재검증했다고 거짓으로 표시하지 않는다. 새 self-signed 키 생성만으로 기존 receipt 신뢰를 만들지 않는다.

## Case별 판정

일반 expected==actual 문자열 비교 대신 고정 case evaluator를 사용한다. 예: mutation late receipt는 mutating capability, native entry/return, receipt hash, applied effect, 실제 postcondition, projection gap, restart 후 읽기, replay 증가 0을 모두 요구한다. 이름변경·save에 대해 필요한 조건이 다르면 capability 계약을 따른다. native call 반환 자체를 효과로 해석하지 않는다.

포장 전용 변경 판정은 부재 SHA를 거부한다. 실행입력 manifest diff=0 + 허용된 generated report 경로만 변경됨을 동시에 요구한다. `docs/` 전체 허용은 삭제한다.


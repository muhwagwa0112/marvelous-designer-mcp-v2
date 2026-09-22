# R4 증거 provenance·의존성 적용성 진행 기록 (2026-09-22)

`05_IMPLEMENTATION_TASKS.json` R4의 진행 상황입니다. 기존 서명 증거는 이동·수정하지 않고 그대로 두고,
"이 후보 변경에 그 증거를 다시 써도 되는가"를 별도 적용성 판단으로 분리했습니다.

## 완료

1. **의존성 closure** (`src/marvd_mcp/qualification/dependencies.py`): 사례별로 테스트 소스·로그 등
   실제 실행에 관여한 파일과 digest를 closure로 삼습니다. `source_scope` 문장, 배포 디렉터리명,
   프로필 표시명은 `metadata_fields`로 분리되어 기술 키에 들어가지 않습니다.
2. **적용성 엔진** (`qualification/applicability.py`): 판정은 `reuse` / `required_retest` /
   `retest_group` / `blocked` 네 가지뿐입니다.
   - closure에 변경된 경로가 있으면 `required_retest`.
   - closure가 비어 영향이 확정되지 않으면 보수적으로 `retest_group`.
   - 공용 경로(`src/marvd_mcp/shared/`, `broker/`, `state/`, `ipc_v3.py`, `plugin/`) 중 하나라도 바뀌면
     closure가 독립을 증명하지 못하는 사례를 `COMMON_DEPENDENCY_CHANGED`로 보수 재검증.
   - 등록된 blocker가 조건 변경 없이 남아 있으면 재실행 대신 `blocked`(LR15).
   - `new_observations = 0`: 이 경로는 새 실행·새 서명을 만들지 않습니다.
3. **supersession 규칙**: 실패→통과는 같은 assertion + defect id + fix revision + 더 새로운 관측일
   때만 연결되고, 같은 revision에서 코드 변경 근거 없이 통과로 바꾸는 시도는 거부됩니다(`SupersessionError`).
4. **승격 경로 분리** (`promotion_plan`): "검토된 fixture에서 첫 native 증거를 만드는 자격 경로"와
   "운영 사용 승격"을 분리해 circular gate를 만들지 않습니다.
5. **92개 사례 매핑**: `capability_group_for_level` + `capability_groups`가 기존 카탈로그 92건을
   capability group에 전부 매핑하며, 누락·중복은 예외입니다(테스트로 실제 카탈로그 검증).
6. **실데이터 적용성 리포트** (`scripts/report_applicability.py`): 라이브 배포의 서명 증거 73건을
   읽어(수정 없이) 작업 트리 변경에 대한 재사용/재시험을 판정합니다.

## 실측(2026-09-22)

- 현재 작업 트리 기준: `reuse 70`, `retest_group 3`, `required_retest 0`
  (`docs/verification/applicability-now-20260922.json`). `retest_group 3`은 로그/테스트 아티팩트가 없는
  windows_host 기록이라 closure가 비어 있어 보수적으로 미확정 처리한 것입니다.
- 공용 codec 변경 시뮬레이션(`--changed-path src/marvd_mcp/shared/codec.py`): 73건 전부 `retest_group`,
  `required_retest 0` — legacy 증거의 closure에 소스 모듈 digest가 없어서 "영향 없음"을 증명할 수 없다는
  사실이 그대로 드러납니다(원본 리포트 `artifacts/applicability/report-codec-change.json`).
- 단위 테스트: `tests/test_qualification_applicability.py` 9건.

## 남은 한계(정직한 기록)

1. **legacy 증거의 closure 심화(2026-09-22 2차)**: 기존 73건은 테스트 파일·로그만 hash했지만,
   `src/marvd_mcp/qualification/closure.py`가 테스트의 **정적 import closure**(저장소 로컬 모듈 한정,
   depth/file 상한)를 현재 트리에서 계산해 기록된 closure와 병합합니다(기록된 digest가 우선).
   - 일반 서버 모듈(`broker/`, `state/`, `qualification/` 등) 변경은 **각 케이스의 closure가 판정**합니다:
     closure 안에 있으면 `required_retest`, 밖이면 `reuse`.
   - wire/kernel 계약 표면(`src/marvd_mcp/shared/`, `plugin/`, `ipc_v3.py`, `bundle.py`, `results.py`)은
     동적 로딩·양측 공유라서 종전대로 **보수적으로 그룹 재검증**(`retest_group`)합니다.
   - closure가 비었거나 상한에 걸려 `truncated`면 독립을 증명할 수 없으므로 `retest_group`.
   실측(`--assume-changed`, 파일은 수정하지 않는 후보 시뮬레이션):
   - `src/marvd_mcp/state/coordinator.py` → `required_retest 33 / retest_group 3 / reuse 37`
     (`artifacts/applicability/report-assume-coordinator.json`) — closure가 판정한 정밀 결과.
   - `src/marvd_mcp/shared/codec.py` → `required_retest 60 / retest_group 13 / reuse 0`
     (`artifacts/applicability/report-assume-codec.json`) — 계약 표면 변경의 보수 결과.
   테스트: `tests/test_dependency_closure.py`(6).
2. **정적 탐색의 한계**: `importlib.import_module`, monkeypatch, 커널이 로드하는 파일은 import 문으로
   드러나지 않습니다. 그래서 계약 표면은 blanket 규칙으로 남기고, 상한 초과는 `retest_group`으로 처리합니다.
3. **기존 증거는 수정·재서명하지 않습니다**: closure 병합은 *판정 시점* 계산이며 저장된 레코드는 그대로입니다.
4. **조건 처리는 R6 registry 소관**입니다: 적용성 엔진은 `conditions=`로 받은 열린 조건을 `not_run`
   (실행 경로가 불확실하면 `blocked`)으로만 표시하고, 조건 자체의 판단·해소는
   `observation/conditions.py`가 담당합니다.
5. **gate 승격은 여전히 운영 판단**입니다. 이 모듈은 판정 근거를 만들 뿐, 어떤 capability를 승격할지는
   별도 절차입니다(`scripts/qualify_release.py`가 사다리 상태만 보고).

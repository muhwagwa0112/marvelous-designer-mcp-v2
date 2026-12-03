# [SUPERSEDED] 2026-11-15/16 구현 준비 문서 모음

> [!WARNING]
> **이 디렉터리의 모든 계획·제안 문서는 대체되었습니다 (SUPERSEDED as of 2026-12-03).**
>
> 새 단일 공식 코드 수준 구현 계획과 작업 DAG를 사용하십시오:
> - **Master Implementation Plan:** [`docs/MASTER_IMPLEMENTATION_PLAN.md`](../MASTER_IMPLEMENTATION_PLAN.md)
> - **Machine-Readable Task Graph:** [`docs/MASTER_TASKS.json`](../MASTER_TASKS.json)

## 대체 사유

`docs/implementation_20261115/` 하위에 누적된 5개의 "적용 전 설계·제안 패키지"(`IMPLEMENTATION_SPEC.md`, `ADDITIONAL_IMPLEMENTATION_PLAN.md`, `HOST_UNBLOCK_CODE_PLAN.md`, `host_unblock_code/`, `remaining_design_026e31f/`, `completion_journey_137431e/`, `stall_fix_8492311/`, `resume_code_20261116/`)는 다음과 같은 구조적 문제로 인해 실행을 가로막고 있었습니다:

1. 빈 provider registry(`installed_routes() -> {}`, `installed_landmark_frames() -> ()`)와 자기차단 코드(`NATIVE_GARMENT_V4_ORDINARY_GRANT_UNAVAILABLE`, `ADAPTIVE_SOURCE_GAPS`)를 누적.
2. MD `2026.1.263.59265` 전체 SDK **639개 함수 중 75개(11.7%)**만 바인딩된 상태(시각 스냅샷/렌더 **0/51**, 원단/PBR **6/107**, 패턴 편집 **26/167**)를 방치.
3. V4(`--deployment`)에서 `AUTHORING_TOOLS` 11개를 숨기고, V2 ordinary authoring의 필수 workflow 17건을 미검증(`gate_passed: false`) 상태로 방치.

과거 기록 참조용으로만 이 디렉터리의 파일들을 보존합니다. **모든 신규 구현은 [`docs/MASTER_IMPLEMENTATION_PLAN.md`](../MASTER_IMPLEMENTATION_PLAN.md)의 `WP-0` ~ `WP-10` 순서로 진행합니다.**

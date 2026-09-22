# R5–R7 진입 조건과 다음 단일 작업 (2026-09-22)

R0–R4는 구현·기록을 마쳤습니다. R5–R7은 아래 외부 전제가 없으면 진행할 수 없고, 각 항목은
"무엇이 준비되면 무엇을 하는가"까지 확정해 두었습니다.

## R5 — 기존 제작 workflow를 broker에 통합

**전제(외부)**

1. **MD fixture 문서**: 현재 살아있는 MD 세션의 문서는 사용자 원본이므로 mutation 대상이 될 수 없습니다.
   격리 fixture 문서(예: `artifacts/fixture-*/fixture.zprj`)를 MD에서 열어 둔 상태가 필요합니다.
2. **fenced kernel 설치**: `plugin/marvd_mcp_v3.py`의 `_command_fence_scope`가 실제 동작하려면 승인된
   kernel 전환(R7)이 먼저 필요합니다. 그 전까지 fence 없는 legacy 명령만 흐릅니다.
3. **broker의 workflow DB 단일 writer 전환**: `md_domain_run`을 broker job으로 옮기는 변경은
   `broker/worker.py`의 runner와 `domain_services.run_domain` 사이 계약을 고정한 뒤 진행합니다.

**준비되면 하는 단일 작업**: fixture 문서에서 rename→fabric→save→restore를 broker job 1건으로 실행하고,
LR17(원본 hash 보존)·LR20(legacy/신규 혼용 거부)을 기록합니다.

## R6 — 관측 한계·fixture·고급 기능

**전제(외부)**

1. 모션 fixture(U07) — 애니메이션/기록·캐시 케이스(AC-081/082/083)가 여기에 막혀 있습니다.
2. consumer 도구 세션 — AC-079/083은 실제 소비툴(Blender/USD 뷰어) 실행이 필요합니다.
3. `GetClothPositions` 빈 리스트 문제 — 네이티브 캐시 관찰 프리미티브가 없어 mesh snapshot 경로를
   export/consumer 좌표계로만 관찰할 수 있습니다.

**준비되면 하는 단일 작업**: `observation/blocker_registry`에 조건 fingerprint를 등록하고, 조건이 바뀌기
전에는 같은 probe를 다시 실행하지 않는 상태로 AC-081 그룹을 `blocked`로 고정합니다.

## R7 — 지원 환경 인수·승인된 단계 전환

**전제(외부)**

1. **cutover 승인**: 새 kernel을 MD에 등록하고 legacy producer를 멈추는 것은 사용자 승인 단계입니다.
   요청하지 않았으므로 수행하지 않았습니다.
2. **rollback 준비**: 구 package로 되돌려도 불명 문서 상태를 성공으로 바꾸지 않는다는 조건을 확인해야 합니다.
3. **독립 승격 순서**: read_only → first_edit → static_export → pattern_sewing → simulation → animation →
   advanced_external. 현재 `core_readonly`만 이 배포 키에서 24/24 ready이고 나머지는 미승격입니다.

**준비되면 하는 단일 작업**: `scripts/qualify_release.py`(예정)로 offline/windows_host 부분집합을 먼저
실행하고, 그 결과로 `first_edit` 승격 여부만 판단합니다.

## 지금 상태에서 "다음 단일 작업"(승인만 있으면 즉시 가능)

- **R5 선행**: fixture 문서를 MD에서 열고 broker job 1건으로 read-only 왕복을 먼저 확인(R5의 0단계).
- **R7 선행**: kernel 전환 계획(`plan_kernel_switch`)을 실제 배포에 적용하기 전 dry-run 결과만 검토.

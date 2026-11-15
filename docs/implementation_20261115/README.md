# Marvelous Designer MCP 구현 준비 명세

최종 모델링 품질, 완전자동화, 안정성을 위한 코드 수준 수정 계획과 검수 결과입니다.

- 검토 기준: `64bd4ae8d74c914970bea66d4c7e559177f43016`
- 기준일: 2026-11-15
- 최종 명세: v3
- 검수: 모델링 품질·자동화·안정성 모두 `ACCEPT`, 열린 명세 blocker 0개

## 현재 차단 해제용 코드 준비

- [HOST_UNBLOCK_CODE_PLAN.md](HOST_UNBLOCK_CODE_PLAN.md): `37d354e` 기준 최초 교정·실제 측정 source·전체 복원 source의 적용 위치, 선행 관계와 코드 준비 범위.
- [scripts/capture_garment_host.py](../../scripts/capture_garment_host.py): 기존 읽기 전용 MCP 6요청을 한 번씩 수집하는 실행 코드.
- [자동화 코드 초안](host_unblock_code/AUTOMATION_PATCH_DESIGN.md), [품질 코드 초안](host_unblock_code/QUALITY_PATCH_DESIGN.md), [안정성 코드 초안](host_unblock_code/STABILITY_PATCH_DESIGN.md).

수집기는 저장소에 추가했으며, 세 런타임 개선안은 **적용 전 코드 초안**입니다. 실제 MD 교정·소유 process·전체 복원 source를 확보하거나 현재 blocked 상태를 해소한 것으로 표시하지 않습니다.

## 최신 구현과 후속 작업

- [IMPLEMENTATION_PROGRESS_AND_BLOCKERS.md](IMPLEMENTATION_PROGRESS_AND_BLOCKERS.md): `37d354e`까지의 구현 범위와 남은 실제 MD 조건.
- [ADDITIONAL_IMPLEMENTATION_PLAN.md](ADDITIONAL_IMPLEMENTATION_PLAN.md): 해당 구현을 기준으로 정리한 F01–F07 추가 작업, 수정 위치·선행 관계·완료 조건.

추가 계획은 품질·자동화·안정성 검수 모두 `ACCEPT`이며, 실제 MD 실행이나 모델링 결과의 합격을 뜻하지 않습니다. 아래 원본 v3 명세와 검수 JSON의 상태는 작성·검수 당시의 기록입니다.

## 파일

| 파일 | 내용 |
|---|---|
| [IMPLEMENTATION_SPEC.md](IMPLEMENTATION_SPEC.md) | 수정 파일·함수, 공통 계약, 실행 순서, 실패 처리와 직접 확인 사례 |
| [IMPLEMENTATION_TASKS.json](IMPLEMENTATION_TASKS.json) | 12개 구현 작업의 선행 관계, 수정 위치와 검증 범위 |
| [REVIEW_VERDICTS.json](REVIEW_VERDICTS.json) | 독립 검수자의 판정, 해결한 지적과 남은 호스트 조건 |

## 원본 v3 명세의 적용 범위

원본 v3 명세 커밋은 구현 준비 문서를 추가했습니다. 해당 명세 작성 시점에는 애플리케이션 코드 구현과 MD·Blender 실행 검증을 수행하지 않았습니다.
명세와 JSON 안의 실행·Git 변경 상태는 문서 작성 및 검수 시점의 기록입니다.

P01·P02부터 작업별 선행 관계에 따라 구현합니다. P12는 각 변경의 직접 확인 범위이며 전체 테스트·CI 실행을 자동 요구하는 별도 단계가 아닙니다.
공개 API, 저장 schema, wire 계약, 일반 문서 권한 policy 및 패키지 구조 변경은 실제 구현 승인 범위에 포함해야 합니다.

검수한 `IMPLEMENTATION_SPEC.md`의 SHA-256:

```text
70373fe9c307f698ea22a0e7f8d0fd8f90358059ca6f7bcf1280b3e696ee04be
```


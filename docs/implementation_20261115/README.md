# Marvelous Designer MCP 구현 준비 명세

최종 모델링 품질, 완전자동화, 안정성을 위한 코드 수준 수정 계획과 검수 결과입니다.

- 검토 기준: `64bd4ae8d74c914970bea66d4c7e559177f43016`
- 기준일: 2026-11-15
- 최종 명세: v3
- 검수: 모델링 품질·자동화·안정성 모두 `ACCEPT`, 열린 명세 blocker 0개

## 파일

| 파일 | 내용 |
|---|---|
| [IMPLEMENTATION_SPEC.md](IMPLEMENTATION_SPEC.md) | 수정 파일·함수, 공통 계약, 실행 순서, 실패 처리와 직접 확인 사례 |
| [IMPLEMENTATION_TASKS.json](IMPLEMENTATION_TASKS.json) | 12개 구현 작업의 선행 관계, 수정 위치와 검증 범위 |
| [REVIEW_VERDICTS.json](REVIEW_VERDICTS.json) | 독립 검수자의 판정, 해결한 지적과 남은 호스트 조건 |

## 적용 범위

이 커밋은 구현 준비 문서를 추가합니다. 애플리케이션 코드 구현과 MD·Blender 실행 검증은 아직 수행하지 않았습니다.
명세와 JSON 안의 실행·Git 변경 상태는 문서 작성 및 검수 시점의 기록입니다.

P01·P02부터 작업별 선행 관계에 따라 구현합니다. P12는 각 변경의 직접 확인 범위이며 전체 테스트·CI 실행을 자동 요구하는 별도 단계가 아닙니다.
공개 API, 저장 schema, wire 계약, 일반 문서 권한 policy 및 패키지 구조 변경은 실제 구현 승인 범위에 포함해야 합니다.

검수한 `IMPLEMENTATION_SPEC.md`의 SHA-256:

```text
70373fe9c307f698ea22a0e7f8d0fd8f90358059ca6f7bcf1280b3e696ee04be
```

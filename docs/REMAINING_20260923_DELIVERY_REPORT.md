# MD-MCP-REMAINING-20260923-r1 전달 보고

기준: 작업지시 ZIP Marvelous_Designer_MCP_Remaining_Work_Order_20260923.zip
저장소: muhwagwa0112/marvelous-designer-mcp-v2 / 브랜치 codex/md-mcp-closed-decisions-20260922
기준 commit: 14c5c53e6cbe55e3c996a4678812e6d604b505b0

## 결론

M00~M06의 코드·배선 잔여 결함을 수정했고, M08의 전달 산출물은 실제 실행 기록에서 생성했습니다.
자체 host(native) 계층은 이 호스트에 candidate 소유 MD가 없어 **미실행**이며, 그 계층만 정확한
NOT_RUN_PROTECTED_STATE로 남았습니다. qualification_complete=false입니다.

| 계층 | 상태 | 근거 |
|---|---|---|
| code | 실행·passed | run-20260923T130500-all / 코드 gate 1 assertion |
| offline | 실행·passed | 같은 run의 52 assertion, RW-001..RW-048 |
| windows host | 실행·passed(방어 assertion) | 사용자 프로세스 무변경, 영수증 없는 소유 주장 거부, shadow teardown의 제3자 파일 보존 |
| md_fixture(native) | 미실행 NOT_RUN_PROTECTED_STATE | MD_NOT_RUNNING — candidate 소유 MD 없음 |
| consumer | 실행·passed | Blender 4.5.8 + usd-core 25.11로 생성 산출물 재개방 |
| delivery | packaged | ZIP·manifest·patch 재독 검증 |

## 검증 실행

| 항목 | 값 |
|---|---|
| tested_source_tree | eec0d2374d13f7bc9a6ea1e5027b3ce1d8cc9499 (clean) |
| run_id | run-20260923T130500-all |
| case ledger | 60 case 중 passed 55, failed 0, not_run 5 |
| 미실행 case | RW-044, RW-049, RW-050, RW-051, RW-052 (전부 native 계층) |
| full suite | 901 passed / 1 skipped (test_work_order_contract_cases: MD 미실행) / flake 1건 재실행 통과 |
| ruff | 이번 변경 파일 위반 0 (기존 파일의 E501은 baseline에도 동일) |

## 주요 교정

- 검증 사실성: run=False/skip/timeout이 returncode=0을 대신 만들지 않습니다. 게이트 판정은
  executed·실제 returncode·selection_complete·측정된 assertion에서만 파생되고, case verdict는
  그 case를 지목한 assertion에서만 나옵니다. per-run immutable evidence + 원자적 latest projection.
- 장면 의미 해시: allowlist projection 하나로 통일해 observed_at/expected_state/경로가 해시에
  재유입되지 않습니다. 변경 없는 재조회는 seal을 깨지 않고, 이름·원단·좌표·epoch·generation 변경은
  native 이전에 거부됩니다. Save As는 세션 유지, New/Open/Restore는 generation 전진.
- v4 계약: result에는 codec payload, artifacts에는 native 산출물, 서명 receipt는
  receipt_ref/transport_meta로 분리했습니다. observe는 역사적 receipt를 인증하되 entry deadline을
  다시 판정하지 않고, 충돌 receipt의 감사 기록은 예외 이후에도 DB에 남습니다. 큐는 DB의 issued
  순서로 선택해 terminal backlog가 새 요청을 굶기지 못합니다.
- broker/복구: v3 requests ∪ commands_v4 합집합 inventory, 새 store의 leadership 선기록,
  checkpoint hash·document generation·fixture·만료에 묶인 서명된 복원 grant, mutation 완료 증거 계약,
  cancel_requested 비종결 처리.
- 경로·fixture: prefix 비교를 컴포넌트 containment로 교체, fixture ref 단일 컴포넌트 강제,
  manifest hash와 실제 bytes 대조, 명시적 빈 허용 목록은 deny-all.
- fixture·소비툴: hierarchy에서 파생한 BVH layout(15채널×61프레임)과 실제 배열 USDA, 예산 기반
  BFS 소비툴 탐색.
- runner: launch receipt와 OS 관측을 대조하는 own-host 취득, 관측 기반 방어 assertion, 실제 소비툴로
  산출물을 여는 consumer runner. CLI 기본값은 dry-run이며 dry-run은 NOT_RUN입니다.

## 미실행·범위

- native MD 계층: R-NATIVE-HOST-NOT-ACQUIRED (docs/remaining_work_20260923/RESIDUALS.json).
  사용자 라이선스 desktop 앱 실행은 이번 작업에서 수행하지 않았고, 그 결정을 residual로 명시했습니다.
- 운영 cutover·기본 MCP 전환·사용자 문서/설정 변경·원격 push 없음.
- docs/CLOSED_DECISIONS_VERIFICATION.json은 폐기하지 않고 history로 보존했습니다(superseded).

## 산출물

- 코드: 로컬 commit(구현·보정) + 이 전달 commit. 요약·잔여는
  docs/REMAINING_20260923_IMPLEMENTATION_RECEIPT.md, case ledger는
  docs/remaining_work_20260923/QUALIFICATION_LATEST.json.
- 패키지: artifacts/md-mcp-remaining-20260923/delivery/ 의 ZIP·manifest·patch.

# MD-MCP-REMAINING-20260923-r1 전달 보고

기준: 작업지시 ZIP Marvelous_Designer_MCP_Remaining_Work_Order_20260923.zip
저장소: muhwagwa0112/marvelous-designer-mcp-v2 / 브랜치 codex/md-mcp-closed-decisions-20260922
기준 commit: 14c5c53e6cbe55e3c996a4678812e6d604b505b0

## 결론

M00~M08의 코드·배선 잔여 결함을 수정했고, **native 계층을 이 호스트에서 실제로 실행**했습니다.
ledger는 60 case 전부 passed, qualification_complete=true입니다.

| 계층 | 상태 | 근거 (실제 실행) |
|---|---|---|
| code | passed | run-20260924T0150-all, 1 assertion |
| offline | passed | 같은 run의 52 assertion (RW-001..RW-048) |
| windows host | passed | 10 assertion: 관측 기반 방어 5건 + native 5건 (RW-042..RW-048 중 guard) |
| md_fixture (native) | passed | RW-044 own-host 취득, RW-049 편집 여정, RW-050 복원, RW-051 단절, RW-052 late receipt |
| consumer | passed | Blender 4.5.8 + usd-core 25.11로 산출물 재개방 (RW-053/054) |
| delivery | packaged | ZIP·manifest·patch 재독 검증 |

## native 실행 실측값

기록: native-run.json (run_id native-20260923T1714Z), 스테이지 영수증은 stages/ - 원본은 artifacts/md-mcp-remaining-20260923/native/에 있고, 전달을 위해 같은 내용을 docs/remaining_work_20260923/native/에 복사해 ZIP에 포함했습니다.

| case | 실측 |
|---|---|
| RW-044 | run이 직접 MD 기동(pid 23324), launch receipt 1f08c1fb ↔ OS 관측 일치, exe sha256 97854b7c, redirect false, user_instances_touched 0 |
| RW-049 | 한 job에서 rename(step-1)+fabric 할당(step-2) 후 저장: artifact edit-result.zprj sha256 e03aa33b, 원본 source 불변, 재개방 readback 5개 검사 전부 true (패턴 면적 15000.00390625 mm² = 100×150 mm) |
| RW-050 | restore_phase=verified, grant 7f6b863a, fabric index map 0→0/1→1/2→2, snapshot mismatch 0, 세 원단 전부 생존, source hash f080db4e 유지 |
| RW-051 | 제출 프로세스 pid 33556이 첫 native 명령 이전에 exit 0, job은 completed로 정산(39 명령/39 영수증), 결과 2회 조회 동일, 조회 후 명령·영수증 증가 0 |
| RW-052 | publisher가 native entry 후 종료, MD 서명 영수증(sha 96f4ccce, 195220 bytes)이 재시작 전 디스크에 존재, 재시작 후 late_receipt 분류(FINAL_RECEIPT_PRESENT), 116/116 settled, adopted 정산 native_calls 0, replay 1→1 |

owned fixture: 두 패턴 100×150 mm, 원단 asset 3종(2개 할당·1개 미할당), 브로커가 검증된 생성 단계에서 해시를 직접 계산해 등록(saved sha256 f080db4e). 자세한 한계는 residual R-FIXTURE-IMPORT-CATALOG를 참고하세요.

## 검증 실행

| 항목 | 값 |
|---|---|
| tested_source_tree | e79d6e72d4d9f4b3765d93fddd2b3c74564c563f (clean) |
| run_id | run-20260924T0150-all |
| case ledger | 60 passed / 0 failed / 0 not_run, qualification_complete=true |
| full suite | 922 passed / 1 skipped (test_work_order_contract_cases: MD 미실행) / 0 failed |

## 주요 교정 (이번 작업 전체)

- 검증 사실성: run=False/skip/timeout이 returncode=0을 만들지 않음, per-run immutable evidence + 원자적 projection, case 판정은 측정된 assertion에서만.
- 장면 의미 해시: allowlist projection 하나, expected_state가 자기 해시에 재유입되지 않음, managed save/reopen의 generation·ref 규칙.
- v4 계약: payload/artifacts/receipt_ref 분리, 역사적 receipt 인증과 entry deadline 검사 분리, 충돌 감사 기록 commit, DB issued 순서 큐 선택.
- broker/복구: v3∪v4 inventory, leadership 선기록, checkpoint hash·generation·fixture에 묶인 서명 복원 grant, mutation 완료 증거 계약, terminal v4 명령의 인증된 settled 판정과 job 투영.
- 경로·fixture: 컴포넌트 containment, fixture ref 단일 컴포넌트, 실제 bytes hash 검증, deny-all 빈 허용 목록.
- runner: launch receipt 기반 own-host 취득, 관측 기반 방어 assertion, 실제 소비툴 consumer runner, 브로커 wake 클릭의 foreground 획득·검증(신선도 규칙은 120초 그대로, 완화 없음).

## 설치 상태와 되돌리기

candidate shadow(bundle a85cb7d3, deployment 96c6dbcb)가 이 머신에 남아 있습니다. 사용자 원본 plugin 엔트리·기본 MCP 등록은 무변경이며, 후보 엔트리는 deployments/96c6dbcb-.../backup/pluginSettings.json(pre_sha256 7663fcbb)로 복원할 수 있습니다. 절차 전문은 artifacts/md-mcp-remaining-20260923/native/native-run.md의 "How to undo the shadow"에 있습니다. 운영 cutover·기본 MCP 전환·사용자 문서 변경·원격 push는 없습니다.

## 산출물

- 코드: 로컬 commit(브랜치 codex/md-mcp-closed-decisions-20260922), 최종 전달 commit은 영수증 참조.
- 영수증·ledger·잔여: docs/REMAINING_20260923_IMPLEMENTATION_RECEIPT.md, docs/remaining_work_20260923/QUALIFICATION_LATEST.json, docs/remaining_work_20260923/RESIDUALS.json.
- 패키지: artifacts/md-mcp-remaining-20260923/delivery/ 의 ZIP·manifest·patch, native 기록과 스테이지 영수증 포함.

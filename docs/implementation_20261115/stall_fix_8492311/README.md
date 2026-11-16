# 8492311 이후 반복 중단: 적용 전 패치와 완료 경로

- 기준 커밋: [`84923119dcfecac1ea2515849373c88a1650d5e8`](https://github.com/muhwagwa0112/marvelous-designer-mcp-v2/commit/84923119dcfecac1ea2515849373c88a1650d5e8)
- 작성일: 2026-11-16, 한국 시간
- 대상 브랜치: `codex/md-quality-automation-20261115`
- 상태: **적용 전 준비 패키지.** 이 커밋은 아래 문서·patch·proposal과 상위 index만 추가/수정한다. `src/`에 패치를 적용하거나 Windows/MD를 실행한 결과가 아니다.

기준 커밋은 이전 `resume_code_20261116` 제안 중 여러 경로를 실제 `src/`로 통합했다. 이번 패키지는 그 구현에서 확인한 재개 결함 5건과, 아직 끝까지 연결되지 않은 교정·최종 전달 2개 경로를 다룬다. 최근 실제 중단의 원본 host request/receipt는 확보하지 못했으므로 아래 결함 중 하나를 이번 실행의 확정 원인으로 지정하지 않는다.

## 재개 오류의 적용 가능한 패치

| 확인한 결함 | 준비한 수정 | 파일 |
|---|---|---|
| dispatcher가 나중에 정상화돼도 `observation_required` activation marker가 남음 | 정상 `authoring_context` 응답 뒤에도 원래 marker를 읽기 전용으로 조정. 메뉴 재전달 없음 | [패치 01](patches/01_calibration_resume.patch) |
| admission 이전 거절이 `args_invalid`로 저장돼 같은 실행이 영구 대기 | 전용 typed 거절과 원인 보존. 기존 상세 유실 기록도 broker의 acquired/미발행 원본 상태를 확인한 경우에만 같은 intent로 재개 | [자동화 상세](AUTOMATION_RESUME_FIX.md) |
| 옵션 읽기 준비 중 request ID 생성 전 실패가 영구 차단 | 기존 helper의 publish 순서를 근거로 미발행 준비만 재개. ID가 있으면 원래 request를 복원 | [패치 01](patches/01_calibration_resume.patch) |
| 정상 `queued/running` finalizer를 terminal 인증 실패로 처리 | pending은 같은 child 관측으로 반환. 알려진 terminal만 원래 인증 수행 | [패치 02](patches/02_generated_resume.patch) |
| ABANDON 이후 재개가 제외된 generation부터 다시 인증 | 기존 ABANDON을 먼저 관측·재인증하고 다음 후보로 이동. final ABANDON의 상대 품질 comparison 이력도 동일하게 복원 | [생성 재개 상세](GENERATED_RESUME_FIX.md) |

두 patch의 production 변경 대상은 8개다.

```text
src/marvd_mcp/authoring_activation.py
src/marvd_mcp/broker/authoring.py
src/marvd_mcp/broker/service.py
src/marvd_mcp/calibration_resume.py
src/marvd_mcp/host_export_options_resume.py
src/marvd_mcp/broker/generated_finalizer.py
src/marvd_mcp/generated_candidates.py
src/marvd_mcp/generated_store.py
```

stable intent, 기존 lease, 승인 만료, 누적 native 예산, 실제 worker 종료 증거, artifact exclusion을 유지한다. `entering/unknown_outcome`을 임의로 미제출로 바꾸지 않는다. 새 dependency·DB 테이블·공개 MCP 명령은 추가하지 않는다.

## 교정과 최종 전달을 끝까지 연결하는 코드

| 제안 | 코드에 구체화한 범위 | 함께 구현·설치해야 하는 부분 |
|---|---|---|
| [교정 완료 경로](CALIBRATION_COMPLETION.md) / [Python 코드](proposals/calibration_completion.py) | 완료된 signed pattern/OBJ 원본 재인증, 실제 reference import DTO, UI 읽기·단위 파싱, 독립 길이/landmark/UV 자료로 수치 계산, 기존 build contract 필드와 measurement profile candidate 생성, 실제 설치 record의 UV source 연결 | 실제 MD의 독립 관측과 build별 교정 검토·설치, reference import/교정 순서 및 route 구성. candidate JSON 자체는 qualification이 아님 |
| [최종 전달 완료 경로](FINAL_DELIVERY_COMPLETION.md) / [Python 코드](proposals/generated_delivery_completion.py) | exact export plan 고정, 실제 parent writer·budget·재개방 문서 연결, 기존 `ExportRunner` 호출, 원본 request/receipt·manifest·파일 인증, `FinalEvidence` 최종 투영 | child request/grant 연결, parent 및 consumer durable journal, 설치된 실제 semantic/quality/consumer source와 fresh-runtime factory. 모두 연결되기 전에는 verified 전달 경로가 아님 |

기존 품질·출력·consumer·editable ZPRJ 요구를 유지한다. 원래 selected ZPRJ와 실제 semantic readback을 연결하며, 파일 존재·재개방 성공·형식상 `passed` 문자열만으로 모델링 품질을 승인하지 않는다.

## 적용 순서

기준 커밋을 대상으로 준비한 명령이다. 실제 생산 적용은 이 문서 커밋에 포함되지 않는다.

```bash
git apply --check \
  docs/implementation_20261115/stall_fix_8492311/patches/01_calibration_resume.patch \
  docs/implementation_20261115/stall_fix_8492311/patches/02_generated_resume.patch
git apply \
  docs/implementation_20261115/stall_fix_8492311/patches/01_calibration_resume.patch \
  docs/implementation_20261115/stall_fix_8492311/patches/02_generated_resume.patch
```

두 patch는 서로 다른 파일을 수정한다. 이후 source가 변경되었다면 해당 변경과 합쳐야 하며, patch를 강제로 적용하지 않는다. `proposals/` 두 모듈은 각 상세 문서의 호출·권한·source 연결을 포함해 통합한다. 독립적으로 파일만 복사하여 생산 완료로 표시하지 않는다. broker admission과 client 재개 코드는 같은 업데이트의 resident broker에 연결해야 한다.

## 수행한 검증

기준 커밋의 실제 원문 8개를 별도 복사본에 놓고 다음 L1 확인을 수행했다.

| 확인 | 결과 |
|---|---|
| `git apply --check <01_calibration_resume.patch> <02_generated_resume.patch>` | 통과 |
| 별도 복사본에 `git apply` 후 제안 수정본과 byte 비교 | 8개 모두 일치 |
| `ast.parse(..., feature_version=(3, 11))` 후 `compile(..., "exec")` | 패치 적용본 8개 통과 |
| 같은 Python 3.11 문법/compile 확인을 `proposals/*.py`에 수행 | 제안 모듈 2개 통과 |

확인에 사용한 interpreter는 Python 3.12.14이며 parser의 `feature_version=(3, 11)`을 지정했다. Python 3.11 환경에서 모듈을 실행한 결과가 아니며, import/dependency 실행이나 기능 테스트도 아니다. 검수 과정에서 발견한 parent writer·재개방 document/catalogue 연결을 제안 코드에 반영했다.

## 미실행·알려진 제약

- 실제 production 적용, Python 모듈 import 실행, 단위·통합 테스트, Windows IPC/UI/MD 실행과 최종 garment/consumer 품질 검증은 하지 않았다. **L4 전체 테스트·CI·E2E 미실행.**
- lifecycle이 `reserved/broker_fenced`에서 중단됐고 원래 process 종료 증거가 없다면 이번 재개 패치도 종료를 가정하거나 요청을 재전달하지 않는다. 같은 action의 관측 대기를 유지한다.
- physical calibration을 위한 독립 UI/기준물체 관측, 전체 editable semantics를 읽는 source, 필요한 native/generated route와 실제 worker acquisition 공급은 host 통합 대상이다. 현재 환경에서 해당 source의 가용성이나 완전자동화 성공을 확인하지 않았다.
- 이전 문서의 `ACCEPT`는 당시 명세 검수 기록이다. 이번 준비 패키지나 실제 모델링 결과의 무결함·완전자동화 판정으로 확대하지 않는다.

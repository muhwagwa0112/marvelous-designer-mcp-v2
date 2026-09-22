# Loop-Recovery 실행 권위 문서 (R0, 2026-09-22)

> **대체 범위 안내 (CDWO-20260922-r1)**: 이 문서의 '사용자 결정 / 재개 요청 / 준비되면 진행' 규칙은
> 후속 패키지 실행 범위에서 대체되었습니다. 현재 권위는
> [AUTONOMOUS_EXECUTION_AUTHORITY.md](AUTONOMOUS_EXECUTION_AUTHORITY.md)입니다. 본문은 역사 기록으로 보존됩니다.

이 문서는 `Marvelous_Designer_MCP_Loop_Recovery_Redesign_20260922` 패키지의 R0 산출물입니다.
목적: 반복 고착 사건을 한 건으로 고정하고, 같은 실패를 무진전으로 재실행하지 않게 하는 권위 규칙을 정합니다.

## 1. 기준선(보존)

- 브랜치 `codex/md-mcp-work-order-20260921`, HEAD `1b5368647106daefa167736482e165a2f5eb7090` (원격 추적 ref와 동일).
- 사용자 dirty 상태·기존 증거·원본 의상/설정은 보존. hard reset/clean/임의 checkout 없음.
- 이번 R0에서 새 profile·state root·배포를 만들지 않았습니다(고착 은폐 금지).

## 2. 사건 기록

| 항목 | 값 |
|---|---|
| incident id | `20260922T114447Z-e2592177` |
| 원본(수집기 출력) | `artifacts/incidents/20260922T114447Z-e2592177/incident.json` |
| 추적 사본 | `docs/incidents/20260922T114447Z-e2592177/incident.json` |
| 배포 | `sewing-live-resume-2` (`64580abe-6013-486a-88c6-adf27a2e8739`) |
| server / plugin bundle | `5d33c6c087e80975…` / `cbc02478efb378ed…` |
| DB 일관 사본 | 같은 디렉터리의 `db-backup.sqlite3` (SQLite backup API, WAL 무시 안 함) |

### 확인된 사실(소스/DB에서 직접)

- 요청 상태: `responded` 152건, **`unknown` 8건**. `unknown` 8건은 **모두 `native_started = 0`** 입니다.
  → 이번 고착은 native 호출이 시작되기 *전* 단계에서 발생했습니다(phase 목록의 `native_publish` 이전).
- writers 테이블에 **8개 소유자 행**이 남아 있고 전부 `recovery_required = 1`입니다(만료된 lease, owner_token은 행에 존재).
- bootstrap 디렉터리에 파일 23건(만료/수동 아카이브 intent + 소수 receipt) — 파일 존재만으로 READY로 판단하지 않습니다(LR11).
- 이번 세션에서 관측한 증상 3종: ① 프로브 강제 종료 → writer lease 잔류 → `INSTANCE_BUSY` 영구 차단,
  ② 자동 감시기 `INTENT_STILL_LIVE` 반복(같은 intent로 재시도), ③ `live_outline_recipe_v3.py`가 `phase=checkpoint`에서 정지하고
  배포 journal에 레시피 요청 0건.

### 분류 결과(증거 기반, 추가 native 실행 없이)

- phase 관측: `task_created` ✅ · `handler_enter` ✅ (unknown 요청 행이 journal에 존재) · `native_publish` ❌
  (`native_started = 0`). 즉 **고착은 native 게시 이전 단계**에서 끝났습니다.
- 관측(제한): `unknown` 행 8건은 이번 세션에서 **운영 측(하네스 컷)이 프로브 프로세스를 종료**한 실행들과
  수가 일치합니다(가설 수준).
  프로브는 MCP 인-프로세스 세션을 기다리는 동안 살아 있었고, 종료 시점에 요청은 이미 journal에 등록되어 있었습니다.
따라서 **클라이언트 수명이 작업 수명을 결정하는 구조**가 후보 원인입니다(R1의 broker 도입 근거).
- **CDWO-20260922-r1 정정(F09)**: `native_started = 0`은 "native publish가 없었다"는 확정 증명이 아닙니다.
  journal `dispatching` 단계와 inbox/claim 파일 증거가 따로 존재하며, 같은 수의 종료와 unknown이 있었다는
  사실만으로 "MCP 세션 내부 원인"을 배제할 수도 없습니다. 위 인과 문장은 **제한된 관측**으로만 유지하고,
  확정 판정에는 트리거 상세 로그·커널 관측이 필요합니다(그 증거는 보존만 하고 새로 생성하지 않음).
- 같은 지문을 다시 실행하지 않은 반복 방지 규칙은 그대로 유지합니다.

### 남은 가설(사실과 구분)

- 가설 H1(부분 확정): 정지는 클라이언트가 MCP 세션/작업 완료를 기다리는 구간에서 발생했고 `native_publish`에 도달하지 못했습니다.
  남은 부분은 "세션 자체의 지연"과 "운영 측 종료"의 기여도 비율이며, R1 broker 도입 후 재측정으로 확인합니다.
- 가설 H2: ①과 ②는 같은 원인(소유자 수명이 클라이언트 프로세스에 묶임)의 두 얼굴이다.
  근거: lease 소유자가 사라진 뒤에도 DB 행이 남고, 재시도는 새 실행을 막는다. 검증: R2의 orphan adoption에서 확인.

## 3. 반복 방지 권위 규칙(이 저장소의 상위 규칙)

1. **실패 지문(fingerprint)** = `error_code + md_build + broker/kernel/contract hash + fixture hash + phase`.
2. 같은 지문의 **무진전 실행은 2회까지** 허용합니다. 두 번 실패하고 입력·환경 변경이 없으면 자동 반복을 멈추고 다음 중 하나를 요구합니다:
   새 증거 수집 / 구현 변경 / 전제(환경·fixture) 준비 / 사용자 결정.
3. **새 job UUID, profile 표시명, deployment 디렉터리 이름은 조건 변화로 인정하지 않습니다**(retry budget을 초기화하지 못함).
4. 단순 대기·status poll은 native 시도를 늘리지 않습니다.
5. 미확정(`unknown`) 요청과 `recovery_required` writer는 **DB 행 삭제·TTL 해제로 정리하지 않습니다**. 복구는 새 Resolution 증거로만 남깁니다.

## 4. bootstrap 오류 분류 요구(LR11)

- reason_code를 뭉개지 않습니다: 만료 intent / 살아 있는 intent / 잘못된 서명 / 사용자 모달은 **각각 다른 코드**여야 합니다(모달은 `WAITING_USER`).
- bootstrap 디렉터리에 파일이 있다는 사실만으로 READY로 보지 않습니다(receipt + challenge 일치 필요).
- 지문이 변하지 않은 상태에서 2회 시도 후에는 새 트리거를 만들지 않습니다(현재 감시기의 무한 재시도 루프가 이 규칙 위반).

## 5. 불가 조건 blocker 등록(LR15)

- `getter empty`, `motion fixture 없음`, `consumer 미연결` 같은 blocker는 **build/contract/fixture와 함께 등록**합니다.
- 동일 입력·환경 재요청은 native probe를 추가하지 않고 즉시 `BLOCKED`를 반환합니다.
- 관련 조건(fixture/build)이 바뀐 경우에만 새 실행을 허용합니다. 새 job ID·profile 이름만으로는 허용하지 않습니다.

## 6. R0 결론과 남은 것

- 완료: 기준선 기록, 사건 1건 수집(OS/DB/manifest/bootstrap/writer/unknown 포함), DB 일관 사본, 사실/가설 분리, 반복 방지 규칙 확정.
- 완료(분류): 위 "분류 결과" 절. 추가 native 실행 0회(기존 DB 증거로 확정).
- 남음: R1에서 broker를 도입한 뒤 같은 지문으로 재측정해 "세션 지연 vs 운영 종료" 기여도를 확정합니다(그 전에는 native 재시도 금지).
- 다음 작업(R1): 상주 broker + 얇은 MCP/CLI 수직 단면. status/cancel은 native session을 만들지 않아야 합니다(LR10).

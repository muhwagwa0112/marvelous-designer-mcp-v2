# Native 및 설치 실행 순서

## 1. 봉인 전

F01/F02/F07의 통합시험과 원래 suite를 먼저 수행한다. F06의 등록 tool/profile와 inherited requirements 합집합을 저장한다. F03 manifest를 만든 뒤 최종 wheel과 plugin bundle을 함께 빌드한다. driver에 하드코딩된 이전 snapshot 경로를 재사용하지 않는다.

## 2. 후보 설치

사용자 production config/default를 read-only로 hash 수집한다. add-only candidate root와 deployment를 새 run에 만든다. 기존 installer/bundle 검증 함수를 사용한다. 후보 이름은 `marvelous-designer-final-candidate`, plugin title은 검증된 candidate profile의 선언과 같아야 한다. 기존 entry를 바꿔서 제목만 맞추지 않는다.

worker/driver가 실제로 실행하는 Python executable, 설치 wheel hash, import된 marvd_mcp 경로, bundle profile/versions, live MD fingerprint를 기록한다. 모든 구성품이 최종 manifest에 속해야 한다. 개발 checkout을 우연히 import하는 설치 시험은 거부한다.

## 3. 소유 MD 및 fixture

기존 사용자 MD를 손대지 않는다. 새 MD 프로세스를 띄우고 launch receipt와 OS의 pid/생성시각/exe hash를 대조한다. singleton redirect면 소유권 취득 실패로 종결한다. 프로세스명을 기준으로 kill하지 않는다.

자체 fixture에서 2개 100×150mm 패턴, 원단 3개(서로 다른 asset), 2개 할당/1개 미할당을 만든다. geometry readback으로 width/height 각각 ±0.1mm, area 상대오차 0.1% 이내를 확인한다. 정확한 단위 보정은 기존 runtime profile을 따른다. topology/placement/sewing/animation용 fixture는 같은 선언 manifest에서 파생하며 사용자 원본을 복사하지 않는다.

## 4. 정상 경로와 raw 재개방

실제 MCP stdio child를 시작해 initialize→tools/list→읽기→plan/실행→job 조회를 거친다. tool 이름/인수는 실행 시 tools/list에서 얻어 봉인된 mapping과 대조한다. 없는 tool을 성공으로 대체하지 않는다.

rename+fabric+save를 수행하고 원본 hash 보존을 확인한다. 새 소유 session/process에서 ZPRJ를 먼저 열고 어떤 보충도 하기 전 observation을 기록한다. 그 뒤에만 공식 sidecar/checkpoint restoration으로 빠진 원단을 복원하고 새 observation을 기록한다. raw와 restored 결과를 다른 case로 판정한다. sidecar hash 누락/변조는 mutation 전 거부해야 한다.

## 5. 실패 경로

시험 전용 candidate profile에서 deterministic barrier를 사용한다. 최초 조회가 아니라 명시한 mutating request의 native-return/receipt-persist/projection 경계에 주입한다. 검증 완료 hook은 release 기본 경로에서 비활성화되어야 한다.

(a) rename 적용+서명 receipt 디스크 보존 뒤 broker projection 전 publisher 종료.
(b) save copy 생성+hash 보존 뒤 동일 gap.
(c) 입력은 accepted됐지만 receipt가 없는 상태에서는 unknown 유지, replay 0.
(d) 실제 stdio MCP 제출자 연결을 끊고 새 클라이언트로 같은 job을 2회 조회.

각 경우 exact request ID와 effect/postcondition, native entry count와 receipt 집합, 최종 artifact hash, 재시작 후 projection을 검사한다. 단순 commands 개수만 같다는 이유로 replay 0을 선언하지 않는다. native entry/audit counter로 같은 request 재진입도 검출한다.

## 6. 전체 도메인과 consumers

F06 목록의 required 기능을 native 경로로 수행한다. 재봉·배치·시뮬레이션·기록·출력과 고급 편집을 빼지 않는다. 실제 MD가 출력한 geometry/cache/animation을 Blender/OpenUSD로 다시 읽고 시간축·단위·프레임수·geometry finite·필요 topology/UV/material을 검사한다. 합성 BVH/USD reopen은 parser 시험일 뿐 MD 시뮬레이션 증거가 아니다.

## 7. 정리와 rollback

각 stage는 예외에서도 자신이 spawn한 publisher를 회수한다. 재사용된 PID를 종료하지 않으며 parent의 생성시각/handle를 소유증거와 비교한다. 네이티브 호출이 아직 불확실하면 MD를 kill하지 않고 outcome을 보존한다. 가능한 경우 작업 소유 MD를 정상 종료한다.

candidate install의 rollback은 byte/hash guard를 적용한다. 제3자가 편집한 config는 덮어쓰지 않는다. 완전 rollback이 불가하면 자신이 추가한 entry만 정확한 역변환으로 제거할 수 있는지 검사하고, 둘 다 불가하면 남은 candidate 경로·hash를 residual로 기록한다. 남은 프로세스/entry/state가 없다는 말을 관측 없이 적지 않는다.

후보 설치/rollback 1회, 새 경로 재설치와 실제 stdio smoke 1회를 수행한다. 사용자 default는 유지한다. evidence export 전체를 다른 임시 폴더로 옮긴 후 검증하며 원래 D:/C: 경로 접근을 차단한 상태에서도 integrity가 통과해야 한다.


# C04–C05 — 실제 사용자 여정

## C04 MCP·취소·장애

설치된 interpreter의 stdio 서버를 별도 클라이언트로 실행하고 initialize/tools/list/status/read/compile/seal/apply/job 상태를 연결한다. 단순 Python 함수 직접 호출로 stdio 성공을 대신하지 않는다.

서로 다른 3개의 의미를 검증한다. (1) 실제 제출자 종료 뒤 broker 계속 실행/새 client에서 같은 job 재조회, (2) Rename 또는 Save가 적용된 뒤 receipt→projection 간격에서 broker 종료/재시작/무중복 정산, (3) entered 이후 응답이 끝내 없을 때 unknown 유지·후속 mutation 차단. 조회-only 장애를 mutation 장애로 대체하지 않는다. MD 자체 강제 종료는 사용하지 않는다.

failure injection은 소유 fixture의 broker/test adapter 경계에만 설치한다. 위치는 실행 전에 고정하고 생산 build에서는 기본 off여야 한다. 실패 label을 생성하는 테스트가 아니라 실제 프로세스 종료·native-entry/receipt/파일 결과를 관측한다.

## C05 최소 필수 기능 여정

| 영역 | 동작 | 합격 관측 |
|---|---|---|
| inspection/planning | runtime/capability/scene 조회 → intent/compile/seal → apply → status | 현재 instance·문서와 원래 plan hash; 다른 scene 변경 시 stale seal 거부 |
| pattern | 100×150mm 두 panel 생성, 이름, 치수/vertex/curve/internal line 변경 | native geometry와 각각의 width/height, outline/inner identity·count; 면적만 일치하는75×200 반례 거부 |
| sewing | 다른 panel의 지정 edge/curve pair와 group 연결·수정 | 실제 seam relation과 대상 edge identity·방향·선택, self-sew 오류 거부 |
| fabric | 서로 다른3종 원단 생성/할당/colorway·이름·속성 변경 | target pattern→fabric mapping과 material property, ZPRJ raw vs sidecar restored catalog 구분 |
| avatar/arrangement | 자체 fixture용 실제 avatar 로드·pose/transform·pattern 배치 | 로드된 asset hash/identity, mm 또는 meter 명시, native 변환 readback; 파일 존재로 loaded 주장 금지 |
| image_pattern | 기존 허용 입력 이미지→schema/preview→reviewed commit | 실제 native pattern objects·geometry·seam reference; preview PNG를 committed로 처리 금지 |

이미지 생성 서비스를 새로 호출할 필요는 없다. 저장소의 허용된 작은 로컬 fixture 이미지를 사용한다. 사용자의 새 이미지 생성 승인이 없는 한 image generation은 사용하지 않는다.

대상 파일은 `domain_runtime.py`, `domain_services.py`, `pattern_dimension.py`, `workflows/runner.py`, `workflows/final_scenarios.py`, `scripts/prepare_final_policy.py`, `scripts/run_native_surface_cases.py` 및 기존 adapter다. 조작 명령이 없으면 먼저 로컬 runtime manifest와 공식 SDK 문서를 비교한다. 검색했다고 runtime 지원을 확정하지 않는다. enum/반환 타입을 추측하지 않는다.

개별 안전거부를 검증하는 음성 테스트와 실제 기능 동작을 검증하는 양성 여정을 모두 유지한다. 모든 기능이 "안전하게 거부"만 하면서 완성됐다고 보고하는 것을 금지한다.

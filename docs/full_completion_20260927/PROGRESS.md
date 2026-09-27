# 작업 계속 중 — MD-MCP-FULL-COMPLETION-20260927-r2

Root goal ACTIVE; product_ready=false. 이 문서는 제품 완료나 승인 영수증이 아니다.

기준: 709cc41f427513a9944178ffa561b624eb8299c3. work-order/는 사용자 제공 패키지의 변경 없는 사본이며, 같은 저장소에 있다는 사실로 보호된 외부 권위가 생기지 않는다.

## 현재 변경

- C00: checkpoint와 release dispatch 분리. 기존 evaluate_closeout은 수정하지 않았으며 제품 완료 권한이 아니다. 외부 controller/signing/nonce/goal hook 연결은 아직 미확립.
- C01: 원본 run/source registry와 새 run을 분리. inspect-original은 기존 v4 DB를 읽기 전용으로 사용한다. settle-original은 기존 정산 facade를 호출한다. 새 action ledger는 과거 실패를 덮지 않고 정산을 별도 연결한다. prepare-candidate는 기존 seal/install/launch/broker 경로를 조합한다. 이 준비 경로의 실앱 검증은 아직 진행 전이다.
- C03: 원본 Save 문서 바인딩 복구, 원 primitive 재발행 방지, 실제 생성/할당 이력과 raw/restored 의미 검사. 별도 fixture 제출자 프로세스가 제출 기록 후 종료하는 경로를 추가했으나 실앱 분리 시나리오는 아직 미실행.

## 이번에 실제 확인한 범위

- 기준 suite collection: 잠긴 dev+usd 환경에서 2004 nodeids. collection만 수행, full suite 실행 아님.
- 원래 attempt12 read request ba0344ab-7e25-4765-9296-cdf2aa3db4dc: 원 서명·binding/config·scope를 인증한 뒤 issued command/permit을 revoked로 전환. 원 job f57f606d-4f71-4e08-ab32-2491cbd8f30a의 unknown 및 결과 해시 유지. native/UI 호출0, native receipt 생성0.
- C03 첫 회귀: 14 failed / 16 passed. 원 로그 보존.
- C03 변경 영향 delta: 13 passed. 원래 요청 해시 재구성과 생성 이력 승인 결함 수정 후 검사. 전체 suite 또는 live 성공으로 합산하지 않음.
- 기존 tests/test_fixture_stage_resume.py의 최소 recipe/빈 생성 이력 기반 SAVED 입력 6개는 강화된 의미 계약에 거부됨. 기존 시험·기대값은 수정하지 않았으며 독립적인 시험 결함/동등성 검토가 필요하다. 최종 필수 분모에서 제외하지 않는다.

## 진행 중인 요구

C02 실앱 원인 진단·smoke, C03 실제 A/B/C 분리와 재개, C04–C09 전체 실제 기능 여정, C10 전체 suite/원래 인수시험/30-read/lock100/설치·rollback·이동 재설치·consumer, C11 독립 승인·최종 납품이 남아 있다.

사용자가 지정한 인앱 ChatGPT Pro에 푸시된 SHA의 소스 검토를 요청한다. 소스 검토는 그 자체로 MD native 실행 증명이나 보호된 HMAC attestation이 아니다. 원본 tests/검증기/threshold/고정 요구는 구현자가 성공을 얻기 위해 바꾸지 않는다.

실제 원 로그는 로컬 D:/MarvD/artifacts/full-completion-20260927-r2/에 있으며, 이 경로는 원격에서 다운로드 가능한 링크가 아니다. 키·원본 실행 DB·사용자 문서는 저장소에 추가하지 않는다.

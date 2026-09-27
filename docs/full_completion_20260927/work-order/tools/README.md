# 도구의 실행 범위

- `verify_package.py`: package bytes 검사. 제품 합격 아님.
- `audit_repository.py`: git 읽기 전용 기준/보호 명세 감사. Windows/MD를 실행하지 않음.
- `progress.py`: 상위 ACTIVE를 보존하는 하위 상태/재개 도구. 모든 task VERIFIED여도 제품 완료를 발행하지 않음.
- `completion_guard.py`: 고정 requirement와 제출 구조/파일/독립 attestation 확인. native 의미 자체를 generic hash로 검증하지 않음. 원래 MD verifier를 외부 감독자가 실행해야 함.

Python 3.11 이상 표준 라이브러리만 사용한다. 생성 환경의 helper tests와 제품 tests는 별개다. `--expected-...` pin과 key/nonce는 감독자가 외부에 보관해야 한다. 같은 사용자 권한 안에서 악의적 파일/키 변경을 막는 sandbox를 이 코드가 자동 설치하는 것은 아니다.

progress 도구의 record exit0은 상태 기록 성공이다. root 완료와 연결하지 않는다. completion_guard exit0만 승인 경로에 연결하며, supervisor는 pin/nonce/source/작업환경 신뢰 경계를 다시 검사한다.

# 완료 권한을 구현자 밖으로 이동

## 위협 모델

실수·목표 축소·보고서 누락은 구조 검증과 고정 분모로 차단한다. 구현자에게 검증기·기준 파일·원시 증거·서명 키의 같은 쓰기 권한이 있으면 악의적 위조를 완전히 막을 수 없다. 따라서 엄격 모드에서는 감독자가 가진 보호 디렉터리에 이 패키지의 계약·검증기·scope pin·nonce·검증 키를 둔다. 구현자는 src/scripts/tests의 제품 변경안과 증거 참조를 제출할 뿐이다.

같은 모델을 새 서브에이전트로 호출했다는 사실만으로 독립 검증이 성립하지 않는다. 같은 파일·키를 모두 수정할 수 있는 reviewer도 보안상 독립 signer가 아니다. 별도 계정/서비스/읽기전용 mount 등 실행 환경이 실제 지원하는 수단을 사용한다. 환경에 지원하지 않는 ACL·hook을 설치했다고 주장하지 않는다.

## 기준 고정

C00에서 감독자는 `ROOT_CONTRACT`와 `REQUIREMENTS_LOCK`의 hash를 따로 보존하고, `709cc41`의 원래 acceptance 정의·baseline tool/profile·최종 전체 suite collection·추가 tool/route를 `CONTROLLER_SCOPE.json`에 고정한다. 기준은 구현자가 작업하며 재생성하는 `required_surface`가 아니다.

현재 package helper는 baseline 요구 338개를 ID별 의무로 확인한다. 이는 338개의 별도 실앱 실행을 추가하라는 뜻이 아니다. 기존 인수검사 244개, tool/profile/domain 74개, 알려진 배선 결함 8개, release gate 12개의 **증거 대응 표**다. 한 원시 여정이 여러 의미를 실증하면 같은 증거를 명시 매핑할 수 있다.

## 제출과 승인

`FINAL_SUBMISSION.json`에는 product_ready/goal_complete/approval 필드를 넣지 않는다. 구현자는 현재 후보의 주장과 원시 파일 참조만 제출한다.

`completion_guard.py`는 strict JSON, 정확한 필수 ID 집합, bool/int 구분, 같은 candidate ID, SHA·파일 closure, origin/role 연결, 전체 suite 선택, 100회 lock 표본, 30회 transport, 필수 미실행/결함 0, 설치/납품 artifact를 검사한다. 구조 검증만 성공하면 `ELIGIBLE_FOR_INDEPENDENT_VERIFICATION`, `product_ready=false`, exit 3이다.

독립 검증기는 원래 MD signer/receipt parser와 원시 measurement를 이용해 아래를 재계산한다. 일반 hash 검증이나 "서명 존재"만으로 승인하지 않는다.

1. command·permit·receipt의 job/request/instance/epoch/config/operation identity 및 진입·반환·effect 축.
2. 실제 목표물·단위·이름·할당·시뮬레이션 상태·시간축·토폴로지 변화의 의미.
3. 제출된 각 AC/RW/FC/IR이 원래 정의가 요구한 evidence level로 충족되는가.
4. consumer가 읽은 파일이 실제 native export와 같은 bytes인가.
5. 같은 최종 runtime/코드/설정이며 다른 후보나 과거 실패를 섞지 않았는가.
6. scope에서 지워진 필수 항목, 수정을 통해 약해진 시험, 알려진 결함 누락이 없는가.

이 검증을 수행한 보호 프로세스만 짧은 유효기간과 일회용 nonce를 포함한 HMAC attestation을 생성한다. 구현자에게 key를 넘기지 않는다. ZIP에 real key·attestation을 제공하지 않는다. 패키지 tests의 key/가짜 증거는 테스트 데이터이며 제품 승인에 사용할 수 없다.

`completion_guard.py`가 attestation MAC, 고정 validator hash, scope, candidate, 제출/증거 hash, 정확한 요구 집합, nonce·유효기간을 확인한 뒤에만 COMPLETE/exit0을 반환한다. supervisor는 nonce를 실제로 사용 처리하여 같은 인증을 재사용하지 못하게 한다. 이 nonce registry와 독립 MD verifier 연결은 C00/C11에서 구현해야 할 통합이다. 현재 도구만 실행했다고 그 외부 연결이 자동 생성되지는 않는다.

## 종료 hook 계약

프레임워크별 특정 API나 존재하지 않는 설정 키를 가정하지 않는다. 실제 goal/stop API가 있을 때만 다음 논리를 연결한다.

```
on_agent_wants_to_complete:
    verdict = protected_completion_guard(current_candidate, fixed_scope, raw_evidence)
    if verdict.product_ready is True and fresh_nonce_consumed_once:
        close_root_goal(COMPLETE)
    elif actionable_work_remains and execution_capacity_available:
        deny_completion_and_dispatch_exact_next_task()
    else:
        save_unfinished_continuation()
        keep_root_goal_active()
```

외부 하네스가 없으면 자동 재호출이나 무한 실행을 약속하지 않는다. 코드·검증·납품 작업은 계속 수행하되 감독 승인 전 COMPLETE를 주장하지 않는다.

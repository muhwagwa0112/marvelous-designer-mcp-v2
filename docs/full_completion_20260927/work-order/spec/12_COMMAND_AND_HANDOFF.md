# 실행 명령과 재개

## 지금 ZIP에 실제로 포함된 도구

```
python -B tools/verify_package.py --expected-manifest-sha256 <별도 보관한 MANIFEST hash>
python -B tools/audit_repository.py --repo <실제 저장소>
python -B tools/progress.py --state-root <감독 상태 폴더> --expected-contract-sha256 <CONTRACT hash> init
python -B tools/progress.py --state-root <감독 상태 폴더> --expected-contract-sha256 <CONTRACT hash> next
```

`AUTHORITY_PINS.json`에 계약·검사도구의 현재 hash를 제공한다. 실제 강제 모드에서는 감독자가 이 pin을 구현자 쓰기 영역 밖에 복사해 사용한다. helper가 같은 폴더의 pin을 읽었다는 사실만으로 외부 신뢰가 생기지 않는다.

## 구현해야 하는 제품 CLI 연결

기존 `scripts/incident_recovery.py`, `scripts/final_closeout.py`를 확장한다. 아래 action은 **현 패키지의 인터페이스 명세이며 현재 저장소에서 이미 실행된 명령이 아니다.** 실제 argparse/help와 통합 검사를 구현한 뒤 사용한다.

- incident `prepare-candidate`: 현재 source/policy/build→owned install/launch/broker 기록. 원본 요청 정산과 분리.
- incident `inspect-original`: original-run/deployment/request 읽기전용 분류.
- incident `settle-original`: 기존 정산 함수와 append-only action 원장 연결.
- incident `probe`: fixed scoped request; setup와 본 요청을 별도 계수.
- fixture `create-saved`, `resume`: 독립 제출자·관측자, 동일 execution_id의 signed parent 경계.
- final `verify-candidate`: 실제 frozen candidate 전체 선택·증거 수집, 실패는 해당 조건으로 남김.
- final `checkpoint`: 중간 보존 전용. goal 상태를 바꾸지 않음.
- final `release`: supervisor completion guard 호출. 단순 packager 성공을 success exit로 반환하지 않음.

`--approve`, `--force-pass`, `--ignore-required`, `--skip-native`, `--accept-partial`, `--set-product-ready`와 같은 완료 우회 option을 추가하지 않는다.

## 실제 완료 guard 호출

```
python -B tools/completion_guard.py \
  --submission <FINAL_SUBMISSION.json> --evidence-root <제출 root> \
  --controller-scope <감독 scope.json> \
  --expected-contract-sha256 <고정 계약 hash> --expected-scope-sha256 <감독 scope hash> \
  --attestation <독립 검증 attestation.json> \
  --controller-key-file <구현 에이전트가 읽지 못하는 key> \
  --controller-nonce <감독자가 현재 발급한 nonce>
```

마지막 명령은 구현자가 아니라 key 권한을 가진 supervisor가 실행한다. attestation 없이 구조 검사하면 exit3이며 product_ready=false다. gate reject는 exit2다. 두 상태를 shell의 `|| true`로 성공 처리하지 않는다.

## 세션 중단 시

`templates/CONTINUATION.md`에 실제 마지막 요청과 다음 명령을 쓴다. 아직 끝낼 수 있는 독립 작업이 있으면 계속한다. 실제 context/capacity가 소진되면 progress interrupt를 기록한다. 다른 세션에서 resume할 때 root goal과 pending 의무를 유지하고 작업지시를 새 작은 목표로 축소하지 않는다. 이 파일을 써두는 것만으로 자동 background 실행이 예약되지는 않는다.

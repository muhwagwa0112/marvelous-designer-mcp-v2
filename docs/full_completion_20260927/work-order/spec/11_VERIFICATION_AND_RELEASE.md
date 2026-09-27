# C10–C11 — 최종 검증·출하 권한

## 최종 후보 동결

C01~C09의 코드가 통합된 뒤 clean committed source를 동결한다. product source, plugin, reviewed bindings/domain profiles, dependency lock, 실행 recipe와 검사 명세의 hash를 분리해 기록한다. 보고서 append나 ZIP checksum 생성은 product runtime의 새 버전이 아니다. 문서-only 변화를 핑계로 전체 native suite를 처음부터 돌리지 않는다. 반대로 runtime/설정/recipe가 바뀌었는데 이전 성공을 새 후보로 표기하지 않는다.

최종 설치는 wheel을 checkout 밖 새 격리 환경에 설치한다. `INCIDENT_BUILD_RESULT`처럼 실제 테스트가 요구하는 값은 검증된 현재 build receipt에서 제공한다. 미설정 KeyError를 환경 미실행으로 닫거나 테스트를 skip으로 바꾸지 않는다.

## 검증 순서

1. 원래 suite collection과 최신 추가 nodeids를 확보하고 고정 baseline의 삭제·기대값 약화를 검사한다.
2. full suite 한 번, lint. 실패하면 불필요한 native/설치 전체 반복을 먼저 하지 않고 실패의 영향집합부터 고친다. 원래 suite 실패를 확인하는 반환 위치를 비싼 downstream 작업보다 앞에 둔다.
3. 최종 후보 same runtime에 최소 실제 transport30 표본. UI/menu/receipt failure가 있으면 전체 성공으로 처리하지 않는다.
4. AC92/RW60/FC64/IR28와 tool/profile/domain의 증거를 기존 native journey에 매핑한다. 별도 동일 동작 반복을 최소화하되 원시 증거의 의미를 바꾸지 않는다.
5. 실제 mutation-after-receipt fault, stdio disconnect, SAVED 이후 resume, raw/restored 관측, 핵심·고급 domain, simulation/animation, consumer를 수행한다.
6. 현재 관련 lock/source 기준100개 표본 전체를 순서대로 기록한다. helper 파일의 일부 변경이 lock 동작에 영향을 주지 않는다는 재사용 주장은 독립 dependency 검토가 있어야 한다. 수집 자체를 가짜로 만들지 않는다.
7. 최종 후보 깨끗한 설치→stdio/native 여정→hash-guarded rollback→제3자 변경 보존→다른 경로 재설치→동일 여정·artifact readback. default는 변하지 않는다.
8. 최종 source/wheel/bundle/patch/runbook/evidence closure가 일치하는 ZIP을 다시 풀어 검증한다. native source checker가 재포장 파일을 native 결과로 읽지 않도록 분리한다.
9. 독립 verifier가 모든 의미 검증과 요구 매핑을 끝내고 짧은 nonce-bound attestation을 발행한다. 그 후 guard만 COMPLETE를 반환한다.

## skip·미실행

필수 case의 skip/xfail/blocked/unsupported는 실패한 최종 조건이다. 원래 suite에서 해당 플랫폼에 맞지 않는 ancillary case가 이미 명시돼 있고 동일 필수 요구의 real native 대체가 있으면 controller scope의 exact nodeid→native case map에 실행 전에 고정한다. 이를 보고 skip은 skip으로 남긴다. 구현자가 실행 후 새 skip map을 만들어 회피하지 않는다.

## 과거 실패·unknown

옛 후보의 실패 로그는 history로 보존한다. 그 로그를 현재 성공 분모에 섞거나 삭제하지 않는다. 현재 후보에 unresolved request/mutation이나 필수 미해결 결함이 있으면 release 불가다. 과거 실패가 독립적으로 격리돼 있으며 현재 후보의 authority/queue/resources에 영향을 주지 않는다는 사실은 verifier가 확인한다. 과거 unknown을 completed로 날조할 필요도, 검증 불가능한 과거 상태를 영원히 현재 후보 자격에 혼합할 필요도 없다.

## 산출물

최종 후보 ZIP, 기준 이후 git patch, source/runtime/execution-input/evidence manifest, actual full-suite collection/outcomes/JUnit, native receipt graph, consumer results, INSTALL.md/ROLLBACK.md, accepted attestation reference와 최종 보고를 납품한다. secret·credential·실행 DB 전체·사용자 문서·설정 backup 원본은 ZIP에 넣지 않는다. 필요한 signed public evidence만 노출한다.

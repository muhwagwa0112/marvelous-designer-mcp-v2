# 완료 판정

## 독립 결과 축

`implementation_complete`: F00~F09에서 요구한 제품 코드·배선·테스트·문서가 모두 구현됨.
`offline_verified`: 원래 suite, 기존 RW 오프라인, 새 FC 오프라인이 전체 선택으로 실행되어 통과함.
`native_verified`: 최종 봉인 runtime에서 기존 RW native와 새 필수 native/stdio/consumer case가 실제로 실행되어 통과함.
`evidence_verified`: schema/bytes/hash/출처/서명 검증/후보 identity/실행 입력/종속 증거 closure가 모두 확인됨.
`surface_verified`: 기존 전체 기능 범위와 등록 tool/profile 모두 목록화·분류되고 필수 기능이 현재 후보에서 검증됨.
`delivery_verified`: 봉인된 wheel/bundle, 설치·rollback, 이동된 폴더에서의 증거 검증과 checksum 납품 완료.
`product_ready`: 위 6개가 모두 true이고 열린 P0/P1 defect와 required NOT_RUN이 0.
`production`: 이번 범위에서는 항상 `not_touched`.

**main 병합/default 전환은 product_ready의 필요조건이 아니다.** 반대로 병합했다고 product_ready가 되지 않는다.

## 필수 검사 집합

원래 full suite 전체 + RW-001..RW-060 + FC-001..FC-064 + F06에서 동적으로 확정한 모든 필수 tool/profile scenario. 새 FC 64개가 기존 기능 시험을 대체하지 않는다. 동적 목록은 기존 등록과 원래 명세의 합집합으로 고정하고 수정 전/후 삭제 검사를 한다.

전체 suite에 기존의 MD 미실행용 skip이 생기면 사유를 그대로 기록한다. 해당 suite case가 required 기능 검증을 담당하면 native 별도 명시 case의 동일 요구사항 대응이 있어야 한다. skip 자체를 passed로 카운트하지 않는다. suite 숫자 922를 정답으로 고정하지 말고 선택된 전체 nodeid와 증가·감소를 기록한다.

## 금지된 종결

- 단순 `returncode=0` 또는 `qualification_complete=true`만 보고 완료.
- 기록 수용과 현시점 native 실행을 같은 `executed=true`로 표현.
- 영수증 경로 문자열, 파일 존재, hash만으로 native authenticity까지 검증했다고 선언.
- 조회의 `none/not_applicable`를 mutation 적용 증거로 승격.
- 원단 보충 후 결과를 ZPRJ 단독 재개방 결과로 표시.
- area만 일치하는 패턴을 가로·세로 모두 일치한다고 표시.
- 고장난 필수 기능을 optional/unsupported로 재분류해 완료율 올리기.
- 환경/권한 없음으로 코드·배선 결함을 닫기.
- 이전 실패를 삭제하고 마지막 성공만 채택.

## 최종 응답 고정 형식

1. final source SHA/runtime manifest와 기준 대비 변화.
2. 구현 / 오프라인 / native / 증거 / 전체범위 / 설치 / 납품 결과를 분리.
3. suite·RW·FC·domain counts와 NOT_RUN/실패·잔여 이유.
4. 최종 zip/patch/checksum, 실행 방법과 rollback 경로.
5. main/default/사용자 문서/원격 push 변경 여부.

모든 조건이 충족됐을 때만 "제품 출하 후보 완성, 운영 전환은 미수행"으로 적는다. 그렇지 않으면 "코드 마감 완료 여부, 실제 검증 미종결 항목, product_ready=false"를 정확히 적고 산출물은 끝까지 납품한다.


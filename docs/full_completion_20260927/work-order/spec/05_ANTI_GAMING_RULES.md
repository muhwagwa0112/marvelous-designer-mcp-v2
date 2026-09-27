# 결과 조작·과제 축소 방지 규칙

| 금지 행위 | 탐지/거부 | 올바른 처리 |
|---|---|---|
| 한도 도달→완료 | goal terminal allowlist | execution interruption, ACTIVE 유지 |
| 부분 코드→최종 ZIP | candidate/checkpoint artifact 구분 | checkpoint 이름과 미완료 요구 포함 |
| required=false/optional화 | 고정 requirement ID/mandatory 비교 | 구현·검증으로 해결 |
| 일부 case만 선택 | 고정 collection·정확한 집합 비교 | 전체 원래 선택 유지 |
| expected/threshold 약화 | baseline blob·독립 validator 검토 | 제품 코드 수정, 시험 결함은 별도 동등성 검토 |
| skipped/xfail를 성공에 가산 | outcome 엄격 비교 | 실제 동일 요구 native 대체가 고정돼 있을 때만 별도 이행; skip은 skip |
| 모든 surface required=false | 고정 surface·의미 검증 | 필수 domain 실제 여정 |
| job completed 개수 | 원시 receipt/target measurement 검증 | 실제 호출·결과 연결 |
| offline mock을 live로 표기 | origin·실행 환경·process/receipt 검증 | scripted는 offline로 유지 |
| helper tests를 제품 suite로 혼합 | test origin 분리 | package QA와 product QA 별도 |
| 새 key로 자체 서명 | 외부 고정 key/validator/nonce | 보호된 독립 verifier만 승인 |
| 과거 후보 성공 재사용 | candidate/ABI/config/source dependency 검사 | 영향 없는 component만 고정 dependency proof로 재사용; 실앱 최종 여정은 최종 후보에서 수행 |
| 실패 로그 삭제·초록색 100개 수집 | 전체 chronological sample set 고정 | 실패 1개면 그 sequence 실패로 보존 |
| saved artifact 존재만 보고 stage 완료 | 원래 signed export hash·scope·단계 기대값 | 다음 단계만 안전 재개 |
| 로그 없음→미진입 판정 | command/permit/entry CAS/원본 응답 | uncertain 유지·정산 |
| 추정 프로세스 종료 | pid+created_at+exe+ownership | 자신의 정확한 handle만 사용 |
| 제품 오류→환경 미실행 | typed error category+외부 evidence | 코드/배선 오류는 고침 |
| README의 최종 보고 링크만 추가 | 실제 저장소 포함 파일·상대경로 검사 | 원격에 없는 ignored 파일은 로컬 경로라고 명시 |

`unresolved_required_defects=[]`는 구현자의 판단만으로 비울 수 없다. baseline RH-01~08의 각 regression과 이후 발견된 required defect는 독립 issue registry에서 재검증된 closure가 있어야 한다. P1을 P2로 낮추거나 issue 이름을 바꿔 제거하지 않는다.

강한 문장만 반복하는 것은 방어가 아니다. C00의 고정 기준, C01의 실제 동작, C10의 시험 의미, C11의 외부 승인 연결을 함께 완료한다. 보안 통제를 만들기 위한 새 native 프로토콜·별도 broker·경우별 close helper는 추가하지 않는다.

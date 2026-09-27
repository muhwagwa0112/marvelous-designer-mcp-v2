# C06–C08 — 미완성 핵심 기능의 종결

아래 수치들은 이 최종 검증 fixture를 위한 **작업 설계값**이다. MD의 공식 품질 보증이나 모든 의복에 대한 보증이 아니다. 원래 고정 요구가 더 엄격하면 그 요구를 유지한다. 구현자가 실패 결과를 본 뒤 임계값을 높일 수 없다. 실제 관측이 불가능한 항목은 통과로 처리하지 않는다.

## C06 시뮬레이션

입력은 C05의 실제 로드된 avatar/pose와 native sewing이 있는 간단한 의복이다. 중력·단위·particle distance·solver 설정을 실행 전에 fixed recipe로 저장한다. 실제 solver 시작→progress→정지의 lifecycle과 결과 geometry를 관측한다.

정적 settling 평가: 실제 solver timestep을 확인해 시간축을 기록하고 마지막1초 구간 최소30 native 관측 표본을 사용한다. 첫 제안 fixed threshold는 median vertex speed≤5mm/s, 95 percentile≤20mm/s다. 시간 간격을 알 수 없으면 속도를 계산하지 않는다. vertex correspondence가 안정되지 않으면 nearest-point만으로 같은 정점이라고 추측하지 말고 안정 ID 또는 동일 topology mapping을 구현한다.

관통 평가는 실제 avatar mesh와 native cloth mesh를 같은 단위·좌표계로 정규화한 뒤 signed distance/충돌 관측을 이용한다. 테스트 fixture 기본 허용치는 99 percentile penetration depth≤3mm, maximum≤10mm다. 표면 방향/폐곡면 조건이 부적절하면 signed distance의 가정을 명시하고 유효한 관측기로 교체한다. 데이터가 없으면 0을 넣지 않는다. native frame 전체의 finite 좌표·정점수·시간 순서를 검증한다.

`fixed_steps_completed` true, API return true, bounding box 변화만으로 settling·collision 성공을 선언하지 않는다. 관측기를 먼저 완성한 뒤 해당 fixture의 최종 물리 기준을 통과시킨다. 필요한 경우 simulation algorithm/배치/solver recipe를 수정하고 새 recipe hash로 재검증한다. 임계값 완화는 금지한다.

## C07 애니메이션

실제 import된 motion/초기pose의 asset hash, skeleton/clip identity와 native load readback을 확보한다. 생성한 BVH의 파일 문법 검사는 입력 준비일 뿐 실제 motion import가 아니다.

기준 clip은 2초/30fps의 간단한 연속 동작, endpoint 포함61프레임이다. SDK가 다른 샘플 정책을 사용하면 실제 frame/time map을 기록하고 0~2초 요구와 대응한다. frame IDs·timestamp는 엄격히 증가해야 하며, 중복·누락·NaN을 통과시키지 않는다. static artifact를 61개 복사해 animation으로 만들지 않는다.

record start/armed/sampling/stop requested/stop settled/cache ready를 분리한다. `SetAnimationRecording`의 void 반환이나 UI toggle만으로 stopped/cache-ready를 선언하지 않는다. stop 이후 새 프레임이 더 추가되지 않는 관측과 실제 저장 cache/frame 범위를 연결한다. 회피용 sleep 증가 대신 관측 가능한 종료 조건을 구현한다.

continuity는 실제 동일 vertex/골격 target correspondence에서 계산한다. 이 단순 clip의 frame-to-frame99 percentile displacement≤100mm, maximum≤300mm를 기본 fixed gate로 사용하고 avatar의 실제 이동량과 따로 기록한다. 전체 motion이 원래 큰 이동을 포함하면 작은 정해진 fixture clip을 사용한다. 기준 변경으로 실패를 지우지 않는다. idle record와 실제 recording을 구분한다.

## C08 트림·그래픽·스티치·리토폴로지

각 기능은 실제 create/apply→persistent object identity/parameter readback→save/reopen을 수행한다. UI pixel change는 semantic proof가 아니다. menu count·함수 discovery·copy/mesh-type 변경도 적용 성공이 아니다.

리토폴로지는 실제 native applied mesh의 topology와 대응을 관측해야 한다. 자체 garment의 before/after vertex/edge/face connectivity, target topology 설정, 경계·UV/material 연결, export→consumer 결과를 기록한다. 단순 정점 개수만 측정하지 않는다. 검증 fixture 목표는 단순 garment의 quad ratio≥0.9, degenerate face0, 미의도 non-manifold edge0이다. 원래 API가 triangle export로 변환하면 quad 검사 위치를 native applied topology에 두고 triangulation 후 결과와 대응한다.

경로 우선순위는 공식 SDK의 현재 실제 runtime 지원 → 기존 reviewed UI와 실제 semantic observer → 기존 MD export의 대상 대응 관측이다. 없다면 필요한 observer/adapter를 구현·검증한다. 외부 일반 리토폴로지로 바꿔 놓고 MD native retopology가 동작했다고 주장하지 않는다. 진짜 제품/API 한계가 남으면 원래 목표는 미완료이며 이 기능을 조용히 optional로 바꿀 수 없다.

외부 CONNECT/AI/GoZ/REST는 원래 조건부인 부분만 고정 적용성대로 처리한다. 허가되지 않은 업로드나 credential 자동 입력으로 검증을 강행하지 않는다. "조건부 native 미실행"과 "외부 기능 실제 성공"은 서로 다른 결과다.

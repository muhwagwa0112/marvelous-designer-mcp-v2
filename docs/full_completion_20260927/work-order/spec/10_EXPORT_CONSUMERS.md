# C09 — 실제 산출물과 소비툴

실제 MD가 출력한 ZPRJ·geometry(OBJ/FBX)·USD/cache/animation을 원래 요구 형식대로 검증한다. 테스트 helper가 별도로 만든 OBJ/USDA는 파서 단위시험에만 사용한다. 성공 artifact의 producer request_id·native export receipt·sha256·size·path·candidate identity를 consumer 입력까지 그대로 연결한다.

Blender/OpenUSD 등 이미 허용된 설치를 발견하고 exe/version/hash를 기록한다. 잠긴 의존성은 불필요하게 업그레이드하지 않는다. 특정 consumer 부재는 설치·대체 가능한 공식 지원 경로를 먼저 확인한다. 임의 라이선스 설치나 대규모 다운로드는 수행하지 않는다.

검증 항목: 단위(mm↔m), up axis, 좌우 handedness, object/mesh/pattern 대응, vertex/face-corner 인덱스, UV seam, material slot과 texture 상대 경로, 0~2초 시간축·61 endpoint-inclusive frame의 실제 매핑, bone/clip 또는 cloth cache 의미, finite 좌표, 실제 목표물의 존재와 변화. 서로 다른 importer의 index reorder는 안정적인 face-corner/object correspondence로 처리하고 숫자 전체가 같아야 한다고 잘못 제한하지 않는다.

ZPRJ raw reimport는 그 파일이 실제 전달한 카탈로그를 먼저 기록한다. sidecar 복원은 별도 단계이며 ZPRJ 자체 보존 증거로 합치지 않는다. 사용자의 원본 asset을 export overwrite하지 않는다.

consumer 보고서는 file-exists=true가 아니라 실제 process invocation, exit code, native/consumer 측정값, artifact SHA를 포함한다. 열기는 성공했으나 geometry·단위·프레임이 틀리면 실패다.

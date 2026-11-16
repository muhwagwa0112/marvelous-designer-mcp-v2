# 최종 OBJ의 UV pair 작업량 수정안

`proposals/output_quality_uv_index.patch`는 고정 HEAD `137431e7`의 `output_quality.py::mesh_metrics()` UV pair 부분만 바꾸는 **미적용 patch**다. `evaluate_output()`이나 profile schema는 바꾸지 않는다.

기존 코드는 모든 UV triangle pair의 실제 공간적 관계를 보기 전에 `len(triangles) ** 2 > 1_000_000`이면 네 UV metric을 unavailable로 만든다. 이 때문에 1,000 triangle을 넘는 최종 OBJ가 조기 거절된다. 제안은 기존 `garment_uv_rest._TriangleIndex`를 재사용해 실제 후보 쌍만 계산한다.

| 항목 | 보존하는 의미 |
|---|---|
| overlap | 실제 AABB가 겹치는 triangle에 기존 `_intersection_area(a,b)>0` 적용 |
| padding | 현재 domain/inter-chart padding 상한만큼 AABB를 확장해 조회하고, 서로 다른 chart에는 기존 9개 `_segment_distance`의 최솟값 적용 |
| exclusions | 같은 original face, 기존 exact intentional stack allowlist를 그대로 제외 |
| indexing | 원본 triangle/face/UV corner를 유지하며 subset sampling이나 downsampling을 하지 않음 |
| finite work | 실제 predicate 후보 `max_work` 기본 1,000,000회. 기존 index의 누적 node/leaf 비교도 1,000,000회, index triangle 최대 250,000개 |
| budget failure | 기존 exception→UV metric unavailable 처리. 작업 미완료를 overlap 0 또는 품질 통과로 바꾸지 않음 |

padding 후보가 빠지지 않는 이유는 현재 padding이 이미 전체 최소값의 상한이기 때문이다. 이보다 더 가까운 두 triangle은 각 좌표축의 AABB 간격도 현재 padding 이하이므로 확장된 bbox 조회에 포함된다. 이후 padding이 줄어도 더 먼 pair는 결과를 줄일 수 없다. 현재 padding이 0 이하이면 inter-chart의 비음수 거리로 개선될 수 없으므로 overlap bbox만 필요하다. chart가 하나뿐인 경우에도 원래 inter-chart gap 계산은 없으므로 overlap bbox만 조회한다.

상위 통합자가 수행할 직접 순수 계산 확인은 두 범위면 충분하다. 첫째, 작은 두-chart mesh에서 기존 구현과 네 UV metric(`uv_density_min/max`, `uv_padding_min`, `uv_overlap_pairs`)의 동일성을 확인한다. 둘째, 연결된 UV grid의 1,000개 초과 triangle에서 미리 정한 실제 값으로 계산이 끝나는지 확인한다. 중첩·공유 edge·떨어진 chart가 첫 사례에 포함되면 exact predicate와 padding 누락을 직접 겨냥한다. 전체 benchmark나 회귀 실행을 추가하지 않는다.

이 담당자는 patch만 작성했으며 계산 사례·문법 확인·MD를 실행하지 않았다. 수치 코드의 검증은 실제 MD build qualification을 의미하지 않는다.

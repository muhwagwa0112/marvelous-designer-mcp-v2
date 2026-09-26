# 실행 명령과 최종 납품

## 이 패키지 도구

```powershell
python scripts/verify_package.py
python scripts/preflight_repo.py --repo <관측된 저장소> --output <자체 run>/preflight.json
python scripts/repro_native_evidence.py --source source_snapshots/native_cases_d85605c.py --output <자체 run>/baseline-repro.json
python -B -m unittest discover -s tests -v
```

snapshot 재현은 이미 결함이 확인된 기준 파일을 사용하므로 exit 1이 기대값이다. 수정 후 native 통합시험의 대체재가 아니며 AST 함수가 새로운 helper를 쓰게 되면 이 도구를 억지로 수정해 제품 검증으로 사용하지 않는다.

## 보고서 형식·파일 무결성 보조 검사

```powershell
python scripts/validate_final_report.py <FINAL_REPORT.json> --evidence-root <납품 root> --require-ready
```

이 보조 도구는 중복·타입·case 집합·누락 evidence·상대경로·파일 size/SHA-256 및 완료 주장 간의 모순만 검사한다. native 서명/관측 사실/도메인 기능 성공을 인증하지 않는다. 출력의 `product_completion_certified=false`는 항상 유지한다. `--require-ready`에서 NOT_READY는 exit 2, 구조/파일 오류는 exit 1이다. F01/F03/F06의 실제 제품 verifier를 통과시키는 명령의 대체재가 아니다.

완료 보고에서 task implementation은 `IMPLEMENTED`, verification은 `PASS`를 쓰고 `evidence`는 `{path,sha256,size}` 객체 배열을 쓴다. run/source/runtime/case의 추가 binding과 서명 결과는 05 문서의 제품 evidence index에 포함한다. 이 보조 검사는 개인 PC에서 아직 변동 중인 파일의 경쟁 공격까지 방어하는 실시간 보안 경계가 아니다. 원본 호스트의 제품 검증기는 05의 핸들·scope·서명 검증 계약을 따른다.

## 저장소에서 구현 후 사용할 명령 계약

아래 `final_closeout.py`는 이번 F09가 **새로 구현할** 저장소 CLI 이름이다. 감사 당시 존재하던 명령이라고 주장하지 않는다. 이 패키지에는 해당 실제 native 실행기가 들어 있지 않다.

```powershell
uv sync --frozen --extra dev --extra usd
uv run pytest -q
uv run ruff check .
uv run python scripts/final_closeout.py inventory --output-root <자체 run>
uv run python scripts/final_closeout.py seal --output-root <자체 run>
uv run python scripts/final_closeout.py qualify --output-root <자체 run> --execute-owned-native
uv run python scripts/final_closeout.py package --output-root <자체 run>
```

각 단계는 명령 결과와 다음 단계의 입력 manifest를 남긴다. `qualify`는 MD 미사용 환경에서 자동으로 dry-run 성공으로 바뀌지 않는다. 입력 검증 실패/미실행/시험 실패에는 서로 다른 nonzero exit를 반환한다. final run을 local branch에 commit하고 stage별 source SHA를 기록한다. `git push`는 수행하지 않는다.

## 납품물

- 수정된 source patch와 로컬 commit ID.
- 잠긴 wheel + plugin bundle + 후보 deployment 생성 절차 및 경로 이동 가능한 설치 ZIP.
- SOURCE_MANIFEST / RUNTIME_MANIFEST / EXECUTION_INPUT_MANIFEST / EVIDENCE_INDEX.
- 원래 full suite, RW60, FC64, required surface scenario의 raw 결과와 재시도 이력.
- FINAL_REPORT.json/.md, UPDATED_README, residuals와 rollback receipt.
- manifest와 SHA256SUMS, 깨끗한 디렉터리 재검증 로그.

변경된 제품 코드가 없는 작업지시 ZIP과 수정된 제품 ZIP을 이름과 설명으로 명확히 구분한다. 사용자에게는 최종 결과와 구체적인 미종결 이유를 함께 반환한다.


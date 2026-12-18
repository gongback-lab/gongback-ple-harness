# gongback-ple-harness

Kaggle 「Google - Agent Harness on Physical-Engineering's Last Exam」 제출용
에이전트 하네스 골격입니다. Docker 없이도 serve 프로토콜과 하네스 루프를
검증할 수 있도록 **모의 평가기(mock protocol v1 evaluator)** 와 단위 테스트를
함께 담았습니다.

- `submission.yaml` — `name: gongback-ple-harness`,
  `model_api: google-cloud/gemini-4-hydrogen`, 공식 `install`/`serve` 계약
  (`{src}` 플레이스홀더, `/opt/harness/venv` 사용, Node/npm 불필요)
- `LICENSE` — Apache-2.0
- `requirements.txt` — `openai==3.72.0`, `websockets==15.0.1`
- `serve.py` — `taskbridge.run(harness.solve)` 엔트리포인트
- `taskbridge.py` — 공식 샘플의 프로토콜 구현을 그대로 vendoring:
  - WebSocket 서버, 요청 다중화(동시 8개), `cancel` 수신 시 10초 창 안의
    `done` 전송, `log`/`usage` 단방향 메시지
  - `exec` / `read_file` / `write_file`(4 MiB 청크 + `append`로 10 MB 초과
    파일 분할) / `http`(과제 MCP 서버 전용)
  - Streamable-HTTP `MCPClient`(JSON·SSE 응답 파싱, 세션 헤더 유지)
- `harness.py` — 오케스트레이터 (아래 참조)
- `prompts/` — 공통 엔지니어링 검증 규칙(`common.md`) + 디시플린별 지식팩
  4종(`structural.md`, `civil.md`, `electrical.md`, `mechanical.md`),
  키워드 스코어링으로 디시플린 자동 판별(`detect_discipline`)
- `verify/`
  - `units.py` — 단위·차원 검사기(7개 SI 기본 차원, 단위 레지스트리·접두어,
    차원 방정식 검사, `.harness_claims.json` 클레임 검사)
  - `artifacts.py` — 지시문에서 산출물 경로·형식 체크리스트 추출
    (`submission.zip`, `model.ifc`, `/app/output/`, OOXML 등), 바이트
    검증기, 태스크 컨테이너용 셸 프로브
  - `gates.py` — 프로브 실행 및 실패 항목(`Gap`) 생성, 클레임 파일 읽기
- `tests/mock_eval.py` — 모의 평가기 + 단위 테스트 (아래 참조)

## 하네스 흐름 (`harness.py`)

| 단계 | 예산 | 하는 일 |
|---|---|---|
| **Recon** | 0~10% | 모델 호출 없이 `exec`로 workdir 트리 확인, 지시문에서 산출물 경로·형식 체크리스트 추출, 디시플린 판별 |
| **Plan** | 같은 10% | 공통 규칙 + 디시플린 지식팩 로드, 태스크 MCP 서버 `initialize`/`tools/list`, 큰 카탈로그(수백 개)에서 관련도 상위 24개만 골라 OpenAI 도구로 노출 |
| **Work** | 다음 60% | `bash`/`read_file`/`write_file` + 선택된 MCP 도구로 툴콜 루프. 한 턴의 복수 툴콜은 최대 8개 동시 실행(`Semaphore(8)`). 페이즈 경계 전 wrap-up 호출(`tool_choice="none"`) |
| **Verify** | 마지막 30% | ① 결정적 게이트: 산출물 존재·비어있지 않음·형식 검사(zip `testzip`/목록, IFC4 헤더·스키마·엔티티 수, OOXML 파트, UTF-8 텍스트, 디렉터리 비어있지 않음), `.harness_claims.json` 단위·차원 검사 ② 읽기 전용 검증 에이전트: 실제 파일을 열어 단위/차원·물리 sanity·역산·스키마 대조 후 `PASS` 또는 번호 매긴 갭 목록 |
| **Self-repair** | 최대 2회 | 갭 목록을 작업 대화에 그대로 돌려보내고 고친 뒤 게이트·검증 재실행. 남은 갭은 최종 메시지에 "Unresolved verification items"로 정직하게 기록 |
| **Deadline** | — | 10/60/30 분할, 페이즈 경계 wrap-up, 6시간 과제 기준 마감 20분 전(`SAVE_BEFORE_SEC=1200`) 저장 지점. 짧은 과제는 세이브 여유를 10%로 축소. `cancel` 프레임은 `Session.cancelled`와 경쟁(`asyncio.wait`)해서 모델 호출·툴 실행 중에도 즉시 반환 → `taskbridge`가 `done` 전송 |

모델 호출은 샘플들과 같은 OpenAI 호환 클라이언트(`OPENAI_BASE_URL`/
`OPENAI_API_KEY`, `MODEL_NAME`)를 쓰며, `temperature`는 보내지 않고
Claude 계열이면 프롬프트 캐시 마커를 붙입니다.

## 테스트 실행

```bash
cd work/kaggle-ple/my-harness

# 전체 (단위 + 실제 WebSocket 모의 평가 4종)
uv run python tests/mock_eval.py
# 또는 pytest
uv run python -m pytest tests/mock_eval.py -q

# 특정 테스트만
.venv/bin/python tests/mock_eval.py test_eval_flow_zip_self_repair
```

모의 평가기(`tests/mock_eval.py`)는 Docker 없이 다음을 실제로 검증합니다.

- **스크립트 OpenAI 호환 서버**가 단계별 응답(툴콜/텍스트/`PASS`)을 반환
- **모의 태스크 컨테이너**(임시 디렉터리)가 `exec`(bash 프로세스),
  `read_file`, `write_file`(10 MB 상한·`append` 누적)을 실제 실행
- **모의 MCP 서버**(Streamable HTTP JSON-RPC, 80개 도구 3페이지 페이지네이션,
  SSE 응답)에 하네스가 `http` 요청으로만 접근
- **시나리오**
  1. `test_eval_flow_report_mcp_parallel_claims` — `task` → 동시 `exec`+MCP
     `tools/call` → 병렬 `write_file` → `read_file` → 검증 `PASS` → `done`.
     MCP 카탈로그 80개 중 24개만 노출, 도구 호출 결과가 모델 대화에 반영,
     클레임 차원 검사 통과, `usage`/`log` 프레임 확인, 동시 요청 2개 이상 관측.
  2. `test_eval_flow_zip_self_repair` — 첫 산출물 누락 → 결정적 게이트 실패 →
     검증 갭 → **repair 1회**로 zip 생성 → 재검증 `PASS` → `done`.
  3. `test_eval_cancel_during_model_call` — 모델 호출이 걸린 상태에서 `cancel`
     수신 → 2초 이내 `done`.
  4. `test_eval_cancel_during_exec` — `sleep 30` 실행 중 `cancel` 수신 →
     프로세스 킬, 2초 이내 `done`.
- **단위 테스트**: `verify.units`(차원·변환·방정식·클레임), `verify.artifacts`
  (체크리스트 추출, zip/IFC/OOXML/PDF/텍스트 검증, 실제 셸 프로브),
  `prompts`(4개 지식팩·디시플린 판별), `submission.yaml`(공식 `kit.spec`
  로드 검증), 예산(10/60/30·20분), `taskbridge` 10 MB 쓰기 분할(4 MiB×3).

## 참고 / 남은 작업

- `artifacts/`는 아직 없습니다. 공식 `eval/run.py`로 dev 29과제 산출물을
  만들려면 Docker + Harbor + HF gated 데이터 접근이 필요합니다.
- `kit check`의 Docker 빌드·스모크는 이 환경에서 실행하지 못했고,
  `submission.yaml`은 공식 `kit.spec` 파서로 검증했습니다.
- 지식팩은 1차 골격이며, dev 과제 피드백(실패 유형)에 맞춰 계속 보강하는
  전제입니다.

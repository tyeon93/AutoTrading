# 18 · 에이전트 배정표

총괄은 사용자가 대화하는 기본 에이전트다. 아래 역할은 개발용이며 [운영 연구 AI 01~08](04-ai.md#연구팀)과 별개다. Codex는 `.codex/agents/`의 TOML, Gemini CLI는 `.gemini/agents/`의 같은 이름인 Markdown을 사용한다. 역할 변경 시 두 설정을 함께 대조한다. 공통 지침은 [AGENTS.md](../AGENTS.md)를 따른다.

[Gemini 인계 지침](../GEMINI.md)에 따라 코드 작성만 넘길 때는 Gemini CLI에서 `/implement 작업ID`를 사용한다. 구현 담당은 지정한 코드와 시험을 작성하고 Gemini 메인 세션이 시험을 실행한다. 읽기 전용 QA의 지적을 반영한 후 기존 총괄에게 결과를 넘긴다. 기존 총괄은 통합본을 다시 검증하고 문서와 Git을 관리한다. 두 도구가 같은 파일을 동시에 편집하지 않는다.

| 번호 | 호출 이름 | 책임 | 담당 경로 | 설계 문서 번호 |
|---|---|---|---|---|
| 00 | 총괄 | 범위·계약·통합·인계 | 공용 파일과 통합 시험 | 00·11·12·14~22 |
| 01 | `architect` | 공통 구조와 계약 | backend/core/, backend/contracts/, backend/api/ | 06·07·09 |
| 02 | `data-engineer` | 저장소와 시장 데이터 | backend/database/, backend/market_data/ | 05·07 |
| 03 | `broker-engineer` | 증권사 조회와 계좌 | backend/brokers/, backend/accounts/ | 07·09 |
| 04 | `strategy-engineer` | 종목 선정과 전략 신호 | backend/strategies/ | 03·04 |
| 05 | `risk-engineer` | 위험 한도와 방어 단계 | backend/risk/ | 02·03·06 |
| 06 | `order-engineer` | 주문 상태와 체결 원장 | backend/orders/, backend/portfolio/ | 02·03·07 |
| 07 | `simulation-engineer` | 백테스트와 가상 체결 | backend/simulation/ | 02·03·10 |
| 08 | `ai-engineer` | AI 연구와 리포트 | backend/research/, backend/reports/ | 04·05·13 |
| 09 | `frontend-engineer` | PC 관리센터 | web/ | 08·09 |
| 10 | `mobile-engineer` | 모바일과 앱 알림 | mobile/, backend/notifications/ | 06·08·09 |
| 11 | `system-engineer` | 보안과 시스템 운영 | backend/security/, backend/recovery/, backend/operations/ | 05·06·09 |
| 12 | `qa-reviewer` | 독립 검증과 회귀 리뷰 | 읽기 전용 | 09·10·12 |

## 실행 방법

- 총괄 아래 서브에이전트를 동시에 최대 3개 사용한다. 한 기능이면 구현 담당 1명과 검토 담당 1명으로 충분하다. 하위 에이전트는 추가 위임하지 않는다.
- 시작할 때 의존성·위험·누락 시험은 병렬 검토할 수 있다. 공통 계약은 한 명이 작성한다. CORE-001 통합 후 DB-001, API-001, SEC-001은 서로 다른 파일에서 진행할 수 있다. 독립 QA는 구현 완료본을 검토한다.
- 서브에이전트가 같은 파일·공용 계약·이전 번호를 요청하면 총괄이 순서를 정한다. 각 담당자는 자기 경로와 지정된 테스트에만 쓴다. 명시된 작업 범위가 더 좁으면 그 범위를 우선한다.
- 역할 설정은 업무 지시다. 시스템의 접근 권한을 분리하는 기능은 아니다. 실제 비밀 저장소나 운영 데이터를 개발 프로젝트에 두지 않는다. 사용자 정의 역할을 못 불러오면 같은 역할표를 기본 서브에이전트에 전달한다. 위임 자체가 불가하면 순차 진행하며 독립 QA 미실시를 보고한다.

## 위임 예시

> API-001 · broker-engineer · CORE-001의 통합 계약 사용. backend/brokers/와 tests/unit/brokers/만 수정. 가상 연결 두 곳에서 정상 0원·부분 장애·환경 불일치를 검증한다. 실제 네트워크·인증·주문은 금지한다. 변경 파일과 실행한 명령 및 T01 결과, 남은 문제를 보고한다.

[공식 서브에이전트 문서](https://developers.openai.com/codex/subagents/) · [Worktree 사용법](https://developers.openai.com/codex/app/worktrees/)

# 동시점 노트 통제: interleaved 재생성 결과

2026-11-16(한국 시간). 사용자가 승인한 Writer 120건과 matcher 480건을 완료하고 논문에 반영했다. 크레딧 소진으로 102건에서 중단됐고, 충전 반영 확인 후 남은 18건만 완료했다. 기존 응답을 다시 생성하거나 결과를 골라 제외하지 않았다. Human 평가는 수행하지 않았다.

## 질문과 설계

이전의 notes-present/notes-absent 비교는 서로 다른 날짜에 생성한 보고서를 사용했다. 그 차이를 줄이기 위해 같은 60개 source run(20 task groups × 3 personas)에서 다음 두 조건을 함께 재생성했다.

- task + 저장된 persona-conditioned notes
- task만 (findings 빈 문자열)

직접 프로필과 Planning brief는 두 조건 모두 없다. Messages 슬롯·native Writer prompt·날짜 문자열·temperature 0·8,192-token cap·모델은 동일하고 findings 슬롯만 바뀐다. 노트 제공 조건의 prompt hash는 기존 taskonly 조건과 60/60 일치한다. 노트는 이전에 persona를 보고 생성된 것이므로 신원·주제·사실 정보 등을 포함할 수 있다. 이는 latent preference만 제거/보존하는 실험이 아니다.

120개 job 순서를 seed2026111602로 무작위로 섞어 실행했다. 중단 전 저장본은 노트50/task52, 재개 후는 노트10/task8로 양쪽 구간에 두 조건이 존재한다. 재개할 때 동일한 protocol/input hash를 검증했다. 이 실험은 중단 없는 단일 호출 묶음이라고 주장하지 않는다. 긴 날짜 차이를 줄인 interleaved 재실행이며, billing pause와 provider alias 사용의 한계는 남는다.

## 결과

아래 비율은 원래 source persona 귀속률이다. task-only에는 persona를 입력하지 않으므로 ‘실제 입력된 persona의 복원 정확도’로 해석하지 않는다.

| Matcher / 입력 | 노트 제공 | task만 | 차이 | 보정 98.75% CI |
|---|---:|---:|---:|---:|
| Solar / 기본 8k cap | 40/60 = 66.7% | 21/60 = 35.0% | +31.7%p | [+15.0, +48.3]%p |
| Solar / 첫 5k cap | 38/60 = 63.3% | 26/60 = 43.3% | +20.0%p | [0.0, +40.0]%p |
| Nano / 기본 8k cap | 38/60 = 63.3% | 23/60 = 38.3% | +25.0%p | [+6.7, +43.3]%p |
| Nano / 첫 5k cap | 37/60 = 61.7% | 22/60 = 36.7% | +25.0%p | [+10.0, +40.0]%p |

Writer는 `google_genai:gemini-3.6-flash`, matcher는 `solar-pro4-260806`와 `gpt-5.4-nano-2026-03-17`이다. 실제 반환 모델명을 600건 모두 검증했다. 기존과 같은 system/tool prompt와 source-run별 hard-negative 후보 및 순서를 유지했다. 기본/5k view는 같은 보고서의 다른 excerpt이며 독립 표본이 아니다.

20개 task group을 단위로 paired bootstrap 10,000회(seed2026111602)를 수행했다. 실행 전에 정한 네 matcher/view 비교에 Bonferroni 보정 98.75% CI를 적용했다. 기존 초기 notes-removal 두 비교의 97.5%와 다르다. 95% CI도 analysis.json에 보존했지만 보정 전 결과로 유리하게 대체하지 않았다.

## 해석

- 기본 view에서는 두 matcher 모두 보정 CI가 양수다. 이전과 다른 시점에 생성된 기준 보고서를 재사용하지 않아도 노트 제공 효과가 관찰됐다.
- 5k cap에서도 점 추정 방향은 모두 양수다. Nano의 보정 CI는 양수지만 Solar는 0에 닿는다. ‘모든 matcher와 모든 길이에서 보정 후 확인됐다’고 쓰지 않는다.
- 결과는 저장된 notes payload가 attribution에 더하는 효과다. 선호·신원·사실 근거가 함께 달라지므로 실제 선호 충족, 보고서 품질, 특정 선호 특징의 인과적 보존을 증명하지 않는다.
- 이 재실행은 직접 프로필이 없는 비교에만 해당한다. 프로필이 있을 때의 notes-removal 비교는 여전히 과거/신규 batch를 비교한다. 다른 Writer/agent architecture에 일반화되는지 검증하지 않았다.

## 품질·실행 기록

- Writer 성공120, Solar 성공240, Nano 성공240: 성공 응답600건. Writer 시도143건, matcher 시도480건이다.
- Writer 오류23건을 로그에 유지했다. 20건은 상세 메시지/코드로 402를 확인했고, 최초 3건은 wrapper 예외만 기록돼 상세 원인을 단독 확인할 수 없다. Gemini 선불 소진 오류를 확인해 중단한 뒤 충전 반영을 기다렸다. Matcher 오류는0건이다.
- Writer의 source-run/condition별 성공은 정확히 한 건씩이므로 저장된 102건을 덮어쓰거나 중복 생성한 성공 기록이 없다.
- 보고서120개 모두 nonempty, 500자 미만0개. 출력 제한: 노트35/60, task3/60. 총38건 모두 분석에 유지했다.
- 5,000자 미만은 노트1/task4, 총5건이다. common-prefix cap은 최대 길이만 같게 하며 실제 길이·완결성·사실 품질은 같게 만들지 않는다.
- 기존 prompt hash, 새 보고서/요청 hash, 모델 snapshot, 후보 순서, frozen protocol을 검증했다. 분석은 모든60개 짝을 요구하며 부분 코호트는 논문에 사용하지 않았다.
- 독립 에이전트가 네 차이와 98.75% CI를 재계산하고 480개 응답 결합과 원고를 확인했으며 최종 substantive finding은 없었다. 리뷰는 API 호출이나 human annotation이 아니다.

## 사용량·비용

성공 응답 usage 기준:

| 구분 | 입력 토큰 | 출력 토큰 |
|---|---:|---:|
| Writer | 1,512,396 | 805,433 |
| Solar | 1,656,156 | 39,316 |
| Nano | 1,568,988 | 30,104 |

표준 단가 기준 동시점 실험 전체 추정은 **USD5.05012435**(중단 전102건 포함), 충전 후 정상 재개 이후 추가분은 약USD1.5584다. 실패 요청의 청구, 캐시 할인, 크레딧, 세금은 확인하지 않았다. 가격 근거는 [Google](https://aistudio.google.com/docs/pricing#gemini-3.6-flash), [Upstage](https://www.upstage.ai/pricing/api), [OpenAI](https://openai.com/index/introducing-gpt-5-4-mini-and-nano/)이며 이 세션 앞 단계에서 확인한 각각 입력/출력 0.75/3.75, 0.30/1.20, 0.20/1.25 USD per1M을 유지했다.

## 원고 변경

- 서론: 장기적 개인화 평가 목표 → 이번 attribution의 의미·입력 의존성 점검으로 연결했다. utility proxy 타당성을 이미 입증했다는 표현은 사용하지 않았다.
- Setup/Results: interleaved 재생성, billing interruption, 네 보정 CI, 신규 두 조건 표 행을 추가했다. 초기 mixed-batch 결과도 표와 요약을 유지했다.
- Discussion/Conclusion: 기본 view의 두 matcher 결과와 Solar capped-view 경계 결과를 함께 기술했다.
- 후속 연구: goal/constraint/explanation-depth 전달 개입을 retrieval과 independently validated preference satisfaction/factual quality로 평가하는 방향을 구분했다. 미실행 연구를 완료된 기여로 제시하지 않았다.
- Limitations: single Writer, 원래20 task groups, profile-present timing, factual-evidence removal, cap에 따른 불확실성을 남겼다.
- 원래 abstract·수치 macros·인용 집합·표/그림은 보존했다. 반복 설명을 줄여 최종10페이지를 유지했다.

최종 PDF: `paper_kaia/main.pdf`. 결과: `analysis.json`. 새 수치: `paper_kaia/notes_samebatch_macros.tex`. 변경 전 PDF/source는 `work/kaia-nohuman-followup-20261116/before_samebatch/`에 보존했다. 로컬 반영만 수행했으며 업로드·커밋·푸시는 하지 않았다.

## 검증/재개 명령

```sh
python -m pytest tests/test_notes_samebatch.py tests/test_notes_nano_replication.py tests/test_notes_removal_execution.py tests/test_analyze_notes_removal.py tests/test_kaia_nohuman_followup.py tests/test_candidate_protocol.py -q
python -m scripts.notes_samebatch
```

관련 테스트22개 통과. cached-only tectonic 빌드 성공, Overfull/undefined reference 없음. 서론, 결과/표, Discussion/한계를 렌더링 확인했다. 기존 analysis.json은 exclusive write로 보존되므로 `--analyze`를 다시 실행하면 원본을 검증·계산한 뒤 덮어쓰기 단계에서 중단한다.

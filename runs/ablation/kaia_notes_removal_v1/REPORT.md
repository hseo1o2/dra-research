# KAIA 노트 제거 보완 실험 — 실제 API 결과

후속 업데이트: Nano로 기본/5,000자 평가 240회를 추가 완료했다. 방향은 같지만 보정 후 통계적 확실성이 matcher에 따라 달랐다. 최신 통합 해석은 [Nano 재평가 결과](nano_replication_v1/REPORT.md)를 참조한다. 아래는 최초 Solar 단계 기록이다.

사용자의 명시적 API 실행 승인에 따라 2026-11-16(한국 시간)에 수행했다. Human 평가는 수행하지 않았다.

## 설계

기존 seed-0 60개 대상(20개 질의 그룹 × 3개 persona)의 네 입력 조합을 비교했다. 두 notes-present 조건은 기존 결과를 재사용하고, 두 notes-absent 조건만 새로 생성했다. 모든 비교에서 brief는 동일한 empty brief이며 task·prompt template·날짜·Writer 설정·후보군과 순서를 유지했다. 원래 Writer prompt 120건을 해시까지 재구성하여 검증했다.

- Writer: Gemini 3.6 Flash, temperature 0, 최대 출력 8,192 토큰.
- Matcher: pinned `solar-pro4-260806`, 기존과 같은 system prompt·tool schema·후보 순서.
- 기본 입력: 기존 serializer의 8,000자 cap. 통제: 앞 5,000자 cap. 실제 serializer는 긴 보고서에 대해 prefix를 반환한다.
- task-alone 조건은 persona를 받지 않으므로 아래 값은 conditioning-persona accuracy가 아니라 **원래 source persona로 귀속된 비율**이다. 후보 구성·task만으로 발생하는 기준을 측정한다.
- profile+notes 기준은 `nobrief`(46/60)이며 own brief까지 포함하는 `full_control`(49/60)이 아니다.

## 결과

| Writer 입력 | 기본 입력: 원래 persona 귀속 | 앞 5,000자 cap |
|---|---:|---:|
| 프로필 + 노트 (기존) | 46/60 = 76.7% | 46/60 = 76.7% |
| 노트만 (task 포함, 기존) | 41/60 = 68.3% | 36/60 = 60.0% |
| 프로필만 (task 포함, 신규) | 50/60 = 83.3% | 48/60 = 80.0% |
| task만 (신규) | 21/60 = 35.0% | 24/60 = 40.0% |

| 사전에 정한 보완 비교 | 기본 입력 차이, 보정 97.5% CI | 앞 5,000자 cap 차이, 보정 97.5% CI |
|---|---:|---:|
| 프로필이 있을 때 노트 제거: 프로필만 − 프로필+노트 | +6.7%p [−3.3, +18.3] | +3.3%p [−5.0, +11.7] |
| 프로필이 없을 때 노트 제공: 노트만 − task만 | +33.3%p [+18.3, +48.3] | +20.0%p [+5.0, +35.0] |

20개 task group 전체를 단위로 10,000회 paired bootstrap(seed 20261116)을 수행했다. 기본/통제 입력 각각 동일한 두 비교에 대해 Bonferroni 보정 97.5% CI를 계산했다. 두 view를 합쳐 새로운 네 가설 확인적 분석으로 주장하지 않았다. 기존 H1–H3의 사전 가설 집합과는 별도 보완 분석이다. 통제 view 추가 결정은 pooled 결과 분석 전에 protocol_prefix5000_amendment.json에 기록했다.

## 해석

프로필을 직접 제공하지 않을 때 persona-conditioned notes는 task-alone 기준보다 원래 persona 귀속을 높였다. 이 차이는 공통 최대 5,000자 입력에서도 양수였다. 기존의 ‘노트+task로도 chance보다 높다’에서 한 단계 더 나아가 task-only baseline과 직접 비교한 근거다.

프로필만으로도 높은 attribution이 가능했다. 그러나 노트 제거의 차이 CI가 0을 포함하므로 ‘노트는 효과가 없다’, ‘두 조건은 동등하다’, ‘노트 제거가 개선한다’고 결론내리지 않는다. 노트 제거는 사실 근거도 제거하므로 이 결과로 노트의 실용적 불필요성이나 보고서 품질·선호 만족도를 주장할 수 없다.

## 실행·검증

- 생성 120회, matcher 평가 240회(기본 120 + prefix 120), 추론 시도/성공 모두 360회. API 오류·재시도 0회. 검색 호출 0회.
- 두 초기 점검 사례도 전체 결과에 포함했으며 추가로 생성하지 않았다.
- 120개 신규 보고서 모두 nonempty, 500자 미만 보고서 0개. 출력 cap: 프로필만 3/60, task만 4/60. 7개 모두 유지했다.
- 5,000자보다 짧은 신규 보고서는 7개(최소 3,643자). 길이 통제는 공통 최대 길이이며 실제 길이를 같게 만든 것은 아니다.
- 실제 반환된 Writer/matcher 모델명, Writer 입력 해시, report 해시, matcher prompt 해시, 후보 순서와 참조 데이터 해시를 검증했다. 기존 기본/prefix matcher prompt 길이도 240건 검증했다.
- 코드 및 과학적 해석을 별도 에이전트가 원본과 재계산해 리뷰했으며 최종 substantive finding은 없었다. 리뷰어는 API 실행이나 annotation에 참여하지 않았다.
- 관련 테스트 16개 통과. 최종 PDF는 10페이지, Overfull box 및 undefined-reference 없음. 첫 페이지, 신규 결과/표와 한계 부분을 렌더링 확인했다.

## 사용량·비용

Writer 입력 232,318 토큰 / 출력(추론 포함) 716,766 토큰. Matcher 입력 1,612,299 토큰 / 출력 38,750 토큰. API 응답 usage에 공식 표준 단가를 적용한 추정 합계는 **USD 3.3923**이다. 실제 청구서·크레딧·캐시 할인·세금은 확인하지 않았다.

단가는 2026-11-16 확인한 [Google 공식 가격](https://aistudio.google.com/docs/pricing#gemini-3.6-flash)(입력 0.75 / 출력 3.75 USD per 1M)과 [Upstage 공식 가격](https://www.upstage.ai/pricing/api)(입력 0.30 / 출력 1.20 USD per 1M)을 사용했다. 자세한 기록은 pricing_sources.json 및 api_events.jsonl이다. 두 분석 JSON의 호출 수와 비용은 view별 비용이 아니라 전체 실행의 누계다.

## 원고 반영

`paper_kaia/main.tex`의 Setup에 보완 설계를 추가하고, Results의 Writing-input 표에 신규 두 조건을 추가했다. 기본/prefix 두 비교와 보정 CI를 본문에 기재했다. Discussion에 profile-only attribution과 연구 근거의 필요성을 구분하고, Limitations에 근거 제거·실행 시점·primary Writer/matcher만 검증한 범위를 명시했다. 원래 abstract·기존 결과 macros·인용 문헌 집합은 유지했다. Related Work와 반복 설명을 줄여 10페이지를 유지했다.

최종 PDF: `paper_kaia/main.pdf`. 신규 숫자는 `paper_kaia/notes_removal_macros.tex`에 별도 생성되어 기존 결과와 구분된다. 소스/결과는 로컬에 반영했으며 업로드·커밋·푸시는 하지 않았다.

## 재검증

분석은 API 없이 다음과 같이 실행할 수 있다(기존 analysis 출력은 보존하므로 동일 파일이 있으면 덮어쓰지 않고 중단한다).

```sh
python -m scripts.analyze_notes_removal
python -m scripts.analyze_notes_removal --prefix5000
python -m pytest tests/test_notes_removal_execution.py tests/test_analyze_notes_removal.py tests/test_kaia_nohuman_followup.py tests/test_candidate_protocol.py -q
```

실행기는 이미 존재하는 응답을 해시로 확인한 후 재사용한다. 비용 제한은 추정액 기준의 중단 임계값이며 병렬 in-flight 호출까지 취소하는 엄격한 청구 상한은 아니다. 이번 비용은 설정한 USD 28 임계값보다 낮다.

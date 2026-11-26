# 노트 제거 결과의 두 번째 matcher 재평가

2026-11-16(한국 시간), 사용자의 명시적 승인으로 기존 신규 보고서 120개를 GPT-5.4-nano-2026-03-17로 재평가했다. 기본 8,000자 cap과 앞 5,000자 cap을 모두 평가했다. **240회 평가가 모두 성공했고, 새 보고서 생성·검색·human 평가는 0회**다.

## 설계와 검증

- 기존 Writer 보고서·정답 대응·후보군·후보 순서를 유지했다. 각 Nano 비교 조건도 기존에 평가한 동일 snapshot의 결과를 재사용했다.
- 기존 Nano의 system prompt, tool schema, temperature 0을 유지했다. 실제 응답 model이 pinned snapshot과 일치하는지 검증했다.
- 240개 요청의 report/input hash, 기준 Nano 결과 hash와 correctness를 실행 전에 requests.json에 고정했다. 분석 전에 원본에서 다시 재구성한 요청과 고정본이 일치하는지 검사했다. 기준 결과가 변경되면 분석을 거부한다.
- 각 입력 범위에서 60개 대상, 20 task groups × 3 personas를 완전히 짝지어 분석했다. 같은 task group을 함께 resample하는 bootstrap 10,000회, seed 20261116이다. 기존 두 보완 비교의 97.5% Bonferroni CI를 그대로 사용했다. 입력 범위는 robustness control이며 네 가설을 묶은 새 confirmatory claim은 하지 않았다.

## Nano 결과

| Writer 입력 | 기본 입력 | 앞 5,000자 cap |
|---|---:|---:|
| 프로필 + 노트 (기존 Nano 기준) | 49/60 = 81.7% | 51/60 = 85.0% |
| 노트만 (기존 Nano 기준) | 39/60 = 65.0% | 32/60 = 53.3% |
| 프로필만 (신규 Nano 평가) | 51/60 = 85.0% | 49/60 = 81.7% |
| task만 (신규 Nano 평가) | 27/60 = 45.0% | 24/60 = 40.0% |

Task-alone 조건은 persona를 받지 않는다. 위 수치는 원래 source persona로의 귀속률이며, 이 조건에서 실제 입력된 persona를 복원하는 정확도로 해석하지 않는다.

| 비교 | 기본 입력 차이, 보정 97.5% CI | 앞 5,000자 cap 차이, 보정 97.5% CI |
|---|---:|---:|
| 프로필이 없을 때 노트 제공: 노트만 − task만 | +20.0%p [0.0, +41.7] | +13.3%p [−1.7, +28.3] |
| 프로필이 있을 때 노트 제거: 프로필만 − 프로필+노트 | +3.3%p [−8.3, +15.0] | −3.3%p [−13.3, +6.7] |

## 해석

노트만 대 task만의 점 추정은 두 view 모두 양수여서 Solar와 방향은 같다. 그러나 Nano의 보정 구간은 기본 입력에서 0에 닿고, 5,000자 통제에서 0을 포함한다. 따라서 **보정 후 두 matcher에서 통계적으로 확인됐다고 주장하지 않는다.** Solar에서 더 강한 통계적 근거가 있고, 그 확실성은 matcher에 의존한다.

참고로 Nano의 보정 전 95% CI는 두 view 모두 양수지만, 이를 근거로 사전에 선택한 보정 결과를 대체하지 않는다. Matcher 간 방향 일치는 독립적인 품질 검증이나 인간 기준의 타당성을 의미하지 않는다.

프로필이 있을 때 노트 제거 효과는 두 view 모두 보정 CI가 0을 포함한다. 동등성·노트의 무용성·노트 제거에 의한 개선을 주장할 수 없다. 이전 단계와 마찬가지로 인과적 보존 경로·실제 선호 충족·사실 품질·다른 agent architecture는 검증하지 않았다. 기존 기준 보고서와 신규 보고서의 생성 시점 차이도 남아 있다.

## 실행 및 비용

API 시도/성공 240/240, 오류·재시도 0. 입력 1,529,475 토큰, 출력 29,786 토큰. 입력 USD0.20/1M, 출력 USD1.25/1M의 [OpenAI 공식 단가](https://openai.com/index/introducing-gpt-5-4-mini-and-nano/) 기준 추정 **USD0.3431275**다. 청구서·캐시 할인·크레딧·세금은 확인하지 않았다.

이전 Solar 단계와 합치면 신규 Writer 생성 120회, matcher 평가 480회, 총 추론 600회이며, 단가 기준 누적 추정은 USD3.7354282다.

## 원고 반영 및 검증

`paper_kaia/notes_nano_macros.tex`를 별도로 생성하고, 기존 두 신규 조건의 Nano 기본/5k 표 칸을 채웠다. Setup에 두 번째 matcher를 추가하고, Results에 네 Nano 보정 CI를 모두 보고했다. Discussion과 Limitations에는 matcher-dependent support를 명시했다. 기존 abstract와 Solar 결과 macros는 보존했다.

독립 리뷰가 실제 데이터로 수치·부호·구간과 주장 범위를 점검했고 최종 substantive finding은 없었다. 관련 오프라인 테스트 19개 통과. 최종 PDF는 10페이지, Overfull box/undefined reference 없음. 결과와 표를 렌더링 확인했다. 이전 PDF/원고는 `work/kaia-nohuman-followup-20261116/before_nano/`에 보존했다.

최종 PDF: `paper_kaia/main.pdf`. 업로드·커밋·푸시는 수행하지 않았다.

## 재검증

```sh
python -m scripts.notes_nano_replication
python -m pytest tests/test_notes_nano_replication.py tests/test_notes_removal_execution.py tests/test_analyze_notes_removal.py tests/test_kaia_nohuman_followup.py tests/test_candidate_protocol.py -q
```

`--analyze`는 API 없이 원본/고정 요청을 검증한 후 통계를 재계산하지만, 기존 analysis.json이 있으면 덮어쓰지 않고 중단한다. 실행은 `--execute`와 환경변수 gate가 모두 있어야 가능하고, 이미 저장된 응답은 입력 결합을 검증한 뒤 재사용한다.

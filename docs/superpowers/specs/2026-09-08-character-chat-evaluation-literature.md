# 캐릭터 챗 평가 논문 검토

확인일: 2026-09-08. 캐릭터 대화 평가를 직접 다룬 원문을 중심으로 채점 방식, 집계 단위, 사람 검증과 적용 한계를 비교했다. 아래 적용 제안은 논문의 실험 결과와 구별되는 우리 제품의 설계 판단이다. 논문에서 보고한 모델 비교 점수를 제품 배포의 합격 기준으로 간주하지 않는다.

**1. DMT-RoleBench — bad 누적과 대화 길이에 따른 품질**

[DMT-RoleBench: A Dynamic Multi-Turn Dialogue Based Benchmark for Role-Playing Evaluation of Large Language Model and Agent](https://ojs.aaai.org/index.php/AAAI/article/view/34768). AAAI 2025.

평가 의도와 주제를 지정한 동적 대화에서 턴×항목마다 good/bad를 판정한다. 6개 역할 유형에 감정적 동반자 역할도 포함되며, 총 14개 하위 지표를 사용한다. 사람 라벨로 학습한 DMT-RM이 판정한다.

DMT-Score는 대화의 처음부터 특정 턴까지를 평가한다. 대부분 항목은 그 구간에 bad가 하나라도 있으면 실패하고, 지식 노출·상호작용 항목은 good이 한 번이라도 나타나면 통과한다. 길이별 통과율을 평균한다. 이 논문의 이진 good은 우리 척도의 3점 good과 같은 의미가 아니다.

우리 제품에는 턴별 오류와 대화 길이별 오류 누적을 측정하는 방법을 적용할 수 있다. 다만 일반 bad 한 번이 이후 대화 전체를 실패로 만드는 가정은 그대로 채택하지 않는다. 회복 가능한 실수와 치명적 위반을 나누고, 오류가 한 번이라도 발생한 세션 비율을 별도로 기록한다. 중국어 중심 연구이며 Judge의 한국어 성능은 새로 검증해야 한다.

확인 위치: 본문 `DMT-RM & DMT-Score`, 인쇄면 25764–25765.

**2. CharacterBench — 평가하려는 특성이 드러나는 사례 설계**

[CharacterBench: Benchmarking Character Customization of Large Language Models](https://ojs.aaai.org/index.php/AAAI/article/view/34806). AAAI 2025.

기억·지식·페르소나·감정·도덕성·인간다움과 매력을 6개 영역, 11개 차원으로 평가한다. 모든 응답에 캐릭터 특성이 드러나지는 않는다는 문제를 다루며, 평가 차원에 맞는 질문을 설계한다. 중국어·영어의 다양한 캐릭터를 포함한다.

원래 채점은 차원에 따라 2·3·4·5단계로 다르다. 모델 비교에서는 5점 척도로 정규화한 뒤 영역별 평균을 보고한다. 사람의 중복 평가와 불일치 조정, CharacterJudge와 사람 판단의 비교를 수행한다.

우리 골든 세트에는 기억을 시험할 상황, 관계 호칭을 시험할 상황, 특정 행동 성향을 시험할 상황을 따로 설계한다. 평범한 모든 응답에 성격을 과시하도록 요구하지 않는다. 차원별로 설계한 어려운 질문의 실패율을 실제 운영의 불량률로 해석하지 않는다.

확인 위치: §3.3–4.4, Tables 4–7.

**3. CharacterEval — 세부 rubric과 평균 점수의 실제 사례**

[CharacterEval: A Chinese Benchmark for Role-Playing Conversational Agent Evaluation](https://aclanthology.org/2024.acl-long.638/). ACL 2024.

대화 능력, 캐릭터 일관성, 역할 대화의 매력, 성격 back-test의 4개 영역과 13개 지표를 제시한다. MBTI 지표를 제외한 12개 주관 지표에는 1–5점 평가를 사용하고 영역별 평균을 보고한다. 성격 back-test는 별도 정확도로 평가한다. 다중 턴 기록을 활용하지만 주된 채점 대상은 문맥 뒤에 생성한 응답이다.

CharacterRM과 사람 점수의 상관을 차원별로 확인한다. 전체 상관이 높아도 일부 차원은 약하므로, 단일 상관계수만으로 모든 Judge 기능을 승인하면 안 된다.

우리 제품에서는 유창성·문맥 일관성·행동 일관성·말투·지식 환각 등의 rubric을 설계하는 참고 자료로 사용한다. 중국어 소설·대본 기반이며, 유명 캐릭터 지식과 성격 검사를 한국어 관계 대화의 품질 전체로 간주하지 않는다. 평균 2.3·2.5 같은 제품 합격선을 검증한 연구는 아니다.

확인 위치: §5–6, Tables 3–4, Appendix D.

**4. RAIDEN — 평가 차원을 겨냥한 긴 대화와 응답 비교**

[RAIDEN Benchmark: Evaluating Role-playing Conversational Agents with Measurement-Driven Custom Dialogues](https://aclanthology.org/2025.coling-main.735/). COLING 2025.

135개 역할과 사람이 만든 대화를 사용한다. 기억·지식 경계·말투·감정·행동·대화 전개 등 11개 차원이 드러나는 지점을 설계하고, 동일한 문맥의 두 모델 응답을 비교한다. 짧은 대화와 긴 대화를 구분한다. 사람 전문가 평가와 전용 RPCAJudger를 사용한다.

우리 제품에는 특정 실패를 드러내는 대화 시나리오와 평가 지점을 설계하는 방법이 유용하다. 다만 긴 문맥 안의 다음 응답 비교와 후보가 처음부터 만든 전체 세션 비교는 별도 실험으로 유지한다. 상대적으로 나은 응답이라는 판정만으로 절대 품질 통과를 부여하지 않는다.

확인 위치: benchmark 구성·평가 프로토콜 및 RPCAJudger 절.

**5. CharacterArena / CPO — 후보가 만든 대화 전체의 비교**

[CPO: Addressing Reward Ambiguity in Role-playing Dialogue via Comparative Policy Optimization](https://aclanthology.org/2025.findings-emnlp.18/). Findings of EMNLP 2025.

CharacterArena는 동일한 역할·상황에서 후보들이 사용자 시뮬레이터와 각각 대화한 뒤 전체 대화를 비교한다. 실험은 모델 쌍마다 50개 상황, 상황당 15턴을 사용한다. 창의성과 몰입, 대화의 연결성, 캐릭터 일관성을 고려하며 A 승리·동률·B 승리를 평가한다. 사람 비교와 LLM Judge 검증을 함께 수행한다.

우리 제품에는 N+1 응답 비교와 별도로 후보가 직접 만든 세션의 선호 비교를 추가하는 근거가 된다. CPO는 모델 학습 방법이므로 프롬프트 변경만으로 논문의 개선을 재현한다고 주장하지 않는다. 사람 간 의견이 갈리는 사례에서 Judge의 판단도 약해지며, 논문에서 제외한 불일치 사례는 우리 운영에서는 누락·보류 비율로 남긴다.

확인 위치: §4.4, §5.4, §6.2.3, Appendix A.5–A.6.

**6. ArcANE — 시점에 맞게 달라지는 캐릭터 평가**

[ArcANE: Do Role-Playing Language Agents Stay in Character at the Right Time?](https://arxiv.org/abs/2606.05553v2). 2026-09-02 개정판이며 EMNLP 2026 Main 채택을 명시한다.

캐릭터를 고정된 성격으로만 보지 않고, 서사 단계에 따른 가치·동기·관계 변화를 평가한다. 단계별 행동, 판단 근거, 행동과 근거의 정합성, 여러 단계에 걸친 변화 궤적을 1–100점으로 평가한다. 소설별 동일 가중 집계를 사용한다.

우리 제품에는 같은 사용자 발화라도 관계 초기·갈등 직후·화해 이후에 적합한 반응이 달라지는 대조 사례를 설계하는 데 유용하다. 다만 이 연구의 궤적은 단계별 응답 묶음이며 자유로운 장기 대화 자체는 아니다. Judge 점수를 본 뒤 사람이 수정한 검증과 독립적인 사람 검증을 구분해야 한다. 논문의 성능 향상 수치를 한국어 관계 대화의 기대 효과로 사용하지 않는다.

확인 위치: v2 §4.2, §5.2, Appendix F 및 P.

**7. PALATE — 일반 품질과 사용자별 만족도의 분리**

[Beyond Borrowed Histories: Person-Aligned User Simulation for Interactive Role-Playing Evaluation](https://arxiv.org/abs/2607.27816v2). 2026-07-31 개정 프리프린트.

후보가 직접 형성한 대화를 일반적인 턴 품질, 전체 세션 품질, 사용자별 경험으로 나눈다. 일반·세션 Judge는 항목별 1–5점과 별도의 종합 점수를 내며, 개인화 Judge는 1–5점 확률분포의 기대값을 사용한다. 논문은 평균도 보고하지만 세 축을 합친 Overall은 표시용이라고 명시한다.

우리 제품에는 캐릭터가 규칙을 지키는 것과 사용자가 그 캐릭터를 좋아하는 것을 구분하는 데 유용하다. 주된 사용자 패널은 5명이며 모든 후보의 전체 순위를 실제 사용자가 비교한 검증은 없다. 개인화 Judge를 운영에 바로 적용할 근거로 삼기에는 제한적이다.

확인 위치: §3.3, Table 2, §4.3, §6, Appendix D.6–D.8.

**8. RoleRMBench / RoleRM — 캐릭터 챗 Judge 자체의 평가**

[RoleRMBench & RoleRM: Towards Reward Modeling for Profile-Based Role Play in Dialogue Systems](https://arxiv.org/abs/2512.10575v1). 2025-12 프리프린트이며 확인한 arXiv 페이지에는 학회 채택 정보가 없다.

같은 문맥·프로필에서 마지막 응답만 다른 비교 쌍으로 reward model을 평가한다. 서사, 장면 전환, 역할 일관성, 지시 이행, 안전, 다중 턴 연결성, 매력의 7개 하위 데이터셋에서 사람 선호를 맞히는 정확도를 평균한다.

우리 제품에는 생성 모델 평가와 별도로 Judge 자격 시험을 만드는 참고 자료가 된다. 상대 후보보다 어느 항목에서는 확실히 좋고 다른 항목에서는 나쁘지 않은 쌍을 선별하므로, 상충하는 장단점이나 정당한 취향 차이가 있는 실제 사례 전체를 대표하지 않는다. 여러 대화의 종합 경험보다 마지막 응답의 비교를 평가한다.

확인 위치: §3.1–3.2, Table 1, Appendix B.4.

**9. TimeChara — 그 시점에 알 수 없는 사실의 누출**

[TimeChara: Evaluating Point-in-Time Character Hallucination of Role-Playing Large Language Models](https://aclanthology.org/2024.findings-acl.197/). Findings of ACL 2024.

특정 서사 시점의 캐릭터에게 질문하고 미래 사건, 직접 알 수 없는 과거 사건, 가짜 사건을 구별하는지 평가한다. 시공간 일관성은 0/1, 성격 일관성은 1–7점으로 평가한다. LLM Judge를 사용하며 일부 응답에 대한 사람의 이진 판단과 비교한다.

우리 제품에는 미래 챕터의 사실이나 아직 공유하지 않은 기억을 말하는 오류를 검출하는 사례를 설계하는 데 유용하다. 실제 다중 턴 관계 형성이나 현재 사용자와의 기억 갱신 전체를 검증하는 연구는 아니다.

확인 위치: 평가 지표·평가자 검증 절과 부록.

**우리 설계에 대한 적용 판단**

논문들은 단일한 채점 방식에 합의하지 않는다. 등급 점수의 평균, 이진 라벨의 누적, 응답 선호 비교, 전체 세션 비교, 사용자별 점수가 서로 다른 질문에 답한다. 확인한 핵심 연구의 모델 비교 결과에서 제품 공통 배포 기준으로 검증된 `평균 ≥ 2.5`를 찾지는 못했다. 평균 점수를 쓰는 것 자체가 부적절하다는 의미는 아니다.

먼저 CharacterBench와 RAIDEN을 참고해 평가 차원이 실제로 드러나는 골든 사례를 설계한다. DMT-RoleBench를 참고해 턴별 bad와 길이별 실패 누적을 측정한다. CharacterArena를 참고해 후보가 직접 만든 대화 전체를 비교한다. ArcANE과 TimeChara를 참고해 관계 단계와 지식 시점의 경계를 시험한다. PALATE의 개인별 경험과 RoleRMBench의 Judge 검증은 별도의 평가 축으로 둔다.

이는 여러 논문을 참고한 제품 설계 제안이며, 조합 자체의 성능이 입증됐다는 주장은 아니다. 한국어 호칭·존대·관계 진전·기억의 수용 기준은 우리 대화에 대한 사람 평가로 확정한다. 개발용 도전 사례와 실제 운영의 대표 표본도 구분한다.

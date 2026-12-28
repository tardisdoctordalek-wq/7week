import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from prompts import split_output, strip_citations, DRAFT_MARK, REVIEW_MARK  # noqa: E402


def test_strip_citations_and_split():
    raw = f"{DRAFT_MARK}\n1) 통증 : VAS 7→5 [근거: 통원 2026-10-02, p.3]\n{REVIEW_MARK}\n- ROM 미측정"
    draft, review = split_output(raw)
    assert strip_citations(draft) == "1) 통증 : VAS 7→5"
    assert review == "- ROM 미측정"


import prompts  # noqa: E402
from datetime import date  # noqa: E402

from prompts import TreatmentPlan, apply_fixed_answers, fixed_answers  # noqa: E402

PLAN = TreatmentPlan(date(2026, 9, 20))
LINE7 = "7) 필요한 치료의 종류·빈도·예상 기간 : " + fixed_answers(PLAN)[7]


def test_item7_replaced_single_line():
    draft = "6) 이유 : 잔존 [근거: p.1]\n7) 필요한 치료의 종류·빈도·예상 기간 : 주 3회 침 4주\n8) 검사 : 없음"
    assert apply_fixed_answers(draft, PLAN) == "6) 이유 : 잔존 [근거: p.1]\n" + LINE7 + "\n8) 검사 : 없음"


def test_item7_replaced_multiline_keeps_blank_line():
    draft = "6) 이유 : 잔존\n\n7) 필요한 치료 : [원장 기재 필요]\n- 침 치료\n- 추나\n\n8) 검사 : 없음"
    assert apply_fixed_answers(draft, PLAN) == "6) 이유 : 잔존\n\n" + LINE7 + "\n\n8) 검사 : 없음"


def test_item7_last_or_missing():
    assert apply_fixed_answers("7) 치료 : 미정", PLAN) == LINE7
    assert apply_fixed_answers("6) 이유 : 잔존\n8) 검사 : 없음", PLAN) == "6) 이유 : 잔존\n" + LINE7 + "\n8) 검사 : 없음"
    assert apply_fixed_answers("6) 이유 : 잔존", PLAN) == "6) 이유 : 잔존\n" + LINE7


def test_item17_not_confused_with_7():
    draft = "6) 이유 : VAS 7) 이후 악화\n7) 치료 : x\n8) 검사 : 없음"
    assert apply_fixed_answers(draft, PLAN).splitlines() == [
        "6) 이유 : VAS 7) 이후 악화",
        *LINE7.splitlines(),
        "8) 검사 : 없음",
    ]


def test_item7_sentence_matches_doctor_example():
    assert PLAN.sentence() == (
        "2026.11.15부터 2026.12.12까지 주 2~3회의 침, 약침 및 한방물리요법 등을 시행하며, "
        "통증 및 제반 증상 완화를 위한 3주, 일상생활 복귀를 위한 재활 1주 등 총 4주의 추가 치료가 필요함.\n"
        "향후 회복 상태와 치료 반응을 재평가하여 치료의 지속 여부 및 기간은 조정될 수 있음. "
        "또한 미발견 상병이나 합병증 병발 시 추가 진단을 요함."
    )
    assert TreatmentPlan(date(2026, 9, 20), 8).sentence() == (
        "2026.11.15부터 2027.01.09까지 주 2~3회의 침, 약침 및 한방물리요법 등을 시행하며, "
        "통증 및 제반 증상 완화를 위한 6주, 일상생활 복귀를 위한 재활 2주 등 총 8주의 추가 치료가 필요함.\n"
        "향후 회복 상태와 치료 반응을 재평가하여 치료의 지속 여부 및 기간은 조정될 수 있음. "
        "또한 미발견 상병이나 합병증 병발 시 추가 진단을 요함."
    )


def test_item7_dates_and_custom_fields():
    assert TreatmentPlan(date(2026, 9, 20), 8).dates() == (date(2026, 11, 15), date(2027, 1, 9))
    # 월말·윤년 넘김: 2027-12-31 사고 → 8주 경과일 2028-02-24 → 추가 치료 2028-02-25 ~ 2028-03-23 (4주)
    assert TreatmentPlan(date(2027, 12, 31), 4).dates() == (date(2028, 2, 25), date(2028, 3, 23))
    custom = TreatmentPlan(date(2026, 9, 20), 8, "주 3회", "침 및 추나요법")
    assert "주 3회의 침 및 추나요법 등을 시행하며" in custom.sentence()
    assert "2026.11.15부터 2027.01.09까지" in custom.sentence()
    draft = "6) 이유 : 잔존\n7) 치료 : x\n8) 검사 : 없음"
    assert custom.sentence() in apply_fixed_answers(draft, custom)


def test_mode_rules_differ():
    facts = prompts.build_system_prompt(prompts.MODE_FACTS)
    prognosis = prompts.build_system_prompt(prompts.MODE_PROGNOSIS)
    assert "예후나 기대 효과" in facts and "치료 지속 시 추가 호전이 기대됨" not in facts
    assert "추세 근거가 없는 예후" in prognosis and "기대 문장은 쓰지 않는다" in prognosis
    for text in (facts, prognosis):
        assert "종합 소견은 쓰지 않음" in text and "진료기록상 확인되지 않음" in text


def test_parse_accident():
    out = f"{prompts.ACCIDENT_MARK} 2026-09-20 [근거: 통원 2026-09-21, p.1]\n{DRAFT_MARK}\n본문"
    assert prompts.parse_accident(out) == (date(2026, 9, 20), "[근거: 통원 2026-09-21, p.1]")
    assert prompts.parse_accident(f"{prompts.ACCIDENT_MARK} 2026.9.20\n")[0] == date(2026, 9, 20)
    assert prompts.parse_accident(f"{prompts.ACCIDENT_MARK} 2026년 9월 20일\n")[0] == date(2026, 9, 20)
    # 근거 안의 날짜를 사고일로 읽지 않는다
    assert prompts.parse_accident(f"{prompts.ACCIDENT_MARK} 확인 불가 [근거: 통원 2026-09-21]\n")[0] is None
    assert prompts.parse_accident(f"{prompts.ACCIDENT_MARK} 2026-13-40\n")[0] is None
    assert prompts.parse_accident("사고일 줄 없음")[0] is None
    assert split_output(out)[0] == "본문"


def test_item7_without_accident():
    out = apply_fixed_answers("6) 이유 : 잔존\n7) 치료 : x\n8) 검사 : 없음", None)
    assert prompts.NO_ACCIDENT_TEXT in out and "추가 치료가 필요함" not in out


def test_system_prompt_lists_opening_and_all_items():
    for mode in prompts.MODES:
        sp = prompts.build_system_prompt(mode)
        assert prompts.OPENING in sp
        assert "기본 서식 고정" in sp
        for idx, item in enumerate(prompts.ITEMS, 1):
            assert f"{idx}) {item} :" in sp


def test_enforce_template_restores_opening_labels_and_trims_footer():
    messy = """# 소견서 초안
상기 환자 2026-09-20 교통사고 후 치료를 지속했으나 증상 잔존하여 소견합니다. [근거: 통원 p.1]

**1) 통증 변화** : 경추부 통증 VAS 7→5 (초진: VAS 7) [근거: 통원 p.1]
1. 경추부: 압통 잔존
2. 요추부: 운동 시 통증
2. **관절가동범위 제한** : 굴곡 30도 제한 [근거: 통원 p.2]
3) 일상생활의 불편
- 보행 시 불편 [근거: 통원 p.2]
- 수면 중 각성 [근거: 통원 p.3]
4) 신경학적 증상과 진찰 소견 : 진료기록상 확인되지 않음
(5) 기존 치료 반응 : 호전 추세이나 잔존 [근거: 통원 p.3]
6) 증상이 지속되는 이유 : 객관적 기능 제한 지속 [근거: 통원 p.3]
7) 치료 계획 : 임의로 쓴 7번
8) 검사 및 영상 결과 : X-ray 특이 소견 없음 [근거: 영상 p.1]

위와 같이 소견합니다.
종합 소견 : 추가 치료가 반드시 필요합니다.
"""
    out = prompts.enforce_template(messy, PLAN)
    assert out.startswith(prompts.OPENING + "\n\n1) 통증 부위와 강도의 변화 : ")
    assert "# 소견서 초안" not in out
    assert "위와 같이 소견합니다" not in out
    assert "종합 소견" not in out
    assert "(초진: VAS 7)" in out
    assert "1. 경추부: 압통 잔존\n2. 요추부: 운동 시 통증" in out
    assert f"2) {prompts.ITEMS[1]} : 굴곡 30도 제한 [근거: 통원 p.2]" in out
    assert f"3) {prompts.ITEMS[2]} :\n- 보행 시 불편 [근거: 통원 p.2]\n- 수면 중 각성 [근거: 통원 p.3]" in out
    assert f"4) {prompts.ITEMS[3]} : 진료기록상 확인되지 않음" in out
    assert f"5) {prompts.ITEMS[4]} : 호전 추세이나 잔존 [근거: 통원 p.3]" in out
    assert f"6) {prompts.ITEMS[5]} : 객관적 기능 제한 지속 [근거: 통원 p.3]" in out
    assert LINE7 in out
    assert "임의로 쓴 7번" not in out
    assert f"8) {prompts.ITEMS[7]} : X-ray 특이 소견 없음 [근거: 영상 p.1]" in out


def test_enforce_template_fills_missing_items_and_handles_edge_cases():
    assert prompts.enforce_template("", PLAN) == ""
    assert prompts.enforce_template("   \n  ", PLAN) == ""

    partial = "1) 통증 부위와 강도의 변화 : VAS 6 [근거: p.1]\n6) 의학적 이유 : 잔존"
    out = prompts.enforce_template(partial, PLAN)
    assert out.startswith(prompts.OPENING + "\n\n")
    for idx in (2, 3, 4, 5, 8):
        assert f"{idx}) {prompts.ITEMS[idx - 1]} : 진료기록상 확인되지 않음" in out
    assert LINE7 in out

    # 항목 번호가 전혀 없는 비정형 출력도 서두·7번을 복원한다.
    unstructured = "상기 환자 사고 후 지속 통증 호소함.\n\n별도 소견 내용"
    out_u = prompts.enforce_template(unstructured, PLAN)
    assert out_u.startswith(prompts.OPENING + "\n\n별도 소견 내용")
    assert LINE7 in out_u

    # 제목 없이 본문만 적힌 경우('진료기록상 확인되지 않음' 포함) 보존한다.
    no_label = "1) 통증 부위와 강도의 변화 : 진료기록상 확인되지 않음\n4) 진료기록상 확인되지 않음\n8) 신경근병증 없음"
    out_nl = prompts.enforce_template(no_label, None)
    assert f"4) {prompts.ITEMS[3]} : 진료기록상 확인되지 않음" in out_nl
    assert f"8) {prompts.ITEMS[7]} : 신경근병증 없음" in out_nl
    assert prompts.NO_ACCIDENT_TEXT in out_nl


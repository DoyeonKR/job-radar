import json
from pathlib import Path

import pytest

from collector import score

CFG = json.loads((Path(__file__).parent.parent / "config.json").read_text("utf-8"))
TODAY = "2026-12-24"


def job(**k):
    base = dict(id="1", title="QA Engineer", company="회사", url="https://e.com", location="서울", text="", employment="정규직",
                posted="", updated="", deadline="", years=None)
    return base | k


@pytest.mark.parametrize("title,text,want", [
    ("QA (경력 3~7년)", "", [3, 7]),
    ("AI Engineer (5~8년)", "", [5, 8]),
    ("QA Manager (5년 이상)", "", [5, None]),
    ("ML (5년 이하)", "", [0, 5]),
    ("QA", "QA 관련 경험이 7년 이상이신 분", [7, None]),
    ("QA", "관련 경력 3년 이상 10년 이하", [3, 10]),
    ("QA", "5+ years of experience in QA", [5, None]),
    ("QA", "2015년 설립, 10년 이상 성장한 회사", None),
    ("QA", "2026년 경력 채용", None),
])
def test_years(title, text, want):
    assert score.years(title, text) == want


@pytest.mark.parametrize("title,out", [
    ("Test Automation Engineer", ""), ("QA Manager (Platform)", ""), ("SW Quality Engineer 모집", ""), ("SW Test Engineer (IVI OS)", ""),
    ("소프트웨어 테스트 엔지니어 [경력]", ""), ("모빌리티 보안 솔루션 QA/QC 엔지니어 [경력]", ""), ("게임 QA", ""), ("SDV Test Platform Engineer", ""),
    ("품질보증(SW QA) 담당자", ""), ("[레이언스] 부품품질 엔지니어", "소프트웨어 QA가 아닌 직무로 보임"),
    ("Penetration Test Engineer (모의해킹 엔지니어)", "QA 직무가 아닌 것으로 보임"), ("[인턴] QA", "인턴·병역특례"), ("로켓프레시 QA 담당자", "소프트웨어 QA가 아닌 직무로 보임"), ("Quality Assurance Engineer (양산 품질 보증)", "소프트웨어 QA가 아닌 직무로 보임"),
    ("Backend Engineer", None), ("Contest Manager", None), ("영업 담당자", None),
])
def test_role(title, out):
    got = score.judge(job(title=title), CFG, TODAY)
    assert (got and got["out"]) == out


@pytest.mark.parametrize("years,out", [([3, 7], "경력 상한이 7년"), ([10, None], "경력 10년 이상 필요"), ([8, 8], ""), ([3, 10], "")])
def test_career_limits(years, out):
    assert score.judge(job(years=years), CFG, TODAY)["out"] == out


@pytest.mark.parametrize("extra", [{"title": "QA Specialist (일반계약직)"}, {"employment": "계약직"}, {"employment": "Temporary"}])
def test_contract_is_dropped(extra):
    assert score.judge(job(**extra), CFG, TODAY) is None


def test_expired_is_dropped_and_today_kept():
    assert score.judge(job(deadline="2026-12-23"), CFG, TODAY) is None
    assert score.judge(job(deadline=TODAY), CFG, TODAY)


def test_closing_date_in_text():
    assert score.closing("지원은 12월 27일(일)에 마감돼요", TODAY) == "2026-12-27"
    assert score.closing("1월 5일 마감", TODAY) == "2027-01-05"


def test_resume_guide_is_not_counted_as_requirement():
    text = "# 자격 요건\n- 꼼꼼한 분\n# 이력서는 이렇게 작성해 주세요\n- Appium 자동화 성과를 적어 주세요"
    assert score.judge(job(text=text), CFG, TODAY)["hits"] == []


def test_score_within_100():
    text = "# 업무\n- " + " ".join(["자동화 Playwright 내부 도구 AI CI/CD API 모바일 Python SQL 테스트 케이스 프로세스 의료"])
    assert score.judge(job(title="SDET", years=[5, None], text=text), CFG, TODAY)["score"] == 100

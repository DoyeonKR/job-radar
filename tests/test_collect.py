import json
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from collector import build, collect, sources
from tests.test_score import CFG

NOW = datetime(2026, 12, 24, 9, tzinfo=ZoneInfo("Asia/Seoul"))
SRC = {"type": "greenhouse", "id": "x", "company": "엑스"}
ONE = CFG | {"sources": [SRC], "manual": []}


def raw(n, **k):
    return sources.job(**(dict(id=f"x-{n}", title="QA Engineer", company="엑스", url=f"https://e.com/{n}", location="서울") | k))


def gives(*jobs):
    return lambda src, wanted: (src, list(jobs), "")


def test_first_seen_is_kept():
    first = collect(ONE, {}, NOW, gives(raw(1)))
    second = collect(ONE, first, NOW.replace(day=26), gives(raw(1), raw(2)))
    assert {j["id"]: j["first_seen"] for j in second["jobs"]} == {"x-1": "2026-12-24", "x-2": "2026-12-26"}
    assert second["started"] == "2026-12-24"


def test_failed_source_keeps_old_jobs_and_closed_jobs_disappear():
    first = collect(ONE, {}, NOW, gives(raw(1)))
    failed = collect(ONE, first, NOW, lambda s, w: (s, None, "URLError"))
    assert [j["id"] for j in failed["jobs"]] == ["x-1"] and failed["sources"][0]["state"] == "error"
    assert collect(ONE, first, NOW, gives())["jobs"] == []


def test_excluded_company_and_overseas():
    cfg = ONE | {"exclude_companies": ["제외상사"]}
    got = collect(cfg, {}, NOW, gives(raw(1, company="주식회사 제외상사"), raw(2, location="Tokyo"), raw(3)))
    assert [j["id"] for j in got["jobs"]] == ["x-3"]


def test_page_cannot_be_broken_by_job_text():
    page = build({"t": "</script><script>alert(1)</script>"}, "<script>D=/*DATA*/null</script>")
    assert page.count("</script>") == 1


def test_greenhouse(monkeypatch):
    data = {"jobs": [
        {"id": 1, "title": "QA", "absolute_url": "https://e.com", "location": {"name": "Seoul"}, "first_published": "2026-12-01T00:00:00-05:00",
         "content": "&lt;h3&gt;업무&lt;/h3&gt;&lt;ul&gt;&lt;li&gt;자동화 &amp;amp; 검증&lt;/li&gt;&lt;/ul&gt;",
         "metadata": [{"name": "Employment_Type", "value": "정규직"}, {"name": "포지션의 소속 자회사를 선택해 주세요.", "value": "토스증권"}]},
        {"id": 2, "title": "QA", "absolute_url": "https://e.com", "metadata": [{"name": '메뉴에 "미노출" 되어야 하는 Job인가요?', "value": True}]},
    ]}
    monkeypatch.setattr(sources, "fetch", lambda *a, **k: json.dumps(data))
    got = sources.greenhouse(SRC, None)
    assert len(got) == 1
    assert (got[0]["company"], got[0]["employment"], got[0]["posted"]) == ("토스증권", "정규직", "2026-12-01")
    assert got[0]["text"] == "# 업무\n- 자동화 & 검증"


def test_greeting_respects_robots(monkeypatch):
    monkeypatch.setattr(sources, "fetch", lambda *a, **k: "User-agent: *\nDisallow: /")
    with pytest.raises(PermissionError):
        sources.greeting({"id": "x", "path": "/ko/apply", "company": "엑스"}, lambda t: True)


def test_greeting(monkeypatch):
    ld = {"@type": "JobPosting", "title": "QA 엔지니어", "description": "<p>경력 3년 이상</p>", "validThrough": "2027-01-10T00:00:00",
          "jobLocation": {"address": {"addressRegion": "경기", "addressLocality": "성남시"}}}
    pages = {"robots.txt": "User-agent: *\nAllow: /", "apply": '<a href="/ko/o/7"><p>QA 엔지니어</p><p>정규직</p></a><a href="/ko/o/8">영업</a>',
             "7": f'<script type="application/ld+json">{json.dumps(ld)}</script>'}
    opened = []

    def fetch(url, *a):
        opened.append(url)
        return pages[url.rsplit("/", 1)[1]]
    monkeypatch.setattr(sources, "fetch", fetch)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    got = sources.greeting({"id": "x", "path": "/ko/apply", "company": "엑스"}, lambda t: "QA" in t)
    assert [(j["title"], j["location"], j["deadline"]) for j in got] == [
        ("QA 엔지니어", "경기 성남시", "2027-01-10"), ("영업", "한국", "")]
    assert not any(u.endswith("/8") for u in opened)


def test_saramin(monkeypatch):
    monkeypatch.setenv("SARAMIN_ACCESS_KEY", "k")
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    data = {"jobs": {"job": [{"id": "9", "url": "https://e.com", "company": {"detail": {"name": "엑스"}}, "keyword": "QA",
                              "position": {"title": "QA", "location": {"name": "서울 &gt; 강남구"}, "experience-level": {"min": 3, "max": 7, "name": "경력3~7년"}},
                              "posting-timestamp": "1766534400", "expiration-timestamp": "1798070400"}]}}
    monkeypatch.setattr(sources, "fetch", lambda *a, **k: json.dumps(data))
    got = sources.saramin({"keywords": ["QA"]}, None)
    assert got[0]["years"] == [3, 7] and got[0]["location"] == "서울 > 강남구"

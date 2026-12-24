import json
import urllib.error
from datetime import datetime
from zoneinfo import ZoneInfo

import pytest

from collector import build, collect, sources
from collector.pipeline import run_source
from tests.test_score import CFG

NOW = datetime(2026, 12, 24, 9, tzinfo=ZoneInfo("Asia/Seoul"))
SRC = {"type": "greenhouse", "id": "x", "company": "엑스"}
ONE = CFG | {"sources": {"greenhouse": {"x": "엑스"}}, "manual": []}


@pytest.fixture(autouse=True)
def empty_cache():
    sources.CACHE.clear()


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


def page(**props):
    return f'<script id="__NEXT_DATA__" type="application/json">{json.dumps({"props": {"pageProps": props}})}</script>'


def query(key, data):
    return {"queryKey": key, "state": {"data": data}}


def serve(monkeypatch, pages):
    opened = []

    def fetch(url, *a, **k):
        opened.append(url)
        if url not in pages:
            raise urllib.error.HTTPError(url, 404, "", {}, None)
        return pages[url]
    monkeypatch.setattr(sources, "fetch", fetch)
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    return opened


def test_greeting_finds_list_page_and_opens_only_matching_jobs(monkeypatch):
    base = "https://x.career.greetinghr.com"
    spot = {"jobPositionCareer": {"careerFrom": 3, "careerTo": 10}, "jobPositionEmployment": {"employmentType": "FULL_TIME_WORKER"},
            "workspacePlace": {"place": "경기도 성남시"}}
    openings = [{"openingId": 7, "title": "QA 엔지니어", "dueDate": "2027-01-10T00:00:00Z", "openingJobPosition": {"openingJobPositions": [spot]}},
                {"openingId": 8, "title": "영업"}]
    boot = query(["publicCareer", "getCareerBootInfo"], {"pages": [{"path": "jobs"}]})
    info = query(["publicCareer", "getCareerBaseInfo"], {"workspace": {"name": "엑스"}})
    opened = serve(monkeypatch, {
        base + "/": page(dehydratedState={"queries": [boot, info]}),
        base + "/ko/jobs": page(dehydratedState={"queries": [query(["openings"], openings)]}),
        base + "/ko/o/7": page(dehydratedState={"queries": [query(["a", "getOpening"], {"detail": "<p>경력 3년 이상</p>"})]}),
    })
    got = sources.greeting({"id": "x", "company": ""}, lambda t: "QA" in t)
    assert [(j["title"], j["company"], j["location"], j["deadline"], j["years"], j["text"]) for j in got] == [
        ("QA 엔지니어", "엑스", "경기도 성남시", "2027-01-10", [3, 10], "경력 3년 이상"), ("영업", "엑스", "한국", "", None, "")]
    assert base + "/ko/o/8" not in opened

    opened.clear()
    assert sources.greeting({"id": "x", "company": "엑스"}, lambda t: "QA" in t) == got
    assert opened == [base + "/ko/jobs"]  # 같은 날에는 목록만 다시 읽는다


def test_ninehire_skips_closed_jobs(monkeypatch):
    base = "https://x.ninehire.site"
    info = {"status": "in_progress", "jobPostingIsActive": True, "title": "QA", "companyName": "엑스", "addressKey": "a",
            "employmentType": ["full_time"], "career": {"range": {"over": 3, "below": 0}}}
    serve(monkeypatch, {
        base + "/robots.txt": f"User-agent: *\nDisallow: /api/\nSitemap: {base}/sitemap.xml",
        base + "/sitemap.xml": "".join(f"<loc>{base}/job_posting/{k}</loc>" for k in "abc"),
        base + "/job_posting/a": page(recruitment=info, jobPosting={"content": "<p>본문</p>"}),
        base + "/job_posting/b": page(recruitment=info | {"status": "closed"}, jobPosting={}),
    })
    got = sources.ninehire({"id": "x", "company": ""}, None)
    assert [(j["id"], j["employment"], j["years"], j["text"]) for j in got] == [("x-a", "정규직", [3, None], "본문")]


def test_same_job_on_two_sites_is_shown_once():
    cfg = ONE | {"sources": {"kakao": {"k": "카카오"}, "greeting": {"m": "모빌"}}}

    def runner(src, wanted):
        title = "[공동체] 모빌 QA 엔지니어" if src["type"] == "kakao" else "QA 엔지니어"
        return src, [raw(src["id"], id=src["id"], title=title, company="모빌")], ""
    assert len(collect(cfg, {}, NOW, runner)["jobs"]) == 1


def test_saramin(monkeypatch):
    monkeypatch.setenv("SARAMIN_ACCESS_KEY", "k")
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    data = {"jobs": {"job": [{"id": "9", "url": "https://e.com", "company": {"detail": {"name": "엑스"}}, "keyword": "QA",
                              "position": {"title": "QA", "location": {"name": "서울 &gt; 강남구"}, "experience-level": {"min": 3, "max": 7, "name": "경력3~7년"}},
                              "posting-timestamp": "1766534400", "expiration-timestamp": "1798070400"}]}}
    monkeypatch.setattr(sources, "fetch", lambda *a, **k: json.dumps(data))
    got = sources.saramin({"keywords": ["QA"]}, None)
    assert got[0]["years"] == [3, 7] and got[0]["location"] == "서울 > 강남구"


def test_saramin_error_shows_code_but_not_key(monkeypatch):
    monkeypatch.setenv("SARAMIN_ACCESS_KEY", "secret-key")
    monkeypatch.setattr(sources, "fetch", lambda *a, **k: json.dumps({"code": 3, "message": "x"}))
    src, found, error = run_source({"type": "saramin", "id": "api", "keywords": ["QA"]}, None)
    assert found is None and error == "SaraminError 3"


def test_saramin_is_called_once_a_day_after_success(monkeypatch):
    monkeypatch.setenv("SARAMIN_ACCESS_KEY", "k")
    monkeypatch.setattr(sources.time, "sleep", lambda s: None)
    calls = []
    monkeypatch.setattr(sources, "fetch", lambda *a, **k: calls.append(1) or json.dumps({"jobs": {"job": []}}))
    for _ in range(3):
        sources.saramin({"keywords": ["QA", "SDET"]}, None)
    assert len(calls) == 2


def test_greenhouse_builds_job_url_when_api_gives_only_home(monkeypatch):
    data = {"jobs": [{"id": 5, "title": "Software Engineer - Test ", "absolute_url": "https://e.com?gh_jid=5"}]}
    monkeypatch.setattr(sources, "fetch", lambda *a, **k: json.dumps(data))
    got = sources.greenhouse(SRC | {"job_url": "https://e.com/career/{slug}-{id}"}, None)
    assert got[0]["url"] == "https://e.com/career/software-engineer-test-5"

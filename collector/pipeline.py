"""수집, 점수 계산, 페이지 만들기를 차례로 실행한다."""
import json
import os
import re
import sys
import webbrowser
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

from . import score, sources

ROOT = Path(__file__).resolve().parent.parent


def expand(cfg):
    return [{"type": kind, "id": id, "company": name, "keywords": cfg.get("saramin_keywords"),
             "job_url": cfg.get("job_urls", {}).get(id)}
            for kind, ids in cfg["sources"].items() for id, name in ids.items()]


def same_job(j):
    """같은 공고가 두 사이트에 올라왔는지 볼 때 쓰는 이름. 머리말과 회사 이름은 빼고 비교한다."""
    title = re.sub(r"^\[[^\]]*\]", "", j["title"]).replace(j["company"], "")
    return j["company"], re.sub(r"[\W_]", "", title).lower()


def run_source(src, wanted):
    if src["type"] == "saramin" and not os.environ.get("SARAMIN_ACCESS_KEY"):
        return src, None, "API 키 없음"
    try:
        return src, sources.KINDS[src["type"]](src, wanted), ""
    except Exception as e:  # 한 사이트가 실패해도 나머지는 계속 모은다
        # 주소에 API 키가 들어갈 수 있어 오류 원문 대신 종류만 남긴다
        return src, None, f"{type(e).__name__} {getattr(e, 'code', '')}".strip()


def collect(cfg, old, now, runner=run_source):
    today = now.date().isoformat()
    before = {j["id"]: j for j in old.get("jobs", [])}
    wanted = lambda title: bool(score.role(title, cfg))
    with ThreadPoolExecutor(12) as pool:
        results = list(pool.map(lambda s: runner(s, wanted), expand(cfg)))
    jobs, status = {}, []
    for src, found, error in results:
        key = f"{src['type']}:{src['id']}"
        kept = 0
        if found is None:
            for j in before.values():
                if j["source"] == key and not score.contract(j) and (not j["deadline"] or j["deadline"] >= today):
                    jobs[j["id"]] = j
                    kept += 1
        for raw in found or []:
            if not re.search(cfg["locations"] + "|한국", raw["location"], re.I) \
                    or any(c in raw["company"] for c in cfg["exclude_companies"]):
                continue
            j = score.judge(raw, cfg, today)
            if j:
                jobs[j["id"]] = j | {"source": key}
                kept += 1
        state = "ok" if found is not None else "off" if error == "API 키 없음" else "error"
        name = src["company"] or next((j["company"] for j in found or []), src["id"])
        status.append({"key": key, "company": name, "state": state, "error": error,
                       "read": len(found or []), "kept": kept})
    for m in cfg["manual"]:
        raw = sources.job(**m)
        j = score.judge(raw, cfg, today)
        if j:
            jobs[j["id"]] = j | {"source": "manual"}
    seen = {}
    for j in list(jobs.values()):
        first = seen.setdefault(same_job(j), j)
        if first["source"] != j["source"]:
            del jobs[j["id"]]
    for j in jobs.values():
        j["first_seen"] = before.get(j["id"], {}).get("first_seen", today)
        j["applied"] = j["url"] in cfg["applied"]
    return {"started": old.get("started", today), "updated": now.isoformat(timespec="minutes"), "sources": status,
            "links": cfg["links"], "jobs": sorted(jobs.values(), key=lambda j: (bool(j["out"]), -j["score"], j["id"]))}


def build(data, template):
    raw = json.dumps(data, ensure_ascii=False).replace("<", "\\u003c")
    return template.replace("/*DATA*/null", raw)


def main():
    cfg = json.loads((ROOT / "config.json").read_text("utf-8"))
    mine = ROOT / "config.local.json"
    # 개인 설정을 쓴 결과는 저장소에 올라가지 않는 local/에 따로 둔다
    base = ROOT / "local" if mine.exists() else ROOT
    if mine.exists():
        cfg |= json.loads(mine.read_text("utf-8"))
    store = base / "data" / "jobs.json"
    old = json.loads(store.read_text("utf-8")) if store.exists() else {}
    now = datetime.now(ZoneInfo(cfg["timezone"]))
    memo = base / ".cache" / "today.json"
    kept = json.loads(memo.read_text("utf-8")) if memo.exists() else {}
    if kept.get("day") == now.date().isoformat():
        sources.CACHE.update(kept["items"])
    data = collect(cfg, old, now)
    memo.parent.mkdir(parents=True, exist_ok=True)
    memo.write_text(json.dumps({"day": now.date().isoformat(), "items": sources.CACHE}, ensure_ascii=False), "utf-8")
    for s in data["sources"]:
        print(f"{s['state']:5} {s['key']:28} 읽음 {s['read']:4}  남김 {s['kept']:3}  {s['error']}")
    if not any(s["state"] == "ok" for s in data["sources"]):
        sys.exit("모든 사이트에서 수집에 실패해 기존 자료를 그대로 둡니다.")
    store.parent.mkdir(parents=True, exist_ok=True)
    if data["jobs"] != old.get("jobs"):  # 바뀐 공고가 없으면 저장소에 새 기록을 남기지 않는다
        store.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", "utf-8")
    page = base / "dist" / "index.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(build(data, (ROOT / "site" / "template.html").read_text("utf-8")), "utf-8")
    print(f"공고 {len(data['jobs'])}건 → {page}")
    if "--open" in sys.argv:
        webbrowser.open(page.as_uri())

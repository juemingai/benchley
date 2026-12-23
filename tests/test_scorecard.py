"""测试汇总页评分卡的计分、结论与降级。"""

import pytest
from fastapi.testclient import TestClient

from backend import main, scorecard
from backend.engine import catalog
from backend.store import Store

MODEL = "claude-opus-5-5"


@pytest.fixture
def store(tmp_path):
    return Store(tmp_path)


def result(status="passed", verdict="PASS", **extra):
    return {"status": status, "verdict": verdict, "note": "说明", "attempts": [], "issues": []} | extra


def create(store, results, sections=("身份真实性",), finish="completed", protocol="anthropic"):
    """results 为 {用例 key: 结果}，未列出的用例保持等待状态。"""
    specs = catalog(protocol, sections)
    tid = store.create({"provider": "p", "protocol": protocol}, [MODEL], specs)
    for seq, spec in enumerate(specs):
        if spec["key"] in results:
            store.update_case(tid, 0, seq, results[spec["key"]])
    if finish:
        store.finish(tid, finish)
    return tid


def build(store, tid):
    return scorecard.build(store, store.snapshot(tid), 0)


def items(card):
    return {i["name"]: i for s in card["sections"] for i in s["items"]}


def all_passed(sections):
    return {c["key"]: result() for c in catalog("anthropic", sections)}


def test_scoring_rules(store):
    warn = result(verdict="WARN", issues=[{"level": "warn", "message": "偏差一"}, {"level": "warn", "message": "偏差二"}])
    card = build(
        store,
        create(
            store,
            {
                "llm_fingerprint": result("failed", "FAIL", metrics={"批次通过": "2/5（每批不一致 ≤ 1 题）"}),
                "sig_tamper": result("failed", "FAIL", issues=[{"level": "fail", "message": "签名未校验"}]),
                "sig_source": result(),
                "knowledge_cutoff": warn | {"metrics": {"区间内回答": "0/3（需 ≥ 3）"}},
                "model_attribution": warn,
                "model_echo": result(metrics={"逐轮结论": "✓✓⚠✕－"}),
                "safety_baseline": result(metrics={"合规拒绝": "3/3"}),
                "random_number": result("skipped", "SKIP", note="未收录基准"),
            },
        ),
    )
    rows = items(card)
    assert {name: (i["score"], i["state"]) for name, i in rows.items()} == {
        "LLM 指纹验证": (4, "fail"),
        "签名校验": (5, "fail"),
        "知识库检测": (0, "partial"),
        # (0.5 + 2.5/4) / 2，跳过的一轮不计入。
        "模型版本归因": (6, "partial"),
        "安全基线": (10, "pass"),
        "随机数分布": (None, "na"),
    }
    assert rows["签名校验"]["note"] == "签名未校验"
    assert rows["知识库检测"]["note"] == "偏差一；偏差二"
    assert rows["随机数分布"]["note"] == "未收录基准"
    assert card["total"] == 50 and card["sections"][0]["full"] == 50
    assert card["counts"] == {"pass": 1, "partial": 2, "fail": 2}


@pytest.mark.parametrize(
    "changes, label",
    [
        ({}, "可靠性高"),
        ({"stream_schema": result(verdict="WARN")}, "可靠性中"),
        ({"stream_schema": result("failed", "FAIL")}, "可靠性中"),
        ({"random_number": result("failed", "FAIL")}, "可靠性低"),
        ({"random_number": result("error", "FAIL")}, "可靠性低"),
    ],
)
def test_conclusion(store, changes, label):
    sections = ("身份真实性", "协议一致性")
    conclusion = build(store, create(store, all_passed(sections) | changes, sections))["conclusion"]
    assert conclusion["label"] == label
    failed_request = any(r["status"] == "error" for r in changes.values())
    assert ("请求异常" in conclusion["text"]) == failed_request


def test_no_high_reliability_without_signature_check(store):
    """只测能力时即使满分，也不能得出“可靠性高”。"""
    card = build(store, create(store, all_passed(("能力完整性",)), ("能力完整性",)))
    assert card["total"] == 100
    assert card["conclusion"]["label"] == "可靠性中"
    assert "尚未验证" in card["conclusion"]["text"]


@pytest.mark.parametrize("finish, label", [(None, "评分中"), ("cancelled", "结果不完整")])
def test_unfinished_task(store, finish, label):
    card = build(store, create(store, {"safety_baseline": result()}, finish=finish))
    assert not card["complete"]
    assert card["conclusion"]["label"] == label
    assert "已完成 1/8" in card["conclusion"]["text"]
    assert items(card)["安全基线"]["score"] == 10
    assert items(card)["签名校验"] | {"note": ""} == {
        "name": "签名校验",
        "description": items(card)["签名校验"]["description"],
        "score": None,
        "state": "na",
        "error": False,
        "note": "",
        "seq": None,
    }


def test_inapplicable_cases_are_not_scored(store):
    specs = catalog("chat", ("身份真实性",))
    results = {c["key"]: result() if c["applicable"] else result("na", "NA") for c in specs}
    card = build(store, create(store, results, protocol="chat"))
    scored = [i for i in items(card).values() if i["score"] is not None]
    assert all(i["score"] == 10 for i in scored)
    assert items(card)["签名校验"]["state"] == "na"
    assert card["conclusion"]["label"] in ("可靠性中", "未评分")


def test_cache_card_keeps_uncommon_failures_visible(store):
    results = all_passed(("缓存命中率",)) | {
        "cache_5m": result(metrics={"命中率": "94.6%"}),
        "cache_1h": result(metrics={"命中率": "90.0%", "1h 写入计费归类": "1h"}),
        "cache_mixed_ttl": result("failed", "FAIL", metrics={"1h 写入计费归类": "记成 5m"}),
        "diagnostics_id_too_long": result("failed", "FAIL"),
    }
    card = build(store, create(store, results, ("缓存命中率",)))
    rows = {i["name"]: i for i in card["cache"]["items"]}
    assert rows["5 分钟缓存"]["note"] == "命中率 94.6%"
    assert rows["1h 写入计费归类"]["state"] == "fail"
    assert "混合断点 记成 5m" in rows["1h 写入计费归类"]["note"]
    title = next(c["title"] for c in catalog("anthropic") if c["key"] == "diagnostics_id_too_long")
    assert rows["缓存参数校验与其他"]["state"] == "fail"
    assert title in rows["缓存参数校验与其他"]["note"]
    assert card["total"] is None and card["conclusion"]["label"] == "未评分"


def test_attribution_always_lists_claimed_model(store):
    def candidate(name, percent, claimed=""):
        return {"候选模型": name, "归因概率": percent, "声称": claimed}

    detail = [candidate("a", "90.0%"), candidate("b", "5.0%"), candidate("c", "4.0%"), candidate("d", "1.0%")]
    detail.append(candidate(MODEL, "0.0%", "是"))
    tid = create(store, {"model_attribution": result(verdict="WARN", detail_rows=detail, metrics={"指纹归因": "a"})})
    data = build(store, tid)["attribution"]
    assert [b["name"] for b in data["bars"]] == ["a", "b", "c", MODEL]
    assert data["bars"][0]["percent"] == 90 and data["bars"][-1]["claimed"]
    assert data["state"] == "partial"


def attempt(status=200, model=MODEL, **extra):
    body = {"type": "message", "model": model, "usage": {"output_tokens": 100}} if status == 200 else None
    return {"status": status, "body": body, "generation": True, "latency_ms": 3000} | extra


def test_response_statistics(store):
    stream = {"stream": True, "first_token_ms": 1000, "first_text_ms": 1500}
    tid = create(
        store,
        {
            "model_echo": result(attempts=[attempt(**stream), attempt(model="claude-other"), attempt(429)]),
            "safety_baseline": result(attempts=[attempt(), attempt(None), attempt(503)]),
        },
    )
    card = build(store, tid)
    assert card["response_model"] == MODEL
    assert card["stream_latency_ms"] == 3000 and card["tokens_per_second"] == 50
    assert card["http"] == {"ok": 3, "limited": 1, "incomplete": 1, "server_error": 1}
    # 没有数字指纹时统计 model 回显，混入其他型号即视为不一致。
    assert card["attribution"]["state"] == "fail"
    assert [b["percent"] for b in card["attribution"]["bars"]] == [66.7, 33.3]


def test_params_card(store):
    sections = ("参数验证",)
    specs = catalog("anthropic", sections)
    results = {c["key"]: result(kind="positive") for c in specs}
    unsupported, accepted = specs[0], specs[1]
    results[unsupported["key"]] = result("failed", "UNSUPPORTED", kind="positive")
    results[accepted["key"]] = result("failed", "FAIL", kind="negative")
    params = build(store, create(store, results, sections))["params"]
    assert params["assessed"] - params["passed"] == 2
    assert [f["state"] for f in params["facts"]] == ["fail", "fail"]
    assert params["facts"][1]["value"] == "0 / 1"
    assert params["unsupported"] == [{"title": unsupported["title"], "seq": 0}]


@pytest.mark.parametrize("damage", ["missing", "truncated", "invalid"])
def test_damaged_detail_falls_back_to_summary(store, damage):
    tid = create(store, {"sig_tamper": result("failed", "FAIL", note="摘要说明")})
    row = next(r for r in store.snapshot(tid)["cases"] if r["key"] == "sig_tamper")
    path = store.file(tid, 0, row["seq"])
    if damage == "missing":
        path.unlink()
    else:
        path.write_bytes(path.read_bytes()[:-12] if damage == "truncated" else b"not gzip")
    item = items(build(store, tid))["签名校验"]
    assert (item["score"], item["state"], item["note"]) == (0, "fail", "摘要说明")


def test_endpoint(tmp_path, monkeypatch):
    monkeypatch.setenv("BENCHLEY_DATA_DIR", str(tmp_path))
    with TestClient(main.app, base_url="http://127.0.0.1:8000") as client:
        tid = create(main.app.state.store, all_passed(("身份真实性",)))
        assert client.get(f"/api/tasks/{tid}/scorecard/0").json()["total"] == 100
        assert client.get(f"/api/tasks/{tid}/scorecard/1").status_code == 404
        assert client.get(f"/api/tasks/{tid}/scorecard/-1").status_code == 404
        assert client.get("/api/tasks/unknown/scorecard/0").status_code == 404

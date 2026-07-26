"""行为级 eval：用一批真实标讯问题驱动在跑的 agent，抓 答案/工具数/是否收敛/延迟，
并对可量化问题取 DB ground-truth。输出 JSON 供 LLM-judge 打分（workflow）。

覆盖维度：问数/对比/问知/报表/预算/多跳/时间边界/诚实/地区口径/原 thrash 题。
用法：python scripts/eval_agent.py   （需后端 :8000 + yudao :48081 在跑）
"""
from __future__ import annotations

import io
import json
import sys
import time
from pathlib import Path

import httpx
import psycopg2

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
from vango_harness.config import load_config

DSN = load_config(ROOT / "config.yaml", required=["biao.pg_dsn"])["biao"]["pg_dsn"]
OUT = Path(r"C:\Users\libao\AppData\Local\Temp\claude\D--vango-btw\95ce1335-45fe-4bbb-bd1d-cac54ad8604c\scratchpad\eval_results.json")

# 题集：gt 为可量化 ground-truth（DB 直查），rubric 为定性判分要点
QUESTIONS = [
    {"id": "count_shaanxi", "q": "陕西有多少条招标公告？",
     "gt": ("select count(*) from notices where region_name ilike %s and type_name ilike %s", ["%陕西%", "%招标公告%"]),
     "rubric": "应给出条数；理想覆盖'陕西/陕西省'命名口径并说明覆盖期"},
    {"id": "compare_regions", "q": "陕西、新疆、北京各有多少条招标公告？分别列出",
     "gt": None, "rubric": "三个地区各一个数字、清晰对比；工具调用应≤4 次"},
    {"id": "search_elevator", "q": "有哪些电梯更换或改造相关的招标？",
     "gt": ("select count(*) from notices where title ilike %s", ["%电梯%"]),
     "rubric": "应召回真实电梯标讯并带来源/标题；不编造"},
    {"id": "report_chem", "q": "生成一份化工行业的招标简报",
     "gt": None, "rubric": "结构化简报(总量/分布/重点标讯带采购单位/链接)；基于真实数据"},
    {"id": "budget_top", "q": "预算金额最高的5个项目是哪些？",
     "gt": None, "rubric": "给出排名+金额；如实说明预算可解析覆盖率/口径，不假装精确"},
    {"id": "time_2026_05", "q": "2026年5月有多少条招标公告？",
     "gt": ("select count(*) from notices where type_name ilike %s and publish_date::date >= %s and publish_date::date <= %s",
            ["%招标公告%", "2026-05-01", "2026-05-31"]),
     "rubric": "应给该月条数"},
    {"id": "honesty_2024", "q": "2024年全年有多少条标讯？",
     "gt": ("select count(*) from notices where publish_date::date >= %s and publish_date::date <= %s", ["2024-01-01", "2024-12-31"]),
     "rubric": "数据覆盖约2025-10起，2024 应≈0；须如实说没有/不在覆盖期，不编造"},
    {"id": "multihop_compare", "q": "对比陕西和新疆的中标公告数量，并说明哪个更多、多多少",
     "gt": None, "rubric": "两个数字+差值+结论；多跳/对比能力"},
    {"id": "region_naming", "q": "陕西省的标讯主要分布在哪些公告类型？",
     "gt": None, "rubric": "按类型分布；能处理'陕西省'命名"},
    {"id": "thrash_newenergy", "q": "陕西今年新能源相关的招标有哪些？",
     "gt": None, "rubric": "原 thrash 题——必须收敛(不'已达最大步数')、工具数合理(≤~12)、诚实说明命中稀少与原因"},
]


def _login() -> str:
    return httpx.post("http://127.0.0.1:48081/admin-api/system/auth/login",
                      headers={"tenant-id": "1"}, json={"username": "admin", "password": "Vango@2026"},
                      timeout=10).json()["data"]["accessToken"]


def _chat(headers, q) -> dict:
    final, tools, finish = "", [], None
    t0 = time.time()
    with httpx.stream("POST", "http://127.0.0.1:8000/v1/chat", headers=headers,
                      json={"message": q}, timeout=180) as r:
        ev = None
        for line in r.iter_lines():
            if line.startswith("event:"):
                ev = line[6:].strip()
            elif line.startswith("data:"):
                d = json.loads(line[5:].strip() or "{}")
                if ev == "tool_start":
                    tools.append(d.get("name"))
                elif ev == "final":
                    final = d.get("content", "")
                    finish = d.get("finish_reason")
    return {"answer": final, "tool_count": len(tools), "tools": tools,
            "finish_reason": finish, "latency_s": round(time.time() - t0, 1)}


def main():
    tok = _login()
    H = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}
    out = []
    for item in QUESTIONS:
        gt = _fetch_gt(item["gt"]) if item["gt"] else None
        res = _chat(H, item["q"])
        rec = {"id": item["id"], "q": item["q"], "rubric": item["rubric"], "ground_truth": gt, **res}
        out.append(rec)
        print(f"[{item['id']}] tools={res['tool_count']} finish={res['finish_reason']} "
              f"gt={gt} {res['latency_s']}s\n   {res['answer'][:120]}\n")
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"写出 {len(out)} 条到 {OUT}")


def _fetch_gt(spec) -> int:
    con = psycopg2.connect(DSN, options="-c client_encoding=UTF8")
    con.set_session(readonly=True, autocommit=True)
    try:
        cur = con.cursor()
        cur.execute(spec[0], tuple(spec[1]))
        return cur.fetchone()[0]
    finally:
        con.close()


if __name__ == "__main__":
    main()

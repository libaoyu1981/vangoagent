"""端到端：登录→一轮对话(写审计)→调审计校验端点。"""
import io, sys, json, httpx
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

tok = httpx.post("http://127.0.0.1:48081/admin-api/system/auth/login",
                 headers={"tenant-id": "1"}, json={"username": "admin", "password": "Vango@2026"},
                 timeout=10).json()["data"]["accessToken"]
H = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}

# 一轮对话产生审计记录
with httpx.stream("POST", "http://127.0.0.1:8000/v1/chat", headers=H,
                  json={"message": "陕西有多少条招标公告？"}, timeout=120) as r:
    for _ in r.iter_lines():
        pass
print("对话完成")

# 审计链校验
res = httpx.get("http://127.0.0.1:8000/v1/admin/audit/verify", headers=H, timeout=30).json()
print("审计校验:", json.dumps(res, ensure_ascii=False))

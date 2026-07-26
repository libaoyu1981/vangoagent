"""记忆 e2e：POST 写一条记忆 → 全新会话提问 → 看是否被召回注入（跨会话记忆，区别于按线程的历史）。"""
import io, sys, json, httpx
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

tok = httpx.post("http://127.0.0.1:48081/admin-api/system/auth/login",
                 headers={"tenant-id": "1"}, json={"username": "admin", "password": "Vango@2026"},
                 timeout=10).json()["data"]["accessToken"]
H = {"Authorization": f"Bearer {tok}", "Content-Type": "application/json"}

# 1) 写一条记忆（确定性，绕开模型是否调 remember）
r = httpx.post("http://127.0.0.1:8000/v1/memories", headers=H,
               json={"content": "我主要关注陕西化工领域的标讯，预算一律按万元口径看", "name": "关注领域"}, timeout=20)
print("写记忆:", r.json())
print("记忆列表:", json.dumps(httpx.get("http://127.0.0.1:8000/v1/memories", headers=H, timeout=10).json(), ensure_ascii=False)[:200])

# 2) 全新会话（thread_id=None）问"我关注什么"——只有记忆被召回才答得出
final = ""
with httpx.stream("POST", "http://127.0.0.1:8000/v1/chat", headers=H,
                  json={"message": "我平时主要关注哪个领域、预算看哪个口径？"}, timeout=120) as resp:
    ev = None
    for line in resp.iter_lines():
        if line.startswith("event:"):
            ev = line[6:].strip()
        elif line.startswith("data:") and ev == "final":
            final = json.loads(line[5:].strip() or "{}").get("content", "")
print("新会话回答:", final[:300])

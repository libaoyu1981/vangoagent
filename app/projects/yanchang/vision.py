"""磅单视觉识别（能力①）：GLM 视觉 VLM-to-JSON。

平台首次"图像入口"——旁路服务，不走主对话 loop（内核 Message.content 仍仅 str）。
模型只把图片抽成对齐 weighbill 宽表的 JSON（白名单字段，读不出填 null、不编造）；
净重勾稽等规则校验是确定性代码；识别结果先进 drafts 暂存，人审确认后才确定性写 weighbill（AI 不入账）。
"""
from __future__ import annotations

import base64
import json
import re
from datetime import datetime

import httpx

# 图片 magic bytes（不信客户端 Content-Type，按文件头判定）
_IMG_MAGIC = (b"\xff\xd8\xff", b"\x89PNG\r\n\x1a\n", b"GIF87a", b"GIF89a", b"BM")


def is_image(data: bytes) -> bool:
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":  # webp
        return True
    return any(data.startswith(sig) for sig in _IMG_MAGIC)

# 对齐 weighbill 宽表的抽取字段（模型只填这些白名单字段）
FIELDS = [
    "ticket_type", "station_name", "source_system", "ticket_no", "vehicle_no", "carrier",
    "shipper", "consignee", "material_name", "gross_weight_t", "tare_weight_t", "net_weight_t",
    "gross_time", "tare_time", "ticket_time", "driver_name", "weigher", "amount_yuan",
]

_PROMPT = (
    "你是磅单识别器。仔细读这张磅单图片，抽取字段，只输出 JSON（不要多余文字、不要编造读不出的内容，读不出填 null）：\n"
    "ticket_type(电子磅单/纸质磅单), station_name(站点/出具站台), source_system(来源系统:神煤交易/秦岭云商/象屿象道/千云等), "
    "ticket_no(磅单号/计量单号), vehicle_no(车号/车牌号，必须保留中文省份简称如陕/晋/蒙，示例：陕K12345；只去掉黄牌/绿牌/环保等颜色或标签前缀，不要去掉省份简称), carrier(承运商/运输单位), "
    "shipper(发货单位/货场/供应商), consignee(收货单位), material_name(煤种/品名/物料/货物名称，按票面原文抽取，不要同义改写或泛化，例如票面写“煤类”就填“煤类”不要改成“煤炭”), "
    "gross_weight_t(毛重,吨;若 kg 则÷1000), tare_weight_t(皮重,吨), net_weight_t(净重,吨), "
    "gross_time(过毛/重车时间), tare_time(过皮/轻车时间), ticket_time(磅单/打印时间), "
    "driver_name(司机), weigher(司磅员/过磅员), amount_yuan(金额/单价,元)。\n"
    "重量统一换算为吨；时间统一 YYYY-MM-DD HH:MM:SS。只输出上述字段构成的一个 JSON 对象，所有值为单行标量（无换行）。"
)


def _parse(s: str) -> dict:
    """稳健提取 JSON：剥 ```fence、退而求其次取最外层 {...}。只取白名单字段（单行标量，避免裸换行破坏 JSON）。"""
    s = (s or "").strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, re.S)
    if m:
        s = m.group(1)
    elif not s.startswith("{"):
        m2 = re.search(r"\{.*\}", s, re.S)
        if m2:
            s = m2.group(0)
    obj = json.loads(s)
    return {k: obj.get(k) for k in FIELDS}


async def recognize_weighbill(image_bytes: bytes, mime: str, base_url: str, api_key: str, model: str) -> dict:
    """图片 → 对齐宽表的 JSON。多模态 OpenAI 兼容请求（GLM-5V-Turbo）。"""
    b64 = f"data:{mime};base64," + base64.b64encode(image_bytes).decode()
    payload = {
        "model": model, "temperature": 0.1, "stream": False,
        "messages": [{"role": "user", "content": [
            {"type": "image_url", "image_url": {"url": b64}},
            {"type": "text", "text": _PROMPT},
        ]}],
    }
    async with httpx.AsyncClient(timeout=90) as c:
        r = await c.post(f"{base_url.rstrip('/')}/chat/completions",
                         headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                         json=payload)
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
    return _parse(content)


_NUM = {"gross_weight_t", "tare_weight_t", "net_weight_t", "amount_yuan"}
_TIME = {"gross_time", "tare_time", "ticket_time"}
_TIME_FMTS = ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M",
              "%Y-%m-%d", "%Y/%m/%d", "%Y年%m月%d日 %H:%M:%S", "%Y年%m月%d日")
_PLATE_PROVINCES = "京津沪渝冀豫云辽黑湘皖鲁新苏浙赣鄂桂甘晋蒙陕吉闽贵粤青藏川宁琼使领"
_FULLWIDTH_TRANS = str.maketrans(
    "０１２３４５６７８９ＡＢＣＤＥＦＧＨＩＪＫＬＭＮＯＰＱＲＳＴＵＶＷＸＹＺ",
    "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ",
)
_PLATE_RE = re.compile(
    rf"([{_PLATE_PROVINCES}])\s*([A-Z])\s*([A-Z0-9挂学警港澳领使试超临]+)",
    re.I,
)


def _parse_time(v: str) -> str | None:
    """容错时间解析：归一为 YYYY-MM-DD HH:MM:SS；解析不出返回 None（避免非标格式让整条入库失败）。"""
    s = str(v).strip()
    try:
        return datetime.fromisoformat(s).strftime("%Y-%m-%d %H:%M:%S")
    except ValueError:
        pass
    for fmt in _TIME_FMTS:
        try:
            return datetime.strptime(s, fmt).strftime("%Y-%m-%d %H:%M:%S")
        except ValueError:
            continue
    return None


def _normalize_vehicle_no(v: object) -> str | None:
    """车牌归一：保留省份简称，只去掉颜色/环保等标签和分隔符。"""
    s = str(v).strip().upper().translate(_FULLWIDTH_TRANS)
    s = re.sub(r"(?:黄色|绿色|蓝色|黄牌|绿牌|蓝牌|新能源|环保|车牌|牌号|车号|车辆号|车辆号码)[:：]?", "", s)
    s = re.sub(r"^[黄绿蓝白黑]\s*", "", s)
    s = re.sub(r"[\s\-_/·.]", "", s)
    m = _PLATE_RE.search(s)
    if m:
        return "".join(m.groups())
    return s or None


def coerce(rec: dict) -> dict:
    """确认入库前的确定性清洗：数值转 float|None、时间归一、空/占位归 None。"""
    out: dict = {}
    for k in FIELDS:
        v = rec.get(k)
        if v in (None, "", "null", "-", "（空白）", "（空）"):
            out[k] = None
        elif k == "vehicle_no":
            out[k] = _normalize_vehicle_no(v)
        elif k in _NUM:
            try:
                num = float(re.sub(r"[^0-9.\-]", "", str(v)) or "x")
                out[k] = None if num != num else num  # 过滤 nan
            except ValueError:
                out[k] = None
        elif k in _TIME:
            out[k] = _parse_time(v)
        else:
            out[k] = str(v).strip() or None
    return out


def validate(rec: dict) -> list[str]:
    """确定性规则校验（不靠 AI）：净重勾稽 + 关键字段在册。返回未过项列表（空=通过）。"""
    issues: list[str] = []
    g, t, n = rec.get("gross_weight_t"), rec.get("tare_weight_t"), rec.get("net_weight_t")
    try:
        if g is not None and t is not None and n is not None:
            if abs(float(g) - float(t) - float(n)) > 0.05:  # 容差 50kg
                issues.append(f"净重勾稽不符：毛{g}-皮{t}≠净{n}")
    except (TypeError, ValueError):
        issues.append("重量字段非数值")
    if not rec.get("vehicle_no"):
        issues.append("缺车号")
    elif not re.match(rf"^[{_PLATE_PROVINCES}][A-Z]", str(rec.get("vehicle_no")).strip().upper()):
        issues.append("车号可能缺省份简称")
    if rec.get("net_weight_t") is None:
        issues.append("缺净重")
    return issues

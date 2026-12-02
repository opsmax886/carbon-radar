#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
碳雷达 · 中国工作日判断
============================================================
判断"今天该不该推送",规则:周一至周五 − 法定节假日 + 调休补班。

为什么需要一个专门模块:
  中国的"工作日"不等于"周一到周五" —— 春节/国庆会放长假,
  而节假日前后又常有"周末补班"。只写 cron 的 1-5 会算错,
  所以必须在代码里判断。

三级数据来源(按优先级,任何一级失败都不影响运行):
  1. config/holidays.yml  —— 手工覆盖(最高优先级,你自己填的一定算数)
  2. data/holidays_cache.json —— 从公开接口拉取并缓存的当年安排
  3. 兜底:只看周一到周五

缓存的意义:接口挂了也能用(取上一年/本年已缓存的数据),
并且每天只请求一次,不给接口添负担。
"""
from __future__ import annotations

import json
import os
import ssl
import urllib.request
from datetime import date, datetime, timedelta

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CONFIG_PATH = os.path.join(ROOT, "config", "holidays.yml")
CACHE_PATH = os.path.join(ROOT, "data", "holidays_cache.json")

# 公开的节假日接口。返回 {"code":0,"holiday":{"01-01":{"holiday":true,"date":"2026-01-01",...}}}
# holiday=true 表示放假;holiday=false 表示"调休补班"(周末要上班)。
API_URL = "https://timor.tech/api/holiday/year/{year}"


def _load_json(path: str, default):
    if os.path.exists(path):
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except (json.JSONDecodeError, OSError):
            pass
    return default


def _save_json(path: str, obj) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(obj, f, ensure_ascii=False, indent=1)


def load_override() -> dict:
    """读取 config/holidays.yml 里的手工覆盖。

    格式:
      holidays: ["2027-01-01", "2027-02-06"]   # 强制当作休息日
      workdays: ["2027-02-07"]                 # 强制当作工作日(补班)
    """
    if not os.path.exists(CONFIG_PATH):
        return {}
    try:
        import yaml
        with open(CONFIG_PATH, "r", encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    except Exception:  # noqa: BLE001
        return {}


def fetch_year(year: int, timeout: int = 12) -> dict[str, bool]:
    """从公开接口拉取某年的工作日安排,返回 {"YYYY-MM-DD": 是否工作日}。

    失败返回空字典,调用方会退回缓存或兜底逻辑。
    """
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    req = urllib.request.Request(
        API_URL.format(year=year),
        headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout, context=ctx) as r:
            data = json.loads(r.read().decode("utf-8", errors="ignore"))
    except Exception:  # noqa: BLE001
        return {}
    if not isinstance(data, dict) or data.get("code") != 0:
        return {}
    out: dict[str, bool] = {}
    for _k, v in (data.get("holiday") or {}).items():
        if not isinstance(v, dict):
            continue
        d = v.get("date")
        if not d:
            continue
        # holiday=true → 放假(非工作日);holiday=false → 调休补班(是工作日)
        out[str(d)] = not bool(v.get("holiday"))
    return out


def _cache_year(year: int, refresh: bool = True) -> dict[str, bool]:
    """取某一年的安排:优先缓存,缓存没有再请求接口。"""
    cache = _load_json(CACHE_PATH, {})
    key = str(year)
    if cache.get(key) and not refresh:
        return cache[key]
    fetched = fetch_year(year)
    if fetched:
        cache[key] = fetched
        _save_json(CACHE_PATH, cache)
        return fetched
    # 接口失败 → 用旧缓存;没有就只能兜底
    return cache.get(key, {})


def is_workday(day: date | None = None, refresh: bool = True) -> bool:
    """判断某天是否应该推送(中国工作日,含节假日与调休补班)。"""
    d = day or datetime.now().date()
    iso = d.isoformat()

    # 1) 手工覆盖最优先
    ov = load_override()
    if iso in set(map(str, (ov.get("holidays") or []))):
        return False
    if iso in set(map(str, (ov.get("workdays") or []))):
        return True

    # 2) 接口/缓存
    table = _cache_year(d.year, refresh=refresh)
    if iso in table:
        return table[iso]

    # 3) 兜底:周一到周五
    return d.weekday() < 5


def describe(day: date | None = None) -> str:
    """给日志用的一句人话说明。"""
    d = day or datetime.now().date()
    iso = d.isoformat()
    wk = "一二三四五六日"[d.weekday()]
    if is_workday(d, refresh=False):
        return f"{iso}(周{wk})是工作日"
    return f"{iso}(周{wk})不是工作日"


def next_workday(day: date | None = None) -> date:
    d = day or datetime.now().date()
    for i in range(1, 31):
        nd = d + timedelta(days=i)
        if is_workday(nd, refresh=False):
            return nd
    return d + timedelta(days=1)

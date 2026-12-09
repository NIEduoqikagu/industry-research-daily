#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""行业研究日报 · GitHub Actions 版数据刷新脚本

完全自包含：不依赖本机 WorkBuddy 技能目录，Token 只从环境变量读取。
本地运行：TUSHARE_TOKEN=xxx python3 refresh.py
GitHub Actions：从 Secrets 注入 TUSHARE_TOKEN。

数据源：Tushare Pro（https://api.waditu.com/dataapi）；仅做数据整理，不构成投资建议。
"""
import sys
import os
import json
import math
import datetime as _dt

import numpy as np
import pandas as pd

# ---------------- 自包含的基础工具（替代本机 _tscommon） ----------------
try:
    from zoneinfo import ZoneInfo
    CN_TZ = ZoneInfo("Asia/Shanghai")
except Exception:  # noqa: BLE001
    CN_TZ = _dt.timezone(_dt.timedelta(hours=8))

API_URL = "https://api.waditu.com/dataapi"
API_HOST = "api.waditu.com"


def now_cn():
    return _dt.datetime.now(CN_TZ)


def today_cn():
    return now_cn().strftime("%Y%m%d")


def get_token():
    for k in ("TUSHARE_TOKEN", "TS_TOKEN"):
        v = (os.environ.get(k) or "").strip()
        if v:
            return v
    raise RuntimeError(
        "TUSHARE_TOKEN_MISSING: 请在 GitHub 仓库 Settings -> Secrets and variables -> Actions "
        "中添加名为 TUSHARE_TOKEN 的 Secret；本地运行可用 TUSHARE_TOKEN=xxx python3 refresh.py"
    )


def redact(text):
    """日志脱敏：任何地方都不打印完整 Token。"""
    if not text:
        return text
    text = str(text)
    for k in ("TUSHARE_TOKEN", "TS_TOKEN"):
        tok = (os.environ.get(k) or "").strip()
        if tok and len(tok) >= 6:
            text = text.replace(tok, "****" + tok[-4:])
    return text


def api_meta():
    return {"api_host": API_HOST}


class TushareClient(object):
    """轻量 Tushare Pro 客户端：只依赖 requests + pandas，不依赖 tushare SDK。"""

    def __init__(self, token, timeout=60):
        self._token = token
        self._timeout = timeout

    def query(self, api_name, fields="", **kwargs):
        import requests
        req = {"api_name": api_name, "token": self._token, "params": kwargs, "fields": fields}
        try:
            res = requests.post(API_URL + "/" + api_name, json=req, timeout=self._timeout)
        except Exception as e:  # noqa: BLE001
            raise RuntimeError("network: " + redact(str(e))[:300])
        try:
            result = res.json()
        except ValueError:
            result = None
        if isinstance(result, dict) and result.get("code") not in (0, None):
            raise RuntimeError("[%s] %s" % (result.get("code"), redact(str(result.get("msg")))))
        if res.status_code != 200:
            raise RuntimeError("http_%s from %s" % (res.status_code, API_HOST))
        if not isinstance(result, dict) or result.get("code") != 0:
            raise RuntimeError("bad_response from %s" % API_HOST)
        data = result.get("data") or {}
        return pd.DataFrame(data.get("items") or [], columns=data.get("fields") or [])


pro = TushareClient(get_token())
HERE = os.path.dirname(os.path.abspath(__file__))

INDEXES = [
    ("000001.SH", "上证指数"),
    ("399001.SZ", "深证成指"),
    ("399006.SZ", "创业板指"),
    ("000300.SH", "沪深300"),
    ("000688.SH", "科创50"),
    ("000905.SH", "中证500"),
    ("000852.SH", "中证1000"),
    ("399005.SZ", "中小100"),
]

HIST_DAYS = 20
MF_DAYS = 5


def q(api, **params):
    df = pro.query(api, **params)
    return df if df is not None else pd.DataFrame()


def clean(x):
    if isinstance(x, (np.integer,)):
        return int(x)
    if isinstance(x, (np.floating, float)):
        f = float(x)
        return None if (math.isnan(f) or math.isinf(f)) else round(f, 4)
    if isinstance(x, (np.bool_, bool)):
        return bool(x)
    if pd.isna(x):
        return None
    return str(x)


def fmt_date(d):
    return "%s-%s-%s" % (d[:4], d[4:6], d[6:8])


def yi_from_qianyuan(x):
    """千元 -> 亿元"""
    return None if x is None else round(float(x) / 1e5, 2)


def fnum(v):
    try:
        return round(float(v), 2)
    except (TypeError, ValueError):
        return None


def median_pos(series, value):
    """value 在历史序列中的百分位（0-100）"""
    s = pd.Series([v for v in series if v is not None and not pd.isna(v)]).dropna()
    if len(s) < 2 or value is None:
        return None
    return round(float((s <= value).mean()) * 100, 1)


def main():
    log = {"steps": [], "rows": {}}
    today = today_cn()
    start_120 = (now_cn() - _dt.timedelta(days=125)).strftime("%Y%m%d")

    # ---------- 1. 交易日历 ----------
    cal = q("trade_cal", exchange="SSE", start_date=start_120, end_date=today)
    cal_days = sorted([str(r["cal_date"]) for r in cal.to_dict("records")
                       if str(r["is_open"]) == "1" and str(r["cal_date"]) <= today])
    if len(cal_days) < HIST_DAYS:
        raise RuntimeError("交易日历数据不足")
    recent = cal_days[-30:]
    log["steps"].append("trade_cal: %d 个交易日" % len(cal_days))

    # 探测最近一个有全市场日线数据的交易日
    probe = q("daily", trade_date=recent[-1])
    if len(probe) == 0:
        for d in reversed(recent[:-1]):
            probe = q("daily", trade_date=d)
            if len(probe) > 0:
                break
    if len(probe) == 0:
        raise RuntimeError("近期无全市场日线数据")
    trade_date = str(probe["trade_date"].iloc[0])
    idx_end = recent.index(trade_date)
    window = recent[max(0, idx_end - HIST_DAYS + 1): idx_end + 1]
    mf_window = window[-MF_DAYS:]
    log["trade_date"] = trade_date
    log["steps"].append("确认最新交易日 %s，回看 %d 日" % (trade_date, len(window)))

    # ---------- 2. 指数行情与估值 ----------
    idx_start = (now_cn() - _dt.timedelta(days=110)).strftime("%Y%m%d")
    indices = []
    for code, name in INDEXES:
        d = q("index_daily", ts_code=code, start_date=idx_start, end_date=today)
        if len(d) == 0:
            continue
        d = d.sort_values("trade_date")
        rows = d.tail(25).to_dict("records")
        cur = rows[-1]
        b = q("index_dailybasic", ts_code=code, start_date=idx_start, end_date=today)
        b = b.sort_values("trade_date") if len(b) else b
        br = b.tail(1).to_dict("records")[0] if len(b) else {}
        indices.append({
            "code": code,
            "name": name,
            "trade_date": str(cur["trade_date"]),
            "close": clean(cur["close"]),
            "change": clean(cur["change"]),
            "pct_chg": clean(cur["pct_chg"]),
            "amount_yi": yi_from_qianyuan(cur.get("amount")),
            "pe_ttm": clean(br.get("pe_ttm")),
            "pb": clean(br.get("pb")),
            "spark": [{"date": str(r["trade_date"]), "close": clean(r["close"])} for r in rows[-20:]],
        })
    log["rows"]["index_daily"] = len(indices)
    log["steps"].append("指数行情 %d 个" % len(indices))

    # ---------- 3. 全市场日线 / 估值 / 资金流 ----------
    daily_by_date = {trade_date: probe}
    for d in window:
        if d in daily_by_date:
            continue
        df = q("daily", trade_date=d)
        if len(df):
            daily_by_date[d] = df

    basic_by_date = {}
    for d in window:
        df = q("daily_basic", trade_date=d)
        if len(df):
            basic_by_date[d] = df

    mf_by_date = {}
    for d in mf_window:
        df = q("moneyflow", trade_date=d)
        if len(df):
            mf_by_date[d] = df
    log["rows"]["daily"] = sum(len(v) for v in daily_by_date.values())
    log["rows"]["daily_basic"] = sum(len(v) for v in basic_by_date.values())
    log["rows"]["moneyflow"] = sum(len(v) for v in mf_by_date.values())
    log["steps"].append("全市场日线 %d 日 / 估值 %d 日 / 资金流 %d 日" %
                        (len(daily_by_date), len(basic_by_date), len(mf_by_date)))

    # ---------- 4. 申万行业成分映射 ----------
    mem = q("index_member_all")
    if len(mem) == 0:
        raise RuntimeError("申万成分映射为空")
    mem = mem[mem["out_date"].isna()].copy()
    mem = mem.sort_values("in_date").drop_duplicates("ts_code", keep="last")
    mem = mem[mem["l1_name"].notna()]
    mapping = mem[["ts_code", "name", "l1_code", "l1_name", "l2_name"]].rename(
        columns={"l1_name": "industry", "l1_code": "industry_code", "l2_name": "sub_industry",
                 "name": "stock_name"})
    log["rows"]["index_member_all"] = len(mapping)
    log["steps"].append("申万一级行业映射 %d 只，%d 个行业" %
                        (len(mapping), mapping["industry"].nunique()))

    # ---------- 5. 市场概览 ----------
    d0 = daily_by_date.get(trade_date, pd.DataFrame())
    pct0 = pd.to_numeric(d0["pct_chg"], errors="coerce") if len(d0) else pd.Series(dtype=float)
    market = {
        "up": int((pct0 > 0).sum()),
        "down": int((pct0 < 0).sum()),
        "flat": int((pct0 == 0).sum()),
        "limit_up": int((pct0 >= 9.8).sum()),
        "limit_down": int((pct0 <= -9.8).sum()),
        "amount_yi": yi_from_qianyuan(pd.to_numeric(d0["amount"], errors="coerce").sum()) if len(d0) else None,
        "stock_count": int(len(d0)),
    }

    # ---------- 6. 行业聚合 ----------
    industry_stats = {}
    for name, g in mapping.groupby("industry"):
        industry_stats[name] = {
            "industry": name,
            "code": str(g["industry_code"].iloc[0]),
            "member_count": int(len(g)),
            "series": [],
            "pe_series": [],
            "net_mf": 0.0,
            "net_mf_5d": 0.0,
            "leader": None,
        }

    for d in window:
        dd = daily_by_date.get(d)
        if dd is None:
            continue
        joined = dd.merge(mapping, on="ts_code", how="inner")
        bb = basic_by_date.get(d)
        if bb is not None and len(bb):
            joined = joined.merge(bb[["ts_code", "total_mv", "pe_ttm", "pb"]], on="ts_code", how="left")
        else:
            joined["total_mv"] = np.nan
            joined["pe_ttm"] = np.nan
            joined["pb"] = np.nan
        joined["pct_chg"] = pd.to_numeric(joined["pct_chg"], errors="coerce")
        joined["amount"] = pd.to_numeric(joined["amount"], errors="coerce")
        joined["total_mv"] = pd.to_numeric(joined["total_mv"], errors="coerce")
        joined["pe_ttm"] = pd.to_numeric(joined["pe_ttm"], errors="coerce")
        joined["pb"] = pd.to_numeric(joined["pb"], errors="coerce")

        for name, sub in joined.groupby("industry"):
            st = industry_stats.setdefault(name, {"industry": name, "code": "", "member_count": 0,
                                                  "series": [], "pe_series": [], "net_mf": 0.0,
                                                  "net_mf_5d": 0.0, "leader": None})
            p = sub["pct_chg"].dropna()
            w = sub["total_mv"].fillna(0)
            if len(p) and w.loc[p.index].sum() > 0:
                pw = float((p * w.loc[p.index]).sum() / w.loc[p.index].sum())
            else:
                pw = float(p.mean()) if len(p) else 0.0
            pe = sub["pe_ttm"].dropna()
            pe = pe[(pe > 0) & (pe < 500)]
            st["series"].append({
                "date": d,
                "pct_weighted": round(pw, 4),
                "pct_equal": round(float(p.mean()), 4) if len(p) else 0.0,
                "up": int((p > 0).sum()),
                "down": int((p < 0).sum()),
                "amount_yi": yi_from_qianyuan(sub["amount"].sum()),
                "pe_median": round(float(pe.median()), 2) if len(pe) else None,
            })
            if len(pe):
                st["pe_series"].append(round(float(pe.median()), 2))

            if d == trade_date:
                st["member_count"] = int(len(sub))
                st["code"] = str(sub["industry_code"].iloc[0]) if "industry_code" in sub else st["code"]
                if len(p):
                    # 排除新股上市首日/复牌等异常涨幅（>30%），避免领涨股失真
                    cand = sub[sub["pct_chg"] <= 30]
                    if len(cand) == 0:
                        cand = sub
                    li = cand["pct_chg"].idxmax()
                    row = sub.loc[li]
                    st["leader"] = {
                        "name": str(row.get("stock_name", "") or row.get("name", "")),
                        "code": str(row.get("ts_code", "")),
                        "pct_chg": clean(row.get("pct_chg")),
                    }

    # 行业资金流
    for d in mf_window:
        mf = mf_by_date.get(d)
        if mf is None:
            continue
        joined = mf.merge(mapping, on="ts_code", how="inner")
        joined["net_mf_amount"] = pd.to_numeric(joined["net_mf_amount"], errors="coerce").fillna(0)
        for name, sub in joined.groupby("industry"):
            st = industry_stats.setdefault(name, {"industry": name, "code": "", "member_count": 0,
                                                  "series": [], "pe_series": [], "net_mf": 0.0,
                                                  "net_mf_5d": 0.0, "leader": None})
            val = float(sub["net_mf_amount"].sum())
            st["net_mf_5d"] += val
            if d == trade_date:
                st["net_mf"] = val

    # 最新估值（市值、PB）
    b0 = basic_by_date.get(trade_date, pd.DataFrame())
    if len(b0):
        jb = b0.merge(mapping, on="ts_code", how="inner")
        jb["total_mv"] = pd.to_numeric(jb["total_mv"], errors="coerce")
        jb["pb"] = pd.to_numeric(jb["pb"], errors="coerce")
        for name, sub in jb.groupby("industry"):
            st = industry_stats.setdefault(name, {"industry": name, "code": "", "member_count": 0,
                                                  "series": [], "pe_series": [], "net_mf": 0.0,
                                                  "net_mf_5d": 0.0, "leader": None})
            st["total_mv_yi"] = round(float(sub["total_mv"].sum() / 1e4), 2)  # 万元 -> 亿元
            pb = sub["pb"].dropna()
            pb = pb[(pb > 0) & (pb < 100)]
            st["pb_median"] = round(float(pb.median()), 2) if len(pb) else None

    industries = []
    for name, st in industry_stats.items():
        series = st["series"]
        if not series:
            continue
        cur = series[-1]
        pcts = [x["pct_weighted"] for x in series]
        pe_med = cur.get("pe_median")
        industries.append({
            "industry": name,
            "code": st["code"],
            "member_count": st["member_count"],
            "pct": cur["pct_weighted"],
            "pct_equal": cur["pct_equal"],
            "pct_5d": round(float(sum(pcts[-5:])), 2),
            "pct_20d": round(float(sum(pcts)), 2),
            "up": cur["up"],
            "down": cur["down"],
            "amount_yi": cur["amount_yi"],
            "net_mf": round(st["net_mf"] / 1e4, 2),       # 万元 -> 亿元
            "net_mf_5d": round(st["net_mf_5d"] / 1e4, 2),
            "pe_ttm": pe_med,
            "pb": st.get("pb_median"),
            "pe_percentile": median_pos(st["pe_series"], pe_med),
            "total_mv_yi": st.get("total_mv_yi"),
            "leader": st["leader"],
            "series": series,
        })
    industries.sort(key=lambda x: x["pct"], reverse=True)
    log["steps"].append("行业聚合完成 %d 个" % len(industries))

    # ---------- 7. 沪深港通 / 龙虎榜 ----------
    hsgt = q("moneyflow_hsgt", start_date=window[0], end_date=trade_date)
    hsgt_rows = []
    if len(hsgt):
        for r in hsgt.sort_values("trade_date").tail(20).to_dict("records"):
            hsgt_rows.append({
                "date": str(r["trade_date"]),
                "north": fnum(r.get("north_money")),   # 万元
                "south": fnum(r.get("south_money")),
                "hgt": fnum(r.get("hgt")),
                "sgt": fnum(r.get("sgt")),
            })

    top = q("top_list", trade_date=trade_date)
    top_rows = []
    if len(top):
        top = top.sort_values("net_amount", ascending=False)
        seen = set()
        for r in top.to_dict("records"):
            key = str(r["ts_code"])
            if key in seen:
                continue
            seen.add(key)
            if len(top_rows) >= 12:
                break
            top_rows.append({
                "name": str(r.get("name", "")),
                "code": str(r.get("ts_code", "")),
                "close": clean(r.get("close")),
                "pct_change": clean(r.get("pct_change")),
                "net_amount_yi": round(float(r.get("net_amount") or 0) / 1e8, 3),
                "reason": str(r.get("reason", "")),
            })

    hsgt10 = q("hsgt_top10", trade_date=trade_date)
    hsgt10_rows = []
    if len(hsgt10):
        for r in hsgt10.sort_values("amount", ascending=False).head(12).to_dict("records"):
            close_v = fnum(r.get("close"))
            chg = fnum(r.get("change"))
            # hsgt_top10 的 change 为涨跌额（元），换算成涨跌幅
            chg_pct = round(chg / (close_v - chg) * 100, 2) if (close_v and chg is not None and (close_v - chg) != 0) else None
            hsgt10_rows.append({
                "name": str(r.get("name", "")),
                "code": str(r.get("ts_code", "")),
                "market_type": str(r.get("market_type", "")),
                "close": close_v,
                "change_pct": chg_pct,
                "amount_yi": round(float(r.get("amount") or 0) / 1e8, 3),
            })

    # ---------- 8. 输出 ----------
    payload = {
        "meta": {
            "trade_date": trade_date,
            "trade_date_cn": fmt_date(trade_date),
            "fetched_at": now_cn().strftime("%Y-%m-%d %H:%M:%S"),
            "source": "Tushare Pro",
            "api_host": api_meta().get("api_host"),
            "timezone": "Asia/Shanghai",
            "demo": False,
            "history_days": len(window),
            "limitations": [
                "申万行业涨跌为成分股按当日总市值加权计算，非申万官方行业指数点位（sw_daily 接口无权限）",
                "行业 PE/PB 为成分股中位数，剔除负值/极端值；分位为本脚本 %d 日样本内分位" % len(window),
                "涨停/跌停按全市场涨跌幅 ≥9.8% / ≤-9.8% 统计，未区分 ST 与 20% 涨跌幅板块",
                "新闻/公告接口（news、anns_d）当前账号无权限，未接入资讯模块",
            ],
        },
        "indices": indices,
        "market": market,
        "northbound": hsgt_rows,
        "industries": industries,
        "toplist": top_rows,
        "hsgt_top10": hsgt10_rows,
    }

    out_path = os.path.join(HERE, "data.js")
    js_payload = "window.DASHBOARD_DATA = " + json.dumps(payload, ensure_ascii=False, default=clean) + ";"
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(js_payload + "\n")

    # index.html 为自包含版时，同步更新内嵌数据，保证 Pages 打开即最新
    html_path = os.path.join(HERE, "index.html")
    if os.path.isfile(html_path):
        import re
        with open(html_path, encoding="utf-8") as f:
            html = f.read()
        new_html, cnt = re.subn(
            r"<script>\nwindow\.DASHBOARD_DATA = .*?\n</script>",
            "<script>\n" + js_payload + "\n</script>",
            html, count=1, flags=re.S)
        if cnt == 1:
            with open(html_path, "w", encoding="utf-8") as f:
                f.write(new_html)
            log["steps"].append("已同步 index.html 内嵌数据")

    log["ok"] = True
    log["output"] = out_path
    log["size_kb"] = round(os.path.getsize(out_path) / 1024, 1)
    print(json.dumps(log, ensure_ascii=False, default=clean))


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(json.dumps({"ok": False, "error": redact(str(e))[:500]}, ensure_ascii=False))
        sys.exit(1)

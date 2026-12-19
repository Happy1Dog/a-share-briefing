#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
一体化流程 · 数据抓取模块（增量数据库版，2026-12-10 重构）

核心变化（用户要求：每次只收集新增数据并维护数据库，而不是重新收集全部）：
  1. 持久数据库 data/db/：每个序列一个 JSON（index_sh / mkt / margin / hsi /
     ixic / nvda / gold / oil / btc / cny / ust10），跨期累积、只增不减。
  2. 增量更新：每次运行只抓取「库内最后日期之后」的新数据 + 重叠 3 天修订位
     （防止 Tushare/东财回填修正），合并进库。
  3. 快照派生：data/YYYYMMDD.json（简报生成所需格式，与旧版完全兼容）
     从数据库切片派生，不再直接来自全量抓取。
  4. prev_amt_yi（昨日全市场成交额，万亿）从 mkt 库自动计算，
     不再需要内容层手工补（修复 12/10 踩坑）。

数据源与口径（沿用既有踩坑修正）：
  - tushare：A股指数 / 全市场成交额(pro.daily 求和) / 两融(rzye/1e8, T+1披露) /
    港股恒指 / 离岸人民币(USDCNH 中间价)
  - 东方财富 push2his：纳指 / 英伟达 / COMEX黄金 / WTI原油 / 比特币(IBIT)
  - FRED：美国10年国债收益率(DGS10)

用法：
  python code/fetch_data.py                 # 增量更新到最新交易日并产出快照
  python code/fetch_data.py --date 20261210 # 增量更新到指定交易日
  python code/fetch_data.py --bootstrap     # 仅用历史快照种子建库（不联网）
"""
import os
import sys
import json
import time
import argparse
import urllib.request

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
DB_DIR = os.path.join(ROOT, 'data', 'db')

# ---------- 配置 ----------
def _load(name):
    with open(os.path.join(BASE, name), 'r', encoding='utf-8') as f:
        return json.load(f)

TS_CFG = _load('tushare_config.json')
FRED_CFG = _load('fred_config.json')

import tushare as ts
ts.set_token(TS_CFG['token'])
PRO = ts.pro_api()

FRED_KEY = FRED_CFG['api_key']
UA = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0 Safari/537.36'

# 绕过系统代理直连数据源
_NO_PROXY = urllib.request.ProxyHandler({})
_OPENER = urllib.request.build_opener(_NO_PROXY)

# 快照覆盖窗口：近两年交易日（与旧版 YEAR_DAYS=505 一致）
YEAR_DAYS = 505
# 增量抓取时向前重叠的天数：重抓最近 N 条并覆盖写回，吸收数据源回填修正
OVERLAP = 3

# 各序列在库中的文件名与类型
SERIES_SIMPLE = ['ixic', 'nvda', 'gold', 'oil', 'btc', 'cny', 'ust10']  # {dates, close}
INDEX_KEYS = ['sh', 'sz', 'cyb', 'kc']                                  # {dates, close, pct, amt}


def _get(url, timeout=25):
    req = urllib.request.Request(url, headers={'User-Agent': UA, 'Referer': 'https://quote.eastmoney.com/'})
    with _OPENER.open(req, timeout=timeout) as r:
        return r.read().decode('utf-8')


def fetch_em_kline(secid, beg, end, retries=4, delay=8, fallback=None):
    """东方财富历史K线：返回 (dates, close)。"""
    def _one(sid):
        url = ('https://push2his.eastmoney.com/api/qt/stock/kline/get'
               '?secid=%s&fields1=f1,f2,f3,f4,f5,f6&fields2=f51,f52,f53,f54,f55,f56,f57,f58'
               '&klt=101&fqt=1&beg=%s&end=%s' % (sid, beg, end))
        j = json.loads(_get(url))
        d = j.get('data')
        if d and d.get('klines'):
            klines = d['klines']
            return ([k.split(',')[0].replace('-', '') for k in klines],
                    [float(k.split(',')[2]) for k in klines])
        return None, None
    for i in range(retries):
        try:
            d, c = _one(secid)
            if d:
                return d, c
        except Exception as e:
            print('  EM retry %d/%d (%s): %s' % (i + 1, retries, secid, str(e)[:60]))
        time.sleep(delay)
    if fallback:
        print('  [降级] %s -> %s' % (secid, fallback))
        try:
            d, c = _one(fallback)
            if d:
                return d, c
        except Exception as e:
            print('  fallback ERR %s: %s' % (fallback, str(e)[:60]))
    return [], []


def fetch_fred(series_id, beg, end):
    """FRED 日度观测：返回 (dates, values)。"""
    b = '%s-%s-%s' % (beg[:4], beg[4:6], beg[6:])
    e = '%s-%s-%s' % (end[:4], end[4:6], end[6:])
    url = ('https://api.stlouisfed.org/fred/series/observations'
           '?series_id=%s&api_key=%s&file_type=json'
           '&observation_start=%s&observation_end=%s&sort_order=asc' % (series_id, FRED_KEY, b, e))
    dates, vals = [], []
    try:
        j = json.loads(_get(url))
        for o in j.get('observations', []):
            v = o.get('value')
            if v and v != '.':
                dates.append(o['date'].replace('-', ''))
                vals.append(float(v))
    except Exception as e:
        print('  FRED %s ERR: %s' % (series_id, str(e)[:80]))
    return dates, vals


def _trade_cal(beg, end):
    """返回交易日列表（升序）。"""
    cal = PRO.trade_cal(exchange='SSE', start_date=beg, end_date=end, is_open='1')
    return sorted(cal['cal_date'].tolist())


# ==================== 数据库层 ====================

def _db_path(name):
    return os.path.join(DB_DIR, 'series_%s.json' % name)


def load_store(name):
    p = _db_path(name)
    if os.path.exists(p):
        with open(p, 'r', encoding='utf-8') as f:
            return json.load(f)
    return None


def save_store(name, store):
    os.makedirs(DB_DIR, exist_ok=True)
    with open(_db_path(name), 'w', encoding='utf-8') as f:
        json.dump(store, f, ensure_ascii=False)


def _merge_series(store, new_dates, new_vals, val_key='close'):
    """按日期合并序列进库。

    store 结构：{'dates': [...], '<列名>': [...], ...}（多列均按 dates 对齐）。
    新值覆盖同日旧值（吸收数据源回填修订）；新日期在其他列补 None。
    """
    if store is None or not store.get('dates'):
        store = {'dates': [], val_key: []}
    keys = [k for k in store.keys() if k != 'dates']
    if val_key not in keys:
        keys.append(val_key)
        store[val_key] = [None] * len(store['dates'])
    maps = {k: dict(zip(store['dates'], store[k])) for k in keys}
    for d, v in zip(new_dates, new_vals):
        maps[val_key][d] = v
    dates = sorted(set(store['dates']) | set(new_dates))
    out = {'dates': dates}
    for k in keys:
        out[k] = [maps[k].get(d) for d in dates]
    return out


def bootstrap_stores():
    """用既有 data/*.json 快照合并建库（只在本机库为空时使用）。"""
    snaps = []
    data_dir = os.path.join(ROOT, 'data')
    if os.path.isdir(data_dir):
        for f in sorted(os.listdir(data_dir)):
            if f.endswith('.json') and f != 'db':
                snaps.append(os.path.join(data_dir, f))
    n_idx = n_simple = 0
    for sp in snaps:
        try:
            with open(sp, 'r', encoding='utf-8') as f:
                d = json.load(f)
        except Exception:
            continue
        # 指数序列（4 维）
        for key in INDEX_KEYS:
            a = d.get('index', {}).get(key)
            if not a:
                continue
            st = load_store('index_%s' % key)
            dates = [x[0] for x in a]
            st = _merge_series(st, dates, [x[1] for x in a], 'close')
            st = _merge_series(st, dates, [x[2] for x in a], 'pct')
            st = _merge_series(st, dates, [x[3] for x in a], 'amt')
            save_store('index_%s' % key, st)
            n_idx += 1
        # mkt
        mk = d.get('mkt')
        if mk and mk.get('dates'):
            st = load_store('mkt')
            st = _merge_series(st, mk['dates'], mk['amt'], 'amt')
            save_store('mkt', st)
        # margin
        mg = d.get('margin')
        if mg and mg.get('dates'):
            st = load_store('margin')
            st = _merge_series(st, mg['dates'], mg['val'], 'val')
            save_store('margin', st)
        # hsi
        hs = d.get('hsi')
        if hs and hs.get('dates'):
            st = load_store('hsi')
            st = _merge_series(st, hs['dates'], hs['close'], 'close')
            save_store('hsi', st)
        # 简单序列
        for key in SERIES_SIMPLE:
            s = d.get(key)
            if s and s.get('dates'):
                st = load_store(key)
                st = _merge_series(st, s['dates'], s['close'], 'close')
                save_store(key, st)
                n_simple += 1
    print('[bootstrap] 快照种子建库完成：%d 个快照, 指数库 %d 项, 简单序列 %d 项' % (
        len(snaps), n_idx, n_simple))


def _fetch_beg(store):
    """增量抓取起点：库内倒数第 OVERLAP 条（重叠修订位）。库空则 None。"""
    if store and store.get('dates'):
        return store['dates'][-OVERLAP]
    return None


def update_stores(target):
    """增量更新所有序列库到 target。只抓新增 + OVERLAP 重叠。"""
    # 确保库存在（空库则先从历史快照种子建库，避免重新抓两年）
    if not os.path.isdir(DB_DIR) or not os.path.exists(_db_path('index_sh')):
        print('[db] 本地库为空，先用历史快照种子建库 ...')
        bootstrap_stores()

    # 交易日历（廉价，每次都取）
    cal = _trade_cal('20240101', target)

    # --- A股指数 ---
    print('[1/5] 增量更新 A股指数 ...')
    for key, code in [('sh', '000001.SH'), ('sz', '399001.SZ'),
                      ('cyb', '399006.SZ'), ('kc', '000688.SH')]:
        st = load_store('index_%s' % key)
        beg = _fetch_beg(st) or cal[0]
        df = PRO.index_daily(ts_code=code, start_date=beg, end_date=target)
        if len(df):
            df = df.sort_values('trade_date')
            st = _merge_series(st, [r['trade_date'] for _, r in df.iterrows()],
                               [round(r['close'], 2) for _, r in df.iterrows()], 'close')
            st = _merge_series(st, [r['trade_date'] for _, r in df.iterrows()],
                               [round(r['pct_chg'], 2) for _, r in df.iterrows()], 'pct')
            st = _merge_series(st, [r['trade_date'] for _, r in df.iterrows()],
                               [round(r['amount'] / 100000, 1) for _, r in df.iterrows()], 'amt')
            save_store('index_%s' % key, st)
        n = len(st['dates']) if st else 0
        print('  index_%s: 库内 %d 条（本次起抓 %s）' % (key, n, beg))

    # --- 全市场成交额（只抓缺失的交易日，不再循环 505 天） ---
    print('[2/5] 增量更新 全市场成交额 ...')
    st = load_store('mkt')
    have = set(st['dates']) if st else set()
    beg = _fetch_beg(st)
    # 需要检查的交易日：从重叠起点之后的所有交易日
    if beg:
        check_days = [d for d in cal if d >= beg]
    else:
        check_days = cal[-YEAR_DAYS:]
    missing = [d for d in check_days if d not in have]
    print('  需检查 %d 天，其中缺失 %d 天' % (len(check_days), len(missing)))
    for d in missing:
        try:
            df = PRO.daily(trade_date=d)
            if len(df):
                st = _merge_series(st, [d], [round(df['amount'].sum() / 100000, 1)], 'amt')
        except Exception as e:
            print('  daily %s ERR: %s' % (d, str(e)[:50]))
        time.sleep(0.12)
    save_store('mkt', st)

    # --- 两融 ---
    print('[3/5] 增量更新 两融余额 ...')
    st = load_store('margin')
    beg = _fetch_beg(st) or cal[-YEAR_DAYS]
    margin = PRO.margin(start_date=beg, end_date=target)
    if len(margin):
        margin = margin.sort_values('trade_date')
        mgy = margin.groupby('trade_date')['rzye'].sum() / 1e8
        # 过滤不完整披露（单日值 < 前一日 60% 视为残缺）
        dates_ok, vals_ok = [], []
        vals = list(mgy.items())
        for i, (d, v) in enumerate(vals):
            if i > 0 and v < vals[i - 1][1] * 0.6:
                continue
            dates_ok.append(d)
            vals_ok.append(round(float(v), 1))
        st = _merge_series(st, dates_ok, vals_ok, 'val')
        save_store('margin', st)
    print('  margin: 库内 %d 条（本次起抓 %s）' % (len(st['dates']), beg))

    # --- 港股恒指 ---
    st = load_store('hsi')
    beg = _fetch_beg(st) or cal[-YEAR_DAYS]
    df = PRO.index_global(ts_code='HSI', start_date=beg, end_date=target)
    if len(df):
        df = df.sort_values('trade_date')
        st = _merge_series(st, [r['trade_date'] for _, r in df.iterrows()],
                           [round(r['close'], 1) for _, r in df.iterrows()], 'close')
        save_store('hsi', st)

    # --- 东财序列（美股/黄金/原油/比特币） ---
    print('[4/5] 增量更新 美股/黄金/原油/比特币（东财） ...')
    for key, secid, kw in [('ixic', '100.NDX', {}), ('nvda', '105.NVDA', {}),
                           ('gold', '101.GC00Y', {'retries': 5, 'delay': 12, 'fallback': '1.518880'}),
                           ('oil', '102.CL00Y', {'retries': 5, 'delay': 12, 'fallback': '1.501018'}),
                           ('btc', '105.IBIT', {})]:
        st = load_store(key)
        beg = _fetch_beg(st) or '20241201'
        d, c = fetch_em_kline(secid, beg, target, **kw)
        if d:
            st = _merge_series(st, d, c, 'close')
            save_store(key, st)
        print('  %s: 库内 %d 条（本次起抓 %s）' % (key, len(st['dates']), beg))

    # --- 离岸人民币 + 美债10Y ---
    print('[5/5] 增量更新 离岸人民币 + 美债10Y ...')
    st = load_store('cny')
    beg = _fetch_beg(st) or '20241201'
    df = PRO.fx_daily(ts_code='USDCNH.FXCM', start_date=beg, end_date=target)
    if len(df):
        df = df.sort_values('trade_date')
        st = _merge_series(st, [r['trade_date'] for _, r in df.iterrows()],
                           [round((r['bid_close'] + r['ask_close']) / 2, 4) for _, r in df.iterrows()],
                           'close')
        save_store('cny', st)
    st = load_store('ust10')
    beg = _fetch_beg(st) or '20241201'
    d, c = fetch_fred('DGS10', beg, target)
    if d:
        st = _merge_series(st, d, c, 'close')
        save_store('ust10', st)
    print('  cny: %d 条, ust10: %d 条' % (len(load_store('cny')['dates']), len(st['dates'])))


def build_snapshot(target):
    """从数据库派生 data/YYYYMMDD.json（格式与旧版完全兼容）。"""
    cal = _trade_cal('20240101', target)
    trade_days = cal[-YEAR_DAYS:]
    day_set = set(trade_days)

    out = {'date': target}

    # A股指数（按快照交易日窗口切片）
    idx = {}
    for key in INDEX_KEYS:
        st = load_store('index_%s' % key)
        m_c = dict(zip(st['dates'], st['close']))
        m_p = dict(zip(st['dates'], st['pct']))
        m_a = dict(zip(st['dates'], st['amt']))
        a = [[d, m_c[d], m_p[d], m_a[d]] for d in trade_days
             if d in m_c and d in m_p and d in m_a]
        idx[key] = a
    out['index'] = idx

    # 全市场成交额
    st = load_store('mkt')
    mm = dict(zip(st['dates'], st['amt']))
    mkt_dates = [d for d in trade_days if d in mm]
    out['mkt'] = {'dates': mkt_dates, 'amt': [mm[d] for d in mkt_dates]}

    # prev_amt_yi：mkt 库中 target 前一个交易日的成交额（万亿）——自动计算
    prev_amt_yi = None
    if target in mm:
        pos = mkt_dates.index(target)
        if pos > 0:
            prev_amt_yi = round(mm[mkt_dates[pos - 1]] / 10000, 2)
    elif mkt_dates:
        prev_amt_yi = round(mm[mkt_dates[-1]] / 10000, 2)
    if prev_amt_yi:
        out['prev_amt_yi'] = prev_amt_yi

    # 两融
    st = load_store('margin')
    mv = dict(zip(st['dates'], st['val']))
    mg_dates = [d for d in trade_days if d in mv]
    out['margin'] = {'dates': mg_dates, 'val': [mv[d] for d in mg_dates]}

    # 港股恒指
    st = load_store('hsi')
    hc = dict(zip(st['dates'], st['close']))
    h_dates = [d for d in trade_days if d in hc]
    out['hsi'] = {'dates': h_dates, 'close': [hc[d] for d in h_dates]}

    # 恒生科技：tushare 常无数据，保持空（内容层可修正）
    out['hstech'] = {'dates': [], 'close': []}

    # 简单序列（近一年）——必须按 target 截断（2026-12-19 实锤：回填历史日期时
    # 全量带入库内更新的海外数据，12/15 快照里出现 12/18 美股收盘）
    for key in SERIES_SIMPLE:
        st = load_store(key)
        ds = [d for d in st['dates'] if d <= target]
        cs = [v for d, v in zip(st['dates'], st['close']) if d <= target]
        out[key] = {'dates': ds, 'close': cs}

    # 当日涨跌家数/涨跌停/成交额前十（单日抓取，廉价）
    print('[snapshot] 抓取 %s 当日涨跌家数/涨跌停/成交额前十 ...' % target)
    df = PRO.daily(trade_date=target)
    daily = df
    up = (daily['pct_chg'] > 0).sum()
    down = (daily['pct_chg'] < 0).sum()
    flat = (daily['pct_chg'] == 0).sum()
    zt = (daily['pct_chg'] >= 9.8).sum()
    dt = (daily['pct_chg'] <= -9.8).sum()
    out['breadth'] = {
        'up': int(up), 'down': int(down), 'flat': int(flat),
        'zt': int(zt), 'dt': int(dt),
        'total_amt': round(float(daily['amount'].sum() / 100000), 0)
    }
    top50 = daily.nlargest(50, 'amount')
    out['heat'] = {
        'top50_avg': round(float(top50['pct_chg'].mean()), 2),
        'top50_med': round(float(top50['pct_chg'].median()), 2),
        'all_avg': round(float(daily['pct_chg'].mean()), 2)
    }
    names = PRO.stock_basic(exchange='', list_status='L', fields='ts_code,name')
    name_map = dict(zip(names['ts_code'], names['name']))
    top10 = daily.nlargest(10, 'amount')
    out['top10'] = [
        {
            'name': name_map.get(r['ts_code'], r['ts_code']),
            'code': r['ts_code'],
            'pct_chg': round(float(r['pct_chg']), 2),
            'close': round(float(r['close']), 2),
            'amount': round(float(r['amount'] / 100000), 1)
        }
        for _, r in top10.iterrows()
    ]
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', default='', help='交易日 YYYYMMDD，默认最新交易日')
    ap.add_argument('--bootstrap', action='store_true', help='仅用历史快照种子建库，不联网、不产快照')
    a = ap.parse_args()

    if a.bootstrap:
        bootstrap_stores()
        # 打印各库覆盖区间
        for name in ['index_sh', 'mkt', 'margin', 'hsi'] + SERIES_SIMPLE:
            st = load_store(name)
            if st and st['dates']:
                print('  %-10s %s ~ %s (%d 条)' % (name, st['dates'][0], st['dates'][-1], len(st['dates'])))
        return

    if a.date:
        target = a.date
    else:
        import datetime
        today = datetime.date.today().strftime('%Y%m%d')
        cal = _trade_cal('20200101', today)
        target = cal[-1]

    print('目标交易日:', target)
    update_stores(target)
    data = build_snapshot(target)

    out_path = os.path.join(ROOT, 'data', '%s.json' % target)
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(data, f, ensure_ascii=False, indent=1)
    print('\nOK 已写入', out_path)
    print('指数点数 sh=%d 全市场成交额=%d 两融=%d' % (
        len(data['index']['sh']),
        len(data['mkt']['amt']), len(data['margin']['val'])))
    print('纳指=%d 英伟达=%d 黄金=%d 原油=%d 比特币=%d' % (
        len(data['ixic']['close']), len(data['nvda']['close']),
        len(data['gold']['close']), len(data['oil']['close']), len(data['btc']['close'])))
    print('prev_amt_yi(自动)=%s' % data.get('prev_amt_yi'))


if __name__ == '__main__':
    main()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
build_premarket.py — 盘前版构建器（2026-12-19 v2，一天一期制）

2026-12-19 用户确立：每天只出一期（06:00 盘前版），不再有晚间收盘复盘版。
盘前版数据语义：
  - A股部分 = 上一交易日收盘（当天尚未开盘/未收盘，最新可用即昨日收盘）
  - 海外部分 = 最新隔夜（美股/商品/比特币今晨已收盘，美债/恒指按源节奏）
因此每期开头必须先增量抓「上一交易日」的 A 股收盘入 series 缓存，
否则次日基底会永远停在旧日期（数据链断裂）。

流程（一条命令完成数据层全部工作）：
  1. data_date = 上一交易日（_trade_cal 判定）
  2. fetch_data.update_stores(D)：增量抓全部序列入 data/db/series_*.json
     （A股只会到 data_date；海外抓到 D，即今日凌晨隔夜）
  3. fetch_data.build_snapshot(data_date)：标准快照（近一年窗口，A股+海外截至 data_date）
  4. 快照标记盘前语义：date=D, data_date=data_date, mode=premarket
  5. 海外 8 序列 + 恒指追加 data_date 之后的新行（今日隔夜行）
  6. content 继承：复制最近一期 content JSON 为骨架 + cover 初稿 + 待重写清单
  7. 打印隔夜摘要（LLM 撰写依据，无需通读全量数据）

输出：
  data/D.json      盘前快照（date=D, data_date=上一交易日, mode=premarket）
  content/D.json   盘前 content 骨架（含 _盘前待重写 清单）

用法：
  python code/build_premarket.py --date 20261222
"""
import os
import sys
import json
import copy
import argparse
import datetime

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
sys.path.insert(0, BASE)

from fetch_data import (_trade_cal, update_stores, build_snapshot,
                        load_store, SERIES_SIMPLE)

WEEK_CN = ['周一', '周二', '周三', '周四', '周五', '周六', '周日']


def find_base_content(date):
    """自动找 content/ 下最近一期 < date 的 JSON；回填场景（补跑历史日期）无更早
    content 时，回退用最早一期作骨架并告警（正常每日运行不受影响）。"""
    best = None
    earliest = None
    for fn in os.listdir(os.path.join(ROOT, 'content')):
        if fn.endswith('.json') and len(fn) == 13 and fn[:8].isdigit():
            if fn[:8] < date and (best is None or fn[:8] > best):
                best = fn[:8]
            if earliest is None or fn[:8] < earliest:
                earliest = fn[:8]
    if best is None and earliest:
        print('!! 回填模式：content/ 无早于 %s 的骨架，回退用最早一期 %s 继承'
              % (date, earliest))
        best = earliest
    return best


def build_premarket_snapshot(date):
    """构建盘前快照：增量抓数 → 标准快照 → 盘前标记 → 隔夜追加。"""
    cal = _trade_cal('20240101', date)
    past = [d for d in cal if d < date]
    if not past:
        print('!! 交易日历异常：无早于 %s 的交易日' % date)
        sys.exit(2)
    data_date = past[-1]
    if data_date > datetime.date.today().strftime('%Y%m%d'):
        print('!! data_date=%s 在未来（当日无收盘数据），无法构建盘前快照'
              '（试跑请选 data_date 为过去日期的目标日）' % data_date)
        sys.exit(2)
    print('[盘前] 简报日 %s | A股数据日 data_date = %s' % (date, data_date))

    print('[盘前] 增量抓取（A股到 %s，海外到 %s）...' % (data_date, date))
    update_stores(date)  # 增量库：全序列，重叠 3 天修订位

    print('[盘前] 派生标准快照（截至 %s）...' % data_date)
    snap = build_snapshot(data_date)
    snap['date'] = date
    snap['data_date'] = data_date
    snap['mode'] = 'premarket'

    # 海外序列追加 data_date 之后的新行（今日凌晨隔夜收盘）
    # 回填检测（2026-12-19 实锤：补跑历史日期时把"今天"的最新隔夜追加进去，
    # 导致 12/15 简报里出现 12/18 美股收盘数据）：库内 A股末项 > data_date
    # 说明是补跑，海外一律以 data_date 截断为准（该日美股收盘 = 当时可见的最新隔夜）
    sh_store = load_store('index_sh')
    backfill = bool(sh_store['dates']) and sh_store['dates'][-1] > data_date
    summary = []
    if backfill:
        print('[盘前] 回填模式：库内末项 %s > data_date %s，跳过隔夜追加（海外同样截至 data_date）'
              % (sh_store['dates'][-1], data_date))
        for key in SERIES_SIMPLE + ['hsi']:
            st = snap[key]
            summary.append('%s: 末项 %s = %s（回填：截至 %s，无隔夜追加）'
                           % (key, st['dates'][-1] if st['dates'] else '-',
                              st['close'][-1] if st['close'] else None, data_date))
    else:
        for key in SERIES_SIMPLE + ['hsi']:
            st = load_store(key)
            extra = [(d, v) for d, v in zip(st['dates'], st['close'])
                     if d > data_date and v is not None]
            n_new = 0
            if extra:
                have = set(snap[key]['dates'])
                add = [(d, v) for d, v in extra if d not in have]
                n_new = len(add)
                snap[key]['dates'] += [a[0] for a in add]
                snap[key]['close'] += [a[1] for a in add]
            last_d = snap[key]['dates'][-1] if snap[key]['dates'] else '-'
            last_v = snap[key]['close'][-1] if snap[key]['close'] else None
            summary.append('%s: 末项 %s = %s（隔夜新增 %d 行）' % (key, last_d, last_v, n_new))
    return snap, data_date, summary


def build_content(date, base_date, base_content):
    """盘前 content 骨架：继承 + cover 初稿 + 待重写清单。"""
    c = copy.deepcopy(base_content)
    wd = WEEK_CN[datetime.date(int(date[:4]), int(date[4:6]), int(date[6:])).weekday()]
    bd = '%s-%s-%s' % (base_date[:4], base_date[4:6], base_date[6:])
    cd = '%s-%s-%s' % (date[:4], date[4:6], date[6:])
    c['_说明'] = ('%s 简报内容 · 盘前版（一天一期制；由 %s 骨架继承 + 隔夜海外增量；'
                  'A股数据截至 %s 收盘。LLM 只需重写 _盘前待重写 列出的字段，其余继承不动。）'
                  % (cd, bd, bd))
    c['cover'] = '%s（%s盘前）· A股信息差简报（盘面数据截至 %s 收盘，隔夜海外已更新） ｜ 作者：李小白' % (cd, wd, bd)
    c['_盘前待重写'] = ['us_stock', 'us_bond', 'oil', 'other_assets', 'analysis']
    return c


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', required=True, help='盘前目标日 YYYYMMDD（今天）')
    a = ap.parse_args()
    date = a.date

    snap, data_date, summary = build_premarket_snapshot(date)

    out_path = os.path.join(ROOT, 'data', '%s.json' % date)
    with open(out_path, 'w', encoding='utf-8') as f:
        json.dump(snap, f, ensure_ascii=False)
    print('written', out_path)

    base_date = find_base_content(date)
    if base_date:
        with open(os.path.join(ROOT, 'content', '%s.json' % base_date), 'r', encoding='utf-8') as f:
            base_content = json.load(f)
        content = build_content(date, base_date, base_content)
    else:
        print('!! 无历史 content 可继承，仅输出数据（content 需 LLM 全量撰写）')
        content = None
    if content:
        content_path = os.path.join(ROOT, 'content', '%s.json' % date)
        with open(content_path, 'w', encoding='utf-8') as f:
            json.dump(content, f, ensure_ascii=False)
        print('written', content_path)

    print('A股数据末项 data_date = %s | 简报日期 date = %s' % (data_date, date))
    print('--- 隔夜摘要（LLM 撰写依据，勿再通读快照）---')
    for s in summary:
        print('  ' + s)
    if content:
        print('待 LLM 重写字段:', ', '.join(content['_盘前待重写']))
    sh = snap['index']['sh']
    print('沪指 %s: 收 %s %s%%' % (sh[-1][0], sh[-1][1], sh[-1][2]))
    print('mkt 末值 %s 亿 | prev_amt_yi %s' % (
        snap['mkt']['amt'][-1], snap.get('prev_amt_yi')))


if __name__ == '__main__':
    main()

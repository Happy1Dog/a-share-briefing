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
    content 时，回退用最早一期作骨架并告警（正常每日运行不受影响）。
    2026-12-19 修复：earliest 也只认 < date 的文件——否则重跑回填日期时会
    继承"自己上一次的产物"，把过期骨架永久焊死在历史版本里。"""
    best = None
    earliest = None
    for fn in os.listdir(os.path.join(ROOT, 'content')):
        if fn.endswith('.json') and len(fn) == 13 and fn[:8].isdigit():
            if fn[:8] >= date:
                continue  # 目标日当天及之后的 content 一律不作骨架
            if best is None or fn[:8] > best:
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


def fetch_news_material(data_date, days=3):
    """抓 data_date 及前两天的新浪财经快讯 + 新闻联播标题，供 LLM 撰写「核心新闻」栏。
    2026-12-19 实锤：此前 news 栏直接继承旧期骨架，12/15 页面上挂着 12/18 的新闻，
    被用户抓包。失败不阻断流程（返回空 → news 栏降级为说明块）。
    tushare news 接口无权限时回退新浪财经滚动 API（只有最新新闻，回填历史日期
    不可用——否则会把"今天"的新闻塞进历史版，时间穿越）。"""
    from fetch_data import PRO
    out = []
    base = datetime.date(int(data_date[:4]), int(data_date[4:6]), int(data_date[6:]))
    for i in range(days):
        d = (base - datetime.timedelta(days=i)).strftime('%Y%m%d')
        for src, tag, cap in (('sina', '新浪财经', 30), ('cctv', '新闻联播', 15)):
            try:
                df = PRO.news(src=src, date=d)
            except Exception as e:
                print('!! news %s %s 抓取失败: %s' % (src, d, e))
                continue
            if df is None or df.empty:
                continue
            if 'datetime' in df.columns:
                df = df.sort_values('datetime', ascending=False)
            for _, r in df.head(cap).iterrows():
                t = str(r.get('title', '') or '')[:60]
                body = str(r.get('content', '') or '')[:80].replace('\n', ' ')
                out.append('[%s %s] %s | %s' % (d, tag, t, body))
    if out:
        return out[:120]
    # 免费兜底：仅当 data_date 就是最近两三天（正常每日盘前运行）才用"最新"新闻
    today = datetime.date.today()
    if base >= today - datetime.timedelta(days=2):
        try:
            import urllib.request
            from fetch_data import _OPENER, UA
            url = ('https://feed.mix.sina.com.cn/api/roll/get'
                   '?pageid=153&lid=2516&num=50&page=1')
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with _OPENER.open(req, timeout=15) as r:
                d = json.loads(r.read().decode('utf-8'))
            data = (d.get('result') or {}).get('data') or []
            for it in data:
                ts = int(float(it.get('ctime') or 0))
                dt = datetime.datetime.fromtimestamp(ts)
                if dt.date() < base:
                    continue  # 只要 data_date 当天及之后的快讯
                out.append('[%s 新浪财经] %s' % (dt.strftime('%Y%m%d %H:%M'),
                                                str(it.get('title', '') or '')[:70]))
            print('tushare news 无权限，改用新浪滚动兜底：%d 条' % len(out))
        except Exception as e:
            print('!! 新浪滚动兜底也失败: %s（news 栏将用补课说明块）' % e)
    return out[:120]


_H2_STYLE = ('font-size:19px;color:#0b3d91;margin-top:28px;padding-top:8px;'
             'border-top:1px solid #e6e9ef;')
_NOTE_P_STYLE = ('margin:6px 0;font-size:13px;color:#5a6b7f;line-height:1.8;')


def _backfill_note(section, title):
    """补课版说明块：该文字栏目依赖当日盘后实时资讯，无历史存档，不做虚构还原。"""
    body = ('补课说明：本期为历史补课版，「%s」栏目依赖当日盘后实时资讯采集，'
            '无历史存档，不做虚构还原，故暂缺。' % section)
    if title.startswith('🎯'):
        return ('<div class="opinion">\n<p style="font-size:13px;font-weight:600;'
                'color:#16324f;margin-bottom:4px;">%s</p>\n<p style="%s">%s</p>\n</div>'
                % (title, _NOTE_P_STYLE, body))
    return ('<h2 style="%s">%s</h2>\n<p style="%s">%s</p>' % (_H2_STYLE, title, _NOTE_P_STYLE, body))


def backfill_notes():
    """回填版三个无存档文字栏的诚实占位（calendar/news 兜底 + opinion）。"""
    return {
        'calendar': _backfill_note('日历推送', '① 日历推送（下周 · 重要事项）'),
        'news': _backfill_note('核心新闻', '② 本周核心新闻'),
        'opinion': _backfill_note('机构观点', '🎯 主流机构观点（本周，含来源）'),
    }


def heat_from_snapshot(snap):
    """补课版温度/量能标签：从快照硬数据派生（沪指涨跌 + 成交额环比），
    涨跌家数与板块热度无历史存档，如实标注。"""
    sh = (snap.get('index') or {}).get('sh') or []
    amt = (snap.get('mkt') or {}).get('amt') or []
    prev = snap.get('prev_amt_yi')
    if not sh:
        return '缩量', '市场热度数据无当日存档（补课版暂缺）。'
    last = sh[-1]
    pct = float(last[2]) if last[2] is not None else 0.0
    tot = (amt[-1] / 10000.0) if amt else None
    prev_t = prev if prev is not None else (amt[-2] / 10000.0 if len(amt) > 1 else None)
    if tot is not None and prev_t:
        tag = '放量' if tot > prev_t else '缩量'
    else:
        tag = '缩量'
    note = ('沪指收 %s（%+.2f%%），两市成交 %s 万亿（前一日 %s 万亿）。'
            '涨跌家数与板块热度无当日存档（补课版暂缺）。'
            % (last[1], pct,
               '%.2f' % tot if tot is not None else '-',
               '%.2f' % prev_t if prev_t else '-'))
    return tag, note


def build_content(date, base_date, base_content, snap=None, data_date=None):
    """盘前 content 骨架：继承 + cover 初稿 + 待重写清单。
    2026-12-19 新增：骨架晚于数据日（补跑历史日期）时，日历/新闻/机构观点是
    「未来内容」——直接继承会时间穿越（12/15 页面挂 12/18 机构观点被用户抓包），
    替换为诚实说明块 + 从快照派生温度标签。"""
    wd = WEEK_CN[datetime.date(int(date[:4]), int(date[4:6]), int(date[6:])).weekday()]
    cd = '%s-%s-%s' % (date[:4], date[4:6], date[6:])
    stale = bool(data_date and base_date and base_date > data_date)
    if base_date is None:
        print('!! 无历史 content 可继承：日历/机构观点用说明块，news 交 LLM 依快讯撰写')
        _notes = backfill_notes()
        c = {'calendar': _notes['calendar'],
             'opinion': _notes['opinion'],
             'news': _notes['news']}
        bd = data_date or date
        bd = '%s-%s-%s' % (bd[:4], bd[4:6], bd[6:])
        c['_说明'] = ('%s 简报内容 · 盘前版（无历史骨架，LLM 全量撰写）' % cd)
        if snap is not None:
            c['heat_tag'], c['heat_note'] = heat_from_snapshot(snap)
    else:
        c = copy.deepcopy(base_content)
        bd = '%s-%s-%s' % (base_date[:4], base_date[4:6], base_date[6:])
        c['_说明'] = ('%s 简报内容 · 盘前版（一天一期制；由 %s 骨架继承 + 隔夜海外增量；'
                      'A股数据截至 %s 收盘。LLM 只需重写 _盘前待重写 列出的字段，其余继承不动。）'
                      % (cd, bd, bd))
        if stale:
            print('!! 骨架 %s 晚于数据日 %s：日历/新闻/机构观点为后期内容，替换为补课说明块'
                  % (base_date, data_date))
            c.update(backfill_notes())
            if snap is not None:
                c['heat_tag'], c['heat_note'] = heat_from_snapshot(snap)
            c['prev_close'] = {}
            c['prev_amt_yi'] = None
    c['cover'] = '%s（%s盘前）· A股信息差简报（盘面数据截至 %s 收盘，隔夜海外已更新） ｜ 作者：李小白' % (cd, wd, bd)
    # news 一律交 LLM 依快讯材料重写（材料由 fetch_news_material 注入）
    c['_盘前待重写'] = ['us_stock', 'us_bond', 'oil', 'other_assets', 'analysis', 'news']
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
    material = fetch_news_material(data_date)
    print('新闻快讯材料 %d 条（LLM 撰写 news 栏依据）' % len(material))
    if base_date:
        with open(os.path.join(ROOT, 'content', '%s.json' % base_date), 'r', encoding='utf-8') as f:
            base_content = json.load(f)
        content = build_content(date, base_date, base_content, snap=snap, data_date=data_date)
    else:
        content = build_content(date, None, None, snap=snap, data_date=data_date)
    content['_news_material'] = material
    content_path = os.path.join(ROOT, 'content', '%s.json' % date)
    with open(content_path, 'w', encoding='utf-8') as f:
        json.dump(content, f, ensure_ascii=False)
    print('written', content_path)

    print('A股数据末项 data_date = %s | 简报日期 date = %s' % (data_date, date))
    print('--- 隔夜摘要（LLM 撰写依据，勿再通读快照）---')
    for s in summary:
        print('  ' + s)
    print('待 LLM 重写字段:', ', '.join(content['_盘前待重写']))
    sh = snap['index']['sh']
    print('沪指 %s: 收 %s %s%%' % (sh[-1][0], sh[-1][1], sh[-1][2]))
    print('mkt 末值 %s 亿 | prev_amt_yi %s' % (
        snap['mkt']['amt'][-1], snap.get('prev_amt_yi')))


if __name__ == '__main__':
    main()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
一体化流程 · 简报防错校验（2026-12-10 新增）

背景：12/10 发邮件后发现资产小图全空白 + 旧数值 —— gen_briefing 的
mini-grid 替换正则提前截断，导致模板旧卡片残留 + canvas ID 重复。
为"bug 不重复发生"，生成后必须跑本脚本；任何一项 FAIL 都以非 0 退出，
pipeline 接此步骤，坏文件不可能再流入发送/发布环节。

校验项：
  V1  mini-grid 唯一（无旧卡片残留）
  V2  canvas ID 无重复（重复 => 旧卡片画不出曲线）
  V3  无旧卡片残留特征字符串（"数据截至 MM/DD"）
  V4  cover 无重复前缀（不得出现"覆盖：覆盖："）
  V5  mini 卡片最新值与 data JSON 一致（抽样：英伟达/黄金/美债/比特币/人民币）
  V6  量能卡含 放量/缩量 或有 prev 值（无"待数据"占位）
  V7  温度卡非"待判断"占位（content 层须提供 heat_tag/heat_note）
  V8  标题日期正确（A股信息差简报 · YYYY-MM-DD）
  V9  数据区脚本含数据末项日期（window.SH_DATES 末项 = data_date，默认 = date）
  V10 无残留占位符（"待数据"）

盘前版（2026-12-19 新增）：data JSON 带 data_date 字段（A股收盘数据实际末项，
盘前版 = 上一交易日，简报日期 = date）。V6/V9/V11 校验数据末项日期而非简报日期。

用法：
  python code/verify_briefing.py --date 20261210
  python code/verify_briefing.py --html output/2026-12-10/final_20261210.html --data data/20261210.json
"""
import os
import re
import sys
import json
import argparse

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)


def _fmt_date(d):
    return '%s-%s-%s' % (d[:4], d[4:6], d[6:])


def run_checks(html_path, data):
    html = open(html_path, encoding='utf-8').read()
    results = []  # (编号, 名称, ok, 详情)

    def check(vid, name, ok, detail=''):
        results.append((vid, name, ok, detail))

    date = data['date']
    # 数据末项日期：盘前版 data_date=上一交易日（< date）；收盘版两者相同
    ddate = data.get('data_date') or date
    premarket = ddate != date

    # V1 mini-grid 唯一
    n_mini = html.count('<div class="mini-grid">')
    check('V1', 'mini-grid 唯一（无旧卡片残留）', n_mini == 1, '出现 %d 次' % n_mini)

    # V2 canvas ID 无重复
    ids = re.findall(r'canvas id="(c[A-Za-z]+)"', html)
    dup = sorted(set(i for i in ids if ids.count(i) > 1))
    check('V2', 'canvas ID 无重复', len(dup) == 0,
          ('重复: ' + ', '.join(dup)) if dup else '共 %d 个' % len(ids))

    # V3 旧卡片残留特征
    residue = re.findall(r'数据截至 \d+/\d+', html)
    check('V3', '无旧卡片残留（数据截至 MM/DD）', len(residue) == 0, str(residue[:3]))

    # V4 cover 无重复前缀
    check('V4', 'cover 无重复前缀', '覆盖：覆盖：' not in html)

    # V5 mini 卡片值与 data JSON 一致（抽样）
    samples = [
        ('英伟达 nvda', 'nvda', 2), ('黄金 gold', 'gold', 2),
        ('美债 ust10', 'ust10', 2), ('比特币 btc', 'btc', 2),
        ('人民币 cny', 'cny', 4),
    ]
    v5_ok, v5_detail = True, []
    for label, key, nd in samples:
        arr = data.get(key, {}).get('close') or []
        if not arr:
            continue
        expect = ('%.4f' if key == 'cny' else '%.2f') % arr[-1]
        if expect not in html:
            v5_ok = False
            v5_detail.append('%s=%s 缺失' % (label, expect))
    check('V5', 'mini 卡片值与 data JSON 一致', v5_ok, '; '.join(v5_detail) or '全部命中')

    # V6 量能卡存在且为当期数据（2026-12-19 加强：旧检查被新闻文本误判通过）
    # 量能卡特征：`<p class="lbl">成交额</p>` 恰好 1 次且属于 cards 卡片块，
    # 卡内"收盘"小字/副行必须含数据末项日期（MM/DD 形式），且含 放量/缩量。
    mmdd = ddate[4:6] + '/' + ddate[6:]
    n_amt = html.count('<p class="lbl">成交额</p>')
    v6_ok, v6_detail = n_amt == 1, '出现 %d 次' % n_amt
    if v6_ok:
        i_amt = html.find('<p class="lbl">成交额</p>')
        region = html[i_amt:i_amt + 1200]
        if ('放量' not in region and '缩量' not in region):
            v6_ok, v6_detail = False, '量能卡无 放量/缩量'
        elif mmdd not in region:
            v6_ok, v6_detail = False, '量能卡不含当期日期 %s（疑似残留上一期）' % mmdd
    check('V6', '量能卡存在且为当期数据', v6_ok, v6_detail)

    # V7 温度卡非待判断
    v7 = '待判断' not in html
    check('V7', '温度卡非"待判断"占位', v7)

    # V8 标题日期
    m = re.search(r'<title>([^<]*)</title>', html)
    want_title = 'A股信息差简报 · %s' % _fmt_date(date)
    check('V8', '标题日期正确', bool(m) and want_title in m.group(1),
          m.group(1) if m else '无标题')

    # V9 数据区脚本含数据末项日期（盘前版 = data_date；收盘版 = date）
    m2 = re.search(r'window\.SH_DATES = \[(.*?)\];', html, re.S)
    v9_ok = False
    if m2:
        dates = re.findall(r'"(\d{8})"', m2.group(1))
        v9_ok = bool(dates) and dates[-1] == ddate
    check('V9', '数据区 SH_DATES 末项 = %s%s' % (ddate, '（盘前版）' if premarket else ''), v9_ok)

    # V10 无占位符
    check('V10', '无"待数据"占位符', '待数据' not in html)

    # V11 图表副标题"截至 MM/DD"不残留旧日期（以数据末项日期为准）
    stale = [s for s in re.findall(r'截至 (\d{1,2}/\d{1,2})', html) if s != mmdd]
    check('V11', '图表副标题截至日期 = %s%s' % (mmdd, '（盘前版）' if premarket else ''),
          len(stale) == 0, str(stale[:3]))

    # V12 结构区块完整性：成交额前十表格必须存在且唯一
    n_top10 = html.count('今日成交额前十个股')
    check('V12', '成交额前十表格存在', n_top10 == 1, '出现 %d 次' % n_top10)

    # V13 图表区结构完整性（2026-12-19 新增：防替换正则误吞图表/滑块）
    # 主图 4 canvas + 滑块 2 元件 + mini 7 canvas，缺一即主脚本报错、全部图表空白
    for anchor, expect in [('chartSh', 1), ('chartCyb', 1), ('chartAmt', 1),
                           ('chartMargin', 1), ('sliderWrap', 1), ('rangeLabel', 1),
                           ('miniSliderWrap', 1), ('handleL', 1), ('handleR', 1)]:
        n = html.count('id="%s"' % anchor)
        if n != expect:
            check('V13', '图表区结构完整', False, '%s 出现 %d 次（应为 %d）' % (anchor, n, expect))
            break
    else:
        n_canvas = len(re.findall(r'<canvas', html))
        check('V13', '图表区结构完整', n_canvas >= 11, 'canvas 共 %d 个（含 4 主图 + 7 mini）' % n_canvas)

    # V14 长文字区已按 content JSON 重写（防替换锚点丢失后静默空转——
    # 2026-12-19 实锤：美股/美债/原油/其余资产四锚点在模板链中丢失，五个
    # 文本段替换全部 no-op，页面文字停留在旧期，结构校验全过、无人发现）
    cpath = os.path.join(ROOT, 'content', '%s.json' % date)
    if os.path.exists(cpath):
        with open(cpath, 'r', encoding='utf-8') as f:
            _c = json.load(f)

        def _ns(t):
            return re.sub(r'\s+', '', re.sub(r'<[^>]+>', '', t or ''))

        _H = _ns(html)
        _bad = []
        for _f in ('analysis', 'us_stock', 'us_bond', 'oil', 'other_assets', 'news'):
            _t = _ns(_c.get(_f, ''))
            if _t and _t[:60] not in _H:
                _bad.append(_f)
        check('V14', '长文字区已按 content 重写', not _bad,
              ('未生效: %s' % ', '.join(_bad)) if _bad else '6 字段探针全部命中')
    else:
        check('V14', '长文字区已按 content 重写', True, '(无 content JSON，跳过)')

    return results


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', default='')
    ap.add_argument('--html', default='')
    ap.add_argument('--data', default='')
    a = ap.parse_args()

    if a.html:
        html_path = a.html
        date_m = re.search(r'(\d{8})', os.path.basename(a.html))
        date = date_m.group(1) if date_m else ''
    else:
        date = a.date
        html_path = os.path.join(ROOT, 'output', _fmt_date(date), 'final_%s.html' % date)

    data_path = a.data or os.path.join(ROOT, 'data', '%s.json' % date)
    if not os.path.exists(html_path):
        print('找不到 %s' % html_path)
        sys.exit(2)
    if not os.path.exists(data_path):
        print('找不到 %s' % data_path)
        sys.exit(2)
    with open(data_path, 'r', encoding='utf-8') as f:
        data = json.load(f)

    results = run_checks(html_path, data)
    n_fail = 0
    print('=' * 56)
    print('简报防错校验：%s' % html_path)
    print('=' * 56)
    for vid, name, ok, detail in results:
        mark = 'PASS' if ok else 'FAIL'
        if not ok:
            n_fail += 1
        print('  [%s] %s %s  %s' % (mark, vid, name, detail))
    print('=' * 56)
    if n_fail:
        print('结果：%d 项 FAIL —— 禁止发布/发送！' % n_fail)
        sys.exit(1)
    print('结果：全部 PASS ✓')
    sys.exit(0)


if __name__ == '__main__':
    main()

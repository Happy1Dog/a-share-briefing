#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
一体化流程 · 简报生成器

读取：
  - data/YYYYMMDD.json        （行情数据，由 fetch_data.py 产出）
  - content/YYYYMMDD.json     （新闻/日历/分析/观点等文字内容，由 AI 填写）
基于最新一期 final HTML 模板，生成当日 final HTML，输出到 output/YYYY-MM-DD/（不覆盖）。

用法：
  python code/gen_briefing.py --date 20261204
  python code/gen_briefing.py --date 20261204 --tmpl output/2026-12-03/final_20261203.html
"""
import os
import re
import json
import argparse

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)

# ---------------------------------------------------------------- 悬浮数据提示
# 2026-12-19 新增：所有 canvas 图表（沪指/创业板/成交额/两融/7 张资产小图）
# 鼠标滑动显示「日期 + 点位/数值」十字参考线与气泡。幂等注入（模板自带则跳过）。
# 坐标换算与 drawIndexChart/drawAmt/drawMargin/drawMini 保持一致（pad/exp 复刻），
# 若模板绘图函数的 pad 参数变更，需同步本段。
HOVER_TIP_MARK = '<!-- HOVER_TIP_V1 -->'

HOVER_TIP_JS = r'''<!-- HOVER_TIP_V1 -->
<script>
(function () {
  function fmtD(s) { return s.slice(0, 4) + '-' + s.slice(4, 6) + '-' + s.slice(6, 8); }

  var tip = document.createElement('div');
  tip.style.cssText = 'position:fixed;z-index:99998;pointer-events:none;display:none;'
    + 'background:rgba(17,32,58,.93);color:#fff;padding:5px 10px;border-radius:6px;'
    + 'font:12px -apple-system,"PingFang SC","Microsoft YaHei",sans-serif;white-space:nowrap;'
    + 'box-shadow:0 3px 10px rgba(0,0,0,.28);border:1px solid rgba(255,255,255,.15);';
  document.body.appendChild(tip);

  function hide() { tip.style.display = 'none'; }

  // 与模板绘图函数一致的计算
  function yLine(vals, i0, i1, i, padT, padB, H, exp) {
    var mn = Infinity, mx = -Infinity;
    for (var k = i0; k <= i1; k++) { if (vals[k] < mn) mn = vals[k]; if (vals[k] > mx) mx = vals[k]; }
    var r = mx - mn || 1; mn -= r * exp; mx += r * exp;
    var plotH = H - padT - padB;
    return padT + (mx - vals[i]) / (mx - mn) * plotH;
  }
  function yBar(vals, i0, i1, i, padT, padB, H) {
    var mx = -Infinity;
    for (var k = i0; k <= i1; k++) if (vals[k] > mx) mx = vals[k];
    mx *= 1.08;
    var plotH = H - padT - padB;
    return padT + plotH - vals[i] / mx * plotH;
  }

  function winBig() { return [window.lo, window.hi]; }
  function winMargin() { return [window.lo, Math.min(window.hi, window.MARGIN_VAL.length - 1)]; }
  function winMini() {
    var n = this.vals().length;
    var ml = Math.max(0, Math.floor(n * window.miniLo));
    var mh = Math.min(n - 1, Math.ceil(n * window.miniHi));
    if (mh - ml < 1) mh = Math.min(n - 1, ml + 1);
    return [ml, mh];
  }

  var CFG = [
    { id: 'chartSh', name: '沪指', color: '#3b82f6',
      dates: function () { return window.SH_DATES; }, vals: function () { return window.SH_CLOSE; },
      win: winBig, padL: 48, padR: 12, padT: 14, padB: 22, exp: 0.06,
      redraw: function () { drawIndexChart('chartSh', 'sh', 180); },
      fmt: function (v) { return v.toFixed(2); } },
    { id: 'chartCyb', name: '创业板指', color: '#e67e22',
      dates: function () { return window.CYB_DATES; }, vals: function () { return window.CYB_CLOSE; },
      win: winBig, padL: 48, padR: 12, padT: 14, padB: 22, exp: 0.06,
      redraw: function () { drawIndexChart('chartCyb', 'cyb', 180); },
      fmt: function (v) { return v.toFixed(2); } },
    { id: 'chartAmt', name: '两市成交', color: '#f5a623',
      dates: function () { return window.SH_DATES; }, vals: function () { return window.MKT_AMT; },
      win: winBig, padL: 48, padR: 12, padT: 12, padB: 20, bars: true,
      redraw: function () { drawAmt(); },
      fmt: function (v) { return v.toFixed(0) + '亿（' + (v / 10000).toFixed(2) + '万亿）'; } },
    { id: 'chartMargin', name: '两融余额', color: '#1a7f37',
      dates: function () { return window.MARGIN_DATES; }, vals: function () { return window.MARGIN_VAL; },
      win: winMargin, padL: 48, padR: 12, padT: 12, padB: 20, exp: 0.08,
      redraw: function () { drawMargin(); },
      fmt: function (v) { return v.toFixed(0) + '亿'; } },
    { id: 'cIxic', name: '纳指', color: '#1e5aa8',
      dates: function () { return window.IXIC_DATES; }, vals: function () { return window.IXIC_CLOSE; },
      win: winMini, padL: 34, padR: 10, padT: 10, padB: 16, exp: 0.12,
      redraw: function () { drawMini('cIxic', IXIC_DATES, IXIC_CLOSE, '#1e5aa8', 110); },
      fmt: function (v) { return v.toFixed(1) + '点'; } },
    { id: 'cNvda', name: '英伟达', color: '#7d3c98',
      dates: function () { return window.NVDA_DATES; }, vals: function () { return window.NVDA_CLOSE; },
      win: winMini, padL: 34, padR: 10, padT: 10, padB: 16, exp: 0.12,
      redraw: function () { drawMini('cNvda', NVDA_DATES, NVDA_CLOSE, '#7d3c98', 110); },
      fmt: function (v) { return '$' + v.toFixed(2); } },
    { id: 'cOil', name: '原油', color: '#e74c3c',
      dates: function () { return window.OIL_DATES; }, vals: function () { return window.OIL_CLOSE; },
      win: winMini, padL: 34, padR: 10, padT: 10, padB: 16, exp: 0.12,
      redraw: function () { drawMini('cOil', OIL_DATES, OIL_CLOSE, '#e74c3c', 110); },
      fmt: function (v) { return '$' + v.toFixed(2); } },
    { id: 'cBond', name: '美债10Y', color: '#c0392b',
      dates: function () { return window.UST10_DATES; }, vals: function () { return window.UST10_CLOSE; },
      win: winMini, padL: 34, padR: 10, padT: 10, padB: 16, exp: 0.12,
      redraw: function () { drawMini('cBond', UST10_DATES, UST10_CLOSE, '#c0392b', 110); },
      fmt: function (v) { return v.toFixed(2) + '%'; } },
    { id: 'cGold', name: '黄金', color: '#b8860b',
      dates: function () { return window.GOLD_DATES; }, vals: function () { return window.GOLD_CLOSE; },
      win: winMini, padL: 34, padR: 10, padT: 10, padB: 16, exp: 0.12,
      redraw: function () { drawMini('cGold', GOLD_DATES, GOLD_CLOSE, '#b8860b', 110); },
      fmt: function (v) { return '$' + v.toFixed(1); } },
    { id: 'cBtc', name: 'BTC', color: '#f39c12',
      dates: function () { return window.BTC_DATES; }, vals: function () { return window.BTC_CLOSE; },
      win: winMini, padL: 34, padR: 10, padT: 10, padB: 16, exp: 0.12,
      redraw: function () { drawMini('cBtc', BTC_DATES, BTC_CLOSE, '#f39c12', 110); },
      fmt: function (v) { return '$' + v.toFixed(0); } },
    { id: 'cCny', name: 'USDCNY', color: '#2e7d32',
      dates: function () { return window.CNY_DATES; }, vals: function () { return window.CNY_CLOSE; },
      win: winMini, padL: 34, padR: 10, padT: 10, padB: 16, exp: 0.12,
      redraw: function () { drawMini('cCny', CNY_DATES, CNY_CLOSE, '#2e7d32', 110); },
      fmt: function (v) { return v.toFixed(4); } }
  ];

  function overlay(cfg, i) {
    var c = document.getElementById(cfg.id); if (!c) return;
    var dpr = window.devicePixelRatio || 1;
    var w = c.clientWidth, H = c.clientHeight;
    var ctx = c.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    var m = cfg.win.call(cfg), i0 = m[0], i1 = m[1];
    var vals = cfg.vals();
    i0 = Math.max(0, Math.min(i0, vals.length - 2));
    i1 = Math.max(i0 + 1, Math.min(i1, vals.length - 1));
    if (i < i0 || i > i1) return;
    var cnt = i1 - i0 + 1;
    var plotW = w - cfg.padL - cfg.padR;
    var stepX = plotW / (cfg.bars ? cnt : cnt - 1);
    var x = cfg.padL + (i - i0) * stepX;
    var y = cfg.bars ? yBar(vals, i0, i1, i, cfg.padT, cfg.padB, H)
                     : yLine(vals, i0, i1, i, cfg.padT, cfg.padB, H, cfg.exp);
    ctx.strokeStyle = 'rgba(11,61,145,.5)'; ctx.setLineDash([3, 3]); ctx.lineWidth = 1;
    ctx.beginPath(); ctx.moveTo(x, cfg.padT - 4); ctx.lineTo(x, H - cfg.padB + 2); ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = cfg.color;
    ctx.beginPath(); ctx.arc(x, y, 3.5, 0, Math.PI * 2); ctx.fill();
    ctx.strokeStyle = '#fff'; ctx.lineWidth = 1.2; ctx.stroke();
  }

  CFG.forEach(function (cfg) {
    var c = document.getElementById(cfg.id);
    if (!c) return;
    c.addEventListener('mousemove', function (ev) {
      var rect = c.getBoundingClientRect();
      var x = ev.clientX - rect.left;
      var w = c.clientWidth;
      var m = cfg.win.call(cfg), i0 = m[0], i1 = m[1];
      var vals = cfg.vals();
      i0 = Math.max(0, Math.min(i0, vals.length - 2));
      i1 = Math.max(i0 + 1, Math.min(i1, vals.length - 1));
      var cnt = i1 - i0 + 1;
      var plotW = w - cfg.padL - cfg.padR;
      var stepX = plotW / (cfg.bars ? cnt : cnt - 1);
      var i = Math.round(i0 + (x - cfg.padL) / stepX);
      if (x < cfg.padL - stepX * 0.6 || x > w - cfg.padR + stepX * 0.6) { hide(); cfg.redraw(); return; }
      i = Math.max(i0, Math.min(i1, i));
      cfg.redraw();
      overlay(cfg, i);
      tip.innerHTML = '<b>' + fmtD(cfg.dates()[i]) + '</b> · ' + cfg.name + ' ' + cfg.fmt(vals[i]);
      tip.style.display = 'block';
      var tx = ev.clientX + 14, ty = ev.clientY - 36;
      if (tx + tip.offsetWidth > window.innerWidth - 8) tx = ev.clientX - tip.offsetWidth - 14;
      if (ty < 4) ty = ev.clientY + 16;
      tip.style.left = tx + 'px'; tip.style.top = ty + 'px';
    });
    c.addEventListener('mouseleave', function () { hide(); cfg.redraw(); });
  });

  // 拖动范围滑块时收起气泡
  ['handleL', 'handleR', 'miniHandleL', 'miniHandleR'].forEach(function (id) {
    var el = document.getElementById(id);
    if (!el) return;
    el.addEventListener('mousedown', hide);
    el.addEventListener('touchstart', hide);
  });
})();
</script>'''


def _jsarr(arr, quote=False):
    if quote:
        return '[' + ','.join(['"' + str(x) + '"' for x in arr]) + ']'
    return '[' + ','.join([str(x) for x in arr]) + ']'


def _find_latest_template(exclude_date=None):
    """在 output/ 下找最新一期的 final HTML 作为模板。

    默认排除 exclude_date（当天）的目录，避免"当天自引用"。
    模板应该是「上一期」的 final HTML。
    """
    outs = []
    for d in os.listdir(os.path.join(ROOT, 'output')):
        m = re.match(r'^(\d{4})-(\d{2})-(\d{2})$', d)
        if m:
            dstr = ''.join(d.split('-'))
            if exclude_date and dstr == exclude_date:
                continue  # 跳过当天，用上一期做模板
            ddir = os.path.join(ROOT, 'output', d)
            for f in os.listdir(ddir):
                if f.startswith('final_') and f.endswith('.html'):
                    outs.append(os.path.join(ddir, f))
    if not outs:
        raise FileNotFoundError('未找到任何 final HTML 模板')
    # 原版 final 优先于 _vN 版本（2026-12-19 实锤：'final_X_v2.html' 字符串排序
    # 恰好排在 'final_X.html' 之后且大于下一期日期目录，v2 残留会被误选为模板）
    plain = [p for p in outs if not re.search(r'_v\d+\.html$', p)]
    pool = plain if plain else outs
    pool.sort()
    return pool[-1]


def _fmt_date(d):
    """YYYYMMDD -> YYYY-MM-DD"""
    return '%s-%s-%s' % (d[:4], d[4:6], d[6:])


def _fmt_slash(d):
    """YYYYMMDD -> MM/DD"""
    return '%s/%s' % (d[4:6], d[6:])


def build_data_script(data):
    """根据数据 JSON 重写头部数据区 <script> 内容。返回 (script_inner_str)。"""
    idx = data['index']
    lines = []
    for key in ['sh', 'sz', 'cyb', 'kc']:
        a = idx[key]
        lines.append('window.%s_DATES = %s;' % (key.upper(), _jsarr([x[0] for x in a], True)))
        lines.append('window.%s_CLOSE = %s;' % (key.upper(), _jsarr([x[1] for x in a])))
        lines.append('window.%s_AMT = %s;' % (key.upper(), _jsarr([x[3] for x in a])))

    mkt = data['mkt']
    lines.append('window.MKT_DATES = %s;' % _jsarr(mkt['dates'], True))
    lines.append('window.MKT_AMT = %s;' % _jsarr(mkt['amt']))

    margin = data['margin']
    lines.append('window.MARGIN_DATES = %s;' % _jsarr(margin['dates'], True))
    lines.append('window.MARGIN_VAL = %s;' % _jsarr(margin['val']))

    hsi = data['hsi']
    lines.append('window.HSI_DATES = %s;' % _jsarr(hsi['dates'], True))
    lines.append('window.HSI_CLOSE = %s;' % _jsarr(hsi['close']))

    # 恒生科技（近3个月联网近似，内容层可修正）
    hst = data.get('hstech', {'dates': [], 'close': []})
    lines.append('window.HSTECH_DATES = %s;' % _jsarr(hst['dates'], True))
    lines.append('window.HSTECH_CLOSE = %s;' % _jsarr(hst['close']))

    for key in ['gold', 'oil', 'ixic', 'nvda', 'btc', 'cny', 'ust10']:
        d = data[key]
        lines.append('window.%s_DATES = %s;' % (key.upper(), _jsarr(d['dates'], True)))
        lines.append('window.%s_CLOSE = %s;' % (key.upper(), _jsarr([round(x, 4) for x in d['close']])))

    # 保留 QA（中证全指）和 DXY 变量占位（模板引用但图已删），给空数组避免报错
    lines.append('window.QA_DATES = %s;' % _jsarr([], True))
    lines.append('window.QA_CLOSE = %s;' % _jsarr([]))
    lines.append('window.DXY_DATES = %s;' % _jsarr([], True))
    lines.append('window.DXY_CLOSE = %s;' % _jsarr([]))

    return '\n'.join(lines)


def build_cards_html(data):
    """生成 A股指数/港股/量能 卡片 HTML（基于数据 JSON）。"""
    d = data['date']
    # 盘前版：A股收盘数据实际是 data_date（上一交易日）的，卡片小字必须显示数据日
    d = data.get('data_date') or d
    idx = data['index']
    prev = data.get('prev_close', {})  # 昨收，可由内容层提供

    def _card(lbl, code_key, prev_close=None, sub_extra=''):
        a = idx[code_key]
        close = a[-1][1]
        pct = a[-1][2]
        cls = 'down' if pct < 0 else ('up' if pct > 0 else '')
        pc = prev_close if prev_close is not None else round(close / (1 + pct / 100), 2)
        sub = '%s 15:00 · 昨收 %.2f' % (_fmt_slash(d), pc)
        return ('<div class="card"><p class="lbl">%s</p><p class="val %s">%.2f '
                '<span class="small">%+.2f%%</span></p><p class="sub">%s%s</p></div>'
                % (lbl, cls, close, pct, sub, sub_extra))

    cards = '<div class="cards">\n'
    cards += _card('上证指数', 'sh')
    cards += _card('创业板指', 'cyb')
    cards += _card('科创50', 'kc')
    cards += _card('深证成指', 'sz')
    cards += '</div>'
    return cards


def build_breadth_card(data):
    """量能卡片（成交额/涨跌家数/涨停跌停/两融）。"""
    d = data.get('data_date') or data['date']
    b = data['breadth']
    margin = data['margin']
    m_last = margin['val'][-1] if margin['val'] else 0
    m_prev = margin['val'][-2] if len(margin['val']) > 1 else m_last
    m_chg = m_last - m_prev
    m_d = margin['dates'][-1] if margin['dates'] else d

    amt_yi = b['total_amt'] / 10000
    amt_prev = data.get('prev_amt_yi')  # 内容层可提供昨日成交额(万亿)
    amt_txt = '%.2f 万亿' % amt_yi
    if amt_prev:
        diff = (amt_yi - amt_prev) * 10000
        sign = '放量' if diff > 0 else '缩量'
        amt_sub = '%s %.0f 亿' % (sign, abs(diff))
    else:
        amt_sub = '%s 收盘' % _fmt_slash(d)

    html = ('<div class="cards">\n'
            '<div class="card"><p class="lbl">成交额</p><p class="val" style="font-size:15px;">%s <span class="small %s">%s</span></p><p class="sub">%s</p></div>\n'
            '<div class="card"><p class="lbl">涨跌家数</p><p class="val" style="font-size:15px;"><span class="up">涨 %d</span> / <span class="down">跌 %d</span></p><p class="sub">%s 收盘</p></div>\n'
            '<div class="card"><p class="lbl">涨停 / 跌停</p><p class="val" style="font-size:15px;"><span class="up">涨停 %d</span> / <span class="down">跌停 %d</span></p><p class="sub">%s 收盘</p></div>\n'
            '<div class="card"><p class="lbl">两融余额</p><p class="val" style="font-size:15px;">%.2f 万亿 <span class="small %s">%+.0f 亿</span></p><p class="sub">%s · 融资余额口径</p></div>\n'
            '</div>') % (
        amt_txt, 'down' if amt_prev and diff < 0 else 'up', amt_sub, _fmt_slash(d),
        b['up'], b['down'], _fmt_slash(d),
        b['zt'], b['dt'], _fmt_slash(d),
        m_last / 10000, 'up' if m_chg >= 0 else 'down', m_chg, _fmt_slash(m_d))
    return html


def build_heat_html(data):
    """龙头股温度卡片。"""
    h = data['heat']
    return '''<!-- 龙头股温度（分位展示，置于成交额前十上方） -->
<div class="heat-card">
  <div class="title">🔥 龙头股温度 · 昨日成交额前 50 个股今日表现</div>
  <div class="heat-row">
    <div class="heat-item"><div class="lbl">今日平均涨跌幅</div><div class="num {c1}">{a:+.2f}%</div><div class="note">全市场平均 {m:+.2f}%</div></div>
    <div class="heat-item"><div class="lbl">今日涨跌幅中位数</div><div class="num {c2}">{med:+.2f}%</div><div class="note">中位 &lt; 均值，龙头分化</div></div>
    <div class="heat-item"><div class="lbl">解读</div><div class="num" style="font-size:14px;color:#16324f;">{tag}</div><div class="note">{note}</div></div>
  </div>
</div>
'''.format(
        a=h['top50_avg'], m=h['all_avg'], med=h['top50_med'],
        c1='down' if h['top50_avg'] < 0 else 'up',
        c2='down' if h['top50_med'] < 0 else 'up',
        tag=data.get('heat_tag', '待判断'), note=data.get('heat_note', ''))


def build_top10_html(data):
    """成交额前十表格。"""
    rows = []
    for i, r in enumerate(data['top10'], 1):
        cls = 'down' if r['pct_chg'] < 0 else ('up' if r['pct_chg'] > 0 else '')
        rows.append('<tr><td>%d</td><td>%s</td><td>%s</td><td class="%s">%+.2f%%</td>'
                    '<td>%.2f</td><td>%.1f</td></tr>' %
                    (i, r['name'], r['code'], cls, r['pct_chg'], r['close'], r['amount']))
    dd = data.get('data_date') or data['date']
    return ('<h3>📈 今日成交额前十个股（%s）</h3>\n<table>\n'
            '<tr><th>排名</th><th>名称</th><th>代码</th><th>今日涨跌</th><th>现价(元)</th><th>成交额(亿)</th></tr>\n'
            '%s\n</table>\n<p class="src" style="margin-top:-4px;">数据来源：Tushare · %s</p>\n'
            % (_fmt_slash(dd), '\n'.join(rows), _fmt_date(dd)))


def build_mini_cards(data):
    """8资产 mini 图卡片（其余资产区）。"""
    def _v(key, unit_suffix=''):
        d = data[key]
        if not d['close']:
            return '<div class="v" style="color:#16324f;">--</div>'
        last = d['close'][-1]
        # 计算涨跌幅
        if len(d['close']) > 1:
            p = (last - d['close'][-2]) / d['close'][-2] * 100
        else:
            p = 0
        cls = 'down' if p < 0 else 'up'
        return ('<div class="v %s">%s <span class="small">%+.2f%%</span></div>'
                % (cls, ('%.4f' if key == 'cny' else '%.2f') % last, p))

    names = [
        ('纳斯达克', 'ixic'), ('英伟达', 'nvda'), ('WTI 原油', 'oil'),
        ('美国10年国债', 'ust10'), ('COMEX 黄金', 'gold'),
        ('比特币', 'btc'), ('美元 / 人民币（离岸）', 'cny'),
    ]
    cards = []
    for name, key in names:
        cards.append('<div class="mini-box"><div class="t">%s</div>%s<div class="d">近一年</div>'
                     '<canvas id="c%s" height="110"></canvas></div>' %
                     (name, _v(key), {'ixic': 'Ixic', 'nvda': 'Nvda', 'oil': 'Oil',
                                      'ust10': 'Bond', 'gold': 'Gold', 'btc': 'Btc', 'cny': 'Cny'}[key]))
    return '<div class="mini-grid">\n' + '\n'.join(cards) + '\n</div>'


def generate(date, tmpl=None, data=None, content=None, overwrite=False):
    """主生成函数。overwrite=True 时覆盖当天 final（pipeline 重跑当天用）。"""
    dstr = _fmt_date(date)

    # 1. 加载数据
    if data is None:
        dp = os.path.join(ROOT, 'data', '%s.json' % date)
        with open(dp, 'r', encoding='utf-8') as f:
            data = json.load(f)

    # 2. 加载模板（排除当天，用上一期做模板）
    if tmpl is None:
        tmpl = _find_latest_template(exclude_date=date)
    html = open(tmpl, encoding='utf-8').read()

    # 2.5 内容层字段覆盖（修复 2026-12-10 踩坑：此前 CLI 只读 data JSON，
    #     content 里的 prev_amt_yi/heat_tag/heat_note 写了不生效）。
    #     优先级：content > data（data 里的 prev_amt_yi 现由 fetch 自动计算）。
    if content:
        for _k in ('prev_amt_yi', 'heat_tag', 'heat_note'):
            # 空值（None/空串）不覆盖：content 留空表示"沿用数据层"，不是清除
            if content.get(_k):
                data[_k] = content[_k]

    # 2.1 剥离模板携带的云导航（2026-12-19 踩坑：output 成品必须是"干净"页，
    #     云导航只由发布步骤 inject_cloud_nav 注入；否则 CURRENT 日期错乱、
    #     发布步骤会因 MARK 已存在而跳过重注入）。
    html = re.sub(r'<!-- CLOUD_NAV_V1 -->[\s\S]*?<!-- /CLOUD_NAV_V1 -->\n?', '', html)
    # 兼容旧注入（无结束标记）：按 cloudSel 监听器结尾匹配
    html = re.sub(r'<!-- CLOUD_NAV_V1 -->[\s\S]*?go\(sel\.value\); \}\);\n\}\)\(\);\n</script>\n?', '', html)

    # 3. 替换标题日期
    old_title = re.search(r'<title>(.*?)</title>', html).group(1)
    html = html.replace(old_title, 'A股信息差简报 · %s' % dstr)

    # 4. 重写数据区（第一个 <script> 块）
    data_script = build_data_script(data)
    html = re.sub(
        r'(<script>\n)(window\.SH_DATES[\s\S]*?)(\n</script>)',
        lambda m: m.group(1) + data_script + m.group(3),
        html, count=1)

    # 5+6. 替换 A股指数卡片 + 量能卡片（2026-12-19 结构化锚点重构）
    # 踩坑史（两代正则事故）：
    # ① 旧 step5 `[\s\S]*?</div>\n</div>` 因卡片同行闭合，会一路吞到滑块块
    #    （12/18 模板）或量能卡块（12/10 模板），导致 sliderWrap 丢失→全部图表
    #    空白，或量能卡被误删。
    # ② 旧 step6 在新模板上失配时静默 no-op，量能卡残留上一期数据。
    # 现方案：替换内容带结构化标记（INDEX_CARDS_V2 / BREADTH_CARDS_V2），
    # 标记存在则按标记替换；否则用「</p></div></div> 行尾锚点」精确匹配 4 卡块
    # （该锚点在 12/04~12/18 全部版式上验证不吞邻近块）；量能卡模板缺失时
    # 在指数卡标记后补插，保证永不残留旧数据、永不丢失区块。
    cards = build_cards_html(data)
    bc = build_breadth_card(data)
    breadth_block = ('<!-- 量能卡片 -->\n<!-- BREADTH_CARDS_V2 -->\n'
                     + bc + '\n<!-- /BREADTH_CARDS_V2 -->')

    m_idx = re.search(r'<!-- INDEX_CARDS_V2 -->[\s\S]*?<!-- /INDEX_CARDS_V2 -->', html)
    if m_idx:
        html = (html[:m_idx.start()] + '<!-- INDEX_CARDS_V2 -->\n' + cards
                + '\n<!-- /INDEX_CARDS_V2 -->' + html[m_idx.end():])
    else:
        html = re.sub(
            r'<div class="cards">\n(?:<div class="card"><p class="lbl">上证指数[\s\S]*?</p></div></div>)',
            lambda _: '<!-- INDEX_CARDS_V2 -->\n' + cards + '\n<!-- /INDEX_CARDS_V2 -->',
            html, count=1)

    m_bc = re.search(r'<!-- BREADTH_CARDS_V2 -->[\s\S]*?<!-- /BREADTH_CARDS_V2 -->', html)
    if m_bc:
        html = html[:m_bc.start()] + breadth_block + html[m_bc.end():]
    else:
        m_bc2 = re.search(
            r'<!-- 量能卡片 -->\n<div class="cards">\n<div class="card"><p class="lbl">成交额[\s\S]*?</div>\n</div>',
            html)
        if m_bc2:
            html = html[:m_bc2.start()] + breadth_block + html[m_bc2.end():]
        else:
            # 模板缺失量能卡（12/18 起的事故版式）：在指数卡标记后补插
            m_after = re.search(r'<!-- /INDEX_CARDS_V2 -->', html)
            if m_after:
                ins = m_after.end()
                html = html[:ins] + '\n\n' + breadth_block + html[ins:]
            else:
                print('!! 警告：量能卡既无锚点可替换也无法补插，请人工检查')

    # 7. 替换龙头股温度
    # 修复(2026-12-10)：旧锚点 `</div>\n\n` 依赖空行，而上一轮替换会吃掉该空行
    # （替换串末尾少一个换行），导致空行逐代丢失；空行一旦没了，正则会从温度
    # 注释一路吞到成交额前十表格末尾，整表被误删。改为结构化锚点：温度卡固定
    # 以「heat-row 闭合 + 卡闭合」两行结束（  </div>\n</div>\n），与空行无关。
    heat = build_heat_html(data)
    html = re.sub(r'<!-- 龙头股温度[\s\S]*?  </div>\n</div>\n?', heat, html, count=1)

    # 8. 替换成交额前十
    top10 = build_top10_html(data)
    html = re.sub(r'<h3>📈 今日成交额前十个股[\s\S]*?数据来源：Tushare[^\n]*\n',
                  top10, html, count=1)

    # 9. 替换 8 资产 mini 卡片
    # 修复(2026-12-10)：旧正则会在第一个嵌套 </div> 处提前截断，导致模板里旧 mini-box
    # 残留 + canvas ID 重复（旧卡片画不出曲线、显示旧数值）。改为从 mini-grid 开头
    # 整块吞到 disclaimer 之前。
    minis = build_mini_cards(data)
    html = re.sub(r'<div class="mini-grid">[\s\S]*?(?=<p class="disclaimer">)',
                  minis + '\n\n', html, count=1)

    # 12. 图表副标题「截至 MM/DD」同步为 A股数据实际末项日期
    #     （盘前版 data_date=上一交易日；收盘版 = date，行为不变）
    ddate = data.get('data_date') or date
    html = re.sub(r'(数据：[^<]*截至 )\d{1,2}/\d{1,2}',
                  lambda m: m.group(1) + '%s/%s' % (ddate[4:6], ddate[6:]),
                  html)

    # 10. 若提供内容 JSON，替换长文字（新闻/日历/分析/观点/其余行情）
    if content is not None:
        html = _apply_content(html, content, date)

    # 10.5 注入图表悬浮数据提示（幂等：模板已带 HOVER_TIP_V1 则跳过）
    if HOVER_TIP_MARK not in html:
        if '</body>' in html:
            html = html.replace('</body>', HOVER_TIP_JS + '\n</body>', 1)
        else:
            html += '\n' + HOVER_TIP_JS

    # 11. 输出到 output/YYYY-MM-DD/（不覆盖已有：同日已存在则加 _vN 后缀）
    out_dir = os.path.join(ROOT, 'output', date[:4] + '-' + date[4:6] + '-' + date[6:])
    os.makedirs(out_dir, exist_ok=True)
    out_path = os.path.join(out_dir, 'final_%s.html' % date)
    # 不覆盖保护：若当天 final 已存在且未显式 overwrite，追加版本号，保留旧版
    if os.path.exists(out_path) and not overwrite:
        i = 2
        while os.path.exists(os.path.join(out_dir, 'final_%s_v%d.html' % (date, i))):
            i += 1
        out_path = os.path.join(out_dir, 'final_%s_v%d.html' % (date, i))
        print('  [提示] 当天 final 已存在，已存为版本 %d（不覆盖）' % i)
    with open(out_path, 'w', encoding='utf-8') as f:
        f.write(html)
    return out_path


def _apply_content(html, content, date):
    """应用内容 JSON 中的长文字替换。content 结构见 content 模板。"""
    d = _fmt_date(date)
    # 覆盖日期说明
    if 'cover' in content:
        html = re.sub(r'覆盖：[^<]*', '覆盖：' + content['cover'], html)
    # 日历推送（1.1）
    if 'calendar' in content and content['calendar']:
        html = re.sub(r'<!-- ===== 1.1 日历推送 ===== -->[\s\S]*?(?=<!-- ===== 1.2)',
                      '<!-- ===== 1.1 日历推送 ===== -->\n' + content['calendar'] + '\n\n',
                      html, count=1)
    # 核心新闻（1.2）
    if 'news' in content and content['news']:
        html = re.sub(r'<!-- ===== 1.2 核心新闻推送 ===== -->[\s\S]*?(?=<h1>第二部分)',
                      '<!-- ===== 1.2 核心新闻推送 ===== -->\n' + content['news'] + '\n\n',
                      html, count=1)
    # 走势分析
    if 'analysis' in content and content['analysis']:
        html = re.sub(r'<!-- 走势分析 -->[\s\S]*?(?=<!-- 机构观点 -->)',
                      '<!-- 走势分析 -->\n' + content['analysis'] + '\n\n', html, count=1)
    # 机构观点
    if 'opinion' in content and content['opinion']:
        html = re.sub(r'<!-- 机构观点 -->[\s\S]*?(?=<!-- 龙头股温度)',
                      '<!-- 机构观点 -->\n' + content['opinion'] + '\n\n', html, count=1)
    # 美股（2026-12-19 修复：替换必须回写锚点注释，否则模板链一代丢失一个锚，
    # 四段行情文字自 12/5 起静默停更——V14 校验即为此而设）
    if 'us_stock' in content and content['us_stock']:
        html = re.sub(r'<!-- 美股（必须披露） -->[\s\S]*?(?=<!-- 关键行情详述：美债 -->)',
                      '<!-- 美股（必须披露） -->\n' + content['us_stock'] + '\n\n', html, count=1)
    # 美债
    if 'us_bond' in content and content['us_bond']:
        html = re.sub(r'<!-- 关键行情详述：美债 -->[\s\S]*?(?=<!-- 原油)',
                      '<!-- 关键行情详述：美债 -->\n' + content['us_bond'] + '\n\n', html, count=1)
    # 原油
    if 'oil' in content and content['oil']:
        html = re.sub(r'<!-- 原油[\s\S]*?(?=<!-- 其余资产简列)',
                      '<!-- 原油 -->\n' + content['oil'] + '\n\n', html, count=1)
    # 其余资产简列
    if 'other_assets' in content and content['other_assets']:
        html = re.sub(r'<!-- 其余资产简列[\s\S]*?(?=<!-- 其余资产 · 近一年走势图 -->)',
                      '<!-- 其余资产简列 -->\n' + content['other_assets'] + '\n\n', html, count=1)
    return html


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', required=True, help='交易日 YYYYMMDD')
    ap.add_argument('--tmpl', default='', help='模板路径，默认自动找最新')
    ap.add_argument('--content', default='', help='内容 JSON 路径，可选')
    ap.add_argument('--overwrite', action='store_true', help='覆盖当天 final（默认不覆盖，存 v2）')
    a = ap.parse_args()

    content = None
    if a.content and os.path.exists(a.content):
        with open(a.content, 'r', encoding='utf-8') as f:
            content = json.load(f)
    elif os.path.exists(os.path.join(ROOT, 'content', '%s.json' % a.date)):
        with open(os.path.join(ROOT, 'content', '%s.json' % a.date), 'r', encoding='utf-8') as f:
            content = json.load(f)

    out = generate(a.date, tmpl=a.tmpl or None, content=content, overwrite=a.overwrite)
    print('OK 生成', out)


if __name__ == '__main__':
    main()

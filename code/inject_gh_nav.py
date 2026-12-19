#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
inject_gh_nav.py — GitHub Pages 版静态历史简报切换条（无 CDN、无云数据库依赖）

在 </body> 前注入一条固定导航：历史简报日期链接 + 当前日期高亮。
index 页 prefix=''，archive 页 prefix='../'。幂等（GH_NAV_MARK 已存在则跳过）。
"""
import re

MARK = '<!-- GH_NAV_V1 -->'


def _bar(prefix, dates, current):
    is_home = not prefix
    links = []
    for d in dates:
        cls = ' class="cur"' if (d == current and not is_home) else ''
        links.append('<a%s href="%sarchive/%s.html">%s</a>' % (cls, prefix, d, d[5:]))
    home = '<a class="cur" href="%sindex.html">最新</a>' % prefix if is_home \
        else '<a href="%sindex.html">最新</a>' % prefix
    return (
        '%s<div id="gh-nav" style="position:sticky;top:0;z-index:99;'
        'background:rgba(255,255,255,.92);backdrop-filter:blur(6px);'
        'border-bottom:1px solid #e5e7eb;padding:8px 14px;font:13px/1.4 '
        '-apple-system,BlinkMacSystemFont,\'Segoe UI\',\'PingFang SC\',sans-serif;">'
        '<b style="margin-right:8px;">📊 A股信息差简报</b>'
        '<span style="color:#6b7280;">历史：</span>%s%s'
        '<style>#gh-nav a{margin:0 6px;color:#2563eb;text-decoration:none;}'
        '#gh-nav a.cur{color:#111;font-weight:600;text-decoration:underline;}</style>'
        '</div>' % (MARK, home, ''.join(links))
    )


def inject(html, prefix='', dates=None, current=None):
    if MARK in html:
        return html  # 幂等
    if not dates:
        dates = [current] if current else []
    bar = _bar(prefix, dates, current)
    m = re.search(r'<body[^>]*>', html)
    if m:
        return html[:m.end()] + '\n' + bar + html[m.end():]
    return bar + html


if __name__ == '__main__':
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument('--html', required=True)
    ap.add_argument('--prefix', default='')
    ap.add_argument('--dates', default='', help='逗号分隔 YYYY-MM-DD 倒序')
    ap.add_argument('--current', required=True)
    a = ap.parse_args()
    ds = [d for d in a.dates.split(',') if d]
    s = open(a.html, encoding='utf-8').read()
    open(a.html, 'w', encoding='utf-8').write(inject(s, a.prefix, ds, a.current))
    print('injected', a.html)

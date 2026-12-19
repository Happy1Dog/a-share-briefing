#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
gh_run.py — GitHub Actions 版全链编排（无 agent、无本机依赖）

流程（一条命令）：
  1. 交易日判定（chinese_calendar）→ 非交易日 exit 0
  2. 从环境变量写 token 配置（TUSHARE_TOKEN / FRED_API_KEY）
  3. build_premarket --date D   （增量抓上一交易日A股 + 今日隔夜海外）
  4. llm_writer    --date D     （GLM API 写 5 个内容字段）
  5. gen_briefing  --date D     （生成 final_D.html）
  6. verify_briefing --date D   （13 项防错校验，失败 exit 1）
  7. 构建发布目录 site/          （index + archive + 静态历史条）

git 回写由 workflow 负责（data/db、content、output、site 全部提交）。

用法（CI）：
  python code/gh_run.py
环境变量：TUSHARE_TOKEN, FRED_API_KEY, LLM_API_KEY(可选), LLM_MODEL, LLM_BASE_URL
"""
import os
import sys
import json
import shutil
import argparse
import datetime
import subprocess

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)
PY = sys.executable

REPO_SLUG = os.environ.get('GITHUB_REPOSITORY', 'owner/repo')
SITE_URL = 'https://%s.github.io/%s/' % tuple(REPO_SLUG.split('/')[:2]) \
    if '/' in REPO_SLUG else '（本地）'


def _run(cmd, env_extra=None):
    print('  >>> %s' % ' '.join(cmd))
    env = os.environ.copy()
    if env_extra:
        env.update(env_extra)
    r = subprocess.run(cmd, cwd=ROOT, env=env)
    return r.returncode


def step0_trading_day():
    sys.path.insert(0, BASE)
    import decide
    d = datetime.date.today()
    plan = decide.plan(d)
    if not plan['is_trading_day']:
        print('[gh_run] %s 非交易日（%s），今天无简报。' % (d, plan.get('note', '')))
        sys.exit(0)
    print('[gh_run] %s 是交易日，继续。' % d)


def step1_write_configs():
    ts = os.environ.get('TUSHARE_TOKEN', '')
    fred = os.environ.get('FRED_API_KEY', '')
    missing = []
    if not ts:
        missing.append('TUSHARE_TOKEN')
    if not fred:
        missing.append('FRED_API_KEY')
    if missing:
        print('[gh_run] 缺少 Secrets: %s（仓库 Settings > Secrets and variables > Actions 配置）'
              % ', '.join(missing))
        sys.exit(1)
    with open(os.path.join(BASE, 'tushare_config.json'), 'w', encoding='utf-8') as f:
        json.dump({'token': ts}, f)
    with open(os.path.join(BASE, 'fred_config.json'), 'w', encoding='utf-8') as f:
        json.dump({'api_key': fred}, f)
    print('[gh_run] token 配置已由 Secrets 写入（不落 git：.gitignore 覆盖）')


def find_final_html(date):
    """output/<date 目录> 里最新的 final_*.html。"""
    dd = date[:4] + '-' + date[4:6] + '-' + date[6:]
    ddir = os.path.join(ROOT, 'output', dd)
    if not os.path.isdir(ddir):
        return None
    cands = [f for f in os.listdir(ddir)
             if f.startswith('final_') and f.endswith('.html')]
    if not cands:
        return None
    # final_YYYYMMDD.html 优先于 _vN 版本
    cands.sort(key=lambda f: (('_v' in f), f))
    return os.path.join(ddir, cands[-1])


def archive_dates():
    """历史存档日期列表（含今天若有产物），倒序。"""
    out = []
    for d in os.listdir(os.path.join(ROOT, 'output')):
        if not (len(d) == 10 and d[4] == '-' and d[7] == '-'):
            continue
        ddir = os.path.join(ROOT, 'output', d)
        if any(f.startswith('final_') and f.endswith('.html')
               for f in os.listdir(ddir) if os.path.isdir(ddir)):
            out.append(d)
    return sorted(out, reverse=True)


def step7_build_site(date):
    """site/ = GitHub Pages 发布目录。"""
    final = find_final_html(date)
    if not final:
        print('[gh_run] !! 未找到 final HTML，无法发布')
        sys.exit(1)
    site = os.path.join(ROOT, 'site')
    if os.path.isdir(site):
        shutil.rmtree(site)
    os.makedirs(os.path.join(site, 'archive'))
    dates = archive_dates()
    run_d = date[:4] + '-' + date[4:6] + '-' + date[6:]
    # 首页永远是「最新一期」而非本次运行日——补跑历史日期时不得劫持首页
    # （2026-12-19 实锤：12/15 回填重跑把首页顶成了 12/15）
    cur = max(dates + [run_d]) if dates else run_d

    sys.path.insert(0, BASE)
    import inject_gh_nav

    # index.html = 最新一期
    final = find_final_html(cur.replace('-', ''))
    if not final:
        print('[gh_run] !! 未找到 %s 的 final HTML' % cur)
        sys.exit(1)
    with open(final, 'r', encoding='utf-8') as f:
        html = f.read()
    html = inject_gh_nav.inject(html, prefix='', dates=dates, current=cur)
    with open(os.path.join(site, 'index.html'), 'w', encoding='utf-8') as f:
        f.write(html)

    # archive/<YYYY-MM-DD>.html = 每期（历史条指向 ../archive/）
    for d in dates:
        f_html = find_final_html(d.replace('-', ''))
        with open(f_html, 'r', encoding='utf-8') as f:
            h = f.read()
        h = inject_gh_nav.inject(h, prefix='../', dates=dates, current=d)
        with open(os.path.join(site, 'archive', '%s.html' % d), 'w', encoding='utf-8') as f:
            f.write(h)

    # 站点元数据（前端/人查目录用）
    with open(os.path.join(site, 'briefings.json'), 'w', encoding='utf-8') as f:
        json.dump({'site': SITE_URL, 'dates': dates, 'current': cur}, f, ensure_ascii=False)
    print('[gh_run] site/ 已构建：%d 期存档，index=%s' % (len(dates), cur))
    print('[gh_run] 站点地址: %s' % SITE_URL)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', default='', help='简报日 YYYYMMDD，默认今天')
    ap.add_argument('--skip-trade-check', action='store_true')
    a = ap.parse_args()

    date = a.date or datetime.date.today().strftime('%Y%m%d')
    print('=' * 60)
    print('A股信息差简报 · GitHub Actions 全链  目标日 %s' % date)
    print('=' * 60)

    if not a.skip_trade_check:
        step0_trading_day()
    step1_write_configs()

    steps = [
        ('Step 2 盘前数据层', [PY, os.path.join(BASE, 'build_premarket.py'), '--date', date]),
        ('Step 3 LLM 内容撰写', [PY, os.path.join(BASE, 'llm_writer.py'), '--date', date]),
        ('Step 4 生成 HTML', [PY, os.path.join(BASE, 'gen_briefing.py'), '--date', date,
                              '--content', 'content/%s.json' % date, '--overwrite']),
        ('Step 5 防错校验', [PY, os.path.join(BASE, 'verify_briefing.py'), '--date', date]),
    ]
    for name, cmd in steps:
        print('\n[%s]' % name)
        rc = _run(cmd)
        if rc != 0:
            print('[gh_run] !! %s 失败（exit %d），终止。' % (name, rc))
            sys.exit(1)

    print('\n[Step 6 构建发布目录]')
    step7_build_site(date)
    print('\n[gh_run] 全链完成。git 回交由 workflow 执行。')


if __name__ == '__main__':
    main()

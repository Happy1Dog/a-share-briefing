#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
llm_writer.py — 全云端版内容撰写（GLM API 直调，无 agent 依赖）

输入：data/D.json 盘前快照 + content/D.json 骨架
输出：重写 5 个字段（us_stock/us_bond/oil/other_assets/analysis）后的 content/D.json

设计要点：
  - 摘要由本脚本从快照计算（末两行 close/pct），无需通读全量数据
  - LLM 输出强制 JSON；解析失败自动重试 1 次；仍失败则继承骨架（降级，不阻断）
  - API：zhipu GLM（glm-4-flash 免费）；key/model/base_url 全部走环境变量
    LLM_API_KEY / LLM_MODEL / LLM_BASE_URL

用法：
  python code/llm_writer.py --date 20261221
"""
import os
import sys
import re
import json
import argparse

try:
    import requests
except ImportError:
    requests = None

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)

FIELDS = ['us_stock', 'us_bond', 'oil', 'other_assets', 'analysis', 'news']
# news 允许为空（快讯材料缺失时骨架里留补课说明块，不硬造）
_OPTIONAL = {'news'}

# 纯文本字段的 HTML 包装壳（LLM 输出正文；骨架里这些字段是带样式的 HTML 块，
# 不包装会导致版式塌掉。已有 HTML（'<' 开头）则原样保留）
_WRAP = {
    'us_stock': ('<div class="alert-orange">\n', '\n</div>'),
    'us_bond': ('<div style="background:#fdf2f2;border:1px solid #f3c6c6;border-left:4px solid #c0392b;border-radius:0 6px 6px 0;padding:14px 16px;margin:12px 0;">\n', '\n</div>'),
    'oil': ('<div style="background:#f7f8fa;border:1px solid #e6e9ef;border-radius:8px;padding:14px 16px;margin:12px 0;">\n', '\n</div>'),
    'other_assets': ('<div style="background:#f7f8fa;border:1px solid #e6e9ef;border-radius:8px;padding:14px 16px;margin:12px 0;">\n', '\n</div>'),
    'analysis': ('<div class="analysis">\n', '\n</div>'),
    # news：自带栏目标题 h2（gen_briefing 从 1.2 锚点起整段替换）
    'news': ('<h2 style="font-size:19px;color:#0b3d91;margin-top:30px;padding-top:8px;'
             'border-top:1px solid #e6e9ef;">② 本周核心新闻</h2>\n', ''),
}
_P_OPEN = '<p style="margin:6px 0;font-size:13px;line-height:1.7;">'
_P_CLOSE = '</p>'


def _wrap_field(field, text):
    """LLM 纯文本 → 模板同款 HTML 块（多段按空行拆 <p>；已是 HTML 则不动）。"""
    text = (text or '').strip()
    if not text:
        return text
    if text.startswith('<'):
        return text
    pre, post = _WRAP[field]
    paras = [p.strip() for p in re.split(r'\n\s*\n', text) if p.strip()]
    body = '\n'.join(_P_OPEN + p.replace('\n', '<br>') + _P_CLOSE for p in paras)
    return pre + body + post

LAB = {'ixic': '纳斯达克', 'nvda': '英伟达', 'hsi': '恒生指数(昨收)',
       'ust10': '美债10Y收益率', 'oil': 'WTI原油', 'gold': 'COMEX黄金',
       'btc': '比特币IBIT', 'cny': '离岸人民币(USDCNH)'}


def pct_of(close_now, close_prev):
    if not close_now or not close_prev:
        return None
    try:
        return round((close_now / close_prev - 1) * 100, 2)
    except Exception:
        return None


def build_summary(snap):
    """从快照提取隔夜摘要（LLM 的唯一数据依据）。"""
    dd = snap.get('data_date', snap['date'])
    lines = []
    for key in ['ixic', 'nvda', 'hsi', 'ust10', 'oil', 'gold', 'btc', 'cny']:
        st = snap.get(key) or {}
        ds, cs = st.get('dates', []), st.get('close', [])
        if not ds:
            lines.append('%s: 无数据' % LAB[key])
            continue
        i = len(ds) - 1
        j = i - 1
        p = pct_of(cs[i], cs[j]) if j >= 0 else None
        note = ''
        if ds[i] == dd:
            note = '（今日隔夜新增）'
        elif ds[i] < dd:
            note = '（注：该资产最新值仍为 %s，当日未更新/休市）' % ds[i]
        lines.append('%s: %s = %s（前值 %s，涨跌 %s%%）%s'
                     % (LAB[key], ds[i], cs[i], cs[j] if j >= 0 else '-', p, note))
    sh = snap['index']['sh']
    lines.append('沪指 %s: 收 %s（%s%%），成交额 %s 亿'
                 % (sh[-1][0], sh[-1][1], sh[-1][2], sh[-1][3]))
    amt = snap.get('mkt', {}).get('amt', [])
    if amt:
        lines.append('两市成交额: %s 亿（前一日 %s 亿）'
                     % (amt[-1], amt[-2] if len(amt) > 1 else '-'))
    return '\n'.join(lines)


def build_prompt(skeleton, summary):
    style = {f: skeleton.get(f, '') for f in FIELDS}
    material = skeleton.get('_news_material') or []
    material_text = '\n'.join(material) if material else '（无，快讯抓取失败）'
    return (
        '你是一只A股信息差简报的内容撰写引擎。今天是简报日，A股数据为上一交易日收盘，'
        '海外数据为最新隔夜。只依据下方【隔夜数据摘要】撰写，不得编造摘要以外的数字。\n\n'
        '【上一期内容（供参考文风与连续性，数字已过时，禁止照抄）】\n'
        + json.dumps(style, ensure_ascii=False, indent=1) + '\n\n'
        '【隔夜数据摘要】\n' + summary + '\n\n'
        '【新闻快讯材料（news 栏唯一依据，不得编造材料以外的事项）】\n'
        + material_text + '\n\n'
        '【要求】\n'
        '1. 只输出一个 JSON 对象，六个键：us_stock, us_bond, oil, other_assets, analysis, news。\n'
        '2. us_stock：美股隔夜（纳指、英伟达），点评涨跌原因与对A股科技股的传导。\n'
        '3. us_bond：美债收益率变动及其含义。\n'
        '4. oil：原油走势与宏观含义。\n'
        '5. other_assets：黄金/比特币/人民币/港股等其余资产一句话各带数字。\n'
        '6. analysis：以「上一交易日A股收盘复盘 + 今日盘前关注」视角写核心信息差，'
        '200-400字，结合摘要数字，给出今日关注点。\n'
        '7. news：从【新闻快讯材料】挑 4-6 条对 A 股影响最大的事项，每条 1-2 句'
        '（一句话事实 + 一句话影响点评），按重要性排序；材料为空则返回空字符串。\n'
        '8. 其余字段各120-250字，中文，直接输出正文（不要小标题编号），数字必须来自摘要。\n'
        '9. 严禁输出 JSON 以外的任何文字。'
    )


def _extract_json(text):
    m = re.search(r'\{[\s\S]*\}', text)
    if not m:
        raise ValueError('no json object in reply')
    obj = json.loads(m.group(0))
    missing = [f for f in FIELDS if f not in _OPTIONAL and not obj.get(f)]
    if missing:
        raise ValueError('missing fields: %s' % missing)
    return {f: str(obj.get(f, '')).strip() for f in FIELDS}


def call_llm(prompt, api_key, model, base_url):
    if requests is None:
        raise RuntimeError('requests not installed')
    url = base_url.rstrip('/') + '/chat/completions'
    r = requests.post(url, headers={
        'Authorization': 'Bearer ' + api_key,
        'Content-Type': 'application/json',
    }, json={
        'model': model,
        'messages': [{'role': 'user', 'content': prompt}],
        'temperature': 0.6,
    }, timeout=120)
    r.raise_for_status()
    return r.json()['choices'][0]['message']['content']


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--date', required=True, help='简报日 YYYYMMDD')
    ap.add_argument('--snap', default='', help='快照路径，默认 data/D.json')
    a = ap.parse_args()
    date = a.date

    snap_path = a.snap or os.path.join(ROOT, 'data', '%s.json' % date)
    content_path = os.path.join(ROOT, 'content', '%s.json' % date)
    with open(snap_path, 'r', encoding='utf-8') as f:
        snap = json.load(f)
    with open(content_path, 'r', encoding='utf-8') as f:
        skeleton = json.load(f)

    api_key = os.environ.get('LLM_API_KEY') or ''
    # 用 or 而非 get 默认值：CI 里未配置的 secret 会展开为空字符串，get 的默认值会被覆盖
    model = os.environ.get('LLM_MODEL') or 'glm-4-flash'
    base_url = os.environ.get('LLM_BASE_URL') or 'https://open.bigmodel.cn/api/paas/v4'

    if not api_key:
        print('[llm] LLM_API_KEY 未设置 → 降级：继承骨架内容不重写')
        skeleton['_llm_fallback'] = 'no_api_key'
    else:
        summary = build_summary(snap)
        prompt = build_prompt(skeleton, summary)
        fields = None
        for attempt in (1, 2):
            try:
                reply = call_llm(prompt, api_key, model, base_url)
                fields = _extract_json(reply)
                break
            except Exception as e:
                print('[llm] 第 %d 次调用/解析失败: %s' % (attempt, e))
        if fields:
            # news 为可选：LLM 返回空串时保留骨架里的补课说明块，不用空值覆盖
            skeleton.update({f: _wrap_field(f, fields[f]) for f in FIELDS
                             if fields[f] or f not in _OPTIONAL})
            skeleton.pop('_盘前待重写', None)
            skeleton.pop('_llm_fallback', None)
            print('[llm] 已重写字段: %s（model=%s）'
                  % (', '.join(f for f in FIELDS if fields[f] or f not in _OPTIONAL), model))
        else:
            skeleton['_llm_fallback'] = 'api_failed'
            print('[llm] 降级：继承骨架内容（_llm_fallback=api_failed）')

    skeleton.pop('_news_material', None)  # 撰写材料不进成品 content

    with open(content_path, 'w', encoding='utf-8') as f:
        json.dump(skeleton, f, ensure_ascii=False, indent=1)
    print('written', content_path)

    # 打印撰写结果摘要供 CI 日志核查
    for f_ in FIELDS:
        print('--- %s ---' % f_)
        print(skeleton.get(f_, '')[:300])


if __name__ == '__main__':
    main()

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
IMA 简报 共享「判断器」：交易日 / 节假日 / 覆盖区间 / 预抓取决策 的唯一真相来源。

两个自动化共用本文件，避免「邮件系统」与「夜间预抓取」各自实现日期逻辑而漂移：
  - 早上发送（邮件系统）：  decide.py send    --date <调度日>
                             -> 是否发送 + 覆盖区间 + 红宝书日期 + 是否聚合日(critical)
  - 夜间预抓取：            decide.py prefetch --date <运行日(夜间)>
                             -> 次日是否为发送日；若是，给出内容查找用的
                                redbook_date / 覆盖区间 / 存储目录 / 是否聚合日(critical)

所有边界统一在此处理：
  · 周末（周六/周日）不发送；
  · 法定节假日（chinese_calendar 判定）不发送，含调休上班；
  · 「下一天不是交易日」的情况（周五晚->周六、周六晚->周日、节前夜->节假日）-> 预抓取跳过；
  · 聚合日（周一 / 节后首个交易日）覆盖多日，预抓取最关键、也最容易漏 -> 标 critical=True。
"""
import sys, json, argparse, datetime, os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

try:
    import chinese_calendar as cal
    def is_trading_day(d: datetime.date) -> bool:
        # 工作日（含调休上班的周末）视为交易日；法定节假日、普通周末视为休市
        return cal.is_workday(d)
except Exception:  # pragma: no cover - 仅当 chinese_calendar 缺失时的兜底
    def is_trading_day(d: datetime.date) -> bool:
        return d.weekday() < 5


def find_last_trading_day(d: datetime.date) -> datetime.date:
    """返回严格早于 d 的最近一个交易日。"""
    cur = d - datetime.timedelta(days=1)
    while True:
        if is_trading_day(cur):
            return cur
        cur -= datetime.timedelta(days=1)


def plan(schedule: datetime.date) -> dict:
    """早上的发送决策（邮件系统共用）。schedule = 自动化实际运行当天。"""
    weekday = schedule.weekday()  # 0=Mon
    trading = is_trading_day(schedule)
    yesterday = schedule - datetime.timedelta(days=1)

    if not trading:
        return {
            "mode": "send",
            "schedule_date": schedule.isoformat(),
            "weekday": weekday,
            "is_trading_day": False,
            "should_send": False,
            "coverage_start": None, "coverage_end": None,
            "coverage_start8": None, "coverage_end8": None,
            "redbook_date": None, "redbook_date8": None,
            "range_days": 0,
            "critical": False,
            "note": "今天为非交易日（周末/法定节假日），按规则不发送邮件。",
        }

    last_td = find_last_trading_day(schedule)
    cov_start = last_td
    cov_end = yesterday
    range_days = (cov_end - cov_start).days + 1
    redbook = last_td

    if weekday == 0:
        note = "周一：统筹上一交易日(周五)至周日的信息"
    elif range_days > 1:
        note = "节后首个交易日：统筹休市期间(上一交易日至昨天)的信息"
    else:
        note = "普通交易日：覆盖昨天(单日)的信息"

    return {
        "mode": "send",
        "schedule_date": schedule.isoformat(),
        "weekday": weekday,
        "is_trading_day": True,
        "should_send": True,
        "coverage_start": cov_start.isoformat(), "coverage_end": cov_end.isoformat(),
        "coverage_start8": cov_start.strftime("%Y%m%d"), "coverage_end8": cov_end.strftime("%Y%m%d"),
        "redbook_date": redbook.isoformat(), "redbook_date8": redbook.strftime("%Y%m%d"),
        "range_days": range_days,
        "critical": range_days > 1,  # 覆盖多日 = 聚合日：预抓取最关键、也最易漏
        "note": note,
    }


def plan_prefetch(run_date: datetime.date) -> dict:
    """夜间预抓取的决策。run_date = 本任务运行当天（夜间）。

    看「次日发送日」M = run_date + 1 是否要发邮件：
      - 若 M 非发送日（周末/节假日）-> should_prefetch=False（无需预抓取）；
      - 若 M 要发 -> 用 M 的 redbook_date / 覆盖区间作为内容查找日期，
        存储目录仍用 run_date（与次日发送的 DATE_END 天然对齐）。
    """
    m = run_date + datetime.timedelta(days=1)  # 次日发送日
    pm = plan(m)

    if not pm["should_send"]:
        return {
            "mode": "prefetch",
            "run_date": run_date.isoformat(),
            "should_prefetch": False,
            "target_send_date": m.isoformat(),
            "reason": "次日(%s)非发送日（周末/法定节假日），无需预抓取" % m.isoformat(),
            "storage_dir": run_date.isoformat(),
        }

    return {
        "mode": "prefetch",
        "run_date": run_date.isoformat(),
        "should_prefetch": True,
        "target_send_date": m.isoformat(),
        "redbook_date": pm["redbook_date"], "redbook_date8": pm["redbook_date8"],
        "coverage_start": pm["coverage_start"], "coverage_end": pm["coverage_end"],
        "coverage_start8": pm["coverage_start8"], "coverage_end8": pm["coverage_end8"],
        "range_days": pm["range_days"],
        "critical": pm["critical"],
        "storage_dir": run_date.isoformat(),  # = 次日发送的 DATE_END
        "note": "预抓取为次日(%s)准备：红宝书=%s，区间=[%s,%s]；%s" % (
            m.isoformat(), pm["redbook_date"], pm["coverage_start"], pm["coverage_end"],
            "聚合日(critical)，务必抓到" if pm["critical"] else "单日",
        ),
    }


def main():
    ap = argparse.ArgumentParser(description="IMA 简报共享判断器")
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("send", help="早上发送决策（邮件系统）")
    s.add_argument("--date", default=None, help="调度日 YYYY-MM-DD，默认今天")
    p = sub.add_parser("prefetch", help="夜间预抓取决策")
    p.add_argument("--date", default=None, help="运行日 YYYY-MM-DD，默认今天")
    a = ap.parse_args()

    d = datetime.date.fromisoformat(a.date) if a.date else datetime.date.today()
    out = plan(d) if a.cmd == "send" else plan_prefetch(d)
    print(json.dumps(out, ensure_ascii=False))


if __name__ == "__main__":
    main()

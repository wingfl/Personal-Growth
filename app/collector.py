# -*- coding: utf-8 -*-
"""在服务里跑招聘采集器：起 node 子进程、收进度、把结果入库。

设计边界：

- 采集器本身在 ``collector/``（Node + 第三方依赖），本模块只负责「起进程、读输出、
  把产出的 JSONL 交给 :mod:`app.market` 入库」，不在 Python 里重写抓取逻辑；
- 服务器镜像里只装了智联适配器需要的运行时（纯 HTTP，无浏览器）；
  51job / BOSS / 猎聘 要真实浏览器，服务器上跑不了，这里会给出明确提示；
- 一次采集是个长任务（几十秒到几分钟），用后台线程跑，状态写内存 + 落 ``ai_job``，
  页面轮询进度，不阻塞请求。

本模块只依赖标准库。
"""

from __future__ import annotations

import json
import os
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone

# 服务器上能跑的平台：只有不依赖浏览器的那个
PLATFORMS = {
    "zhaopin": {"label": "智联招聘", "needs_browser": False,
                "note": "纯 HTTP 抓页面，不需要浏览器"},
    "51job": {"label": "前程无忧", "needs_browser": True,
              "note": "需要真实浏览器通过 WAF，只能在本机跑"},
    "boss": {"label": "BOSS 直聘", "needs_browser": True,
             "note": "需要登录态与安全验证，只能在本机跑"},
    "liepin": {"label": "猎聘", "needs_browser": False,
               "note": "需要猎聘授权 Key，配好 data/liepin-token.txt 才可用"},
}

# 内存里的任务表：单用户单进程，够用；重启后历史看 ai_job
_JOBS = {}
_SCHEDULER = None
_LOCK = threading.Lock()


class CollectorError(ValueError):
    """采集器不可用、参数不对、子进程失败，消息直接给人看。"""


def _now():
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def repo_root() -> str:
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def collector_dir() -> str:
    """采集器目录：优先 GROWTH_COLLECTOR_DIR，其次仓库内的 collector/。"""
    override = os.environ.get("GROWTH_COLLECTOR_DIR")
    if override:
        return os.path.abspath(override)
    return os.path.join(repo_root(), "collector")


def node_binary() -> str:
    """node 可执行文件；没有就抛错，让人知道要装。"""
    return os.environ.get("GROWTH_NODE") or "node"


def _week_tag(moment=None):
    """ISO 周，和 collector/run.js 里的 weekTag() 同口径（UTC 周四定位）。"""
    import datetime as dt

    d = moment or dt.datetime.now(dt.timezone.utc)
    t = dt.datetime(d.year, d.month, d.day, tzinfo=dt.timezone.utc)
    day = t.isoweekday()
    t = t + dt.timedelta(days=4 - day)
    year_start = dt.datetime(t.year, 1, 1, tzinfo=dt.timezone.utc)
    week = int(((t - year_start).days) / 7) + 1
    return "%dW%02d" % (t.year, week)


def output_dir(moment=None) -> str:
    """采集产出的目录：data/market/raw/<周>/。"""
    return os.path.join(repo_root(), "data", "market", "raw", _week_tag(moment))


def available() -> dict:
    """这个环境能不能跑采集：node 在不在、采集器在不在、哪些平台可用。"""
    directory = collector_dir()
    entry = os.path.join(directory, "run.js")
    node = node_binary()
    node_ok = False
    node_version = ""
    try:
        out = subprocess.run([node, "-v"], capture_output=True, text=True, timeout=10)
        node_ok = out.returncode == 0
        node_version = (out.stdout or "").strip()
    except (OSError, subprocess.SubprocessError):
        node_ok = False
    platforms = []
    for key, info in PLATFORMS.items():
        usable = node_ok and os.path.exists(entry)
        if info.get("needs_browser"):
            usable = False  # 服务器镜像没有浏览器，本机也不在这里判断
        platforms.append({
            "id": key, "label": info["label"], "usable": usable,
            "needs_browser": info["needs_browser"], "note": info["note"],
        })
    return {
        "ok": node_ok and os.path.exists(entry),
        "node": node, "node_ok": node_ok, "node_version": node_version,
        "collector_dir": directory, "entry": entry,
        "entry_exists": os.path.exists(entry),
        "platforms": platforms,
    }


def _build_args(platform, city, roles, pages, delay_ms):
    args = [node_binary(), "run.js",
            "--platform", platform,
            "--city", city,
            "--roles", ",".join(roles),
            "--pages", str(pages)]
    if delay_ms:
        args += ["--delay", str(delay_ms)]
    return args


def _read_jsonl(path):
    rows = []
    if not os.path.exists(path):
        return rows
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if not line:
                continue
            try:
                rows.append(json.loads(line))
            except ValueError:
                continue
    return rows


def _find_output(platform, city, stamp):
    """子进程写出的文件：<平台>-<城市>-<日期>.jsonl。"""
    return os.path.join(output_dir(), "%s-%s-%s.jsonl" % (platform, city, stamp))


def run(platform="zhaopin", city="杭州", roles=None, pages=1, delay_ms=1500,
        ingest=True, role=None, timeout=900, log=None) -> dict:
    """同步跑一次采集；返回产出文件、条数与入库统计。

    调用方（Web）把它放进后台线程，自己只读 :func:`job` 的进度。
    """
    log = log or (lambda message: None)
    state = available()
    if not state["ok"]:
        raise CollectorError(
            "这个环境跑不了采集器：node %s，采集器目录 %s"
            % ("可用" if state["node_ok"] else "不可用", state["collector_dir"]))
    info = PLATFORMS.get(platform)
    if not info:
        raise CollectorError("不认识的平台：%s（可选：%s）"
                             % (platform, " / ".join(PLATFORMS)))
    if info.get("needs_browser"):
        raise CollectorError(
            "%s 需要真实浏览器（过 WAF / 安全验证），服务器上跑不了；"
            "请在本机跑 node collector/run.js --platform %s" % (info["label"], platform))
    roles = [item.strip() for item in (roles or []) if str(item).strip()]
    if not roles:
        raise CollectorError("至少给一个岗位关键词")
    pages = int(pages or 1)
    if pages < 1 or pages > 10:
        raise CollectorError("pages 只能是 1–10")

    stamp = datetime.now().strftime("%Y-%m-%d")
    args = _build_args(platform, city, roles, pages, delay_ms)
    log("开始采集：%s @ %s，%d 个方向 × %d 页" % (info["label"], city, len(roles), pages))
    started = time.time()
    try:
        proc = subprocess.run(args, cwd=collector_dir(), capture_output=True,
                              text=True, timeout=timeout, encoding="utf-8",
                              errors="replace")
    except subprocess.TimeoutExpired:
        raise CollectorError("采集超时（%d 秒）：可能是平台限流，稍后再试" % timeout)
    except OSError as exc:
        raise CollectorError("启动采集器失败：%s" % exc)
    elapsed = round(time.time() - started, 1)
    tail = (proc.stdout or "").strip().splitlines()[-12:]
    for line in tail:
        log(line)
    if proc.returncode != 0:
        detail = (proc.stderr or proc.stdout or "").strip().splitlines()[-3:]
        raise CollectorError("采集器失败：%s" % ("；".join(detail) or "退出码 %d" % proc.returncode))

    out_file = _find_output(platform, city, stamp)
    rows = _read_jsonl(out_file)
    log("采集完成：%s 条（%s 秒）→ %s" % (len(rows), elapsed, os.path.basename(out_file)))
    result = {"platform": platform, "city": city, "roles": roles, "pages": pages,
              "file": out_file, "fetched": len(rows), "elapsed": elapsed,
              "stdout_tail": tail}
    if ingest and rows:
        from . import market as market_module
        from .store import DEFAULT_DB, Store

        # 入库要 store；Web 层传进来的连接不能跨线程用，这里自己开一个用完关掉。
        store = Store(DEFAULT_DB)
        try:
            stats = market_module.ingest(store, out_file, target_role=role)
        finally:
            store.close()
        result["ingest"] = stats
        log("入库：新增 %d、更新 %d、跳过 %d"
            % (stats["created"], stats["updated"], stats["skipped"]))
    elif ingest:
        result["ingest"] = {"created": 0, "updated": 0, "skipped": 0}
        log("这次没采到新岗位（平台可能限流）")
    return result


# ---- 后台任务 ---------------------------------------------------------
def start(platform="zhaopin", city="杭州", roles=None, pages=1, delay_ms=1500,
          ingest=True, role=None) -> dict:
    """起一个后台采集任务，立刻返回 job_id；进度用 :func:`job` 查。"""
    state = available()
    if not state["ok"]:
        raise CollectorError(
            "这个环境跑不了采集器：node %s，采集器目录 %s"
            % ("可用" if state["node_ok"] else "不可用", state["collector_dir"]))
    info = PLATFORMS.get(platform)
    if not info:
        raise CollectorError("不认识的平台：%s" % platform)
    if info.get("needs_browser"):
        raise CollectorError(
            "%s 需要真实浏览器，服务器上跑不了；请在本机跑" % info["label"])
    with _LOCK:
        running = [item for item in _JOBS.values() if item["status"] == "running"]
        if running:
            raise CollectorError("已经有一个采集任务在跑（%s），等它结束" % running[0]["id"])
        job_id = uuid.uuid4().hex[:12]
        _JOBS[job_id] = {
            "id": job_id, "status": "running", "platform": platform,
            "platform_label": info["label"], "city": city,
            "roles": list(roles or []), "pages": pages,
            "started_at": _now(), "finished_at": None,
            "lines": [], "result": None, "error": "",
        }
        snapshot = dict(_JOBS[job_id])

    def log(message):
        with _LOCK:
            item = _JOBS.get(job_id)
            if item is not None:
                item["lines"].append(message)
                del item["lines"][:-40]  # 只留最近 40 行

    def worker():
        try:
            result = run(platform=platform, city=city, roles=roles, pages=pages,
                         delay_ms=delay_ms, ingest=ingest, role=role, log=log)
            with _LOCK:
                _JOBS[job_id].update(status="done", result=result, finished_at=_now())
        except Exception as exc:  # noqa: BLE001 - 后台线程不能把异常抛出去
            log("失败：%s" % exc)
            with _LOCK:
                _JOBS[job_id].update(status="failed", error=str(exc), finished_at=_now())

    thread = threading.Thread(target=worker, daemon=True, name="collector-%s" % job_id)
    thread.start()
    return snapshot


def job(job_id) -> dict | None:
    with _LOCK:
        item = _JOBS.get(job_id)
        return dict(item) if item else None


def latest() -> dict | None:
    """最近一个任务；页面一进来就能显示上次结果。"""
    with _LOCK:
        if not _JOBS:
            return None
        newest = max(_JOBS.values(), key=lambda item: item["started_at"])
        return dict(newest)

# ---- 定时采集 ---------------------------------------------------------
# 一个轻量调度器：服务启动时起一个守护线程，每小时看一次该不该跑。
# 不引 APScheduler 之类的依赖：单用户、一周一次，自己算时间就够了。
WEEKDAY_LABELS = ["周一", "周二", "周三", "周四", "周五", "周六", "周日"]
_TICK_SECONDS = 3600


def _last_run_file() -> str:
    from . import runtime

    return os.path.join(runtime.app_dirs()["home"], "collector-last-run.txt")


def _read_last_run():
    """上次自动采集的时间（ISO 字符串）；没跑过返回空。"""
    try:
        with open(_last_run_file(), encoding="utf-8") as handle:
            return handle.read().strip()
    except OSError:
        return ""


def _write_last_run(stamp):
    from . import runtime

    try:
        path = _last_run_file()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "w", encoding="utf-8") as handle:
            handle.write(stamp)
    except OSError:
        pass


def schedule_state() -> dict:
    """定时采集的当前设置与上次运行时间，给界面显示。"""
    from . import config as config_module

    settings = config_module.load().get("collector") or {}
    if not isinstance(settings, dict):
        settings = {}
    schedule = settings.get("schedule") or {}
    if not isinstance(schedule, dict):
        schedule = {}
    weekday = schedule.get("weekday")
    return {
        "enabled": bool(schedule.get("enabled", False)),
        "weekday": int(weekday) if isinstance(weekday, int) and 0 <= weekday <= 6 else 0,
        "hour": int(schedule.get("hour") or 9) if str(schedule.get("hour") or "").isdigit()
        else 9,
        "last_run": _read_last_run(),
        "weekday_label": WEEKDAY_LABELS[int(weekday) if isinstance(weekday, int)
                                        and 0 <= weekday <= 6 else 0],
    }


def save_schedule(payload) -> dict:
    """保存定时采集设置。"""
    from . import config as config_module

    if not isinstance(payload, dict):
        raise ValueError("定时设置必须是 JSON 对象")
    settings = config_module.load().get("collector") or {}
    if not isinstance(settings, dict):
        settings = {}
    schedule = dict(settings.get("schedule") or {})
    if "enabled" in payload:
        if not isinstance(payload["enabled"], bool):
            raise ValueError("enabled 只能是 true / false")
        schedule["enabled"] = payload["enabled"]
    if "weekday" in payload:
        try:
            weekday = int(payload["weekday"])
        except (TypeError, ValueError):
            raise ValueError("weekday 必须是 0–6")
        if weekday < 0 or weekday > 6:
            raise ValueError("weekday 必须是 0–6（0 是周一）")
        schedule["weekday"] = weekday
    if "hour" in payload:
        try:
            hour = int(payload["hour"])
        except (TypeError, ValueError):
            raise ValueError("hour 必须是 0–23")
        if hour < 0 or hour > 23:
            raise ValueError("hour 必须是 0–23")
        schedule["hour"] = hour
    settings["schedule"] = schedule
    config_module.save({"collector": settings})
    return schedule_state()


def _due(schedule, now) -> bool:
    """现在该不该跑：到点了、且这一轮还没跑过。"""
    if not schedule.get("enabled"):
        return False
    if now.weekday() != schedule.get("weekday"):
        return False
    if now.hour < schedule.get("hour"):
        return False
    last = _read_last_run()
    if last:
        try:
            import datetime as dt

            last_dt = dt.datetime.fromisoformat(last.replace("Z", "+00:00"))
            if last_dt.astimezone().date() == now.date():
                return False  # 今天已经跑过
        except ValueError:
            pass
    return True


def _scheduler_loop(log=None):
    """每小时醒一次，到点就跑一次采集。异常吞掉，不能让线程死掉。"""
    import datetime as dt

    log = log or (lambda message: None)
    while True:
        try:
            schedule = schedule_state()
            now = dt.datetime.now()
            if _due(schedule, now):
                settings = (config_module.load().get("collector") or {})
                roles = [item.strip() for item in
                         (settings.get("roles") or "").split(",") if item.strip()]
                if roles:
                    log("定时采集开始：%s" % "、".join(roles))
                    result = run(platform=settings.get("platform") or "zhaopin",
                                 city=settings.get("city") or "杭州",
                                 roles=roles, pages=int(settings.get("pages") or 1),
                                 log=log)
                    _write_last_run(_now())
                    log("定时采集完成：%d 条" % result["fetched"])
        except Exception as exc:  # noqa: BLE001 - 调度线程不能死
            log("定时采集失败：%s" % exc)
        time.sleep(_TICK_SECONDS)


def start_scheduler(log=None):
    """服务启动时调一次：起后台调度线程（幂等，重复调用不会起第二个）。"""
    global _SCHEDULER
    with _LOCK:
        if _SCHEDULER is not None:
            return False
        _SCHEDULER = threading.Thread(target=_scheduler_loop, args=(log,),
                                      daemon=True, name="collector-scheduler")
        _SCHEDULER.start()
    return True

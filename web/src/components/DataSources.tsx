import { useCallback, useEffect, useRef, useState } from "react";
import { Database, Radar, RefreshCw } from "lucide-react";
import {
  api,
  useApi,
  type CollectorJob,
  type CollectorPayload,
  type KnowledgePayload,
  type KnowledgePull,
  type KnowledgeScan,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/input";
import { ErrorState } from "@/components/ui/states";

type Notice = { tone: "ok" | "err"; text: string } | null;

/** 知识库：填路径、测连通、扫一遍、导进来。不用命令行。 */
export function KnowledgeCard() {
  const { data, error, loading, reload } = useApi<KnowledgePayload>("/api/knowledge");
  const [docsDir, setDocsDir] = useState("");
  const [onlyReports, setOnlyReports] = useState(false);
  const [busy, setBusy] = useState<"save" | "scan" | "pull" | null>(null);
  const [notice, setNotice] = useState<Notice>(null);
  const [scan, setScan] = useState<KnowledgeScan | null>(null);
  const [pull, setPull] = useState<KnowledgePull | null>(null);

  useEffect(() => {
    if (!data) return;
    setDocsDir(data.docs_dir);
    setOnlyReports(data.only_reports);
  }, [data]);

  async function save() {
    setBusy("save");
    setNotice(null);
    try {
      await api.post<KnowledgePayload>("/api/knowledge", {
        docs_dir: docsDir,
        only_reports: onlyReports,
      });
      reload();
      setNotice({ tone: "ok", text: "已保存" });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  async function doScan() {
    setBusy("scan");
    setNotice(null);
    setPull(null);
    try {
      const result = await api.post<KnowledgeScan>("/api/knowledge/scan", {
        docs_dir: docsDir,
        only_reports: onlyReports,
      });
      setScan(result);
      setNotice({ tone: "ok", text: `扫到 ${result.total} 份` });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  async function doPull() {
    setBusy("pull");
    setNotice(null);
    try {
      const result = await api.post<KnowledgePull>("/api/knowledge/pull", {
        docs_dir: docsDir,
        only_reports: onlyReports,
      });
      setPull(result);
      reload();
      setNotice({
        tone: result.failed ? "err" : "ok",
        text: `导入完成：新增 ${result.imported}，重复 ${result.duplicated}，失败 ${result.failed}`,
      });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  const state = data?.state;
  const ready = Boolean(state?.exists && state?.readable);

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">知识库</CardTitle>
          <CardDescription>工作产出的原始文档放这里，导入后成为档案与证据的来源</CardDescription>
        </div>
        <Database className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        {loading ? (
          <p className="text-sm text-muted-foreground">读取中…</p>
        ) : error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : data ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              {ready ? (
                <Badge variant="success">可读 · {state?.total} 份</Badge>
              ) : (
                <Badge variant="warning">{state?.error || "读不到"}</Badge>
              )}
              {ready && state ? (
                <Badge variant="muted">
                  周报月报 {state.reports} · 其它 {state.others}
                </Badge>
              ) : null}
              {data.from_env ? <Badge variant="outline">路径来自环境变量</Badge> : null}
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block sm:col-span-2">
                <span className="mb-1 block text-xs text-muted-foreground">知识库目录</span>
                <Input
                  value={docsDir}
                  onChange={(e) => setDocsDir(e.target.value)}
                  placeholder={data.effective_dir || "/kb"}
                />
              </label>
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={onlyReports}
                  onChange={(e) => setOnlyReports(e.target.checked)}
                />
                只导入周报月报
              </label>
              <div className="text-xs text-muted-foreground">
                当前生效：<code className="select-all break-all">{data.effective_dir}</code>
              </div>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={save} disabled={busy !== null}>
                {busy === "save" ? "保存中…" : "保存"}
              </Button>
              <Button size="sm" variant="outline" onClick={doScan} disabled={busy !== null}>
                {busy === "scan" ? "扫描中…" : "扫描"}
              </Button>
              <Button
                size="sm"
                variant="outline"
                onClick={doPull}
                disabled={busy !== null || !ready}
              >
                {busy === "pull" ? "导入中…" : "导入"}
              </Button>
              <Button size="sm" variant="ghost" onClick={reload} disabled={busy !== null}>
                <RefreshCw className="h-3.5 w-3.5" />
              </Button>
            </div>

            {notice ? (
              <Badge variant={notice.tone === "ok" ? "success" : "danger"}>{notice.text}</Badge>
            ) : null}

            {scan ? (
              <div className="max-h-48 space-y-1 overflow-auto rounded-md bg-muted px-3 py-2 text-xs">
                {scan.items.slice(0, 40).map((item) => (
                  <div key={item.title} className="flex items-baseline gap-2">
                    <span className="shrink-0 text-muted-foreground">
                      {item.doc_type === "weekly_report"
                        ? "周报"
                        : item.doc_type === "monthly_report"
                          ? "月报"
                          : "其它"}
                    </span>
                    <span className="flex-1 truncate">{item.title}</span>
                    <span className="shrink-0 text-muted-foreground">{item.chars} 字</span>
                  </div>
                ))}
                {scan.total > 40 ? (
                  <div className="text-muted-foreground">还有 {scan.total - 40} 份…</div>
                ) : null}
              </div>
            ) : null}

            {pull && pull.failed > 0 ? (
              <div className="space-y-1 text-xs text-danger">
                {pull.items
                  .filter((item) => item.status === "failed")
                  .slice(0, 5)
                  .map((item) => (
                    <div key={item.title}>
                      {item.title}：{item.error}
                    </div>
                  ))}
              </div>
            ) : null}
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}

/** 岗位采集：选平台城市关键词，点一下后台跑，进度实时刷。 */
export function CollectorCard() {
  const { data, error, loading, reload } = useApi<CollectorPayload>("/api/collector");
  const [platform, setPlatform] = useState("zhaopin");
  const [city, setCity] = useState("杭州");
  const [roles, setRoles] = useState("");
  const [pages, setPages] = useState(1);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<Notice>(null);
  const [job, setJob] = useState<CollectorJob | null>(null);
  const [scheduleOn, setScheduleOn] = useState(false);
  const [weekday, setWeekday] = useState(0);
  const [hour, setHour] = useState(9);
  const timer = useRef<number | null>(null);

  useEffect(() => {
    if (!data) return;
    setPlatform(data.settings.platform);
    setCity(data.settings.city);
    setRoles(data.settings.roles);
    setPages(data.settings.pages);
    setJob(data.job);
    setScheduleOn(data.schedule.enabled);
    setWeekday(data.schedule.weekday);
    setHour(data.schedule.hour);
  }, [data]);

  async function saveSchedule(next: { enabled?: boolean; weekday?: number; hour?: number }) {
    setNotice(null);
    try {
      await api.post("/api/collector/schedule", {
        enabled: next.enabled ?? scheduleOn,
        weekday: next.weekday ?? weekday,
        hour: next.hour ?? hour,
      });
      reload();
      setNotice({ tone: "ok", text: "定时设置已保存" });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    }
  }

  const poll = useCallback(async () => {
    try {
      const latest = await api.get<CollectorJob>("/api/collector/job");
      if (latest && latest.id) setJob(latest);
      if (!latest || latest.status !== "running") {
        if (timer.current) {
          window.clearInterval(timer.current);
          timer.current = null;
        }
        reload();
      }
    } catch {
      if (timer.current) {
        window.clearInterval(timer.current);
        timer.current = null;
      }
    }
  }, [reload]);

  useEffect(() => {
    return () => {
      if (timer.current) window.clearInterval(timer.current);
    };
  }, []);

  async function start() {
    setBusy(true);
    setNotice(null);
    try {
      const started = await api.post<CollectorJob>("/api/collector/run", {
        platform,
        city,
        roles,
        pages,
      });
      setJob(started);
      setNotice({ tone: "ok", text: "已开始，进度会自动刷新" });
      if (timer.current) window.clearInterval(timer.current);
      timer.current = window.setInterval(poll, 2000);
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const state = data?.state;
  const usable = state?.platforms.filter((item) => item.usable) ?? [];
  const current = state?.platforms.find((item) => item.id === platform);
  const running = job?.status === "running";

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">岗位采集</CardTitle>
          <CardDescription>按方向抓招聘岗位，采完自动入库对照</CardDescription>
        </div>
        <Radar className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        {loading ? (
          <p className="text-sm text-muted-foreground">读取中…</p>
        ) : error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : data ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              {state?.ok ? (
                <Badge variant="success">采集器可用 · node {state.node_version}</Badge>
              ) : (
                <Badge variant="warning">
                  {state?.node_ok ? "找不到采集器目录" : "这台机器没装 node"}
                </Badge>
              )}
              {usable.length ? (
                <Badge variant="muted">可用平台 {usable.length} 个</Badge>
              ) : null}
            </div>

            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1 block text-xs text-muted-foreground">平台</span>
                <Select value={platform} onChange={(e) => setPlatform(e.target.value)}>
                  {(state?.platforms ?? []).map((item) => (
                    <option key={item.id} value={item.id} disabled={!item.usable}>
                      {item.label}
                      {item.usable ? "" : "（不可用）"}
                    </option>
                  ))}
                </Select>
              </label>
              <label className="block">
                <span className="mb-1 block text-xs text-muted-foreground">城市</span>
                <Input value={city} onChange={(e) => setCity(e.target.value)} />
              </label>
              <label className="block sm:col-span-2">
                <span className="mb-1 block text-xs text-muted-foreground">岗位方向（逗号分隔）</span>
                <Input
                  value={roles}
                  onChange={(e) => setRoles(e.target.value)}
                  placeholder="AI产品经理,大模型产品经理,智能体产品经理"
                />
              </label>
              <label className="block">
                <span className="mb-1 block text-xs text-muted-foreground">每个方向页数</span>
                <Input
                  type="number"
                  min={1}
                  max={10}
                  value={pages}
                  onChange={(e) => setPages(Number(e.target.value) || 1)}
                />
              </label>
              <div className="flex items-end">
                <Button size="sm" onClick={start} disabled={busy || running || !state?.ok}>
                  {running ? "采集中…" : busy ? "启动中…" : "开始采集"}
                </Button>
              </div>
            </div>

            {current && !current.usable ? (
              <p className="text-xs text-muted-foreground">{current.note}</p>
            ) : null}

            <div className="space-y-2 rounded-md border border-border px-3 py-2">
              <label className="flex items-center gap-2 text-sm">
                <input
                  type="checkbox"
                  checked={scheduleOn}
                  onChange={(e) => {
                    setScheduleOn(e.target.checked);
                    saveSchedule({ enabled: e.target.checked });
                  }}
                />
                每周自动采一次
              </label>
              {scheduleOn ? (
                <div className="flex flex-wrap items-center gap-2 text-sm">
                  <Select
                    className="w-28"
                    value={String(weekday)}
                    onChange={(e) => {
                      const next = Number(e.target.value);
                      setWeekday(next);
                      saveSchedule({ weekday: next });
                    }}
                  >
                    {["周一", "周二", "周三", "周四", "周五", "周六", "周日"].map(
                      (label, index) => (
                        <option key={label} value={index}>
                          {label}
                        </option>
                      ),
                    )}
                  </Select>
                  <Select
                    className="w-24"
                    value={String(hour)}
                    onChange={(e) => {
                      const next = Number(e.target.value);
                      setHour(next);
                      saveSchedule({ hour: next });
                    }}
                  >
                    {Array.from({ length: 24 }, (_, index) => (
                      <option key={index} value={index}>
                        {String(index).padStart(2, "0")}:00
                      </option>
                    ))}
                  </Select>
                  <span className="text-xs text-muted-foreground">
                    {data?.schedule.last_run
                      ? `上次自动采集 ${data.schedule.last_run.slice(0, 16).replace("T", " ")}`
                      : "还没自动采集过"}
                  </span>
                </div>
              ) : null}
            </div>

            {notice ? (
              <Badge variant={notice.tone === "ok" ? "success" : "danger"}>{notice.text}</Badge>
            ) : null}

            {job && job.id ? (
              <div className="space-y-2 rounded-md bg-muted px-3 py-2 text-xs">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge
                    variant={
                      job.status === "done"
                        ? "success"
                        : job.status === "failed"
                          ? "danger"
                          : "info"
                    }
                  >
                    {job.status === "done" ? "已完成" : job.status === "failed" ? "失败" : "进行中"}
                  </Badge>
                  <span className="text-muted-foreground">
                    {job.platform_label} · {job.city} · {job.roles.join("、")}
                  </span>
                </div>
                {job.status === "done" && job.result ? (
                  <div>
                    采到 {job.result.fetched} 条（{job.result.elapsed} 秒）
                    {job.result.ingest
                      ? ` · 入库新增 ${job.result.ingest.created}、更新 ${job.result.ingest.updated}`
                      : ""}
                  </div>
                ) : null}
                {job.error ? <div className="text-danger">{job.error}</div> : null}
                {job.lines.length ? (
                  <div className="max-h-32 overflow-auto font-mono text-2xs text-muted-foreground">
                    {job.lines.map((line, index) => (
                      <div key={index}>{line}</div>
                    ))}
                  </div>
                ) : null}
              </div>
            ) : null}
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}

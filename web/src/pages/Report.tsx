import { useState } from "react";
import { ArrowUpRight, Bot, RefreshCw, Sparkles, TrendingUp } from "lucide-react";
import { api, useApi, type AiReportPayload, type AiScore } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { ErrorState, PageSkeleton } from "@/components/ui/states";
import { EChart } from "@/components/charts/EChart";
import { aiPositionOption, gapPercent } from "@/lib/charts";

export function Report() {
  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">分析报告</h2>
        <p className="mt-1.5 text-sm text-muted-foreground">
          定位与成长：模型按目标岗位看档案，给出判断；结果非确定，非确定处可回溯
        </p>
      </div>
      <AiView />
    </div>
  );
}

function AiView() {
  const { data, error, loading, reload } = useApi<AiReportPayload>("/api/report");
  const [busy, setBusy] = useState(false);
  const [fresh, setFresh] = useState<AiReportPayload | null>(null);

  async function regenerate() {
    setBusy(true);
    try {
      const result = await api.post<AiReportPayload>("/api/report/run", { persist: true });
      setFresh(result);
      reload();
    } catch {
      /* 失败时保留旧结果，不影响已落库的快照 */
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <PageSkeleton rows={4} />;
  if (error) return <ErrorState message={error} onRetry={reload} />;

  const ready = (d: AiReportPayload | null): d is AiReportPayload =>
    !!d && d.mode === "ai" && Array.isArray(d.scores) && d.scores.length > 0;

  const generate = (
    <div className="flex justify-end">
      <Button size="sm" variant="outline" onClick={regenerate} disabled={busy}>
        <RefreshCw className={`mr-1 h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
        {busy ? "分析中…" : data && ready(data) ? "重新分析" : "开始分析"}
      </Button>
    </div>
  );

  if (fresh && ready(fresh)) return <AiReport data={fresh} />;
  if (!data) return null;
  if (!ready(data)) {
    return (
      <>
        {generate}
        <AiReport data={null} />
      </>
    );
  }
  return (
    <>
      {generate}
      <AiReport data={data} />
      {"snapshot_at" in data && data.snapshot_at ? (
        <p className="text-2xs text-muted-foreground">
          快照时间：{String(data.snapshot_at).replace("T", " ").slice(0, 19)} · 上面的结论来自已落库的快照
        </p>
      ) : null}
    </>
  );
}

function AiReport({ data }: { data: AiReportPayload | null }) {
  if (!data)
    return (
      <Card>
        <CardContent className="py-10 text-center text-sm text-muted-foreground">
          还没有分析结果。点「开始分析」，模型会按目标岗位读档案给出定位与成长判断；
          一次调用约几十秒。
        </CardContent>
      </Card>
    );

  const gapOf = (s: AiScore) => gapPercent(s);
  const ranked = [...data.scores].sort((a, b) => gapOf(a) - gapOf(b));
  const weakest = ranked[0];
  const strongest = ranked[ranked.length - 1];
  const lead = data.next_steps[0];
  const positioning = data.positioning ?? { fit: "", risk: "" };
  const source = data.template_source
    ? data.template_source === "fixed" ? "固定框架"
      : data.template_source === "fallback" ? "回退模板" : "模型推理"
    : "模型推理";

  return (
    <>
      <Card>
        <CardHeader>
          <div>
            <CardTitle className="text-lg leading-snug">{data.headline}</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">当前定位判断</p>
          </div>
          <Bot className="h-4 w-4 text-muted-foreground" aria-hidden />
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid gap-3 sm:grid-cols-3">
            <Figure
              label="最缺"
              value={weakest ? weakest.name : "—"}
              note={weakest ? `差 ${Math.abs(gapOf(weakest))} 个百分点` : ""}
              tone="gap"
            />
            <Figure
              label="最稳"
              value={strongest ? strongest.name : "—"}
              note={strongest ? `${(strongest.my_score ?? 0).toFixed(1)} / 5` : ""}
              tone="ok"
            />
            <Figure
              label="先做"
              value={lead ? lead.title : "—"}
              note={lead ? lead.action : ""}
              tone="plain"
            />
          </div>
          {positioning.fit ? <p className="text-sm leading-relaxed">{positioning.fit}</p> : null}
          {positioning.risk ? (
            <p className="text-xs leading-relaxed text-muted-foreground">
              风险：{positioning.risk}
            </p>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="text-base">定位：我的水平 vs 市场门槛</CardTitle>
            <CardDescription>
              每个点是一项能力，编号对应下方清单；虚线上方=超出门槛，下方=不足；点越大差距越大
            </CardDescription>
          </div>
          <span className="flex items-center gap-3 text-2xs text-muted-foreground">
            <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-success" />超出</span>
            <span className="flex items-center gap-1"><span className="h-2 w-2 rounded-full bg-danger" />不足</span>
          </span>
        </CardHeader>
        <CardContent className="space-y-4">
          <EChart option={aiPositionOption(data.scores)} height={Math.max(300, 40 * data.scores.length)} />
          <ol className="grid gap-x-6 gap-y-1.5 text-xs sm:grid-cols-2 lg:grid-cols-3">
            {data.scores.map((score, index) => {
              const gap = gapPercent(score);
              return (
                <li key={score.code || score.name} className="flex items-baseline gap-2">
                  <span className="w-3 shrink-0 tabular-nums text-muted-foreground">{index + 1}</span>
                  <span className="whitespace-nowrap font-medium">{score.name}</span>
                  <span className="text-muted-foreground">
                    我 {(score.my_score ?? 0).toFixed(1)} / 门槛 {(score.market_demand ?? 0).toFixed(1)}
                  </span>
                  <span className={gap < 0 ? "text-danger" : "text-success"}>
                    {gap < 0 ? `差 ${Math.abs(gap)}` : `超 ${gap}`}
                  </span>
                </li>
              );
            })}
          </ol>
        </CardContent>
      </Card>

      {data.growth.length > 0 ? (
        <Card>
          <CardHeader>
            <div>
              <CardTitle className="text-base">怎么走到这里的</CardTitle>
              <CardDescription>真正发生过变化的能力，以及转折点</CardDescription>
            </div>
            <TrendingUp className="h-4 w-4 text-muted-foreground" aria-hidden />
          </CardHeader>
          <CardContent className="space-y-3">
            {data.growth.map((item, index) => (
              <div
                key={`${item.name}-${index}`}
                className="rounded-md border-l-2 border-primary/40 bg-muted/40 px-3 py-2"
              >
                <div className="text-sm font-medium">{item.name}</div>
                <div className="mt-1 flex flex-wrap items-center gap-1.5 text-xs text-foreground/70">
                  <span>{item.from || "—"}</span>
                  <ArrowUpRight className="h-3 w-3 text-muted-foreground" aria-hidden />
                  <span>{item.to || "—"}</span>
                </div>
                {item.turning_point ? (
                  <p className="mt-1.5 text-xs leading-relaxed text-foreground/70">
                    转折点：{item.turning_point}
                  </p>
                ) : null}
                {item.meaning ? (
                  <p className="mt-1 text-xs leading-relaxed">{item.meaning}</p>
                ) : null}
              </div>
            ))}
          </CardContent>
        </Card>
      ) : null}

      <div className="grid gap-5 md:grid-cols-2">
        <AiDetailCard title="差在哪 · 怎么补" items={data.gaps} tone="gap" />
        <AiDetailCard title="凭什么" items={data.strengths} tone="ok" />
      </div>

      {data.next_steps.length > 0 ? (
        <Card>
          <CardHeader>
            <CardTitle className="text-base">下一步</CardTitle>
          </CardHeader>
          <CardContent className="space-y-2">
            {data.next_steps.map((step, index) => (
              <div
                key={`${step.title}-${index}`}
                className="flex items-baseline gap-2 rounded-md border border-border px-3 py-2"
              >
                <span className="num text-xs text-foreground/50">{index + 1}</span>
                <span className="text-sm font-medium">{step.title}</span>
                <span className="ml-auto text-xs leading-relaxed text-foreground/70">
                  {step.action}
                </span>
              </div>
            ))}
          </CardContent>
        </Card>
      ) : null}

      {data.insights ? (
        <Card>
          <CardContent className="flex items-start gap-2 py-3 text-sm leading-relaxed">
            <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-muted-foreground" aria-hidden />
            <span>{data.insights}</span>
          </CardContent>
        </Card>
      ) : null}

      <div className="flex flex-wrap items-center gap-2 text-2xs text-muted-foreground">
        <Badge variant="muted">提示词 v{data.prompt_version ?? "—"}</Badge>
        <Badge variant="muted">模板 v{data.template_version ?? "—"} · {source}</Badge>
        <span>来源：{source} · 检索失败不影响分析 · 非确定结论按运行记录可回溯</span>
      </div>
    </>
  );
}

function Figure({
  label,
  value,
  note,
  tone,
}: {
  label: string;
  value: string;
  note: string;
  tone: "gap" | "ok" | "plain";
}) {
  const color =
    tone === "gap" ? "text-rose-600" : tone === "ok" ? "text-teal-600" : "text-foreground";
  return (
    <div className="rounded-md border border-border px-3 py-2">
      <div className="text-2xs text-muted-foreground">{label}</div>
      <div className={`mt-0.5 truncate text-sm font-semibold ${color}`}>{value}</div>
      <div className="mt-0.5 truncate text-2xs text-foreground/60">{note}</div>
    </div>
  );
}

function AiDetailCard({
  title,
  items,
  tone,
}: {
  title: string;
  items: AiReportPayload["gaps"];
  tone: "gap" | "ok";
}) {
  const dot = tone === "gap" ? "bg-rose-500" : "bg-teal-600";
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{title}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-2.5">
        {items.map((item, index) => (
          <div key={`${item.code}-${index}`} className="rounded-md border border-border px-3 py-2">
            <div className="flex items-baseline gap-2">
              <span className={`mt-0.5 h-1.5 w-1.5 shrink-0 rounded-full ${dot}`} />
              <span className="text-sm font-medium">{item.name}</span>
              {tone === "gap" && item.priority ? (
                <span className="ml-auto num text-2xs text-foreground/50">#{item.priority}</span>
              ) : null}
            </div>
            <p className="mt-1 text-xs leading-relaxed text-foreground/70">{item.analysis}</p>
            {tone === "gap" && item.action ? (
              <p className="mt-1.5 text-xs leading-relaxed text-foreground">{item.action}</p>
            ) : null}
          </div>
        ))}
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground">模型未给出该项</p>
        ) : null}
      </CardContent>
    </Card>
  );
}

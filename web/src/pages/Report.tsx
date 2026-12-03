import { useState, type ReactNode } from "react";
import { ArrowUpRight, Bot, RefreshCw, Sparkles, TrendingUp } from "lucide-react";
import { api, useApi, type AiReportPayload, type AiScore } from "@/lib/api";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState, PageSkeleton } from "@/components/ui/states";
import { EChart } from "@/components/charts/EChart";
import { aiGapOption, aiScoreOption, gapPercent } from "@/lib/charts";

export function Report() {
  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">分析报告</h2>
        <p className="mt-1.5 text-sm text-muted-foreground">
          由模型按目标岗位推理分析框架，再读档案给出判断；结果非确定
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
    } catch (exc) {
      void exc;
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <PageSkeleton rows={4} />;
  if (error) return <ErrorState message={error} onRetry={reload} />;

  // 老后端或空态没有 scores，这里防御性判空，避免 .map() 崩溃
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

  if (fresh && ready(fresh)) return <AiReport data={fresh} error={null} busy={false} />;
  if (!data) return null;
  if (!ready(data)) {
    return (
      <>
        {generate}
        <AiReport data={null} error={null} busy={false} />
      </>
    );
  }
  return (
    <>
      {generate}
      <AiReport data={data} error={null} busy={false} />
      {"snapshot_at" in data && data.snapshot_at ? (
        <p className="text-2xs text-muted-foreground">
          快照时间：{String(data.snapshot_at).replace("T", " ").slice(0, 19)} · 上面的结论来自已落库的快照
        </p>
      ) : null}
    </>
  );
}

function AiReport({
  data,
  error,
  busy,
}: {
  data: AiReportPayload | null;
  error: string | null;
  busy: boolean;
}) {
  if (busy) return <PageSkeleton rows={4} />;
  if (error) return <ErrorState message={error} />;
  if (!data)
    return (
      <Card>
        <CardContent className="py-10 text-center text-sm text-muted-foreground">
          还没有分析结果。点「开始分析」，模型会按目标岗位推理分析框架，再读档案给出判断；
          一次调用约几十秒。
        </CardContent>
      </Card>
    );

  const gapOf = (s: AiScore) => gapPercent(s);
  const ranked = [...data.scores].sort((a, b) => gapOf(a) - gapOf(b));
  const weakest = ranked[0];
  const strongest = ranked[ranked.length - 1];
  const lead = data.next_steps[0];

  return (
    <>
      <Card>
        <CardHeader>
          <div>
            <CardTitle className="text-lg leading-snug">{data.headline}</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">
              分析框架：
              {data.template
                ? `${data.template.tag} · ${data.template.lens || "按岗位推理"}${
                    data.template.source === "fallback" ? "（回退模板）" : ""
                  }`
                : "按岗位推理"}
              {data.basis ? ` · ${data.basis}` : ""}
            </p>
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
          <details className="rounded-md border border-border bg-muted/50 px-3 py-2">
            <summary className="cursor-pointer text-xs font-medium text-foreground/70">
              展开判断
            </summary>
            <p className="mt-2 text-sm leading-relaxed">{data.where}</p>
          </details>
        </CardContent>
      </Card>

      <div className="grid gap-5 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle className="text-base">我的水平 vs 市场门槛</CardTitle>
            <ArrowUpRight className="h-4 w-4 text-muted-foreground" aria-hidden />
          </CardHeader>
          <CardContent>
            {data.scores.length === 0 ? (
              <p className="text-sm text-muted-foreground">模型未给出维度评分</p>
            ) : (
              <EChart
                option={aiScoreOption(data.scores)}
                height={Math.max(200, data.scores.length * 46)}
              />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle className="text-base">差多少</CardTitle>
            <span className="text-xs text-muted-foreground">红=不足 · 绿=超出</span>
          </CardHeader>
          <CardContent>
            {data.scores.length === 0 ? (
              <p className="text-sm text-muted-foreground">模型未给出维度评分</p>
            ) : (
              <EChart
                option={aiGapOption(data.scores)}
                height={Math.max(200, data.scores.length * 46)}
              />
            )}
          </CardContent>
        </Card>
      </div>

      <div className="grid gap-5 md:grid-cols-2">
        <AiDetailCard title="差在哪" items={data.gaps} tone="gap" />
        <AiDetailCard title="凭什么" items={data.strengths} tone="ok" />
      </div>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">下一步</CardTitle>
          <span className="text-xs text-muted-foreground">点开看理由</span>
        </CardHeader>
        <CardContent className="space-y-2">
          {data.next_steps.map((step, index) => (
            <details key={step.title} className="rounded-md border border-border px-3 py-2">
              <summary className="flex cursor-pointer items-baseline gap-2">
                <span className="num text-xs text-foreground/50">{index + 1}</span>
                <span className="text-sm font-medium">{step.title}</span>
                <span className="ml-auto hidden max-w-[55%] truncate text-xs text-foreground/60 sm:block">
                  {step.action}
                </span>
              </summary>
              <p className="mt-2 text-xs leading-relaxed text-foreground/70">{step.why}</p>
              <p className="mt-1 text-sm leading-relaxed">{step.action}</p>
            </details>
          ))}
          {data.next_steps.length === 0 ? (
            <p className="text-sm text-muted-foreground">模型未给出行动建议</p>
          ) : null}
        </CardContent>
      </Card>

      <div className="grid gap-5 md:grid-cols-2">
        {data.trajectory ? (
          <CollapseCard title="怎么变的" icon={<TrendingUp className="h-4 w-4 text-muted-foreground" />} text={data.trajectory} />
        ) : null}
        {data.insights ? (
          <CollapseCard title="另一个角度" icon={<Sparkles className="h-4 w-4 text-muted-foreground" />} text={data.insights} />
        ) : null}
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

function CollapseCard({
  title,
  icon,
  text,
}: {
  title: string;
  icon: ReactNode;
  text: string;
}) {
  return (
    <Card>
      <details className="px-4 py-3">
        <summary className="flex cursor-pointer items-center justify-between gap-2">
          <span className="text-base font-semibold">{title}</span>
          {icon}
        </summary>
        <p className="mt-2 text-sm leading-relaxed">{text}</p>
      </details>
    </Card>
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
  const bar = tone === "gap" ? "bg-rose-500" : "bg-teal-600";
  return (
    <Card>
      <CardHeader>
        <CardTitle className="text-base">{title}</CardTitle>
        <span className="text-xs text-muted-foreground">{items.length} 项</span>
      </CardHeader>
      <CardContent className="space-y-2.5">
        {items.map((item) => (
          <details key={item.code} className="rounded-md px-1 py-0.5">
            <summary className="cursor-pointer">
              <div className="flex items-baseline justify-between gap-2">
                <span className="text-sm font-medium">{item.name}</span>
                {item.my_level != null ? (
                  <span className="num text-xs text-foreground/60">
                    {item.my_level.toFixed(1)} / 5
                  </span>
                ) : null}
              </div>
              <div className="mt-1 h-1 w-full overflow-hidden rounded-full bg-muted">
                <div
                  className={`h-1 rounded-full ${bar}`}
                  style={{ width: `${Math.min(100, Math.max(4, ((item.my_level ?? 0) / 5) * 100))}%` }}
                />
              </div>
              <p className="mt-1 line-clamp-2 text-xs leading-relaxed text-foreground/70">
                {item.analysis}
              </p>
            </summary>
            <p className="mt-1.5 text-xs leading-relaxed">{item.analysis}</p>
            {item.evidence ? (
              <p className="mt-1 text-2xs leading-relaxed text-foreground/60">
                依据：{item.evidence}
              </p>
            ) : null}
          </details>
        ))}
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground">模型未给出该项</p>
        ) : null}
      </CardContent>
    </Card>
  );
}

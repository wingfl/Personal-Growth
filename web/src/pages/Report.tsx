import { useState } from "react";
import { ArrowUpRight, RefreshCw, Sparkles, Target, TrendingUp } from "lucide-react";
import { api, useApi, type ReportPayload } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { ErrorState, PageSkeleton } from "@/components/ui/states";

const money = (value: number | null | undefined) =>
  value == null ? "—" : `¥${value.toLocaleString()}`;


export function Report() {
  const { data, error, loading, reload } = useApi<ReportPayload>("/api/report");
  const [busy, setBusy] = useState(false);

  async function regenerate() {
    setBusy(true);
    try {
      await api.post<ReportPayload>("/api/report/run", {});
      reload();
    } finally {
      setBusy(false);
    }
  }

  if (loading) return <PageSkeleton rows={4} />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;

  const { position, scope, gaps, strengths, timeline, next_steps } = data;
  const role = scope.role;
  const maxGap = gaps[0]?.high_share ?? 1;

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">分析报告</h2>
          <p className="mt-1.5 text-sm text-muted-foreground">
            {scope.profile.name} · {scope.profile.title} · {scope.profile.city}
            {role ? ` ｜ 目标：${role.name}` : ""}
          </p>
        </div>
        <Button size="sm" variant="outline" onClick={regenerate} disabled={busy}>
          <RefreshCw className={`mr-1 h-3.5 w-3.5 ${busy ? "animate-spin" : ""}`} />
          {busy ? "重算中…" : "重新分析"}
        </Button>
      </div>

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="text-base">我现在在哪</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">{position.verdict}</p>
          </div>
          <Target className="h-4 w-4 text-muted-foreground" aria-hidden />
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="flex flex-wrap items-baseline gap-x-6 gap-y-2">
            <div>
              <div className="text-xs text-muted-foreground">当前月薪</div>
              <div className="num text-3xl font-semibold">{money(position.salary)}</div>
            </div>
            <div>
              <div className="text-xs text-muted-foreground">市场位置</div>
              <div className="num text-2xl font-semibold">
                {position.percentile == null ? "—" : `${Math.round(position.percentile)}%`}
              </div>
              <div className="text-2xs text-muted-foreground">
                {position.percentile == null
                  ? "没有样本"
                  : `同城同岗里，${Math.round(100 - position.percentile)}% 比你高`}
              </div>
            </div>
            <div>
              <div className="text-xs text-muted-foreground">匹配度</div>
              <div className="num text-2xl font-semibold">
                {position.match == null ? "—" : `${position.match}%`}
              </div>
              <div className="text-2xs text-muted-foreground">高薪岗位要求覆盖率</div>
            </div>
            <div>
              <div className="text-xs text-muted-foreground">下一档</div>
              <div className="num text-2xl font-semibold">{money(position.next_band_at)}</div>
            </div>
            <div className="ml-auto flex gap-1.5">
              <Badge variant="outline">低位 {money(position.p25)}</Badge>
              <Badge variant="outline">中位 {money(position.p50)}</Badge>
              <Badge variant="outline">高位 {money(position.p75)}</Badge>
            </div>
          </div>

          <PositionBar
            p25={position.p25}
            p50={position.p50}
            p75={position.p75}
            salary={position.salary}
          />
          <p className="text-2xs text-muted-foreground">
            对照 {position.samples} 条同城同岗岗位；匹配度 = 高薪岗位要求你覆盖了多少
          </p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="text-base">差在哪</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">
              条越长，说明岗位越看重它；右边是你现在的能力值。条长、值低，就是该补的地方
            </p>
          </div>
          <ArrowUpRight className="h-4 w-4 text-muted-foreground" aria-hidden />
        </CardHeader>
        <CardContent className="space-y-2.5">
          {gaps.length === 0 ? (
            <p className="text-sm text-muted-foreground">还没有市场样本，先去采集一批招聘数据</p>
          ) : (
            gaps.map((gap, index) => (
              <div key={gap.code} className="flex items-center gap-3">
                <span className="w-20 shrink-0 text-sm">{gap.name}</span>
                {index === 0 ? <Badge variant="warning">最该补</Badge> : null}
                <div className="relative h-4 flex-1 overflow-hidden rounded-full bg-muted">
                  <div
                    className="h-full rounded-full bg-primary/80"
                    style={{ width: `${Math.max(3, (gap.high_share / maxGap) * 100)}%` }}
                  />
                </div>
                <span className="num w-14 shrink-0 text-right text-xs text-muted-foreground">
                  {gap.high_share}%
                </span>
                <span className="num w-14 shrink-0 text-right text-sm font-medium">
                  {gap.avg_strength == null ? "—" : gap.avg_strength.toFixed(1)}
                </span>
              </div>
            ))
          )}
        </CardContent>
      </Card>

      <div className="grid gap-5 lg:grid-cols-[1.35fr_1fr]">
        <Card>
          <CardHeader>
            <div>
              <CardTitle className="text-base">凭什么</CardTitle>
              <p className="mt-1 text-xs text-muted-foreground">
                你已经长出来的能力，数字是强度
              </p>
            </div>
            <Sparkles className="h-4 w-4 text-muted-foreground" aria-hidden />
          </CardHeader>
          <CardContent className="space-y-2.5">
            {strengths.map((item) => (
              <div key={item.code}>
                <div className="flex items-baseline justify-between gap-2 text-sm">
                  <span>{item.name}</span>
                  <span
                    className="num text-xs text-muted-foreground"
                    title="强度 1=参与过 2=独立完成常规 3=独立负责复杂 4=定标准/带人 5=定义方向并被外部验证"
                  >
                    {item.avg_strength == null ? "—" : item.avg_strength.toFixed(1)} / 5
                  </span>
                </div>
                <div className="mt-1 h-2 overflow-hidden rounded-full bg-muted">
                  <div
                    className="h-full rounded-full bg-primary/65"
                    style={{ width: `${Math.max(2, ((item.avg_strength ?? 0) / 5) * 100)}%` }}
                  />
                </div>
              </div>
            ))}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div>
              <CardTitle className="text-base">怎么变的</CardTitle>
              <p className="mt-1 text-xs text-muted-foreground">
                任职分段
              </p>
            </div>
            <TrendingUp className="h-4 w-4 text-muted-foreground" aria-hidden />
          </CardHeader>
          <CardContent className="space-y-3">
            <div className="space-y-2">
              {timeline.tenure.map((item) => (
                <div key={`${item.company}-${item.start}`} className="flex items-baseline gap-2 text-sm">
                  <span className="num shrink-0 text-xs text-muted-foreground">
                    {(item.start ?? "").slice(0, 7)} →{" "}
                    {item.is_current ? "至今" : (item.end ?? "").slice(0, 7)}
                  </span>
                  <span className="truncate">
                    {item.company} · {item.title}
                  </span>
                  {item.is_current ? <Badge variant="default">当前</Badge> : null}
                </div>
              ))}
              {timeline.tenure.length === 0 ? (
                <p className="text-sm text-muted-foreground">还没有填工作经历</p>
              ) : null}
            </div>
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="text-base">下一步</CardTitle>
            <p className="mt-1 text-xs text-muted-foreground">
              每条都带依据；依据来自上面的能力值与市场数字
            </p>
          </div>
        </CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-3">
          {next_steps.map((step, index) => (
            <div key={step.title} className="rounded-md border border-border p-3">
              <div className="flex items-baseline gap-2">
                <span className="num text-xs text-muted-foreground">{index + 1}</span>
                <span className="text-sm font-medium">{step.title}</span>
              </div>
              <p className="mt-2 text-xs text-muted-foreground">{step.why}</p>
              <p className="mt-1.5 text-xs">{step.action}</p>
            </div>
          ))}
          {next_steps.length === 0 ? (
            <p className="text-sm text-muted-foreground">补齐场景与证据后再看一次</p>
          ) : null}
        </CardContent>
      </Card>

      <p className="text-2xs leading-relaxed text-muted-foreground">
        名词：强度 1–5＝参与过 / 独立完成常规 / 独立负责复杂 / 定标准·带人 / 定义方向并被外部验证｜
        市场位置＝同城同岗里你超过多少比例的岗位。
      </p>
    </div>
  );
}

function PositionBar({
  p25,
  p50,
  p75,
  salary,
}: {
  p25: number | null;
  p50: number | null;
  p75: number | null;
  salary: number | null;
}) {
  const values = [p25, p50, p75, salary].filter((v): v is number => v != null && v > 0);
  if (values.length < 4) return null;
  const min = Math.min(p25 as number, salary as number) * 0.85;
  const max = Math.max(p75 as number, salary as number) * 1.05;
  const at = (value: number) => `${((value - min) / (max - min)) * 100}%`;
  return (
    <div className="relative h-10">
      <div className="absolute top-4 h-1.5 w-full rounded-full bg-muted" />
      <div
        className="absolute top-4 h-1.5 rounded-full bg-primary/25"
        style={{ left: at(p25 as number), width: `calc(${at(p75 as number)} - ${at(p25 as number)})` }}
      />
      {[
        { value: p25 as number, label: "低位" },
        { value: p50 as number, label: "中位" },
        { value: p75 as number, label: "高位" },
      ].map((tick) => (
        <div key={tick.label} className="absolute top-0 -translate-x-1/2 text-center" style={{ left: at(tick.value) }}>
          <div className="text-2xs text-muted-foreground">{tick.label}</div>
          <div className="mx-auto mt-0.5 h-3 w-px bg-border" />
        </div>
      ))}
      <div className="absolute top-2 -translate-x-1/2" style={{ left: at(salary as number) }}>
        <div className="h-5 w-0.5 bg-primary" />
        <div className="mt-0.5 whitespace-nowrap text-2xs font-medium">你</div>
      </div>
    </div>
  );
}

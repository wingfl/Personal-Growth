import { BriefcaseBusiness, Crosshair, MapPin, Sparkles } from "lucide-react";
import { useApi } from "@/lib/api";
import type { MarketPayload, MarketInsight, SalaryBenchmark } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EChart } from "@/components/charts/EChart";
import { EmptyState, ErrorState, PageSkeleton } from "@/components/ui/states";
import { aiDirectionOption, aiLadderOption } from "@/lib/charts";

const money = (value: number | null | undefined) =>
  value == null ? "—" : `¥${Math.round(value).toLocaleString()}`;

/** 薪资阶梯：模型判断的三档区间，红线上是我的薪资。 */
function AiSalary({ ai, current }: { ai: MarketInsight; current: number | null }) {
  const ladder = ai.salary_ladder ?? [];
  if (!ladder.length) return null;
  return (
    <div className="mt-6">
      <EChart option={aiLadderOption(ladder, current)} height={200} />
      <div className="mt-3 space-y-1.5">
        {ladder.map((row) => (
          <div key={row.key} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
            <span className="whitespace-nowrap font-medium">{row.name}</span>
            <span className="num shrink-0 tabular-nums text-muted-foreground">
              {money(row.from)} – {money(row.to)}
            </span>
            <span className="text-foreground/80">{row.judgement}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

/** 方向格局：模型挑的方向，每个方向一条薪资区间。 */
function AiDirections({ ai }: { ai: MarketInsight }) {
  const directions = ai.directions ?? [];
  if (!directions.length) return null;
  return (
    <div className="space-y-3">
      <EChart option={aiDirectionOption(directions)} height={40 + 34 * directions.length} />
      <div className="space-y-1.5">
        {directions.map((row) => (
          <div key={row.name} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-sm">
            <span className="whitespace-nowrap font-medium">{row.name}</span>
            <span className="num shrink-0 tabular-nums text-muted-foreground">
              {money(row.salary_from)} – {money(row.salary_to)}
            </span>
            <span className="text-foreground/80">{row.judgement}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

function Benchmarks({ items }: { items: SalaryBenchmark[] }) {
  if (!items.length) {
    return (
      <p className="text-sm text-muted-foreground">
        还没有录入行业报告口径的薪资。命令：<code className="rounded bg-muted px-1.5 py-0.5">python -m app.cli market benchmark add --role-name 产品经理 --p50 20000 --source 报告名</code>
      </p>
    );
  }
  return (
    <div className="space-y-3">
      {items.map((item) => (
        <div key={`${item.role_name}-${item.city}-${item.source}`} className="rounded-lg border border-border p-3">
          <div className="flex flex-wrap items-baseline justify-between gap-2">
            <span className="font-medium">
              {item.role_name}
              {item.city ? ` · ${item.city}` : ""}
            </span>
            <span className="text-sm tabular-nums">
              {money(item.p25)} – {money(item.p50)} – {money(item.p75)}
            </span>
          </div>
          <div className="mt-1 text-xs text-muted-foreground">
            {item.source || "未注明来源"}
            {item.as_of ? ` · ${item.as_of}` : ""}
          </div>
        </div>
      ))}
    </div>
  );
}

/** 模型推理出的市场判断：门槛、我的位置、差距与下一步，每条都带判断和动作。 */
function AiAnalysis({ ai }: { ai: MarketInsight }) {
  return (
    <div className="space-y-4">
      <Card className="border-primary/30">
        <CardHeader className="pb-3">
          <div className="flex items-center gap-2 text-xs font-medium text-primary">
            <Sparkles className="h-3.5 w-3.5" />
            AI 判断
            {ai.prompt_version ? <span className="text-muted-foreground">· 提示词 v{ai.prompt_version}</span> : null}
          </div>
          <CardTitle className="mt-1 text-xl">{ai.headline}</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div>
            <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">岗位门槛</div>
            <p className="mt-1 text-sm leading-7 text-foreground/90">{ai.threshold}</p>
          </div>
          <div>
            <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">我的位置</div>
            <p className="mt-1 text-sm leading-7 text-foreground/90">{ai.position}</p>
          </div>
          {ai.salary_judgement ? (
            <div>
              <div className="text-xs font-medium uppercase tracking-wide text-muted-foreground">薪资判断</div>
              <p className="mt-1 text-sm leading-7 text-foreground/90">{ai.salary_judgement}</p>
            </div>
          ) : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader className="pb-3">
          <CardTitle className="text-lg">差距与下一步</CardTitle>
        </CardHeader>
        <CardContent className="space-y-3">
          {ai.gaps.length ? ai.gaps.map((gap) => (
            <div key={gap.code || gap.name} className="rounded-lg border border-border p-3">
              <div className="flex items-baseline gap-2">
                <Badge variant="outline">{gap.priority}</Badge>
                <span className="font-medium">{gap.name}</span>
              </div>
              {gap.analysis ? <p className="mt-2 text-sm text-muted-foreground">{gap.analysis}</p> : null}
              {gap.action ? (
                <p className="mt-1.5 text-sm text-foreground/90"><span className="text-primary">下一步：</span>{gap.action}</p>
              ) : null}
            </div>
          )) : (
            <p className="text-sm text-muted-foreground">暂时没有需要补的差距。</p>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

export function Market() {
  const { data, error, loading, reload } = useApi<MarketPayload>("/api/market");

  if (loading) return <PageSkeleton />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">市场定位</h1>
        <p className="mt-2 text-muted-foreground">
          {data.city || "全部城市"} · 互联网软件产品岗
        </p>
      </header>

      {data.ai && data.ai.headline ? (
        <AiAnalysis ai={data.ai} />
      ) : (
        <Card className="p-6">
          <EmptyState
            title="还没有 AI 判断"
            description="到「分析管理 → AI 洞察」点一次「重新生成市场分析」，模型会读完岗位样本和你的能力证据给出判断。"
            icon={<Sparkles className="h-6 w-6" />}
          />
        </Card>
      )}

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="flex items-center gap-2">
              <Crosshair className="h-4 w-4 text-primary" />
              我在哪一档
            </CardTitle>
            <CardDescription>模型按样本判断的三档薪资区间，红线是我的当前月薪。</CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-baseline gap-3">
            <span className="text-3xl font-semibold tabular-nums">{money(data.current_salary)}</span>
            <span className="text-muted-foreground">当前月薪</span>
            {data.ai?.position_percent != null ? (
              <Badge variant="muted" className="font-normal">
                比我高的岗位只有 {100 - Math.round(data.ai.position_percent)}%
              </Badge>
            ) : null}
          </div>
          {data.ai ? (
            <AiSalary ai={data.ai} current={data.current_salary} />
          ) : (
            <p className="mt-4 text-sm text-muted-foreground">生成一次市场分析后，这里给出薪资阶梯判断。</p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <MapPin className="h-4 w-4 text-primary" />
            往哪个方向走
          </CardTitle>
          <CardDescription>模型挑出来的方向，以及我在每个方向的匹配度。</CardDescription>
        </CardHeader>
        <CardContent>
          {data.ai && (data.ai.directions ?? []).length ? (
            <AiDirections ai={data.ai} />
          ) : (
            <p className="text-sm text-muted-foreground">生成一次市场分析后，这里给出方向判断。</p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <BriefcaseBusiness className="h-4 w-4 text-primary" />
            行业报告口径
          </CardTitle>
          <CardDescription>公开发布的薪资口径，作参照。</CardDescription>
        </CardHeader>
        <CardContent>
          <Benchmarks items={data.benchmarks ?? []} />
        </CardContent>
      </Card>
    </div>
  );
}

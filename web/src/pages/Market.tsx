import { BriefcaseBusiness, Crosshair, MapPin, Sparkles, TrendingUp } from "lucide-react";
import { useApi } from "@/lib/api";
import type { CapabilityGap, CapabilitiesPayload, MarketPayload, MarketTag, SalaryBenchmark } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { EChart } from "@/components/charts/EChart";
import { ErrorState, PageSkeleton } from "@/components/ui/states";
import { bandHeatOption, fitQuadrantOption, salaryPointOption } from "@/lib/charts";
import { cn } from "@/lib/utils";

const FAMILY: Record<string, string> = {
  product: "产品",
  design: "设计",
  engineering: "研发",
  qa: "测试",
  operations: "运营",
  management: "管理",
  other: "其他",
};

const money = (value: number | null | undefined) =>
  value == null ? "—" : `¥${Math.round(value).toLocaleString()}`;

/** 薪资散点：一个岗位一个点。原来的 14 格色带是「区间覆盖计数」，看起来像分布，其实不是。 */
function SalaryStrip({ data }: { data: MarketPayload }) {
  const points = data.salary_points ?? [];
  if (!points.length) {
    return <p className="text-sm text-muted-foreground">还没有写明薪资的岗位样本。</p>;
  }
  return (
    <div className="mt-6">
      <EChart option={salaryPointOption(data)} height={220} />
      <div className="mt-2 flex flex-wrap items-baseline justify-end gap-2 text-sm text-muted-foreground">
        <span className="num">
          低位 {money(data.p25)} · 中位 {money(data.p50)} · 高位 {money(data.p75)}
        </span>
      </div>
      <div className="mt-2 flex flex-wrap items-center gap-x-4 gap-y-1.5 text-2xs text-muted-foreground">
        <span className="flex items-center gap-1.5"><i className="h-2 w-2 rounded-full" style={{ background: "#a5b4fc" }} />低位档</span>
        <span className="flex items-center gap-1.5"><i className="h-2 w-2 rounded-full" style={{ background: "#4f46e5" }} />中位档</span>
        <span className="flex items-center gap-1.5"><i className="h-2 w-2 rounded-full" style={{ background: "#0d9488" }} />高位档</span>
        <span className="flex items-center gap-1.5"><i className="inline-block w-4 border-t border-dashed" style={{ borderColor: "rgba(113,113,122,.7)" }} />分位线</span>
        <span className="flex items-center gap-1.5"><i className="inline-block w-4 border-t-2" style={{ borderColor: "#f43f5e" }} />我</span>
      </div>
    </div>
  );
}

function Tags({ tags }: { tags: MarketTag[] }) {
  if (!tags.length) return null;
  return (
    <div className="flex flex-wrap gap-1.5">
      {tags.slice(0, 8).map((t) => (
        <Badge key={t.tag} variant="muted" className="font-normal">
          {t.tag}
        </Badge>
      ))}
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
            {item.sample_size ? ` · 样本 ${item.sample_size}` : ""}
          </div>
        </div>
      ))}
    </div>
  );
}

function GapNote({ gap, total, rank }: { gap: CapabilityGap; total: number; rank: number }) {
  return (
    <div>
      <div className="flex items-center gap-2">
        <Badge>{rank}</Badge>
        <span className="text-lg font-medium">{gap.name}</span>
      </div>
      <div className="mt-2 text-sm text-muted-foreground">
        高薪岗位 {gap.high_share}%（{gap.high_count} / {total} 条）要求它。
      </div>
      {gap.examples.length ? (
        <div className="mt-1 text-xs text-muted-foreground">例如：{gap.examples.slice(0, 2).join("、")}</div>
      ) : null}
    </div>
  );
}

export function Market() {
  const { data, error, loading, reload } = useApi<MarketPayload>("/api/market");
  const caps = useApi<CapabilitiesPayload>("/api/capabilities");
  const strengthOf: Record<string, number | null> = {};
  for (const item of caps.data?.items ?? []) strengthOf[item.code] = item.avg_strength;

  if (loading) return <PageSkeleton />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;

  const recommendations = data.recommendations ?? [];
  const groups = data.groups ?? [];
  const fit = data.fit ?? [];
  const bands = data.bands ?? [];

  return (
    <div className="space-y-6">
      <header>
        <h1 className="text-2xl font-semibold tracking-tight">市场定位</h1>
        <p className="mt-2 text-muted-foreground">
          {data.city || "全部城市"} · 互联网软件产品岗
          {data.excluded ? `（另有 ${data.excluded} 个不对口的岗位已排除）` : ""}。
        </p>
      </header>

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="flex items-center gap-2">
              <Crosshair className="h-4 w-4 text-primary" />
              我的位置
            </CardTitle>
            <CardDescription>按 JD 写明的薪资范围，不是行业报告。</CardDescription>
          </div>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-baseline gap-3">
            <span className="text-3xl font-semibold tabular-nums">{money(data.current_salary)}</span>
            <span className="text-muted-foreground">当前月薪</span>
            {data.percentile != null ? (
              <Badge variant="muted" className="font-normal">
                有 {Math.round(data.percentile)}% 的岗位薪资下限低于这个数
              </Badge>
            ) : null}
            {data.band_name ? (
              <Badge variant="muted" className="font-normal">
                当前档位：{data.band_name}
              </Badge>
            ) : null}
          </div>
          <SalaryStrip data={data} />
        </CardContent>
      </Card>

      <div className="grid gap-6 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <div>
              <CardTitle className="flex items-center gap-2">
                <TrendingUp className="h-4 w-4 text-primary" />
                市场要求
              </CardTitle>
            </div>
          </CardHeader>
          <CardContent className="pt-0">
            {fit.length ? (
              <EChart option={fitQuadrantOption(fit, strengthOf)} height={380} />
            ) : (
              <p className="text-sm text-muted-foreground">还没有足够的岗位样本或能力值。</p>
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <div>
              <CardTitle className="flex items-center gap-2">
                <Sparkles className="h-4 w-4 text-primary" />
                先补这两项
              </CardTitle>
            </div>
          </CardHeader>
          <CardContent className="space-y-5">
            {recommendations.length ? (
              recommendations.map((gap, index) => (
                <GapNote key={gap.code} gap={gap} total={data.high_postings || 0} rank={index + 1} />
              ))
            ) : (
              <p className="text-sm text-muted-foreground">样本还不够，暂时算不出建议。</p>
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <div>
            <CardTitle className="flex items-center gap-2">
              <BriefcaseBusiness className="h-4 w-4 text-primary" />
              能力 × 薪资档
            </CardTitle>
          </div>
        </CardHeader>
        <CardContent className="pt-0">
          {bands.length ? (
            <EChart option={bandHeatOption(bands)} height={380} />
          ) : (
            <p className="text-sm text-muted-foreground">还没有足够的分档样本。</p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <MapPin className="h-4 w-4 text-primary" />
            按方向看样本
          </CardTitle>
        </CardHeader>
        <CardContent className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
          {groups.map((group) => (
            <div key={`${group.role_family}-${group.keyword}`} className="rounded-lg border border-border p-4">
              <div className="flex items-baseline justify-between gap-2">
                <span className="truncate font-medium">{group.keyword || FAMILY[group.role_family]}</span>
                <span className="whitespace-nowrap text-sm text-muted-foreground">{group.postings} 条</span>
              </div>
              <div className="mt-1 text-sm tabular-nums">
                {money(group.salary_lo)} – {money(group.salary_hi)}
              </div>
              <div className="mt-3">
                <Tags tags={group.top_tags} />
              </div>
            </div>
          ))}
          {!groups.length ? <p className="text-sm text-muted-foreground">还没有岗位样本。</p> : null}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="flex items-center gap-2">
            <MapPin className="h-4 w-4 text-primary" />
            行业报告口径
          </CardTitle>
          <CardDescription>公开发布的薪资口径，作参照。</CardDescription>
        </CardHeader>
        <CardContent>
          <Benchmarks items={data.benchmarks ?? []} />
        </CardContent>
      </Card>

      <p className={cn("text-sm text-muted-foreground")}>{data.caveat}</p>
    </div>
  );
}

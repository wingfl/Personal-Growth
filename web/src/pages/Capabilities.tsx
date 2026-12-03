import { Link } from "react-router-dom";
import { ArrowUpRight, BadgeCheck, Sparkles } from "lucide-react";
import { useApi, type CapabilitiesPayload, type CapabilityInsight } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EChart } from "@/components/charts/EChart";
import { EmptyState, ErrorState, PageSkeleton } from "@/components/ui/states";
import { strengthRadarOption, aiShapeOption } from "@/lib/charts";
import { cn } from "@/lib/utils";

function levelLabel(level: number): string {
  if (level >= 4.5) return "定义方向";
  if (level >= 3.5) return "定标准/带人";
  if (level >= 2.5) return "独立负责";
  if (level >= 1.5) return "独立完成";
  if (level >= 0.5) return "参与";
  return "无信号";
}

/** 模型推理出的能力判断：每条一项能力，我的水平 vs 市场门槛 */
function AiPortrait({ ai }: { ai: CapabilityInsight }) {
  const caps = [...ai.capabilities].sort((a, b) => b.level - a.level);
  return (
    <Card className="border-primary/30">
      <CardHeader className="pb-3">
        <div className="flex items-center gap-2 text-xs font-medium text-primary">
          <Sparkles className="h-3.5 w-3.5" />
          AI 判断
          {ai.prompt_version ? <span className="text-muted-foreground">· 提示词 v{ai.prompt_version}</span> : null}
        </div>
        <CardTitle className="mt-1 text-xl">{ai.headline}</CardTitle>
      </CardHeader>
      <CardContent className="space-y-5">
        {ai.portrait ? <p className="text-sm leading-7 text-foreground/90">{ai.portrait}</p> : null}

        <div className="space-y-3">
          {caps.map((cap) => {
            const gap = cap.level - cap.market_demand;
            return (
              <div key={cap.code} className="rounded-lg border border-border p-3">
                <div className="flex items-baseline justify-between gap-3">
                  <span className="font-medium">{cap.name}</span>
                  <Badge variant={gap >= 0 ? "success" : "warning"} className="font-normal">
                    {levelLabel(cap.level)}
                  </Badge>
                </div>
                <div className="mt-2 space-y-1.5">
                  <div className="flex items-center gap-2">
                    <span className="shrink-0 whitespace-nowrap text-xs text-muted-foreground">我的水平</span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                      <div className="h-full rounded-full bg-primary/75" style={{ width: `${cap.level / 5 * 100}%` }} />
                    </div>
                    <span className="num w-8 shrink-0 text-right text-xs tabular-nums">{cap.level.toFixed(1)}</span>
                  </div>
                  <div className="flex items-center gap-2">
                    <span className="shrink-0 whitespace-nowrap text-xs text-muted-foreground">市场门槛</span>
                    <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                      <div className="h-full rounded-full bg-amber-500/70" style={{ width: `${cap.market_demand / 5 * 100}%` }} />
                    </div>
                    <span className="num w-8 shrink-0 text-right text-xs tabular-nums">{cap.market_demand.toFixed(1)}</span>
                  </div>
                </div>
                {cap.judgement ? <p className="mt-2 text-sm text-muted-foreground">{cap.judgement}</p> : null}
              </div>
            );
          })}
        </div>
      </CardContent>
    </Card>
  );
}

/**
 * 结论由模型推理（ai_insight）；下面的能力形状与原始证据只作为数据本身，
 * 不再用关键词规则算「市场要求」或「强度排名」当结论。
 */
export function Capabilities() {
  const { data, error, loading, reload } = useApi<CapabilitiesPayload>("/api/capabilities");

  if (loading) return <PageSkeleton rows={3} />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;

  const { categories, ai } = data;
  const items = categories.flatMap((group) => group.capabilities);
  const aiCaps = ai?.capabilities ?? [];
  const aiByCode = new Map(aiCaps.map((cap) => [cap.code, cap]));
  const hasCapability = items.some((item) => item.avg_strength);
  const hasAi = aiCaps.length > 0;

  return (
    <div className="space-y-6">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">能力画像</h2>
        </div>
        <Button asChild variant="outline" size="sm">
          <Link to="/market">
            对照市场要求 <ArrowUpRight className="h-4 w-4" />
          </Link>
        </Button>
      </div>

      {ai && ai.capabilities?.length ? (
        <AiPortrait ai={ai} />
      ) : (
        <Card className="p-6">
          <EmptyState
            title="还没有 AI 判断"
            description="到「分析管理 → AI 洞察」点一次「重新生成能力画像」，模型会读完你的证据和岗位样本给出判断。"
            icon={<Sparkles className="h-6 w-6" />}
          />
        </Card>
      )}

      {hasAi ? (
        <Card>
          <CardHeader>
            <CardTitle>能力形状</CardTitle>
          </CardHeader>
          <CardContent className="pt-0">
            <EChart option={aiShapeOption(aiCaps)} height={380} />
          </CardContent>
        </Card>
      ) : hasCapability ? (
        <Card>
          <CardHeader>
            <CardTitle>能力形状</CardTitle>
          </CardHeader>
          <CardContent className="pt-0">
            <EChart option={strengthRadarOption(items)} height={380} />
          </CardContent>
        </Card>
      ) : null}

      {hasCapability ? (
        <div className="space-y-6">
          {categories.map((group) => (
            <section key={group.name} className="space-y-3">
              <h3 className="text-lg font-semibold">{group.name}</h3>
              <div className="grid gap-4 lg:grid-cols-2">
                {group.capabilities.map((item) => {
                  const level = aiByCode.get(item.code)?.level;
                  const value = level ?? item.avg_strength;
                  return (
                    <Card key={item.id} className="p-5">
                      <div className="flex items-start justify-between gap-3">
                        <div>
                          <div className="text-base font-semibold">{item.name}</div>
                          <div className="mt-1 text-sm text-muted-foreground">{item.definition}</div>
                        </div>
                        <Badge variant={value ? "info" : "muted"}>
                          {value ? `${value.toFixed(1)} / 5` : "待积累"}
                        </Badge>
                      </div>
                      <div className="mt-3 flex gap-1">
                        {[1, 2, 3, 4, 5].map((step) => (
                          <span
                            key={step}
                            className={cn(
                              "h-1.5 flex-1 rounded-full",
                              (value ?? 0) >= step - 0.5 ? "bg-primary" : "bg-muted",
                            )}
                          />
                        ))}
                      </div>
                    </Card>
                  );
                })}
              </div>
            </section>
          ))}
        </div>
      ) : (
        <Card className="p-6">
          <EmptyState
            title="还没有能力值"
            description="先把已确认的工作事项标注到能力词典：python -m app.cli capability map，再用 python -m app.cli ai confirm 确认建议。"
            icon={<BadgeCheck className="h-6 w-6" />}
          />
        </Card>
      )}
    </div>
  );
}

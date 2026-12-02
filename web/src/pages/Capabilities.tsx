import { Link } from "react-router-dom";
import { ArrowUpRight, BadgeCheck, Quote } from "lucide-react";
import { useApi, type CapabilitiesPayload } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { EChart } from "@/components/charts/EChart";
import { EmptyState, ErrorState, PageSkeleton } from "@/components/ui/states";
import { strengthRadarOption } from "@/lib/charts";
import { cn } from "@/lib/utils";

/**
 * 这一页只回答「我现在各项能力到什么水平」。
 * 刻意不显示证据条数、资料篇数这类处理量：强度是结论，条数只是中间过程。
 */
export function Capabilities() {
  const { data, error, loading, reload } = useApi<CapabilitiesPayload>("/api/capabilities");

  if (loading) return <PageSkeleton rows={3} />;
  if (error) return <ErrorState message={error} onRetry={reload} />;
  if (!data) return null;

  const { categories, demand } = data;
  const items = categories.flatMap((group) => group.capabilities);
  const strengthOf = new Map(items.map((item) => [item.name, item.avg_strength]));
  const hasCapability = items.some((item) => item.avg_strength);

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

      {!hasCapability ? (
        <Card className="p-6">
          <EmptyState
            title="还没有能力值"
            description="先把已确认的工作事项标注到能力词典：python -m app.cli capability map，再用 python -m app.cli ai confirm 确认建议。"
            icon={<BadgeCheck className="h-6 w-6" />}
          />
        </Card>
      ) : (
        <>
          <Card>
            <CardHeader>
              <div>
                <CardTitle>市场要什么，我到哪了</CardTitle>
              </div>
            </CardHeader>
            <CardContent className="pt-0">
              {demand.items.length ? (
                <div className="space-y-2.5">
                  {demand.items.map((row) => {
                    const mine = strengthOf.get(row.name);
                    return (
                      <div key={row.name} className="flex items-center gap-3">
                        <span className="w-20 shrink-0 text-sm">{row.name}</span>
                        <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                          <div
                            className="h-full rounded-full bg-primary/70"
                            style={{ width: `${Math.min(100, row.share)}%` }}
                          />
                        </div>
                        <span className="num w-12 shrink-0 text-right text-xs text-muted-foreground">
                          {row.share.toFixed(1)}%
                        </span>
                        <span className="num w-14 shrink-0 text-right text-sm font-medium">
                          {mine == null ? "—" : mine.toFixed(1)}
                        </span>
                      </div>
                    );
                  })}
                </div>
              ) : (
                <EmptyState
                  title="还没有足够的岗位样本"
                  description="先跑一次采集并入库，这里会显示下一档位的能力要求。"
                  icon={<BadgeCheck className="h-6 w-6" />}
                />
              )}
            </CardContent>
          </Card>

          <div className="grid gap-6 lg:grid-cols-2">
            <Card>
              <CardHeader>
                <div>
                  <CardTitle>能力形状</CardTitle>
                </div>
              </CardHeader>
              <CardContent className="pt-0">
                <EChart option={strengthRadarOption(items)} height={400} />
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <div>
                  <CardTitle>按能力排</CardTitle>
                </div>
              </CardHeader>
              <CardContent className="space-y-2 pt-0">
                {[...items]
                  .sort((a, b) => (b.avg_strength ?? 0) - (a.avg_strength ?? 0))
                  .map((item) => (
                    <div key={item.code} className="flex items-center gap-3">
                      <span className="w-20 shrink-0 text-sm">{item.name}</span>
                      <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                        <div
                          className="h-full rounded-full bg-primary/75"
                          style={{ width: `${((item.avg_strength ?? 0) / 5) * 100}%` }}
                        />
                      </div>
                      <span className="num w-9 shrink-0 text-right text-sm">
                        {item.avg_strength == null ? "—" : item.avg_strength.toFixed(1)}
                      </span>
                    </div>
                  ))}
              </CardContent>
            </Card>
          </div>

          <div className="space-y-6">
            {categories.map((group) => (
              <section key={group.name} className="space-y-3">
                <h3 className="text-lg font-semibold">{group.name}</h3>
                <div className="grid gap-4 lg:grid-cols-2">
                  {group.capabilities.map((item) => (
                    <Card key={item.id} className="p-6">
                      <div className="flex items-start justify-between gap-3">
                        <div>
                          <div className="text-lg font-semibold">{item.name}</div>
                          <div className="mt-1 text-sm text-muted-foreground">{item.definition}</div>
                        </div>
                        <Badge variant={item.avg_strength ? "info" : "muted"}>
                          {item.avg_strength ? `${item.avg_strength.toFixed(1)} / 5` : "待积累"}
                        </Badge>
                      </div>

                      <div className="mt-4">
                        <div className="flex gap-1">
                          {[1, 2, 3, 4, 5].map((level) => (
                            <span
                              key={level}
                              className={cn(
                                "h-1.5 flex-1 rounded-full",
                                (item.avg_strength ?? 0) >= level - 0.5 ? "bg-primary" : "bg-muted",
                              )}
                            />
                          ))}
                        </div>
                        <div className="mt-1 flex justify-between text-2xs text-muted-foreground">
                          <span>参与</span>
                          <span>定义方向</span>
                        </div>
                      </div>

                      {item.recent[0] && (
                        <div className="mt-4 rounded-md bg-muted/60 p-3">
                          <div className="flex gap-2 text-sm leading-6">
                            <Quote className="mt-1 h-3.5 w-3.5 shrink-0 text-muted-foreground" aria-hidden />
                            <span>{item.recent[0].statement}</span>
                          </div>
                        </div>
                      )}
                    </Card>
                  ))}
                </div>
              </section>
            ))}
          </div>
        </>
      )}
    </div>
  );
}

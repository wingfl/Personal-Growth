import { Link } from "react-router-dom";
import { ArrowRight } from "lucide-react";
import { useApi, type CapabilitiesPayload, type ProjectCard } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { PageSkeleton, ErrorState, EmptyState } from "@/components/ui/states";

/**
 * 总览只回答两件事：我现在每项能力到什么水平，做过哪些项目。
 * 刻意不显示「处理了多少」——证据条数、资料篇数、片段数都不出现在这里。
 */
export function Home() {
  const caps = useApi<CapabilitiesPayload>("/api/capabilities");
  const projects = useApi<{ total: number; items: ProjectCard[] }>("/api/projects");

  if (caps.loading || projects.loading) return <PageSkeleton />;
  if (caps.error) return <ErrorState message={caps.error} onRetry={caps.reload} />;
  if (!caps.data) return null;

  const aiCaps = caps.data.ai?.capabilities ?? [];
  const items = aiCaps.length
    ? [...aiCaps]
        .sort((a, b) => b.level - a.level)
        .map((cap) => ({ code: cap.code, name: cap.name, value: cap.level as number | null }))
    : [...caps.data.items]
        .sort((a, b) => (b.avg_strength ?? 0) - (a.avg_strength ?? 0))
        .map((item) => ({ code: item.code, name: item.name, value: item.avg_strength }));
  const top = projects.data?.items
    .filter((project) => (project.capabilities ?? []).length > 0)
    .slice(0, 9) ?? [];

  return (
    <div className="space-y-5">
      <Card>
        <CardHeader>
          <CardTitle className="text-base">能力值</CardTitle>
          {caps.data.ai?.headline ? (
            <Badge variant="info" className="font-normal">
              AI 判断 · 提示词 v{caps.data.ai.prompt_version}
            </Badge>
          ) : null}
          <Button asChild variant="ghost" size="sm">
            <Link to="/capabilities">
              能力画像 <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </Button>
        </CardHeader>
        <CardContent>
          <div className="grid gap-x-8 gap-y-3 sm:grid-cols-2">
            {items.map((item) => (
              <div key={item.code} className="flex items-center gap-3">
                <span className="w-20 shrink-0 text-sm">{item.name}</span>
                <div className="h-2 flex-1 overflow-hidden rounded-full bg-muted">
                  <div
                    className="h-full rounded-full bg-primary/75"
                    style={{ width: `${((item.value ?? 0) / 5) * 100}%` }}
                  />
                </div>
                <span className="num w-9 shrink-0 text-right text-sm font-medium">
                  {item.value == null ? "—" : item.value.toFixed(1)}
                </span>
              </div>
            ))}
          </div>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle className="text-base">项目</CardTitle>
          <Button asChild variant="ghost" size="sm">
            <Link to="/archive?tab=projects">
              全部项目 <ArrowRight className="h-3.5 w-3.5" />
            </Link>
          </Button>
        </CardHeader>
        <CardContent>
          {top.length === 0 ? (
            <EmptyState title="还没有项目" description="导入资料后，项目会自动建立。" />
          ) : (
            <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-3">
              {top.map((project) => (
                <Link
                  key={project.id}
                  to="/archive?tab=projects"
                  className="rounded-md border border-border px-3 py-2.5 transition-colors hover:border-primary/50"
                >
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate text-sm font-medium">{project.name}</span>
                    <Badge variant={project.status === "active" ? "success" : "muted"}>
                      {project.status ?? "未填"}
                    </Badge>
                  </div>
                  <div className="mt-2 flex flex-wrap gap-1.5">
                    {(project.capabilities ?? []).map((cap) => (
                      <span
                        key={cap.name}
                        className="rounded bg-primary-weak px-1.5 py-0.5 text-2xs"
                      >
                        {cap.name}
                      </span>
                    ))}
                  </div>
                </Link>
              ))}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

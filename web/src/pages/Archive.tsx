import { useEffect, useMemo, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { FolderKanban, Inbox, Search } from "lucide-react";
import { useApi, type ItemCard, type ProjectCard } from "@/lib/api";
import { Card, CardContent, CardHeader, CardTitle, CardDescription } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input, Select, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/input";
import { ErrorState, EmptyState, PageSkeleton } from "@/components/ui/states";
import { ITEM_TYPE_LABEL as TYPE_LABEL, DATE_PRECISION_LABEL } from "@/lib/labels";
import { day } from "@/lib/utils";

type ItemsPayload = { total: number; items: ItemCard[] };
type ProjectsPayload = { total: number; items: ProjectCard[]; span: { start: string; end: string } | null };
type ProjectDetail = {
  project: ProjectCard & { intro?: string | null; background?: string | null; outcome_summary?: string | null; contribution_summary?: string | null };
  items: (ItemCard & { domain_name?: string | null })[];
  item_count: number;
  by_type: { key: string; count: number }[];
};
type DocCard = {
  id: string;
  title: string;
  doc_type: string | null;
  period_start: string | null;
  period_end: string | null;
  fragment_count: number;
  proposal_counts: Record<string, number>;
};
type DocsPayload = { total: number; items: DocCard[] };


export function Archive() {
  const [params, setParams] = useSearchParams();
  const [tab, setTab] = useState(params.get("tab") ?? "items");
  const [query, setQuery] = useState("");
  const [type, setType] = useState("");
  const [projectId, setProjectId] = useState(params.get("project") ?? "");
  const [detail, setDetail] = useState<string | null>(params.get("project"));
  // 档案的默认心智是时间线；表格是「要查具体一条」时的第二选择
  const [view, setView] = useState<"timeline" | "table">("timeline");

  const itemPath = useMemo(() => {
    const search = new URLSearchParams({ limit: view === "timeline" ? "200" : "100" });
    if (query.trim()) search.set("q", query.trim());
    if (type) search.set("type", type);
    if (projectId) search.set("project_id", projectId);
    return `/api/items?${search.toString()}`;
  }, [query, type, projectId, view]);

  const items = useApi<ItemsPayload>(itemPath);
  const projects = useApi<ProjectsPayload>("/api/projects");
  const documents = useApi<DocsPayload>("/api/documents?limit=100");
  const projectDetail = useApi<ProjectDetail>(detail ? `/api/projects/${detail}` : "/api/projects");

  useEffect(() => {
    if (detail) params.set("project", detail);
    else params.delete("project");
    setParams(params, { replace: true });
  }, [detail]);

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div>
          <h2 className="text-2xl font-semibold tracking-tight">成长档案</h2>
          <p className="mt-2 text-base text-muted-foreground">
            每条记录都可回溯到原文片段
          </p>
        </div>
      </div>

      <Tabs value={tab} onValueChange={setTab}>
        <TabsList>
          <TabsTrigger value="items">事项</TabsTrigger>
          <TabsTrigger value="projects">项目</TabsTrigger>
          <TabsTrigger value="documents">资料</TabsTrigger>
        </TabsList>

        <TabsContent value="items" className="mt-4 space-y-4">
          <div className="flex flex-wrap items-center gap-2">
            <div className="relative">
              <Search className="absolute left-2.5 top-2.5 h-4 w-4 text-muted-foreground" aria-hidden />
              <Input
                aria-label="搜索事项标题"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="搜索事项标题"
                className="w-64 pl-8"
              />
            </div>
            <Select value={type} onChange={(event) => setType(event.target.value)}>
              <option value="">全部类型</option>
              {Object.entries(TYPE_LABEL).map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </Select>
            <Select value={projectId} onChange={(event) => setProjectId(event.target.value)}>
              <option value="">全部项目</option>
              {projects.data?.items.map((project) => (
                <option key={project.id} value={project.id}>
                  {project.name}
                </option>
              ))}
            </Select>
            {(query || type || projectId) && (
              <Button variant="ghost" size="sm" onClick={() => { setQuery(""); setType(""); setProjectId(""); }}>
                清除筛选
              </Button>
            )}
          </div>

          <div className="flex items-center justify-between gap-2">
            <p className="text-2xs text-muted-foreground">
              {items.data && items.data.total > items.data.items.length
                ? "按发生时间分组"
                : "按发生时间分组"}
            </p>
            <div className="inline-flex rounded-md border border-border p-0.5">
              {([["timeline", "时间轴"], ["table", "表格"]] as const).map(([value, label]) => (
                <button
                  key={value}
                  type="button"
                  onClick={() => setView(value)}
                  className={`rounded px-2 py-1 text-xs transition-colors ${
                    view === value ? "bg-primary text-primary-foreground" : "text-muted-foreground hover:bg-muted"
                  }`}
                >
                  {label}
                </button>
              ))}
            </div>
          </div>

          {items.loading ? (
            <PageSkeleton rows={2} />
          ) : items.error ? (
            <ErrorState message={items.error} onRetry={items.reload} />
          ) : items.data && items.data.items.length === 0 ? (
            <EmptyState
              title="这个筛选下没有记录"
              description="换个关键词或清除筛选；如果库里还没有事项，先导入资料并提取。"
              action={<Button variant="outline" onClick={() => { setQuery(""); setType(""); setProjectId(""); }}>清除筛选</Button>}
            />
          ) : (
            view === "timeline" ? (
              <Timeline items={items.data?.items ?? []} />
            ) : (
            <div className="overflow-x-auto rounded-lg border border-border bg-card">
                <table className="w-full min-w-[600px] text-sm">
                  <thead className="bg-muted/60 text-left text-xs text-muted-foreground">
                    <tr>
                      <th className="px-4 py-2.5 font-medium">时间</th>
                      <th className="px-4 py-2.5 font-medium">事项</th>
                      <th className="px-4 py-2.5 font-medium">类型</th>
                      <th className="px-4 py-2.5 font-medium">项目</th>
                    </tr>
                  </thead>
                  <tbody>
                    {items.data?.items.map((item) => (
                      <tr key={item.id} className="border-t border-border hover:bg-muted/40">
                        <td className="num whitespace-nowrap px-4 py-2.5 text-xs text-muted-foreground">
                          {day(item.occurred_at)}
                          {item.date_precision && item.date_precision !== "day" && (
                            <span className="ml-1 text-2xs opacity-70">
                              {DATE_PRECISION_LABEL[item.date_precision] ?? item.date_precision}
                            </span>
                          )}
                        </td>
                        <td className="px-4 py-2.5">
                          <div className="flex items-center gap-2">
                            <span>{item.title}</span>
                            {item.is_routine && <Badge variant="muted">例行</Badge>}
                            {item.is_follow_up_needed && <Badge variant="warning">待跟进</Badge>}
                          </div>
                        </td>
                        <td className="whitespace-nowrap px-4 py-2.5 text-xs text-muted-foreground">
                          {TYPE_LABEL[item.item_type ?? ""] ?? item.item_type ?? "—"}
                        </td>
                        <td className="px-4 py-2.5 text-xs">
                          {item.project_name ? (
                            <button
                              className="text-primary hover:underline"
                              onClick={() => { setProjectId(item.project_id ?? ""); setDetail(item.project_id); setTab("projects"); }}
                            >
                              {item.project_name}
                            </button>
                          ) : (
                            <span className="text-muted-foreground">—</span>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )
          )}
        </TabsContent>

        <TabsContent value="projects" className="mt-4">
          {projects.loading ? (
            <PageSkeleton rows={2} />
          ) : projects.error ? (
            <ErrorState message={projects.error} onRetry={projects.reload} />
          ) : (
            <div className="grid gap-4 lg:grid-cols-[1fr_360px]">
              <div className="grid gap-3 sm:grid-cols-2">
                {projects.data?.span && (
                  <div className="flex items-center justify-between text-2xs text-muted-foreground sm:col-span-2">
                    <span className="num">{projects.data.span.start}</span>
                    <span>每个项目一条横条，跨度按事项的最早 / 最晚日期推算</span>
                    <span className="num">{projects.data.span.end}</span>
                  </div>
                )}
                {projects.data?.items.map((project) => (
                  <button
                    key={project.id}
                    onClick={() => setDetail(project.id)}
                    className={`rounded-lg border p-4 text-left transition-colors hover:bg-muted/40 ${
                      detail === project.id ? "border-primary bg-primary-weak/40" : "border-border bg-card"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate text-sm font-medium">{project.name}</span>
                      <Badge variant={project.status === "active" ? "success" : "muted"}>
                        {project.status ?? "未填"}
                      </Badge>
                    </div>
                    <p className="mt-1 line-clamp-3 text-sm text-muted-foreground">
                      {project.intro || project.goal || "暂无项目介绍"}
                    </p>
                    <div className="mt-2 flex flex-wrap items-center gap-1.5">
                      {(project.capabilities ?? []).map((cap) => (
                        <span
                          key={cap.name}
                          className="rounded bg-primary-weak px-1.5 py-0.5 text-2xs text-foreground"
                          title={`${cap.count} 条证据`}
                        >
                          {cap.name}
                          <span className="num ml-1 font-medium">
                            {cap.avg_strength == null ? "—" : cap.avg_strength.toFixed(1)}
                          </span>
                        </span>
                      ))}
                      {(project.capabilities ?? []).length === 0 && (
                        <span className="text-2xs text-muted-foreground">还没有能力证据</span>
                      )}
                    </div>
                    <div className="mt-1 text-2xs text-muted-foreground">
                      {project.item_count} 条事项 · 最近 {day(project.last_activity)}
                    </div>
                    <SpanBar project={project} span={projects.data?.span ?? null} />
                  </button>
                ))}
                {projects.data?.items.length === 0 && (
                  <div className="sm:col-span-2">
                    <EmptyState title="还没有项目" description="提取资料时，模型识别到的项目会自动建立。" icon={<FolderKanban className="h-6 w-6" />} />
                  </div>
                )}
              </div>

              <Card className="h-fit lg:sticky lg:top-20">
                {!detail ? (
                  <CardContent className="py-10 text-center text-sm text-muted-foreground">
                    选择一个项目查看详情
                  </CardContent>
                ) : projectDetail.loading ? (
                  <CardContent className="space-y-2 py-6">
                    <div className="skeleton h-5 w-2/3" />
                    <div className="skeleton h-4 w-full" />
                    <div className="skeleton h-4 w-5/6" />
                  </CardContent>
                ) : projectDetail.data ? (
                  <>
                    <CardHeader>
                      <div>
                        <CardTitle className="text-base">{projectDetail.data.project.name}</CardTitle>
                        <CardDescription>
                          {projectDetail.data.item_count} 条事项 · {projectDetail.data.project.my_role || "角色未填"}
                        </CardDescription>
                      </div>
                      <Button variant="ghost" size="sm" onClick={() => setDetail(null)}>
                        关闭
                      </Button>
                    </CardHeader>
                    <CardContent className="space-y-4">
                      <Field label="介绍" value={projectDetail.data.project.intro} />
                      <Field label="目标" value={projectDetail.data.project.goal} />
                      <Field label="背景" value={projectDetail.data.project.background} />
                      <Field label="结果" value={projectDetail.data.project.outcome_summary} />
                      <div>
                        <div className="mb-1.5 text-xs text-muted-foreground">事项构成</div>
                        <div className="space-y-1">
                          {projectDetail.data.by_type.map((row) => (
                            <div key={row.key} className="flex items-center gap-2 text-xs">
                              <div className="h-1.5 flex-1 overflow-hidden rounded-full bg-muted">
                                <div
                                  className="h-full rounded-full bg-primary/70"
                                  style={{ width: `${(row.count / Math.max(projectDetail.data!.item_count, 1)) * 100}%` }}
                                />
                              </div>
                              <span className="whitespace-nowrap text-muted-foreground">
                                {TYPE_LABEL[row.key] ?? row.key}
                              </span>
                              <span className="num w-6 text-right">{row.count}</span>
                            </div>
                          ))}
                        </div>
                      </div>
                      <div>
                        <div className="mb-1.5 text-xs text-muted-foreground">最近事项</div>
                        <ul className="space-y-1.5">
                          {projectDetail.data.items.slice(0, 5).map((item) => (
                            <li key={item.id} className="text-xs">
                              <span className="num mr-1.5 text-muted-foreground">{day(item.occurred_at)}</span>
                              {item.title}
                            </li>
                          ))}
                        </ul>
                      </div>
                    </CardContent>
                  </>
                ) : (
                  <CardContent className="py-6">
                    <ErrorState message={projectDetail.error ?? "读取失败"} onRetry={projectDetail.reload} />
                  </CardContent>
                )}
              </Card>
            </div>
          )}
        </TabsContent>

        <TabsContent value="documents" className="mt-4">
          {documents.loading ? (
            <PageSkeleton rows={2} />
          ) : documents.error ? (
            <ErrorState message={documents.error} onRetry={documents.reload} />
          ) : documents.data?.items.length === 0 ? (
            <EmptyState
              title="还没有导入资料"
              description="把飞书导出的周报/月报放进一个目录，用命令行导入。"
              icon={<Inbox className="h-6 w-6" />}
            />
          ) : (
            <div className="overflow-x-auto rounded-lg border border-border bg-card">
              <table className="w-full min-w-[600px] text-sm">
                <thead className="bg-muted/60 text-left text-xs text-muted-foreground">
                  <tr>
                    <th className="px-4 py-2.5 font-medium">资料</th>
                    <th className="px-4 py-2.5 font-medium">期间</th>
                    <th className="px-4 py-2.5 font-medium">片段</th>
                    <th className="px-4 py-2.5 font-medium">建议</th>
                  </tr>
                </thead>
                <tbody>
                  {documents.data?.items.map((doc) => (
                    <tr key={doc.id} className="border-t border-border hover:bg-muted/40">
                      <td className="px-4 py-2.5">{doc.title}</td>
                      <td className="num whitespace-nowrap px-4 py-2.5 text-xs text-muted-foreground">
                        {day(doc.period_start)} ~ {day(doc.period_end)}
                      </td>
                      <td className="num px-4 py-2.5 text-xs">{doc.fragment_count}</td>
                      <td className="px-4 py-2.5">
                        <div className="flex gap-1">
                          {Object.entries(doc.proposal_counts ?? {}).map(([status, count]) => (
                            <Badge key={status} variant={status === "pending" ? "warning" : "muted"}>
                              {status} {count}
                            </Badge>
                          ))}
                          {Object.keys(doc.proposal_counts ?? {}).length === 0 && (
                            <span className="text-xs text-muted-foreground">未提取</span>
                          )}
                        </div>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </TabsContent>

      </Tabs>
    </div>
  );
}

function Field({ label, value }: { label: string; value?: string | null }) {
  return (
    <div>
      <div className="text-xs text-muted-foreground">{label}</div>
      <p className="mt-0.5 text-sm leading-6">{value || <span className="text-muted-foreground">未填写</span>}</p>
    </div>
  );
}

/**
 * 项目跨度条：project.end_date 全为 NULL，只能按事项的最早/最晚日期推。
 * 宽度是相对全部项目的时间窗，所以能横向比较「谁拉得长、谁刚起步」。
 */
function SpanBar({
  project,
  span,
}: {
  project: ProjectCard;
  span: { start: string; end: string } | null;
}) {
  if (!span || !project.span_start || !project.span_end) return null;
  const total = Date.parse(span.end) - Date.parse(span.start);
  if (!(total > 0)) return null;
  const left = ((Date.parse(project.span_start) - Date.parse(span.start)) / total) * 100;
  const width = Math.max(((Date.parse(project.span_end) - Date.parse(project.span_start)) / total) * 100, 1.5);
  const days = Math.round((Date.parse(project.span_end) - Date.parse(project.span_start)) / 86400000) + 1;
  const tone =
    project.status === "active"
      ? "bg-primary/70"
      : project.status === "done"
        ? "bg-muted-foreground/40"
        : "bg-primary/35";
  // 月份刻度：让不同卡片上的横条能在同一把尺子上比较，而不是各看各的长度
  const ticks: number[] = [];
  const cursor = new Date(span.start);
  cursor.setDate(1);
  for (;;) {
    const next = new Date(cursor.getFullYear(), cursor.getMonth() + 1, 1);
    if (next.getTime() > Date.parse(span.end)) break;
    if (next.getTime() > Date.parse(span.start)) {
      ticks.push(((next.getTime() - Date.parse(span.start)) / total) * 100);
    }
    cursor.setMonth(cursor.getMonth() + 1);
  }
  return (
    <div
      className="relative mt-2 h-2 w-full overflow-hidden rounded-full bg-muted"
      title={`${day(project.span_start)} → ${day(project.span_end)}，约 ${days} 天`}
    >
      {ticks.map((tick) => (
        <span
          key={tick}
          className="absolute inset-y-0 w-px bg-background/60"
          style={{ left: `${tick}%` }}
          aria-hidden
        />
      ))}
      <div className={`absolute inset-y-0 rounded-full ${tone}`} style={{ left: `${left}%`, width: `${width}%` }} />
    </div>
  );
}

/** 事项类型决定时间轴上的点色：交付/发布最亮，沟通次之，问题与复盘用警示色。 */
function toneFor(type?: string | null) {
  if (!type) return "bg-muted-foreground/40";
  if (type === "issue_handling" || type === "review") return "bg-warning";
  if (type === "release" || type === "development" || type === "testing") return "bg-primary";
  if (type === "communication" || type === "coordination" || type === "management") return "bg-primary/45";
  return "bg-primary/70";
}

/**
 * 时间轴视图：按月分组，月头给出该月条数与相对密度，下面逐条列出。
 * 目的是「看出哪几个月在密集产出」，表格只负责查具体某一条。
 */
function Timeline({ items }: { items: ItemCard[] }) {
  const groups = useMemo(() => {
    const map = new Map<string, ItemCard[]>();
    for (const item of items) {
      const month = (item.occurred_at ?? "").slice(0, 7) || "未知";
      const list = map.get(month) ?? [];
      list.push(item);
      map.set(month, list);
    }
    return [...map.entries()].sort((a, b) => b[0].localeCompare(a[0]));
  }, [items]);

  if (groups.length === 0) return null;

  return (
    <div className="space-y-5">
      {groups.map(([month, list]) => (
        <section key={month} className="grid gap-2 sm:grid-cols-[132px_1fr]">
          <div className="sm:sticky sm:top-20 sm:self-start">
            <div className="num text-sm font-medium">
              {month === "未知" ? "未知时间" : `${month.slice(0, 4)} 年 ${Number(month.slice(5, 7))} 月`}
            </div>

          </div>
          <ol className="relative border-l border-border pl-4">
            {list.map((item) => (
              <li key={item.id} className="relative pb-3 last:pb-0">
                <span className={`absolute -left-[21px] top-2 h-2 w-2 rounded-full ${toneFor(item.item_type)}`} />
                <div className="flex flex-wrap items-baseline gap-x-2 gap-y-1">
                  <span className="num text-2xs text-muted-foreground">{item.occurred_at?.slice(5, 10) ?? "—"}</span>
                  <span className="text-sm leading-6">{item.title}</span>
                  {item.is_routine && <Badge variant="muted">例行</Badge>}
                  {item.is_follow_up_needed && <Badge variant="warning">待跟进</Badge>}
                </div>
                <div className="mt-0.5 flex flex-wrap items-center gap-x-2 text-2xs text-muted-foreground">
                  <span>{TYPE_LABEL[item.item_type ?? ""] ?? item.item_type ?? "未分类"}</span>
                  {item.project_name && (
                    <>
                      <span>·</span>
                      <span>{item.project_name}</span>
                    </>
                  )}
                  {(item.capabilities ?? []).slice(0, 2).map((cap) => (
                    <span key={cap.name} className="rounded bg-primary-weak px-1.5 py-0.5 text-foreground">
                      {cap.name}
                      <span className="num ml-1">
                        {cap.avg_strength == null ? "—" : cap.avg_strength.toFixed(1)}
                      </span>
                    </span>
                  ))}
                </div>
              </li>
            ))}
          </ol>
        </section>
      ))}
    </div>
  );
}

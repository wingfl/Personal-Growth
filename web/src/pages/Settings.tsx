import { useEffect, useState } from "react";
import { Briefcase, Cpu, Plug, ShieldCheck, Terminal, Target, UserRound } from "lucide-react";
import {
  api,
  useApi,
  type DiagnoseReport,
  type LlmPayload,
  type LlmTestResult,
  type CareerPayload,
  type Profile,
  type TargetRole,
  type WorkHistory,
  type TargetRolesPayload,
  type RoleTemplatesPayload,
  type RoleTemplateCheck,
  type RoleTemplateGenerated,
  type AgentLinkAgent,
  type AgentLinkResult,
  type AgentLinkStatus,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select } from "@/components/ui/input";
import { ErrorState, PageSkeleton } from "@/components/ui/states";

type Health = {
  ok: boolean;
  db: string;
  generated_at: string;
  counts: Record<string, number>;
};

const FAMILY_HINT: Record<string, string> = {
  product: "产品",
  design: "设计",
  engineering: "研发",
  qa: "测试",
  operations: "运营",
  management: "管理",
  other: "其它",
};

export function Settings() {
  const { data, error, loading, reload } = useApi<Health>("/api/health");

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">设置</h2>
        <p className="mt-2 text-base text-muted-foreground">
          模型服务与场景可以在这里改；档案事实仍走命令行确认后写入
        </p>
      </div>

      <ModelService />
      <RoleTemplateCard />
      <IdentityCard />
      <WorkHistoryCard />
      <Scenario />
      <AgentCard />
      <SelfCheck />

      {loading ? (
        <PageSkeleton rows={2} />
      ) : error ? (
        <ErrorState message={error} onRetry={reload} />
      ) : (
        data && (
          <>
            <Card>
              <CardHeader>
                <div>
                  <CardTitle className="text-base">数据源</CardTitle>
                </div>
                <Badge variant="success">
                  <ShieldCheck className="mr-0.5 h-3 w-3" /> 正常
                </Badge>
              </CardHeader>
              <CardContent className="space-y-4">
                <div>
                  <div className="text-xs text-muted-foreground">数据库路径</div>
                  <code className="mt-0.5 block select-all break-all rounded-md bg-muted px-3 py-2 text-xs">
                    {data.db}
                  </code>
                </div>
                <p className="text-xs text-muted-foreground">
                  读取时间：{data.generated_at.slice(0, 16).replace("T", " ")}
                </p>
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <div>
                  <CardTitle className="text-base">常用命令</CardTitle>
                </div>
                <Terminal className="h-4 w-4 text-muted-foreground" aria-hidden />
              </CardHeader>
              <CardContent className="grid gap-3 text-xs sm:grid-cols-2">
                <Command text="python -m app.cli overview" note="终端版总览" />
                <Command text="python -m app.cli backup" note="备份数据库" />
                <Command text="python -m app.cli ai proposals" note="待审建议（命令行确认）" />
                <Command text="python tools/check_all.py" note="质量闸门 9 步（含密钥扫描）" />
                <Command text="python -m app.web --port 8765" note="启动本界面" />
                <Command text="cd web && npm run build" note="前端有改动时重新构建" />
              </CardContent>
            </Card>
          </>
        )
      )}
    </div>
  );
}

function ModelService() {
  const { data, error, loading, reload } = useApi<LlmPayload>("/api/llm");
  const [provider, setProvider] = useState("");
  const [baseUrl, setBaseUrl] = useState("");
  const [model, setModel] = useState("");
  const [key, setKey] = useState("");
  const [busy, setBusy] = useState<"save" | "test" | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  useEffect(() => {
    if (!data) return;
    setProvider(data.llm.provider);
    setBaseUrl(data.llm.base_url);
    setModel(data.llm.model);
  }, [data]);

  const presets = data?.presets ?? [];
  const preset = presets.find((item) => item.id === provider);
  const keyStore = data?.llm.key_store === "keychain" ? "系统钥匙串"
    : data?.llm.key_store === "dpapi" ? "系统凭据（DPAPI 加密）"
    : "本机文件（0600）";

  function pickProvider(id: string) {
    setProvider(id);
    const found = presets.find((item) => item.id === id);
    if (!found) return;
    if (found.base_url) setBaseUrl(found.base_url);
    if (found.models.length > 0) setModel(found.models[0]);
  }

  async function save() {
    setBusy("save");
    setNotice(null);
    try {
      await api.post<LlmPayload>("/api/llm", { provider, base_url: baseUrl, model, api_key: key });
      setKey("");
      reload();
      setNotice({ tone: "ok", text: "已保存" });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  async function test() {
    setBusy("test");
    setNotice(null);
    try {
      const result = await api.post<LlmTestResult>("/api/llm/test", {});
      setNotice({ tone: "ok", text: `可用 · ${(result.duration_ms / 1000).toFixed(1)} 秒` });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">模型服务</CardTitle>
          <CardDescription>密钥只在本机</CardDescription>
        </div>
        <Cpu className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        {loading ? (
          <p className="text-sm text-muted-foreground">读取中…</p>
        ) : error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : (
          <>
            <div className="grid gap-3 sm:grid-cols-2">
              <label className="block">
                <span className="mb-1 block text-xs text-muted-foreground">服务商</span>
                <Select className="w-full" value={provider} onChange={(e) => pickProvider(e.target.value)}>
                  {presets.map((item) => (
                    <option key={item.id} value={item.id}>
                      {item.label}
                    </option>
                  ))}
                </Select>
              </label>
              <label className="block">
                <span className="mb-1 block text-xs text-muted-foreground">模型</span>
                <Input value={model} onChange={(e) => setModel(e.target.value)} list="llm-models" />
                <datalist id="llm-models">
                  {(preset?.models ?? []).map((name) => (
                    <option key={name} value={name} />
                  ))}
                </datalist>
              </label>
              <label className="block">
                <span className="mb-1 block text-xs text-muted-foreground">Base URL</span>
                <Input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} />
              </label>
              <label className="block">
                <span className="mb-1 block text-xs text-muted-foreground">API Key</span>
                <Input
                  type="password"
                  value={key}
                  onChange={(e) => setKey(e.target.value)}
                  placeholder={data?.llm.has_key ? `已保存 ${data.llm.key}，留空不改` : "粘贴密钥"}
                  autoComplete="off"
                />
              </label>
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={save} disabled={busy !== null}>
                {busy === "save" ? "保存中…" : "保存"}
              </Button>
              <Button size="sm" variant="outline" onClick={test} disabled={busy !== null}>
                {busy === "test" ? "连接中…" : "测试连接"}
              </Button>
              {notice ? (
                <Badge variant={notice.tone === "ok" ? "success" : "warning"}>{notice.text}</Badge>
              ) : null}
            </div>
            {data?.llm.legacy_has_key ? (
              <p className="text-xs text-muted-foreground">
                旧版 data/llm.json 里还有明文密钥，点「保存」会搬进{keyStore}并从文件里抹掉。
              </p>
            ) : null}
            <p className="text-xs text-muted-foreground">
              配置：{data?.llm.path}（界面、CLI、MCP 读的是同一份）。密钥存{keyStore}，不写进配置文件。
            </p>
          </>
        )}
      </CardContent>
    </Card>
  );
}

function AgentCard() {
  const { data, error, loading, reload } = useApi<AgentLinkStatus>("/api/agent-link");
  const [busy, setBusy] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);
  const [open, setOpen] = useState<string | null>(null);

  async function copySnippet(item: AgentLinkAgent, text: string) {
    setNotice(null);
    try {
      await navigator.clipboard.writeText(text);
      setNotice({ tone: "ok", text: `${item.label} 片段已复制` });
    } catch {
      // 浏览器不给剪贴板权限时退化成「展开让人自己选」：内容已经显示在下面
      setOpen(item.id);
      setNotice({ tone: "err", text: "浏览器拒绝了剪贴板，片段已展开，请手动复制" });
    }
  }

  async function install(item: AgentLinkAgent) {
    setBusy(item.id);
    setNotice(null);
    try {
      const result = await api.post<AgentLinkResult>("/api/agent-link", { agent: item.id });
      const done = result.state === "added" ? "已写入"
        : result.state === "updated" ? "已更新"
        : "已经连好";
      setNotice({ tone: "ok", text: `${item.label} ${done}` });
      reload();
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">连接 agent</CardTitle>
          <CardDescription>外部 agent 读同一份数据，写只落成待确认建议</CardDescription>
        </div>
        <Plug className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        {loading ? (
          <p className="text-sm text-muted-foreground">读取中…</p>
        ) : error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : data && !data.ok ? (
          <p className="text-sm text-warning">{data.error}</p>
        ) : data ? (
          <>
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={data.running ? "success" : "muted"}>
                后端{data.running ? "运行中" : "未启动"}
              </Badge>
              {data.mode === "remote" ? (
                <Badge variant="outline">服务器模式</Badge>
              ) : (
                <Badge variant={data.linked.length ? "success" : "muted"}>
                  {data.linked.length ? `${data.linked.length} 个已连接` : "还没有 agent 连上"}
                </Badge>
              )}
            </div>

            {data.mode === "remote" ? (
              <p className="text-sm text-muted-foreground">
                agent 跑在你自己的电脑上，配置也在那台机器。挑一个 agent 复制片段，
                把 <code className="rounded bg-muted px-1 py-0.5">GROWTH_TOKEN</code> 换成服务器上的 API 令牌。
                {data.backend ? `后端 ${data.backend}。` : ""}
                {(data.token_count ?? 0) === 0
                  ? " 服务器上还没有令牌：先跑一次 auth token create。" : ""}
              </p>
            ) : null}

            <div className="divide-y divide-border">
              {data.agents.map((item) => (
                <div key={item.id} className="flex items-center gap-2 py-2 first:pt-0 last:pb-0">
                  <span className="w-36 shrink-0 text-sm">{item.label}</span>
                  {data.mode === "remote" ? null : (
                    <Badge variant={item.linked ? "success" : item.exists ? "outline" : "muted"}>
                      {item.linked ? "已连接" : item.exists ? "已安装" : "未检测到"}
                    </Badge>
                  )}
                  <span className="flex-1" />
                  <Button
                    size="sm"
                    variant={data.mode === "remote" ? "default" : "ghost"}
                    onClick={() => (data.mode === "remote"
                      ? copySnippet(item, data.snippets[item.id] ?? "")
                      : setOpen(open === item.id ? null : item.id))}
                  >
                    {data.mode === "remote" ? "复制片段" : "片段"}
                  </Button>
                  {data.mode === "remote" ? null : (
                    <Button
                      size="sm"
                      onClick={() => install(item)}
                      disabled={!item.writable || busy !== null}
                    >
                      {busy === item.id ? "写入中…" : item.linked ? "重写" : "连接"}
                    </Button>
                  )}
                </div>
              ))}
            </div>

            {open ? (
              <pre className="max-h-56 overflow-auto rounded-md bg-muted px-3 py-2 text-xs">
                {data.snippets[open]}
              </pre>
            ) : null}

            {notice ? (
              <Badge variant={notice.tone === "ok" ? "success" : "warning"}>{notice.text}</Badge>
            ) : null}
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}

function SelfCheck() {
  const { data, error, loading, reload } = useApi<DiagnoseReport>("/api/diagnose");

  const keyStore = data?.secrets.backend === "keychain" ? "系统钥匙串"
    : data?.secrets.backend === "dpapi" ? "系统凭据（DPAPI 加密）"
    : "本机文件（0600）";

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">自检</CardTitle>
          <CardDescription>版本、配置来源、密钥存储、MCP 连接</CardDescription>
        </div>
        <ShieldCheck className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3 text-xs">
        {loading ? (
          <p className="text-sm text-muted-foreground">读取中…</p>
        ) : error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : data ? (
          <>
            <div className="grid gap-2 sm:grid-cols-2">
              <Row label="应用版本" value={data.app.version} />
              <Row label="Python" value={data.app.python} />
              <Row label="配置文件" value={data.config.path} mono />
              <Row label="数据目录" value={data.paths.home} mono />
              <Row label="数据库" value={data.database.path} mono />
              <Row label="数据模型" value={`${data.model.entities} 实体 / ${data.model.enums} 枚举`} />
              <Row label="密钥存储" value={keyStore} />
              <Row label="密钥来源" value={data.config.key_source ?? "未找到"} />
              <Row label="访问口令" value={data.auth?.enabled ? "已设置" : "未设置（本机模式）"} />
              <Row label="API 令牌" value={`${data.auth?.token_count ?? 0} 个有效`} />
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={data.mcp.connected ? "success" : "warning"}>
                MCP {data.mcp.connected ? "已连接" : "未连接"}
              </Badge>
              {data.mcp.backend ? (
                <span className="text-muted-foreground">后端 {data.mcp.backend}</span>
              ) : null}
              {data.migration.needed ? (
                <Badge variant="warning">旧配置待迁移</Badge>
              ) : null}
            </div>
            <p className="text-muted-foreground">
              外部 agent 用 <code className="select-all">{data.mcp.command}</code> 接入本机数据，
              写操作只会落成待确认建议。
            </p>
          </>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Row({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <div className="text-muted-foreground">{label}</div>
      {mono ? (
        <code className="mt-0.5 block select-all break-all rounded-md bg-muted px-2 py-1">
          {value}
        </code>
      ) : (
        <div className="mt-0.5">{value}</div>
      )}
    </div>
  );
}

function IdentityCard() {
  const { data, error, loading, reload } = useApi<Profile>("/api/profile");
  const [form, setForm] = useState({
    current_title: "",
    location_city: "",
    industry: "",
    years_of_experience: "",
    current_salary: "",
    expected_salary: "",
    target_position: "",
  });
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  useEffect(() => {
    if (!data?.exists) return;
    setForm({
      current_title: data.current_title ?? "",
      location_city: data.city ?? "",
      industry: data.industry ?? "",
      years_of_experience: data.years_of_experience == null ? "" : String(data.years_of_experience),
      current_salary: data.current_salary == null ? "" : String(data.current_salary),
      expected_salary: data.expected_salary == null ? "" : String(data.expected_salary),
      target_position: data.target_position ?? "",
    });
  }, [data]);

  function update(key: keyof typeof form, value: string) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function save() {
    setBusy(true);
    setNotice(null);
    try {
      await api.post<Profile>("/api/profile", form);
      reload();
      setNotice({ tone: "ok", text: "已保存，分析会按这组参数" });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">身份与薪资</CardTitle>
        </div>
        <UserRound className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        {loading ? (
          <p className="text-sm text-muted-foreground">读取中…</p>
        ) : error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : (
          <>
            <div className="grid gap-3 sm:grid-cols-3">
              <Field label="当前职位">
                <Input value={form.current_title} onChange={(e) => update("current_title", e.target.value)} />
              </Field>
              <Field label="城市">
                <Input value={form.location_city} onChange={(e) => update("location_city", e.target.value)} />
              </Field>
              <Field label="行业">
                <Input value={form.industry} onChange={(e) => update("industry", e.target.value)} />
              </Field>
              <Field label="工作年限">
                <Input
                  inputMode="numeric"
                  value={form.years_of_experience}
                  onChange={(e) => update("years_of_experience", e.target.value)}
                />
              </Field>
              <Field label="当前月薪">
                <Input
                  inputMode="numeric"
                  value={form.current_salary}
                  onChange={(e) => update("current_salary", e.target.value)}
                />
              </Field>
              <Field label="期望月薪">
                <Input
                  inputMode="numeric"
                  value={form.expected_salary}
                  onChange={(e) => update("expected_salary", e.target.value)}
                />
              </Field>
            </div>
            <Field label="目标岗位（一句话）">
              <Input
                value={form.target_position}
                onChange={(e) => update("target_position", e.target.value)}
                placeholder="AI 产品经理"
              />
            </Field>
            <div className="flex items-center gap-2">
              <Button size="sm" onClick={save} disabled={busy}>
                {busy ? "保存中…" : "保存"}
              </Button>
              {notice ? (
                <Badge variant={notice.tone === "ok" ? "success" : "warning"}>{notice.text}</Badge>
              ) : null}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}


const EMPLOYMENT_TYPES = [
  { code: "full_time", label: "全职" },
  { code: "intern", label: "实习" },
  { code: "part_time", label: "兼职" },
  { code: "outsource", label: "外包/驻场" },
  { code: "freelance", label: "自由职业" },
];

const EMPTY_CAREER = {
  company: "",
  title: "",
  department: "",
  employment_type: "full_time",
  city: "",
  start: "",
  end: "",
  is_current: false,
  salary: "",
  salary_months: "12",
  summary: "",
  achievements: "",
};

function period(start: string | null, end: string | null) {
  const left = start ? start.slice(0, 7) : "?";
  const right = end ? end.slice(0, 7) : "至今";
  return `${left} → ${right}`;
}

function WorkHistoryCard() {
  const { data, error, loading, reload } = useApi<CareerPayload>("/api/career");
  const [form, setForm] = useState(EMPTY_CAREER);
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  function update<K extends keyof typeof form>(key: K, value: (typeof form)[K]) {
    setForm((prev) => ({ ...prev, [key]: value }));
  }

  async function submit() {
    setBusy(true);
    setNotice(null);
    const body = {
      company: form.company,
      title: form.title,
      department: form.department,
      employment_type: form.employment_type,
      city: form.city,
      start_date: form.start ? `${form.start}-01` : null,
      end_date: form.is_current || !form.end ? null : `${form.end}-01`,
      is_current: form.is_current,
      salary: form.salary,
      salary_months: form.salary_months,
      summary: form.summary,
      achievements: form.achievements,
    };
    try {
      if (editing) {
        await api.post<CareerPayload>(`/api/career/${editing}`, body);
      } else {
        await api.post<CareerPayload>("/api/career", body);
      }
      setForm(EMPTY_CAREER);
      setEditing(null);
      reload();
      setNotice({ tone: "ok", text: editing ? "已更新" : "已添加一段" });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(false);
    }
  }

  function edit(item: WorkHistory) {
    setEditing(item.id);
    setForm({
      company: item.company ?? "",
      title: item.title ?? "",
      department: item.department ?? "",
      employment_type: item.employment_type || "full_time",
      city: item.city ?? "",
      start: item.start_date ? item.start_date.slice(0, 7) : "",
      end: item.end_date ? item.end_date.slice(0, 7) : "",
      is_current: item.is_current,
      salary: item.salary == null ? "" : String(item.salary),
      salary_months: String(item.salary_months ?? 12),
      summary: item.summary ?? "",
      achievements: item.achievements ?? "",
    });
  }

  async function remove(item: WorkHistory) {
    try {
      await api.del<CareerPayload>(`/api/career/${item.id}`);
      reload();
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    }
  }

  const totalMonths = (data?.items ?? []).reduce((sum, item) => sum + (item.months ?? 0), 0);

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">工作经历</CardTitle>
          <CardDescription>当前这段是分析主语，之前的作背景。</CardDescription>
        </div>
        <Briefcase className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        {loading ? (
          <p className="text-sm text-muted-foreground">读取中…</p>
        ) : error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : (
          <>
            <div className="space-y-2">
              {(data?.items ?? []).map((item) => (
                <div key={item.id} className="rounded-md border border-border px-3 py-2.5">
                  <div className="flex flex-wrap items-baseline gap-2">
                    <span className="num text-xs text-muted-foreground">{period(item.start_date, item.end_date)}</span>
                    {item.months != null ? (
                      <span className="text-2xs text-muted-foreground">{item.months} 个月</span>
                    ) : null}
                    {item.is_current ? <Badge variant="default">当前</Badge> : null}
                    <span className="text-sm font-medium">{item.company}</span>
                    <span className="text-sm text-muted-foreground">{item.title}</span>
                    {item.salary ? (
                      <span className="num text-xs text-muted-foreground">
                        ¥{item.salary.toLocaleString()} × {item.salary_months}
                      </span>
                    ) : null}
                    <span className="flex-1" />
                    <Button size="sm" variant="ghost" onClick={() => edit(item)}>
                      编辑
                    </Button>
                    <Button size="sm" variant="ghost" onClick={() => remove(item)}>
                      删除
                    </Button>
                  </div>
                  {item.summary ? (
                    <p className="mt-1 line-clamp-2 text-xs text-muted-foreground">{item.summary}</p>
                  ) : null}
                </div>
              ))}
              {(data?.total ?? 0) === 0 ? (
                <p className="text-sm text-muted-foreground">还没有记录。先加当前这段，之前的能补多少补多少。</p>
              ) : (
                <p className="text-2xs text-muted-foreground">
                  共 {data?.total} 段，合计 {(totalMonths / 12).toFixed(1)} 年
                </p>
              )}
            </div>

            <div className="grid gap-3 rounded-md border border-dashed border-border p-3 sm:grid-cols-3">
              <Field label={editing ? "公司" : "新增一段：公司"}>
                <Input value={form.company} onChange={(e) => update("company", e.target.value)} />
              </Field>
              <Field label="职位">
                <Input value={form.title} onChange={(e) => update("title", e.target.value)} />
              </Field>
              <Field label="部门">
                <Input value={form.department} onChange={(e) => update("department", e.target.value)} />
              </Field>
              <Field label="任职类型">
                <Select
                  className="w-full"
                  value={form.employment_type}
                  onChange={(e) => update("employment_type", e.target.value)}
                >
                  {EMPLOYMENT_TYPES.map((type) => (
                    <option key={type.code} value={type.code}>
                      {type.label}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="城市">
                <Input value={form.city} onChange={(e) => update("city", e.target.value)} />
              </Field>
              <Field label="月薪">
                <Input
                  inputMode="numeric"
                  value={form.salary}
                  onChange={(e) => update("salary", e.target.value)}
                />
              </Field>
              <Field label="开始时间">
                <Input type="month" value={form.start} onChange={(e) => update("start", e.target.value)} />
              </Field>
              <Field label="结束时间">
                <Input
                  type="month"
                  value={form.end}
                  disabled={form.is_current}
                  onChange={(e) => update("end", e.target.value)}
                />
              </Field>
              <Field label="薪资月数">
                <Input
                  inputMode="numeric"
                  value={form.salary_months}
                  onChange={(e) => update("salary_months", e.target.value)}
                />
              </Field>
              <label className="flex items-end gap-2 pb-2 text-sm sm:col-span-3">
                <input
                  type="checkbox"
                  checked={form.is_current}
                  onChange={(e) => update("is_current", e.target.checked)}
                />
                这段是当前任职（结束时间留空）
              </label>
              <Field label="做了什么" className="sm:col-span-3">
                <textarea
                  value={form.summary}
                  onChange={(e) => update("summary", e.target.value)}
                  rows={3}
                  className="w-full rounded-md border border-input bg-card px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/20"
                  placeholder="职责、负责的模块、和谁协作"
                />
              </Field>
              <Field label="主要成果" className="sm:col-span-3">
                <textarea
                  value={form.achievements}
                  onChange={(e) => update("achievements", e.target.value)}
                  rows={2}
                  className="w-full rounded-md border border-input bg-card px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/20"
                  placeholder="可量化的结果：留存、营收、效率提升"
                />
              </Field>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={submit} disabled={busy}>
                {busy ? "保存中…" : editing ? "更新这段" : "添加这段"}
              </Button>
              {editing ? (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setEditing(null);
                    setForm(EMPTY_CAREER);
                  }}
                >
                  取消编辑
                </Button>
              ) : null}
              {notice ? (
                <Badge variant={notice.tone === "ok" ? "success" : "warning"}>{notice.text}</Badge>
              ) : null}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}

function RoleTemplateCard() {
  const { data, error, loading, reload } = useApi<RoleTemplatesPayload>("/api/role-templates");
  const [tag, setTag] = useState("");
  const [useLlm, setUseLlm] = useState(false);
  const [busy, setBusy] = useState<"generate" | "check" | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);
  const [selected, setSelected] = useState<string | null>(null);
  const [report, setReport] = useState<RoleTemplateCheck | null>(null);

  useEffect(() => {
    if (!data || selected) return;
    setSelected(data.items[0]?.file ?? null);
  }, [data, selected]);

  async function generate() {
    setBusy("generate");
    setNotice(null);
    try {
      const result = await api.post<RoleTemplateGenerated>("/api/role-template/generate", {
        tag,
        use_llm: useLlm,
        save: true,
      });
      setTag("");
      setSelected(result.path ? result.path.split(/[\\/]/).pop() ?? null : null);
      setReport(null);
      reload();
      setNotice({ tone: "ok", text: `已生成 ${result.competencies} 项能力` });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  async function check() {
    if (!selected) return;
    setBusy("check");
    setNotice(null);
    try {
      const result = await api.post<RoleTemplateCheck>("/api/role-template/check", { name: selected });
      setReport(result);
      setNotice({ tone: result.ok ? "ok" : "err", text: result.ok ? "可以进流水线" : "还需要改模板" });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  const current = data?.items.find((item) => item.file === selected) ?? null;

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">岗位模板</CardTitle>
          <CardDescription>能力锚点与评分口径，分析按它算</CardDescription>
        </div>
        <Target className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        {loading ? (
          <p className="text-sm text-muted-foreground">读取中…</p>
        ) : error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : (
          <>
            <div className="space-y-2">
              {(data?.items ?? []).map((item) => (
                <div
                  key={item.file}
                  className="flex flex-wrap items-center gap-2 rounded-md border border-border px-3 py-2"
                >
                  <span className="text-sm font-medium">{item.tag}</span>
                  {item.draft ? <Badge variant="warning">草稿</Badge> : <Badge variant="success">已校准</Badge>}
                  <span className="text-xs text-muted-foreground">
                    {item.competencies} 项能力 · {item.activities} 个活动
                  </span>
                  <span className="text-xs text-muted-foreground">v{item.version ?? "—"}</span>
                  <span className="flex-1" />
                  <Button
                    size="sm"
                    variant={item.file === selected ? "default" : "ghost"}
                    onClick={() => {
                      setSelected(item.file);
                      setReport(null);
                    }}
                  >
                    选中
                  </Button>
                </div>
              ))}
              {data?.items.length === 0 ? (
                <p className="text-sm text-muted-foreground">还没有模板，下面生成一份</p>
              ) : null}
            </div>

            <div className="grid gap-3 rounded-md border border-dashed border-border p-3 sm:grid-cols-2">
              <Field label="生成模板：岗位标签">
                <Input value={tag} onChange={(e) => setTag(e.target.value)} placeholder="AI 产品经理" />
              </Field>
              <label className="flex items-end gap-2 pb-2 text-sm">
                <input
                  type="checkbox"
                  checked={useLlm}
                  onChange={(e) => setUseLlm(e.target.checked)}
                />
                用模型起草
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={generate} disabled={!tag.trim() || busy !== null}>
                {busy === "generate" ? "生成中…" : "生成"}
              </Button>
              <Button
                size="sm"
                variant="ghost"
                onClick={check}
                disabled={!selected || busy !== null}
              >
                {busy === "check" ? "体检中…" : "体检"}
              </Button>
              {notice ? (
                <Badge variant={notice.tone === "ok" ? "success" : "warning"}>{notice.text}</Badge>
              ) : null}
            </div>

            {current && report ? (
              <div className="grid gap-2 sm:grid-cols-2">
                <Row
                  label="schema"
                  value={report.schema.ok ? "通过" : `${report.schema.problems.length} 处问题`}
                />
                <Row
                  label="JD 覆盖"
                  value={
                    !report.jd
                      ? "—"
                      : report.jd.skipped
                        ? "本机没有 JD 语料"
                        : `${report.jd.total} 条样本 / ${report.jd.requirements} 句要求`
                  }
                />
                <Row
                  label="挂不上能力的比例"
                  value={report.jd && !report.jd.skipped ? `${Math.round(report.jd.unmapped_ratio * 100)}%` : "—"}
                />
                <Row
                  label="零命中的能力"
                  value={report.jd?.zero.length ? report.jd.zero.join("、") : "无"}
                />
                <Row
                  label="没有证据的能力"
                  value={report.history?.uncalibrated.length ? report.history.uncalibrated.join("、") : "无"}
                />
                <Row label="结论" value={report.ok ? "可以进流水线" : "还需要改模板"} />
              </div>
            ) : null}
          </>
        )}
      </CardContent>
    </Card>
  );
}

const EMPTY_ROLE = { name: "", role_family: "product", city: "", level: "", keywords: "", is_primary: false };

function Scenario() {
  const { data, error, loading, reload } = useApi<TargetRolesPayload>("/api/target-roles");
  const [form, setForm] = useState(EMPTY_ROLE);
  const [editing, setEditing] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  async function submit() {
    setBusy(true);
    setNotice(null);
    try {
      const body = { ...form, keywords: form.keywords };
      if (editing) {
        await api.post<TargetRolesPayload>(`/api/target-roles/${editing}`, body);
      } else {
        await api.post<TargetRolesPayload>("/api/target-roles", body);
      }
      setForm(EMPTY_ROLE);
      setEditing(null);
      reload();
      setNotice({ tone: "ok", text: editing ? "已更新" : "已添加" });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(false);
    }
  }

  async function makePrimary(role: TargetRole) {
    try {
      await api.post<TargetRolesPayload>(`/api/target-roles/${role.id}`, { is_primary: true });
      reload();
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    }
  }

  async function stop(role: TargetRole) {
    try {
      await api.del<TargetRolesPayload>(`/api/target-roles/${role.id}`);
      reload();
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    }
  }

  function edit(role: TargetRole) {
    setEditing(role.id);
    setForm({
      name: role.name ?? "",
      role_family: role.role_family ?? "product",
      city: role.city ?? "",
      level: role.level ?? "",
      keywords: role.keywords.join("，"),
      is_primary: role.is_primary,
    });
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">目标岗位</CardTitle>
        </div>
        <Target className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        {loading ? (
          <p className="text-sm text-muted-foreground">读取中…</p>
        ) : error ? (
          <ErrorState message={error} onRetry={reload} />
        ) : (
          <>
            <div className="space-y-2">
              {(data?.items ?? []).map((role) => (
                <div
                  key={role.id}
                  className="flex flex-wrap items-center gap-2 rounded-md border border-border px-3 py-2"
                >
                  <span className="text-sm font-medium">{role.name}</span>
                  {role.is_primary ? <Badge variant="default">主要方向</Badge> : null}
                  {!role.is_active ? <Badge variant="muted">已停用</Badge> : null}
                  <Badge variant="outline">{FAMILY_HINT[role.role_family ?? "other"] ?? role.role_family}</Badge>
                  {role.city ? <span className="text-xs text-muted-foreground">{role.city}</span> : null}
                  {role.level ? <span className="text-xs text-muted-foreground">{role.level}</span> : null}
                  <span className="flex-1" />
                  {role.is_primary ? null : (
                    <Button size="sm" variant="ghost" onClick={() => makePrimary(role)}>
                      设为主要
                    </Button>
                  )}
                  <Button size="sm" variant="ghost" onClick={() => edit(role)}>
                    编辑
                  </Button>
                  <Button size="sm" variant="ghost" onClick={() => stop(role)}>
                    停用
                  </Button>
                </div>
              ))}
            </div>

            <div className="grid gap-3 rounded-md border border-dashed border-border p-3 sm:grid-cols-2">
              <Field label={editing ? "岗位名称" : "新增岗位"}>
                <Input
                  value={form.name}
                  onChange={(e) => setForm({ ...form, name: e.target.value })}
                  placeholder="AI 产品经理"
                />
              </Field>
              <Field label="岗位族">
                <Select
                  className="w-full"
                  value={form.role_family}
                  onChange={(e) => setForm({ ...form, role_family: e.target.value })}
                >
                  {(data?.role_families ?? []).map((family) => (
                    <option key={family.code} value={family.code}>
                      {family.label}
                    </option>
                  ))}
                </Select>
              </Field>
              <Field label="城市">
                <Input value={form.city} onChange={(e) => setForm({ ...form, city: e.target.value })} />
              </Field>
              <Field label="职级">
                <Input
                  value={form.level}
                  onChange={(e) => setForm({ ...form, level: e.target.value })}
                  placeholder="中级 / 高级"
                />
              </Field>
              <Field label="检索关键词（逗号分隔）">
                <Input
                  value={form.keywords}
                  onChange={(e) => setForm({ ...form, keywords: e.target.value })}
                  placeholder="AI产品经理，智能体"
                />
              </Field>
              <label className="flex items-end gap-2 pb-2 text-sm">
                <input
                  type="checkbox"
                  checked={form.is_primary}
                  onChange={(e) => setForm({ ...form, is_primary: e.target.checked })}
                />
                设为主要方向
              </label>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <Button size="sm" onClick={submit} disabled={busy}>
                {busy ? "保存中…" : editing ? "更新岗位" : "添加岗位"}
              </Button>
              {editing ? (
                <Button
                  size="sm"
                  variant="ghost"
                  onClick={() => {
                    setEditing(null);
                    setForm(EMPTY_ROLE);
                  }}
                >
                  取消编辑
                </Button>
              ) : null}
              {notice ? (
                <Badge variant={notice.tone === "ok" ? "success" : "warning"}>{notice.text}</Badge>
              ) : null}
            </div>
          </>
        )}
      </CardContent>
    </Card>
  );
}

function Field({
  label,
  children,
  className,
}: {
  label: string;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <label className={className ? `block ${className}` : "block"}>
      <span className="mb-1 block text-xs text-muted-foreground">{label}</span>
      {children}
    </label>
  );
}

function Command({ text, note }: { text: string; note: string }) {
  return (
    <div>
      <code className="block select-all rounded-md bg-muted px-3 py-2 text-2xs">{text}</code>
      <div className="mt-1 text-2xs text-muted-foreground">{note}</div>
    </div>
  );
}

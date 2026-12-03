import { useEffect, useState } from "react";
import { FileCode2, History, Search, SlidersHorizontal } from "lucide-react";
import {
  api,
  useApi,
  type AdminPayload,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input, Select, Textarea } from "@/components/ui/input";
import { ErrorState, PageSkeleton } from "@/components/ui/states";

const STAMP = (value?: string) => (value ? value.replace("T", " ").slice(0, 19) : "—");

export function Admin() {
  const { data, error, loading, reload } = useApi<AdminPayload>("/api/admin");

  return (
    <div className="space-y-5">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">分析管理</h2>
        <p className="mt-2 text-base text-muted-foreground">
          提示词、分析框架、检索后端与运行历史都在这里；改提示词会升版本号
        </p>
      </div>

      {loading ? (
        <PageSkeleton rows={4} />
      ) : error ? (
        <ErrorState message={error} onRetry={reload} />
      ) : !data ? null : (
        <>
          <PromptCard data={data} onChanged={reload} />
          <div className="grid gap-5 lg:grid-cols-2">
            <FrameCard data={data} onChanged={reload} />
            <SearchCard data={data} onChanged={reload} />
          </div>
          <HistoryCard data={data} />
        </>
      )}
    </div>
  );
}

function Notice({ value }: { value: { tone: "ok" | "err"; text: string } | null }) {
  if (!value) return null;
  return (
    <p className={`text-xs ${value.tone === "ok" ? "text-primary" : "text-destructive"}`}>
      {value.text}
    </p>
  );
}

function PromptCard({ data, onChanged }: { data: AdminPayload; onChanged: () => void }) {
  const [system, setSystem] = useState(data.prompt.system_prompt);
  const [user, setUser] = useState(data.prompt.user_prompt_template);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  useEffect(() => {
    setSystem(data.prompt.system_prompt);
    setUser(data.prompt.user_prompt_template);
  }, [data.prompt.system_prompt, data.prompt.user_prompt_template]);

  async function save() {
    setBusy(true);
    setNotice(null);
    try {
      await api.post("/api/admin/prompt", {
        system_prompt: system,
        user_prompt_template: user,
      });
      onChanged();
      setNotice({ tone: "ok", text: "已保存，版本号 +1" });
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
          <CardTitle className="text-base">分析提示词</CardTitle>
          <CardDescription>
            当前 v{data.prompt.version} · {data.prompt.path} · 保存后下一次分析用新版本
          </CardDescription>
        </div>
        <FileCode2 className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        <label className="block">
          <span className="mb-1 block text-xs text-muted-foreground">系统提示词</span>
          <Textarea rows={10} value={system} onChange={(e) => setSystem(e.target.value)} />
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-muted-foreground">用户提示词模板</span>
          <Textarea rows={3} value={user} onChange={(e) => setUser(e.target.value)} />
        </label>
        <div className="flex items-center gap-3">
          <Button size="sm" onClick={save} disabled={busy}>
            {busy ? "保存中…" : "保存并升版本"}
          </Button>
          <Notice value={notice} />
        </div>
      </CardContent>
    </Card>
  );
}

function FrameCard({ data, onChanged }: { data: AdminPayload; onChanged: () => void }) {
  const [tag, setTag] = useState(data.role_tags[0] ?? "");
  const [code, setCode] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  async function setFixed() {
    setBusy(true);
    setNotice(null);
    try {
      const result = await api.post<{ tag: string; code: string }>("/api/admin/fixed", {
        tag,
        code: code || undefined,
      });
      onChanged();
      setNotice({ tone: "ok", text: `已固定：${result.tag}（${result.code ?? "匹配模板"}）` });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(false);
    }
  }

  const fixed = data.settings.fixed_codes ?? [];

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">岗位固定框架</CardTitle>
          <CardDescription>设了之后该岗位分析不再每次重推分析视角</CardDescription>
        </div>
        <SlidersHorizontal className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        {fixed.length > 0 && (
          <div className="flex flex-wrap gap-1.5">
            {fixed.map((entry, i) => (
              <Badge key={i} variant="muted">
                {String(entry.tag ?? "")} · v{String(entry.version ?? 1)}
              </Badge>
            ))}
          </div>
        )}
        <label className="block">
          <span className="mb-1 block text-xs text-muted-foreground">岗位标签</span>
          <Select value={tag} onChange={(e) => setTag(e.target.value)} className="w-full">
            {data.role_tags.length === 0 && <option value="">（还没有模板岗位）</option>}
            {data.role_tags.map((item) => (
              <option key={item} value={item}>{item}</option>
            ))}
          </Select>
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-muted-foreground">模板 code（留空按标签匹配）</span>
          <Input value={code} onChange={(e) => setCode(e.target.value)} placeholder="留空自动匹配" />
        </label>
        <div className="flex items-center gap-3">
          <Button size="sm" onClick={setFixed} disabled={busy || !tag}>
            {busy ? "设置中…" : "设为固定框架"}
          </Button>
          <Notice value={notice} />
        </div>
      </CardContent>
    </Card>
  );
}

function SearchCard({ data, onChanged }: { data: AdminPayload; onChanged: () => void }) {
  const [web, setWeb] = useState(data.settings.web);
  const [backend, setBackend] = useState(data.settings.search_backend);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  useEffect(() => {
    setWeb(data.settings.web);
    setBackend(data.settings.search_backend);
  }, [data.settings.web, data.settings.search_backend]);

  async function save() {
    setBusy(true);
    setNotice(null);
    try {
      await api.post("/api/admin/search", { web, search_backend: backend });
      onChanged();
      setNotice({ tone: "ok", text: "已保存" });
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
          <CardTitle className="text-base">联网检索</CardTitle>
          <CardDescription>检索失败不影响分析，离线也能出报告</CardDescription>
        </div>
        <Search className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent className="space-y-3">
        <label className="flex items-center gap-2 text-sm">
          <input type="checkbox" checked={web} onChange={(e) => setWeb(e.target.checked)} />
          分析时联网检索公开资料
        </label>
        <label className="block">
          <span className="mb-1 block text-xs text-muted-foreground">检索后端</span>
          <Select value={backend} onChange={(e) => setBackend(e.target.value)} className="w-full">
            {data.backends.map((item) => (
              <option key={item.value} value={item.value}>{item.label}</option>
            ))}
          </Select>
        </label>
        <div className="flex items-center gap-3">
          <Button size="sm" onClick={save} disabled={busy}>
            {busy ? "保存中…" : "保存"}
          </Button>
          <Notice value={notice} />
        </div>
      </CardContent>
    </Card>
  );
}

function HistoryCard({ data }: { data: AdminPayload }) {
  const items = data.history.items ?? [];
  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">分析历史</CardTitle>
          <CardDescription>共 {data.history.total} 次 · 提示词 v / 模板 v / 来源</CardDescription>
        </div>
        <History className="h-4 w-4 text-muted-foreground" aria-hidden />
      </CardHeader>
      <CardContent>
        {items.length === 0 ? (
          <p className="text-sm text-muted-foreground">还没有跑过分析</p>
        ) : (
          <div className="divide-y divide-border">
            {items.map((row) => (
              <div key={row.run_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 py-2.5 text-sm">
                <span className="tabular-nums text-muted-foreground">{STAMP(row.created_at)}</span>
                <span className="font-medium">{row.target_tag || "—"}</span>
                <Badge variant="muted">提示词 v{row.prompt_version}</Badge>
                <Badge variant="muted">模板 v{row.template_version} · {row.template_source}</Badge>
                <span className="w-full text-muted-foreground">{row.headline || "—"}</span>
              </div>
            ))}
          </div>
        )}
      </CardContent>
    </Card>
  );
}

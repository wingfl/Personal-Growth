import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { ArrowRight, Check, Cpu, Upload, UserRound } from "lucide-react";
import {
  api,
  useApi,
  type CapabilitiesPayload,
  type LlmPayload,
  type LlmTestResult,
  type Profile,
} from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";

type Imported = { status: string; document_id: string; title: string; fragment_count: number };

/**
 * 首次启动向导：模型服务 → 身份与岗位 → 第一份资料。
 * 三步都在这一页，走完就不再打扰。
 */
export function Onboarding() {
  const navigate = useNavigate();
  const [step, setStep] = useState(1);

  return (
    <div className="mx-auto max-w-[720px] space-y-5">
      <div>
        <h2 className="text-2xl font-semibold tracking-tight">三步开始</h2>
        <p className="mt-2 text-base text-muted-foreground">
          接上模型服务，填身份，导入一份资料
        </p>
      </div>

      <Steps current={step} />

      {step === 1 ? <ModelStep onDone={() => setStep(2)} /> : null}
      {step === 2 ? (
        <IdentityStep onBack={() => setStep(1)} onDone={() => setStep(3)} />
      ) : null}
      {step === 3 ? (
        <ImportStep
          onBack={() => setStep(2)}
          onDone={() => {
            localStorage.setItem("growth.welcomed", "1");
            navigate("/");
          }}
        />
      ) : null}
    </div>
  );
}

function Steps({ current }: { current: number }) {
  const items = [
    { n: 1, label: "模型服务", icon: Cpu },
    { n: 2, label: "身份与岗位", icon: UserRound },
    { n: 3, label: "第一份资料", icon: Upload },
  ];
  return (
    <div className="flex items-center gap-2">
      {items.map(({ n, label, icon: Icon }) => (
        <div key={n} className="flex items-center gap-2">
          <Badge variant={n === current ? "default" : n < current ? "success" : "muted"}>
            {n < current ? <Check className="h-3 w-3" /> : <Icon className="h-3 w-3" />}
            {label}
          </Badge>
          {n < items.length ? <span className="h-px w-6 bg-border" /> : null}
        </div>
      ))}
    </div>
  );
}

function ModelStep({ onDone }: { onDone: () => void }) {
  const { data, loading, error, reload } = useApi<LlmPayload>("/api/llm");
  const [baseUrl, setBaseUrl] = useState<string | null>(null);
  const [model, setModel] = useState<string | null>(null);
  const [apiKey, setApiKey] = useState("");
  const [busy, setBusy] = useState<"test" | "save" | null>(null);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);

  const baseValue = baseUrl ?? data?.llm.base_url ?? "";
  const modelValue = model ?? data?.llm.model ?? "";

  async function save() {
    const body: Record<string, string> = {};
    if (baseUrl && baseUrl.trim()) body.base_url = baseUrl.trim();
    if (model && model.trim()) body.model = model.trim();
    if (apiKey.trim()) body.api_key = apiKey.trim();
    if (Object.keys(body).length) {
      await api.post<LlmPayload>("/api/llm", body);
      reload();
    }
  }

  async function test() {
    setBusy("test");
    setNotice(null);
    try {
      await save();
      const result = await api.post<LlmTestResult>("/api/llm/test", {});
      setNotice({ tone: "ok", text: `可用 · ${(result.duration_ms / 1000).toFixed(1)} 秒` });
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  async function next() {
    setBusy("save");
    setNotice(null);
    try {
      await save();
      onDone();
    } catch (exc) {
      setNotice({ tone: "err", text: (exc as Error).message });
    } finally {
      setBusy(null);
    }
  }

  if (loading) {
    return <Card><CardContent className="py-6 text-sm text-muted-foreground">读取中…</CardContent></Card>;
  }
  if (error) {
    return <Card><CardContent className="py-6 text-sm text-warning">{error}</CardContent></Card>;
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">模型服务</CardTitle>
          <CardDescription>密钥只存本机钥匙串</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <Label text="接口地址">
          <Input
            value={baseValue}
            onChange={(event) => setBaseUrl(event.target.value)}
            placeholder="https://api.example.com/v1"
          />
        </Label>
        <Label text="模型名">
          <Input
            value={modelValue}
            onChange={(event) => setModel(event.target.value)}
            placeholder="deepseek-v4-1-flash"
          />
        </Label>
        <Label text="密钥">
          <Input
            type="password"
            value={apiKey}
            onChange={(event) => setApiKey(event.target.value)}
            placeholder={data?.llm.has_key ? `已保存 ${data.llm.key}` : "粘贴一次，之后只显示掩码"}
          />
        </Label>

        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Button size="sm" variant="ghost" onClick={test} disabled={busy !== null}>
            {busy === "test" ? "测试中…" : "测试连接"}
          </Button>
          <span className="flex-1" />
          <Button size="sm" onClick={next} disabled={busy !== null}>
            下一步 <ArrowRight className="h-3.5 w-3.5" />
          </Button>
        </div>
        {notice ? (
          <Badge variant={notice.tone === "ok" ? "success" : "warning"}>{notice.text}</Badge>
        ) : null}
      </CardContent>
    </Card>
  );
}

function IdentityStep({ onBack, onDone }: { onBack: () => void; onDone: () => void }) {
  const { data, reload } = useApi<Profile>("/api/profile");
  const [form, setForm] = useState<Record<string, string>>({});
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);

  const value = (key: string) =>
    form[key] ?? ((data?.[key as keyof Profile] as string | number | null | undefined)?.toString() ?? "");

  async function save() {
    setBusy(true);
    setNotice(null);
    try {
      await api.post<Profile>("/api/profile", form);
      reload();
      onDone();
    } catch (exc) {
      setNotice((exc as Error).message);
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <div>
          <CardTitle className="text-base">身份与岗位</CardTitle>
          <CardDescription>分析时的参照系</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid gap-3 sm:grid-cols-2">
          <Label text="姓名">
            <Input value={value("display_name")} onChange={(e) => setForm({ ...form, display_name: e.target.value })} />
          </Label>
          <Label text="当前职位">
            <Input value={value("current_title")} onChange={(e) => setForm({ ...form, current_title: e.target.value })} />
          </Label>
          <Label text="城市">
            <Input value={value("location_city")} onChange={(e) => setForm({ ...form, location_city: e.target.value })} />
          </Label>
          <Label text="目标岗位">
            <Input value={value("target_position")} onChange={(e) => setForm({ ...form, target_position: e.target.value })} />
          </Label>
          <Label text="当前月薪">
            <Input value={value("current_salary")} onChange={(e) => setForm({ ...form, current_salary: e.target.value })} />
          </Label>
          <Label text="期望月薪">
            <Input value={value("expected_salary")} onChange={(e) => setForm({ ...form, expected_salary: e.target.value })} />
          </Label>
        </div>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Button size="sm" variant="ghost" onClick={onBack} disabled={busy}>
            上一步
          </Button>
          <span className="flex-1" />
          <Button size="sm" onClick={save} disabled={busy}>
            {busy ? "保存中…" : "下一步"} <ArrowRight className="h-3.5 w-3.5" />
          </Button>
        </div>
        {notice ? <Badge variant="warning">{notice}</Badge> : null}
      </CardContent>
    </Card>
  );
}

function ImportStep({ onBack, onDone }: { onBack: () => void; onDone: () => void }) {
  const [title, setTitle] = useState("");
  const [text, setText] = useState("");
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState<{ tone: "ok" | "err"; text: string } | null>(null);
  const [ready, setReady] = useState(false);
  const caps = useApi<CapabilitiesPayload>("/api/capabilities");

  async function submit() {
    setBusy(true);
    setNotice(null);
    try {
      const result = await api.post<Imported>("/api/documents/import", {
        title: title || "第一份资料",
        text,
      });
      if (result.status === "duplicate") {
        setNotice({ tone: "err", text: "这份资料已经在库里了" });
      } else {
        setNotice({ tone: "ok", text: `已入库 ${result.fragment_count} 段` });
        setReady(true);
      }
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
          <CardTitle className="text-base">第一份资料</CardTitle>
          <CardDescription>粘贴一份周报或项目说明</CardDescription>
        </div>
      </CardHeader>
      <CardContent className="space-y-3">
        <Label text="标题">
          <Input value={title} onChange={(event) => setTitle(event.target.value)} placeholder="2026 年第 47 周周报" />
        </Label>
        <Label text="正文">
          <textarea
            value={text}
            onChange={(event) => setText(event.target.value)}
            rows={8}
            className="w-full rounded-md border border-input bg-card px-3 py-2 text-sm text-foreground placeholder:text-muted-foreground focus-visible:border-primary focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-primary/20"
            placeholder="把周报正文粘在这里"
          />
        </Label>
        <div className="flex flex-wrap items-center gap-2 pt-1">
          <Button size="sm" variant="ghost" onClick={onBack} disabled={busy}>
            上一步
          </Button>
          <span className="flex-1" />
          {ready ? (
            <Button size="sm" onClick={onDone}>
              看分析报告 <ArrowRight className="h-3.5 w-3.5" />
            </Button>
          ) : (
            <Button size="sm" onClick={submit} disabled={busy || !text.trim()}>
              {busy ? "导入中…" : "导入"}
            </Button>
          )}
        </div>
        {notice ? (
          <Badge variant={notice.tone === "ok" ? "success" : "warning"}>{notice.text}</Badge>
        ) : null}
        {ready && caps.data ? (
          <p className="text-xs text-muted-foreground">
            下一步在命令行跑 <code className="select-all">python -m app.cli ai extract</code>
            ，再用 python -m app.cli ai confirm 确认后落库。
          </p>
        ) : null}
      </CardContent>
    </Card>
  );
}

function Label({ text, children }: { text: string; children: React.ReactNode }) {
  return (
    <label className="block">
      <span className="mb-1 block text-xs text-muted-foreground">{text}</span>
      {children}
    </label>
  );
}

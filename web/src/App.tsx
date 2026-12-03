import { useEffect, useState } from "react";
import { Navigate, Route, Routes, useLocation, useNavigate } from "react-router-dom";
import { Sidebar } from "./components/layout/Sidebar";
import { Topbar } from "./components/layout/Topbar";
import { Home } from "./pages/Home";
import { Report } from "./pages/Report";
import { Archive } from "./pages/Archive";
import { Capabilities } from "./pages/Capabilities";
import { Market } from "./pages/Market";
import { Settings } from "./pages/Settings";
import { Admin } from "./pages/Admin";
import { Onboarding } from "./pages/Onboarding";
import { api } from "./lib/api";

const WELCOMED = "growth.welcomed";

/** 库里空着、又没走过向导时，第一次进来直接去向导；之后不再打扰。 */
function useFirstRun() {
  const navigate = useNavigate();
  const location = useLocation();
  const [ready, setReady] = useState(false);

  useEffect(() => {
    if (localStorage.getItem(WELCOMED)) {
      setReady(true);
      return;
    }
    let alive = true;
    Promise.all([
      api.get<{ counts: Record<string, number> }>("/api/health").catch(() => null),
      api.get<{ exists: boolean }>("/api/profile").catch(() => null),
    ]).then(([health, profile]) => {
      if (!alive) return;
      const empty = !profile?.exists
        && (health?.counts?.work_item ?? 0) === 0
        && (health?.counts?.source_document ?? 0) === 0;
      setReady(true);
      if (empty && location.pathname === "/") navigate("/welcome", { replace: true });
    });
    return () => {
      alive = false;
    };
    // 只在首次挂载时判断，后续路由变化不再拦截
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return ready;
}

export default function App() {
  const ready = useFirstRun();

  return (
    <div className="flex">
      <Sidebar />
      <div className="min-w-0 flex-1">
        <Topbar />
        <main className="mx-auto w-full max-w-[1280px] px-4 py-6 md:px-10 md:py-10">
          {ready ? (
            <Routes>
              <Route path="/" element={<Report />} />
              <Route path="/welcome" element={<Onboarding />} />
              <Route path="/dashboard" element={<Home />} />
              <Route path="/archive" element={<Archive />} />
              <Route path="/insights" element={<Navigate to="/archive" replace />} />
              <Route path="/capabilities" element={<Capabilities />} />
              <Route path="/market" element={<Market />} />
              <Route path="/goals" element={<Navigate to="/dashboard" replace />} />
              <Route path="/review" element={<Navigate to="/dashboard" replace />} />
              <Route path="/settings" element={<Settings />} />
              <Route path="/admin" element={<Admin />} />
              <Route path="*" element={<Report />} />
            </Routes>
          ) : null}
        </main>
      </div>
    </div>
  );
}

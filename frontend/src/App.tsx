import { useEffect, useState } from "react";
import { fetchAlerts, fetchHealthDb, type AlertItem, type HealthDb } from "./api/client";
import { FundFlowGraph } from "./components/FundFlowGraph";

export default function App() {
  const [health, setHealth] = useState<HealthDb | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [alertsError, setAlertsError] = useState<string | null>(null);

  useEffect(() => {
    fetchHealthDb()
      .then(setHealth)
      .catch((error: unknown) => {
        setHealthError(error instanceof Error ? error.message : "API unreachable");
      });
    fetchAlerts()
      .then((page) => setAlerts(page.items))
      .catch((error: unknown) => {
        setAlertsError(error instanceof Error ? error.message : "Alert query failed");
      });
  }, []);

  return (
    <div className="flex min-h-screen flex-col bg-stone-100 text-stone-900">
      <header className="border-b border-stone-300 bg-white px-5 py-3">
        <div className="flex items-baseline justify-between gap-4">
          <div>
            <h1 className="text-lg font-semibold">AML investigation workspace</h1>
            <p className="text-sm text-stone-600">
              Compliance decision support only. Human sign-off is required before filing.
            </p>
          </div>
          <p className="text-xs text-stone-600">
            {health
              ? `Database ${health.status} · ${health.role} · pgvector ${health.pgvector}`
              : healthError
                ? `API ${healthError}`
                : "Checking API"}
          </p>
        </div>
      </header>
      <main className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[280px_minmax(0,1fr)_320px]">
        <section className="border-b border-stone-300 bg-white lg:border-r lg:border-b-0">
          <h2 className="border-b border-stone-200 px-4 py-2 text-sm font-medium">Alert queue</h2>
          {alertsError ? (
            <p className="px-4 py-3 text-sm text-red-700">{alertsError}</p>
          ) : alerts.length === 0 ? (
            <p className="px-4 py-3 text-sm text-stone-500">No alerts loaded yet.</p>
          ) : (
            <ul>
              {alerts.map((alert) => (
                <li key={alert.alert_id} className="border-b border-stone-100 px-4 py-3 text-sm">
                  <div className="font-medium">{alert.account}</div>
                  <div className="text-stone-600">
                    {alert.status} · {alert.currency}
                    {alert.score !== null ? ` · ${alert.score}` : ""}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </section>
        <section className="min-h-80 bg-stone-50">
          <h2 className="border-b border-stone-200 bg-white px-4 py-2 text-sm font-medium">
            Fund flow
          </h2>
          <div className="h-[calc(100%-37px)]">
            <FundFlowGraph elements={[]} />
          </div>
        </section>
        <section className="border-t border-stone-300 bg-white lg:border-t-0 lg:border-l">
          <h2 className="border-b border-stone-200 px-4 py-2 text-sm font-medium">STR editor</h2>
          <p className="px-4 py-3 text-sm text-stone-500">
            Grounds of suspicion and citation pills appear after an investigation run.
          </p>
        </section>
      </main>
    </div>
  );
}

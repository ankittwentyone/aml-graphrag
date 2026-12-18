import type { AlertItem } from "../api/client";

const FILTERS = ["", "OPEN", "PENDING_REVIEW", "MANUAL_QUEUE", "AUTO_CLOSED", "STR_APPROVED", "STR_DISMISSED"];

type Props = {
  alerts: AlertItem[];
  selectedId: string | null;
  filter: string;
  running: boolean;
  onFilter: (status: string) => void;
  onSelect: (alert: AlertItem) => void;
  onRun: () => void;
};

export function AlertQueue({ alerts, selectedId, filter, running, onFilter, onSelect, onRun }: Props) {
  return (
    <section className="flex min-h-0 flex-col border-b border-stone-300 bg-white lg:border-r lg:border-b-0">
      <h2 className="border-b border-stone-200 px-4 py-2 text-sm font-medium">Alert queue</h2>
      <div className="flex flex-wrap gap-1 border-b border-stone-200 px-3 py-2">
        {FILTERS.map((status) => (
          <button
            key={status || "all"}
            type="button"
            onClick={() => onFilter(status)}
            className={`rounded px-2 py-1 text-xs ${filter === status ? "bg-stone-800 text-white" : "bg-stone-100 text-stone-700"}`}
          >
            {status || "All"}
          </button>
        ))}
      </div>
      <button
        type="button"
        disabled={!selectedId || running}
        onClick={onRun}
        className="mx-3 mt-3 rounded bg-stone-900 px-3 py-2 text-sm text-white disabled:bg-stone-300"
      >
        {running ? "Running investigation" : "Run investigation"}
      </button>
      <ul className="mt-2 min-h-0 flex-1 overflow-auto">
        {alerts.length === 0 ? (
          <li className="px-4 py-3 text-sm text-stone-500">No alerts in this filter.</li>
        ) : (
          alerts.map((alert) => (
            <li key={alert.alert_id}>
              <button
                type="button"
                onClick={() => onSelect(alert)}
                className={`w-full border-b border-stone-100 px-4 py-3 text-left text-sm ${selectedId === alert.alert_id ? "bg-amber-50" : ""}`}
              >
                <div className="font-medium">{alert.account}</div>
                <div className="text-stone-600">
                  {alert.status} · {alert.currency}
                  {alert.score !== null ? ` · ${alert.score}` : ""}
                  {alert.hard_signal ? ` · ${alert.hard_signal}` : ""}
                </div>
              </button>
            </li>
          ))
        )}
      </ul>
    </section>
  );
}

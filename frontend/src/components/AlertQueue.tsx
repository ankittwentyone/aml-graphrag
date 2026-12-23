import type { AlertItem } from "../api/client";

const FILTERS = ["", "OPEN", "PENDING_REVIEW", "MANUAL_QUEUE", "AUTO_CLOSED", "STR_APPROVED", "STR_DISMISSED"];
const SIGNALS = [
  ["", "Any trigger"],
  ["motif", "Motifs"],
  ["multi", "Multi-motif"],
  ["structuring", "Structuring"],
  ["fan_in", "Fan-in"],
  ["fan_out", "Fan-out"],
  ["pass_through", "Pass-through"],
  ["cycle", "Cycle"],
  ["velocity", "Velocity"],
  ["review", "Review"],
] as const;

type Props = {
  alerts: AlertItem[];
  total: number;
  selectedId: string | null;
  filter: string;
  signal: string;
  query: string;
  running: boolean;
  onFilter: (status: string) => void;
  onSignal: (signal: string) => void;
  onQuery: (query: string) => void;
  onSelect: (alert: AlertItem) => void;
  onRun: () => void;
};

export function AlertQueue({
  alerts,
  total,
  selectedId,
  filter,
  signal,
  query,
  running,
  onFilter,
  onSignal,
  onQuery,
  onSelect,
  onRun,
}: Props) {
  return (
    <section className="flex min-h-0 flex-col border-b border-stone-300 bg-white lg:border-r lg:border-b-0">
      <h2 className="border-b border-stone-200 px-4 py-2 text-sm font-medium">
        Alert queue · {total}
      </h2>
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
      <div className="flex flex-wrap gap-1 border-b border-stone-200 px-3 py-2">
        {SIGNALS.map(([value, label]) => (
          <button
            key={value || "any"}
            type="button"
            onClick={() => onSignal(value)}
            className={`rounded px-2 py-1 text-xs ${signal === value ? "bg-stone-800 text-white" : "bg-stone-100 text-stone-700"}`}
          >
            {label}
          </button>
        ))}
      </div>
      <label className="border-b border-stone-200 px-3 py-2 text-xs text-stone-600">
        Search account or entity
        <input
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          className="mt-1 w-full rounded border border-stone-300 px-2 py-1 text-sm text-stone-900"
        />
      </label>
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
                  {alert.entity_name ? `${alert.entity_name} · ` : ""}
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

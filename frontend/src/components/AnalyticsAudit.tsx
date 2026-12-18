import type { AuditEvent, DailyRow } from "../api/client";

type Props = {
  daily: DailyRow[];
  events: AuditEvent[];
};

export function AnalyticsAudit({ daily, events }: Props) {
  const maxCount = Math.max(1, ...daily.map((row) => Number(row.tx_count)));
  return (
    <div className="grid min-h-0 flex-1 grid-cols-1 gap-4 overflow-auto p-4 lg:grid-cols-2">
      <section className="rounded border border-stone-300 bg-white p-4">
        <h2 className="text-sm font-medium">Daily volume</h2>
        <ul className="mt-3 space-y-2">
          {daily.map((row) => (
            <li key={`${row.day}-${row.currency}`} className="text-sm">
              <div className="flex justify-between">
                <span>
                  {row.day} · {row.currency}
                </span>
                <span>
                  {row.tx_count} tx · {row.amount_sum}
                </span>
              </div>
              <div className="mt-1 h-2 rounded bg-stone-100">
                <div
                  className="h-2 rounded bg-stone-700"
                  style={{ width: `${(Number(row.tx_count) / maxCount) * 100}%` }}
                />
              </div>
            </li>
          ))}
        </ul>
      </section>
      <section className="rounded border border-stone-300 bg-white p-4">
        <h2 className="text-sm font-medium">Audit timeline</h2>
        <ol className="mt-3 space-y-2 text-sm">
          {events.map((event) => (
            <li key={event.event_id} className="border-b border-stone-100 pb-2">
              <div className="font-medium">{event.kind}</div>
              <div className="text-xs text-stone-500">
                {event.ts} · {event.investigation_id}
              </div>
            </li>
          ))}
        </ol>
      </section>
    </div>
  );
}

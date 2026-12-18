import type { EvidencePayload, StatuteChunk } from "../api/client";

type Props = {
  evidence: EvidencePayload | null;
  chunk: StatuteChunk | null;
  screeningNote: string | null;
};

export function EvidenceDrawer({ evidence, chunk, screeningNote }: Props) {
  return (
    <div className="border-t border-stone-200 px-4 py-3 text-sm">
      <h3 className="font-medium">Evidence</h3>
      {evidence ? (
        <dl className="mt-2 grid grid-cols-[auto_1fr] gap-x-3 gap-y-1">
          <dt className="text-stone-500">Transaction</dt>
          <dd>{evidence.transaction.tx_id}</dd>
          <dt className="text-stone-500">Amount</dt>
          <dd>
            {evidence.transaction.amount} {evidence.transaction.currency}
          </dd>
          <dt className="text-stone-500">From</dt>
          <dd>{evidence.transaction.from_account}</dd>
          <dt className="text-stone-500">To</dt>
          <dd>{evidence.transaction.to_account}</dd>
          <dt className="text-stone-500">Time</dt>
          <dd>{evidence.transaction.ts}</dd>
          <dt className="text-stone-500">Sender z-score</dt>
          <dd>{evidence.baseline.z_score ?? "n/a"}</dd>
        </dl>
      ) : null}
      {chunk ? (
        <div className="mt-3">
          <div className="font-medium">{chunk.section}</div>
          <p className="mt-1 whitespace-pre-wrap text-stone-700">{chunk.body}</p>
        </div>
      ) : null}
      {screeningNote ? <p className="mt-2 text-stone-700">{screeningNote}</p> : null}
      {!evidence && !chunk && !screeningNote ? (
        <p className="mt-2 text-stone-500">Select a citation to load the ledger row or statute chunk.</p>
      ) : null}
    </div>
  );
}

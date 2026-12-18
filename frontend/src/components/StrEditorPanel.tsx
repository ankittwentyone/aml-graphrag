import type { EvidencePayload, Investigation, StatuteChunk } from "../api/client";
import { EvidenceDrawer } from "./EvidenceDrawer";

const TAG = /(\[TX:[^\]]+\]|\[OS:[^\]]+\]|\[RULE:[^\]]+\])/g;

type Props = {
  investigation: Investigation | null;
  stages: { node: string; ms: number }[];
  gs1: string;
  reason: string;
  evidence: EvidencePayload | null;
  chunk: StatuteChunk | null;
  screeningNote: string | null;
  busy: boolean;
  error: string | null;
  onGs1: (value: string) => void;
  onReason: (value: string) => void;
  onCitation: (tag: string) => void;
  onApprove: () => void;
  onDismiss: () => void;
  onExport: (format: "json" | "xml") => void;
};

function narrative(investigation: Investigation | null, gs1: string) {
  if (gs1) {
    return gs1;
  }
  const claims = investigation?.draft?.grounds_of_suspicion_gs1 ?? [];
  return claims.map((claim) => claim.text).join("\n\n");
}

export function StrEditorPanel(props: Props) {
  const text = narrative(props.investigation, props.gs1);
  const parts = text.split(TAG);
  const pending = props.investigation?.status === "PENDING_REVIEW";
  const approved = props.investigation?.status === "STR_APPROVED";

  return (
    <section className="flex min-h-0 flex-col border-t border-stone-300 bg-white lg:border-t-0 lg:border-l">
      <h2 className="border-b border-stone-200 px-4 py-2 text-sm font-medium">STR editor</h2>
      <div className="min-h-0 flex-1 overflow-auto">
        <div className="px-4 py-3 text-sm">
          {props.investigation ? (
            <p>
              {props.investigation.status}
              {props.investigation.llm_calls ? ` · ${props.investigation.llm_calls} draft calls` : " · no draft call"}
            </p>
          ) : (
            <p className="text-stone-500">Select an alert and run the investigation.</p>
          )}
          {props.stages.length > 0 ? (
            <ol className="mt-2 list-decimal pl-5 text-xs text-stone-600">
              {props.stages.map((stage) => (
                <li key={`${stage.node}-${stage.ms}`}>
                  {stage.node} · {stage.ms} ms
                </li>
              ))}
            </ol>
          ) : null}
          {props.investigation?.draft ? (
            <div className="mt-3">
              <p className="font-medium">{props.investigation.draft.detected_typology}</p>
              <p className="mt-1">{props.investigation.draft.subject_summary}</p>
            </div>
          ) : null}
          {text ? (
            <p className="mt-3 leading-6">
              {parts.map((part, index) =>
                part.startsWith("[") ? (
                  <button
                    key={`${part}-${index}`}
                    type="button"
                    onClick={() => props.onCitation(part)}
                    className="mx-0.5 rounded bg-stone-800 px-1.5 py-0.5 text-xs text-white"
                  >
                    {part}
                  </button>
                ) : (
                  <span key={`${part}-${index}`}>{part}</span>
                ),
              )}
            </p>
          ) : null}
          {props.investigation?.citation_errors?.length ? (
            <ul className="mt-2 list-disc pl-5 text-red-700">
              {props.investigation.citation_errors.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          ) : null}
          <label className="mt-3 block text-xs text-stone-600">
            Grounds of suspicion
            <textarea
              value={props.gs1}
              onChange={(event) => props.onGs1(event.target.value)}
              className="mt-1 h-28 w-full rounded border border-stone-300 p-2 text-sm text-stone-900"
            />
          </label>
          <label className="mt-2 block text-xs text-stone-600">
            Decision reason
            <input
              value={props.reason}
              onChange={(event) => props.onReason(event.target.value)}
              className="mt-1 w-full rounded border border-stone-300 p-2 text-sm text-stone-900"
            />
          </label>
          <div className="mt-3 flex flex-wrap gap-2">
            <button
              type="button"
              disabled={!pending || props.busy}
              onClick={props.onApprove}
              className="rounded bg-emerald-800 px-3 py-1.5 text-white disabled:bg-stone-300"
            >
              Approve and export
            </button>
            <button
              type="button"
              disabled={!pending || props.busy}
              onClick={props.onDismiss}
              className="rounded bg-stone-700 px-3 py-1.5 text-white disabled:bg-stone-300"
            >
              Dismiss false positive
            </button>
            <button
              type="button"
              disabled={!approved || props.busy}
              onClick={() => props.onExport("json")}
              className="rounded border border-stone-400 px-3 py-1.5 disabled:text-stone-400"
            >
              JSON
            </button>
            <button
              type="button"
              disabled={!approved || props.busy}
              onClick={() => props.onExport("xml")}
              className="rounded border border-stone-400 px-3 py-1.5 disabled:text-stone-400"
            >
              XML
            </button>
          </div>
          {props.error ? <p className="mt-2 text-red-700">{props.error}</p> : null}
        </div>
        <EvidenceDrawer evidence={props.evidence} chunk={props.chunk} screeningNote={props.screeningNote} />
      </div>
    </section>
  );
}

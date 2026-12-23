import { useCallback, useEffect, useMemo, useState } from "react";
import type { ElementDefinition } from "cytoscape";
import {
  downloadExport,
  fetchAlerts,
  fetchAudit,
  fetchDaily,
  fetchEvidence,
  fetchGraph,
  fetchHealthDb,
  fetchInvestigation,
  fetchLatestInvestigation,
  openInvestigation,
  runInvestigation,
  submitDecision,
  type AlertItem,
  type AuditEvent,
  type DailyRow,
  type EvidencePayload,
  type GraphPayload,
  type HealthDb,
  type Investigation,
  type StatuteChunk,
} from "./api/client";
import { AlertQueue } from "./components/AlertQueue";
import { AnalyticsAudit } from "./components/AnalyticsAudit";
import { FundFlowGraph } from "./components/FundFlowGraph";
import { StrEditorPanel } from "./components/StrEditorPanel";

export default function App() {
  const [tab, setTab] = useState<"workspace" | "analytics">("workspace");
  const [health, setHealth] = useState<HealthDb | null>(null);
  const [healthError, setHealthError] = useState<string | null>(null);
  const [alerts, setAlerts] = useState<AlertItem[]>([]);
  const [filter, setFilter] = useState("OPEN");
  const [signal, setSignal] = useState("motif");
  const [query, setQuery] = useState("");
  const [alertTotal, setAlertTotal] = useState(0);
  const [selected, setSelected] = useState<AlertItem | null>(null);
  const [investigation, setInvestigation] = useState<Investigation | null>(null);
  const [graph, setGraph] = useState<GraphPayload | null>(null);
  const [stages, setStages] = useState<{ node: string; ms: number }[]>([]);
  const [gs1, setGs1] = useState("");
  const [reason, setReason] = useState("");
  const [selectedTx, setSelectedTx] = useState<string | null>(null);
  const [evidence, setEvidence] = useState<EvidencePayload | null>(null);
  const [chunk, setChunk] = useState<StatuteChunk | null>(null);
  const [screeningNote, setScreeningNote] = useState<string | null>(null);
  const [daily, setDaily] = useState<DailyRow[]>([]);
  const [events, setEvents] = useState<AuditEvent[]>([]);
  const [running, setRunning] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadAlerts = useCallback((status: string, nextSignal: string, nextQuery: string) => {
    fetchAlerts(status || undefined, nextSignal || undefined, nextQuery || undefined)
      .then((page) => {
        setAlerts(page.items);
        setAlertTotal(page.count);
      })
      .catch((caught: unknown) => setError(caught instanceof Error ? caught.message : "Alert query failed"));
  }, []);

  useEffect(() => {
    fetchHealthDb()
      .then(setHealth)
      .catch((caught: unknown) => setHealthError(caught instanceof Error ? caught.message : "API unreachable"));
    loadAlerts("OPEN", "motif", "");
  }, [loadAlerts]);

  useEffect(() => {
    if (tab !== "analytics") {
      return;
    }
    Promise.all([fetchDaily(), fetchAudit()])
      .then(([dailyPage, auditPage]) => {
        setDaily(dailyPage.items);
        setEvents(auditPage.items);
      })
      .catch((caught: unknown) => setError(caught instanceof Error ? caught.message : "Analytics query failed"));
  }, [tab]);

  const elements = useMemo<ElementDefinition[]>(() => {
    if (!graph) {
      return [];
    }
    const cycle = new Set(graph.cycle_tx_ids);
    const nodes = graph.nodes.map((node) => ({
      data: { id: node.id, label: node.label },
      classes: node.id === selected?.account ? "seed" : "",
    }));
    const edges = graph.edges.map((edge) => ({
      data: { id: edge.tx_id, source: edge.source, target: edge.target, amount: edge.amount },
      classes: cycle.has(edge.tx_id) ? "cycle" : "",
    }));
    return [...nodes, ...edges];
  }, [graph, selected]);

  const onSelectTx = useCallback(
    (txId: string) => {
      setSelectedTx(txId);
      setChunk(null);
      setScreeningNote(null);
      if (!investigation) {
        return;
      }
      fetchEvidence(investigation.investigation_id, txId)
        .then(setEvidence)
        .catch((caught: unknown) => setError(caught instanceof Error ? caught.message : "Evidence query failed"));
    },
    [investigation],
  );

  async function refreshCase(investigationId: string) {
    const [detail, subgraph] = await Promise.all([fetchInvestigation(investigationId), fetchGraph(investigationId)]);
    setInvestigation(detail);
    setGraph(subgraph);
    const claims = detail.draft?.grounds_of_suspicion_gs1 ?? [];
    setGs1(claims.map((claim) => claim.text).join("\n\n"));
  }

  async function onRun() {
    if (!selected) {
      return;
    }
    setRunning(true);
    setError(null);
    setEvidence(null);
    setChunk(null);
    setScreeningNote(null);
    try {
      const opened = await openInvestigation(selected.alert_id);
      const result = await runInvestigation(opened.investigation_id);
      setStages(result.stages ?? []);
      await refreshCase(opened.investigation_id);
      loadAlerts(filter, signal, query);
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : "Investigation failed");
    } finally {
      setRunning(false);
    }
  }

  function onCitation(tag: string) {
    const tx = tag.match(/^\[TX:([^\]]+)\]$/);
    const rule = tag.match(/^\[RULE:([^\]]+)\]$/);
    const hit = tag.match(/^\[OS:([^\]]+)\]$/);
    if (tx) {
      onSelectTx(tx[1]);
      return;
    }
    if (rule) {
      const found = investigation?.chunks?.find((item) => item.chunk_id === rule[1]) ?? null;
      setChunk(found);
      setEvidence(null);
      setScreeningNote(found ? null : `Chunk ${rule[1]} is not in the retrieved set.`);
      return;
    }
    if (hit) {
      const found = investigation?.screening?.hits?.find((item) => item.hit_id === hit[1]);
      setScreeningNote(found ? `${found.hit_id} ${found.caption ?? ""}`.trim() : `Screening hit ${hit[1]}`);
      setEvidence(null);
      setChunk(null);
    }
  }

  async function decide(action: "APPROVE_STR" | "DISMISS_FP") {
    if (!investigation) {
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await submitDecision(investigation.investigation_id, action, gs1, reason);
      await refreshCase(investigation.investigation_id);
      loadAlerts(filter, signal, query);
      if (action === "APPROVE_STR") {
        await downloadExport(investigation.investigation_id, "json");
      }
    } catch (caught: unknown) {
      setError(caught instanceof Error ? caught.message : "Decision failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className="flex min-h-screen flex-col bg-stone-100 text-stone-900">
      <header className="border-b border-stone-300 bg-white px-5 py-3">
        <div className="flex items-baseline justify-between gap-4">
          <div>
            <h1 className="text-lg font-semibold">AML investigation workspace</h1>
            <p className="text-sm text-stone-600">
              Compliance Decision Support Only — Human Sign-Off Required Before Filing.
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
        <div className="mt-2 flex gap-2">
          <button
            type="button"
            onClick={() => setTab("workspace")}
            className={`rounded px-3 py-1 text-sm ${tab === "workspace" ? "bg-stone-900 text-white" : "bg-stone-200"}`}
          >
            Workspace
          </button>
          <button
            type="button"
            onClick={() => setTab("analytics")}
            className={`rounded px-3 py-1 text-sm ${tab === "analytics" ? "bg-stone-900 text-white" : "bg-stone-200"}`}
          >
            Analytics and audit
          </button>
        </div>
      </header>
      {tab === "analytics" ? (
        <AnalyticsAudit daily={daily} events={events} />
      ) : (
        <main className="grid min-h-0 flex-1 grid-cols-1 lg:grid-cols-[280px_minmax(0,1fr)_340px]">
          <AlertQueue
            alerts={alerts}
            total={alertTotal}
            selectedId={selected?.alert_id ?? null}
            filter={filter}
            signal={signal}
            query={query}
            running={running}
            onFilter={(status) => {
              setFilter(status);
              loadAlerts(status, signal, query);
            }}
            onSignal={(nextSignal) => {
              setSignal(nextSignal);
              loadAlerts(filter, nextSignal, query);
            }}
            onQuery={(nextQuery) => {
              setQuery(nextQuery);
              loadAlerts(filter, signal, nextQuery);
            }}
            onSelect={(alert) => {
              setSelected(alert);
              setError(null);
              void fetchLatestInvestigation(alert.alert_id)
                .then((latest) => {
                  if (!latest.investigation_id) {
                    setInvestigation(null);
                    setGraph(null);
                    setStages([]);
                    setGs1("");
                    return null;
                  }
                  return refreshCase(latest.investigation_id);
                })
                .catch((caught: unknown) => setError(caught instanceof Error ? caught.message : "Investigation lookup failed"));
            }}
            onRun={() => void onRun()}
          />
          <section className="flex min-h-80 flex-col bg-stone-50">
            <h2 className="border-b border-stone-200 bg-white px-4 py-2 text-sm font-medium">
              Fund flow
              {graph ? ` · ${graph.nodes.length} nodes` : ""}
              {graph?.truncated ? " · truncated" : ""}
            </h2>
            <div className="min-h-0 flex-1">
              <FundFlowGraph elements={elements} selectedTxId={selectedTx} onSelectTx={onSelectTx} />
            </div>
          </section>
          <StrEditorPanel
            investigation={investigation}
            stages={stages}
            gs1={gs1}
            reason={reason}
            evidence={evidence}
            chunk={chunk}
            screeningNote={screeningNote}
            busy={busy || running}
            error={error}
            onGs1={setGs1}
            onReason={setReason}
            onCitation={onCitation}
            onApprove={() => void decide("APPROVE_STR")}
            onDismiss={() => void decide("DISMISS_FP")}
            onExport={(format) => {
              if (!investigation) {
                return;
              }
              void downloadExport(investigation.investigation_id, format).catch((caught: unknown) => {
                setError(caught instanceof Error ? caught.message : "Export failed");
              });
            }}
          />
        </main>
      )}
    </div>
  );
}

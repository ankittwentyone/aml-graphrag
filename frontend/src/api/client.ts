const baseUrl = import.meta.env.VITE_API_URL ?? "http://127.0.0.1:8000";

export type HealthDb = {
  status: string;
  role: string;
  postgres: string;
  pgvector: string;
};

export type AlertItem = {
  alert_id: string;
  account: string;
  currency: string;
  status: string;
  score: number | null;
  hard_signal: string | null;
  created_at: string;
  entity_name: string | null;
};

export type GraphEdge = {
  tx_id: string;
  source: string;
  target: string;
  amount: string;
  ts: string;
};

export type GraphPayload = {
  nodes: { id: string; label: string }[];
  edges: GraphEdge[];
  cycle_tx_ids: string[];
  truncated: boolean;
  timed_out: boolean;
};

export type StatuteChunk = {
  chunk_id: string;
  source: string;
  section: string | null;
  body: string;
  rrf?: string | number;
};

export type DraftClaim = {
  text: string;
  citations: string[];
};

export type StrDraft = {
  subject_summary: string;
  detected_typology: string;
  grounds_of_suspicion_gs1: DraftClaim[];
  recommended_action: string;
};

export type Investigation = {
  investigation_id: string;
  alert_id: string;
  status: string;
  account: string;
  currency: string;
  score: { score?: number; hard?: string[]; reason?: string; status?: string } | number | null;
  motifs: Record<string, unknown> | null;
  cycles: { cycles?: { tx_ids: string[]; hops: number }[] } | null;
  chunks: StatuteChunk[] | null;
  screening: { status?: string; reason?: string | null; hits?: { hit_id: string; caption?: string }[] } | null;
  draft: StrDraft | null;
  citation_errors: string[] | null;
  llm_calls: number;
};

export type RunResult = {
  investigation_id: string;
  status: string;
  score: { score?: number; reason?: string } | null;
  stages: { node: string; ms: number }[];
  llm_calls: number;
  citation_errors: string[];
};

export type EvidencePayload = {
  transaction: {
    tx_id: string;
    ts: string;
    from_bank: string;
    from_account: string;
    to_bank: string;
    to_account: string;
    amount: string;
    currency: string;
    payment_format: string | null;
  };
  baseline: {
    z_score: number | null;
    mean_prior: string | null;
    n_recent: number;
  };
};

export type DailyRow = {
  day: string;
  currency: string;
  tx_count: number;
  amount_sum: string;
  laundering_count: number;
};

export type AuditEvent = {
  event_id: number;
  investigation_id: string;
  ts: string;
  kind: string;
  payload: Record<string, unknown>;
};

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(`${baseUrl}${path}`);
  if (!response.ok) {
    throw new Error(`${response.status} ${await response.text()}`);
  }
  return response.json() as Promise<T>;
}

async function sendJson<T>(path: string, body?: unknown): Promise<T> {
  const response = await fetch(`${baseUrl}${path}`, {
    method: "POST",
    headers: body ? { "Content-Type": "application/json" } : undefined,
    body: body ? JSON.stringify(body) : undefined,
  });
  if (!response.ok) {
    throw new Error(`${response.status} ${await response.text()}`);
  }
  return response.json() as Promise<T>;
}

export function fetchHealthDb() {
  return getJson<HealthDb>("/health/db");
}

export function fetchAlerts(status?: string, signal?: string, q?: string) {
  const params = new URLSearchParams();
  if (status) params.set("status", status);
  if (signal) params.set("signal", signal);
  if (q) params.set("q", q);
  const query = params.toString();
  return getJson<{ items: AlertItem[]; count: number }>(`/api/alerts${query ? `?${query}` : ""}`);
}

export function fetchLatestInvestigation(alertId: string) {
  return getJson<{ investigation_id: string | null }>(
    `/api/investigations?alert_id=${encodeURIComponent(alertId)}`,
  );
}

export function openInvestigation(alertId: string) {
  return sendJson<{ investigation_id: string; status: string }>("/api/investigations", { alert_id: alertId });
}

export function fetchInvestigation(investigationId: string) {
  return getJson<Investigation>(`/api/investigations/${investigationId}`);
}

export function runInvestigation(investigationId: string) {
  return sendJson<RunResult>(`/api/investigations/${investigationId}/run`);
}

export function fetchGraph(investigationId: string) {
  return getJson<GraphPayload>(`/api/investigations/${investigationId}/graph`);
}

export function fetchEvidence(investigationId: string, txId: string) {
  return getJson<EvidencePayload>(`/api/investigations/${investigationId}/evidence/${encodeURIComponent(txId)}`);
}

export function submitDecision(
  investigationId: string,
  action: "APPROVE_STR" | "DISMISS_FP",
  editedGs1: string,
  reason: string,
) {
  return sendJson<{ status: string }>(`/api/investigations/${investigationId}/decision`, {
    action,
    edited_gs1: editedGs1,
    reason,
  });
}

export async function downloadExport(investigationId: string, format: "json" | "xml") {
  const response = await fetch(`${baseUrl}/api/investigations/${investigationId}/export?format=${format}`);
  if (!response.ok) {
    throw new Error(`${response.status} ${await response.text()}`);
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = `str-${investigationId}.${format}`;
  link.click();
  URL.revokeObjectURL(url);
}

export function fetchDaily() {
  return getJson<{ items: DailyRow[]; count: number }>("/api/analytics/daily");
}

export function fetchAudit(investigationId?: string) {
  const query = investigationId ? `?investigation_id=${encodeURIComponent(investigationId)}` : "";
  return getJson<{ items: AuditEvent[]; count: number }>(`/api/audit/events${query}`);
}

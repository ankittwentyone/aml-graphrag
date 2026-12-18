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
};

async function getJson<T>(path: string): Promise<T> {
  const response = await fetch(`${baseUrl}${path}`);
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`);
  }
  return response.json() as Promise<T>;
}

export function fetchHealthDb() {
  return getJson<HealthDb>("/health/db");
}

export function fetchAlerts() {
  return getJson<{ items: AlertItem[]; count: number }>("/api/alerts");
}

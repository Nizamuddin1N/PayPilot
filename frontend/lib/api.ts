export const API_BASE = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000";

export class SignedOut extends Error {}

export async function staffAccount(action: "login" | "logout" | "me", body?: object) {
  const res = await fetch(`${API_BASE}/api/auth/staff/${action}`, {
    credentials: "include", cache: "no-store",
    method: action === "me" ? "GET" : "POST",
    headers: { "Content-Type": "application/json" },
    body: body ? JSON.stringify(body) : undefined,
  });
  const result = await res.json();
  if (!res.ok) throw new Error(result.detail || "Unable to sign in.");
  return result;
}

export type AuditEvent = {
  id: number;
  event_type: string;
  detail: {
    filters?: { category?: string; max_price_inr?: number; tags?: string[] };
    result_count?: number;
    pitch?: string;
    [key: string]: unknown;
  };
  created_at: string;
};

export type SessionSummary = {
  session_id: string;
  event_count: number;
  last_event_at: string;
};

export async function fetchSessions(): Promise<SessionSummary[]> {
  const res = await fetch(`${API_BASE}/api/audit/sessions`, { cache: "no-store", credentials: "include" });
  if (res.status === 401 || res.status === 403) throw new SignedOut();
  if (!res.ok) throw new Error("failed to load sessions");
  return res.json();
}

export async function fetchAuditTrail(
  sessionId: string
): Promise<{ session_id: string; events: AuditEvent[] }> {
  const res = await fetch(`${API_BASE}/api/audit/${sessionId}`, { cache: "no-store", credentials: "include" });
  if (res.status === 401 || res.status === 403) throw new SignedOut();
  if (!res.ok) throw new Error("failed to load audit trail");
  return res.json();
}

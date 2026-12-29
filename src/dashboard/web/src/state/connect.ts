import { attachKeyboard } from "./keyboard";
import { mockFrameUrl, mockHistory, startMock } from "./mock";
import type { ClientMessage, HistoryMsg } from "../types/messages";
import type { EvaluationResults } from "./evaluation";
import { connectBackend, type Transport } from "./ws";

let current: Transport | null = null;

/** Send a control message to whichever transport is active (backend or mock). */
export function send(msg: ClientMessage) {
  current?.send(msg);
}

const params = () => new URLSearchParams(window.location.search);

/** Mock mode: `?mock=1`, or by default under `npm run dev`. Live backend: `?live=1`, or by default in a build. */
export function isMock(p = params()): boolean {
  return p.has("mock") || (import.meta.env.DEV && !p.has("live"));
}

/** Backend address defaults to the page's host on port 8000; override with `?backend=host:port`. */
function backendHost(p = params()): string {
  // Production uses the same host and port that served the dashboard.
  // The Vite development server connects to Python on port 8000.
  return p.get("backend") ?? (
    import.meta.env.DEV
      ? `${window.location.hostname}:8000`
      : window.location.host
  );
}

export function connect(): { transport: Transport; dispose: () => void } {
  const p = params();
  const protocol = window.location.protocol === "https:" ? "wss" : "ws";

const transport = isMock(p)
  ? startMock(p)
  : connectBackend(`${protocol}://${backendHost(p)}/ws`);
  current = transport;
  const detachKeys = attachKeyboard(transport);
  return {
    transport,
    dispose: () => {
      detachKeys();
      transport.close();
      if (current === transport) current = null;
    },
  };
}

/** MJPEG stream from the backend, or the still mock frame in mock mode. */
export function videoUrl(): string {
  const p = params();
  return isMock(p)
  ? mockFrameUrl(p)
  : `${window.location.protocol}//${backendHost(p)}/video`;
}

/** One user's selection history, from the backend or generated in mock mode. */
export async function fetchHistory(user: string, signal?: AbortSignal): Promise<HistoryMsg> {
  const p = params();
  if (isMock(p)) return mockHistory(user);
  const res = await fetch(`${window.location.protocol}//${backendHost(p)}/api/history?user=${encodeURIComponent(user)}`, { signal });
  if (!res.ok) throw new Error(`History request failed (${res.status})`);
  return (await res.json()) as HistoryMsg;
}

/** Study results from every session log. Mock mode has none: invented numbers could pass for findings. */
export async function fetchEvaluation(signal?: AbortSignal): Promise<EvaluationResults | null> {
  const p = params();
  if (isMock(p)) return null;
  const res = await fetch(`${window.location.protocol}//${backendHost(p)}/api/evaluation`, { signal });
  const body = await res.json().catch(() => null);
  if (!res.ok || !body) throw new Error(body?.detail ?? `Evaluation request failed (${res.status})`);
  return body as EvaluationResults;
}

export type QuestionnaireInfo = {
  entries: { participant: string; condition: string }[];
  participants: string[];
  default_participant: string | null;
};

export type SavedQuestionnaire = { participant: string; condition: string; warnings: string[] };

/** The server refused the answers; `issues` says what to fix. */
export class QuestionnaireRejected extends Error {
  issues: string[];

  constructor(issues: string[]) {
    super(issues.join(" "));
    this.issues = issues;
  }
}

/** Saved questionnaires and the participant IDs seen in the session logs. Mock mode has none. */
export async function fetchQuestionnaires(signal?: AbortSignal): Promise<QuestionnaireInfo | null> {
  const p = params();
  if (isMock(p)) return null;
  const res = await fetch(`${window.location.protocol}//${backendHost(p)}/api/questionnaires`, { signal });
  if (!res.ok) throw new Error(`Questionnaire request failed (${res.status})`);
  return (await res.json()) as QuestionnaireInfo;
}

/** Save one completed questionnaire to questionnaires.csv next to the session logs. */
export async function saveQuestionnaire(answers: Record<string, unknown>): Promise<SavedQuestionnaire> {
  const p = params();
  if (isMock(p)) throw new QuestionnaireRejected(["Questionnaires are saved by the live backend, not in mock mode."]);
  const res = await fetch(`${window.location.protocol}//${backendHost(p)}/api/questionnaires`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(answers),
  });
  if (res.ok) return (await res.json()) as SavedQuestionnaire;
  const detail = (await res.json().catch(() => null))?.detail;
  const list: unknown[] = Array.isArray(detail) ? detail : [detail];
  const issues = list
    .filter((item) => item != null)
    .map((item) => (typeof item === "string" ? item : ((item as { msg?: string }).msg ?? JSON.stringify(item))));
  throw new QuestionnaireRejected(issues.length ? issues : [`The server answered ${res.status}.`]);
}

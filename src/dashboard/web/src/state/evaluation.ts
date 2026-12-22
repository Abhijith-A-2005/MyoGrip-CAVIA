/** Shape of `GET /api/evaluation` (docs/interfaces.md section 9) and the page's number logic. */

export type MetricValue = { n: number; mean: number | null; sd: number | null };
export type MetricUnit = "number" | "percent";
export type SeriesMetric = "commands" | "selection_time_s";

export type ParticipantRow = { participant: string; condition: string } & Record<SeriesMetric, number | null>;
export type AdaptationRow = { trial_index: number; n: number } & Record<SeriesMetric, number | null>;

export type EvaluationResults = {
  data_available: boolean;
  conditions: Record<string, { available: boolean; metrics: Record<string, MetricValue> }>;
  participants: ParticipantRow[];
  adaptation: AdaptationRow[];
  quality?: { questionnaire_issues?: string[] };
};

/** What to fix in the typed-in answers, so a blank score is never a mystery. */
export function questionnaireNote(issues: string[] | undefined): string | null {
  if (!issues?.length) return null;
  const more = issues.length > 1 ? ` (and ${issues.length - 1} more)` : "";
  return `Check questionnaires.csv: ${issues[0]}${more}`;
}

/** Mean ± SD. Rates arrive as 0-1 and are shown in percent, spread included. */
export function formatMetric(metric: MetricValue | undefined, unit: MetricUnit): string {
  if (!metric || metric.n === 0 || metric.mean == null) return "--";
  const show = (v: number) => (unit === "percent" ? (v * 100).toFixed(0) : v.toFixed(1));
  const mean = unit === "percent" ? `${show(metric.mean)}%` : show(metric.mean);
  return metric.sd == null ? mean : `${mean} ± ${show(metric.sd)}`;
}

/** Round axis maximum (1, 2 or 5 times a power of ten) at or above every value. */
export function axisTop(values: number[]): number {
  const max = Math.max(0, ...values);
  if (max === 0) return 1;
  const power = 10 ** Math.floor(Math.log10(max));
  return [1, 2, 5, 10].map((step) => Number((step * power).toPrecision(1))).find((top) => top >= max) ?? max;
}

type Runs = { trial: number; trial_active: boolean; rest: number; rest_active: boolean };

/** Changes only when a trial or rest window ends. */
export function finishedRuns(s: Runs | null): string {
  if (!s) return "0/0";
  return `${s.trial - Number(s.trial_active)}/${s.rest - Number(s.rest_active)}`;
}

export const CONDITIONS = ["C1_MANUAL", "C2_STATIC", "C3_ADAPTIVE"];

/** Commands per condition for each participant who did at least two, in C1-C2-C3 order. */
export function pairedCommands(rows: ParticipantRow[]): [string, { condition: string; value: number }[]][] {
  const groups = new Map<string, { condition: string; value: number }[]>();
  for (const condition of CONDITIONS) {
    for (const r of rows) {
      if (r.condition !== condition || r.commands == null) continue;
      groups.set(r.participant, [...(groups.get(r.participant) ?? []), { condition, value: r.commands }]);
    }
  }
  return [...groups].filter(([, points]) => points.length > 1);
}

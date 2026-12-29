import { Header } from "./components/Header";
import { Panel } from "./components/Panel";
import type { Condition } from "./types/messages";
import { useEffect, useState } from "react";
import { AdaptationChart, ConditionChart, PairedChart } from "./components/EvaluationCharts";
import { fetchEvaluation, fetchQuestionnaires } from "./state/connect";
import type { QuestionnaireInfo, SavedQuestionnaire } from "./state/connect";
import { finishedRuns, formatMetric, pairedCommands, questionnaireNote, type EvaluationResults, type MetricUnit } from "./state/evaluation";
import { useDashboard } from "./state/store";
import { QuestionnaireDialog } from "./QuestionnaireDialog";
import "./EvaluationPage.css";

const CONDITIONS: Condition[] = ["C1_MANUAL", "C2_STATIC", "C3_ADAPTIVE"];
const SHORT: Record<Condition, string> = { C1_MANUAL: "Manual", C2_STATIC: "Static", C3_ADAPTIVE: "Adaptive" };
type Metric = { name: string; how: string; key: string; unit: MetricUnit };

const METRICS: Metric[] = [
  { name: "EMG commands", how: "Gestures from menu shown to confirm", key: "commands", unit: "number" },
  { name: "Selection time", how: "Seconds, menu shown to confirming long flex", key: "selection_time_s", unit: "number" },
  { name: "Incorrect selections", how: "Confirmed grip differs from the task", key: "incorrect_rate", unit: "percent" },
  { name: "First-option acceptance", how: "Top item confirmed with no navigation", key: "first_option_acceptance_rate", unit: "percent" },
  { name: "Grasp success", how: "Marked by the experimenter per trial", key: "grasp_success_rate", unit: "percent" },
  { name: "False activations", how: "Gestures per minute of instructed rest", key: "false_activations_per_min", unit: "number" },
];

const QUESTIONNAIRES: Metric[] = [
  { name: "Workload", how: "NASA-TLX, raw", key: "raw_tlx", unit: "number" },
  { name: "Perceived control", how: "Likert, 7 points", key: "control_score", unit: "number" },
  { name: "Confidence", how: "Likert, 7 points", key: "confidence_score", unit: "number" },
  { name: "Ease of use", how: "System Usability Scale", key: "sus_score", unit: "number" },
];

function ResultTable({
  rows,
  results,
}: {
  rows: Metric[];
  results: EvaluationResults | null;
}) {
  return (
    <table className="rt">
      <thead>
        <tr>
          <th scope="col" className="rt-name">
            <span className="sr-only">Measure</span>
          </th>
          {CONDITIONS.map((c) => (
            <th key={c} scope="col" className="rt-cond" data-cond={c}>
              <span className="rt-swatch" />
              {SHORT[c]}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r) => (
          <tr key={r.name}>
            <th scope="row" className="rt-name">
              <span className="rt-metric">{r.name}</span>
              <span className="rt-how">{r.how}</span>
            </th>
            {CONDITIONS.map((c) => {
              const condition = results?.conditions[c];
              const text = formatMetric(condition?.available ? condition.metrics[r.key] : undefined, r.unit);
              return (
                <td key={c} className="rt-cell num" data-value={text !== "--" || undefined}>
                  {text}
                </td>
              );
            })}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

/** Faint dashed sketches, shown until a figure has data. */
type Figure = { title: string; sketch: React.ReactNode; ready: (r: EvaluationResults) => boolean; chart: (r: EvaluationResults) => React.ReactNode };

const FIGURES: Figure[] = [
  {
    title: "Selection time by condition",
    ready: (r) => r.participants.some((p) => p.selection_time_s != null),
    chart: (r) => <ConditionChart rows={r.participants} metric="selection_time_s" unit="s" />,
    sketch: (
      <>
        {[40, 120, 200].map((x, i) => (
          <g key={x}>
            <line x1={x + 20} y1={18 + i * 6} x2={x + 20} y2={92 - i * 4} />
            <rect x={x} y={34 + i * 8} width="40" height={34 - i * 4} rx="3" />
          </g>
        ))}
      </>
    ),
  },
  {
    title: "EMG commands by condition",
    ready: (r) => r.participants.some((p) => p.commands != null),
    chart: (r) => <ConditionChart rows={r.participants} metric="commands" unit="commands" />,
    sketch: (
      <>
        {[
          [40, 22],
          [120, 46],
          [200, 64],
        ].map(([x, y]) => (
          <rect key={x} x={x} y={y} width="40" height={100 - y} rx="3" />
        ))}
      </>
    ),
  },
  {
    title: "Per-participant comparison",
    ready: (r) => pairedCommands(r.participants).length > 0,
    chart: (r) => <PairedChart rows={r.participants} />,
    sketch: (
      <>
        {[30, 70, 110, 150, 190, 230].map((x, i) => (
          <g key={x}>
            <line x1={x} y1={30 + (i % 3) * 8} x2={x} y2={70 - (i % 2) * 10} />
            <circle cx={x} cy={30 + (i % 3) * 8} r="4" />
            <circle cx={x} cy={70 - (i % 2) * 10} r="4" />
          </g>
        ))}
      </>
    ),
  },
  {
    title: "Adaptation over trials",
    ready: (r) => r.adaptation.length > 1,
    chart: (r) => <AdaptationChart rows={r.adaptation} />,
    sketch: <polyline points="10,24 50,40 90,52 130,66 170,72 210,78 250,80" />,
  },
];

function Ghost({ title, sketch }: Pick<Figure, "title" | "sketch">) {
  return (
    <figure className="ghost">
      <svg viewBox="0 -46 260 150" aria-hidden>
        <line className="ghost-axis" x1="4" y1="100" x2="256" y2="100" />
        <g className="ghost-marks">{sketch}</g>
      </svg>
      <figcaption>
        <span className="ghost-title">{title}</span>
        <span className="ghost-wait">Awaiting trials</span>
      </figcaption>
    </figure>
  );
}

export function EvaluationPage() {
  const [results, setResults] = useState<EvaluationResults | null>(null);
  const [error, setError] = useState<string | null>(null);
  const finished = useDashboard((s) => finishedRuns(s.session));
  const link = useDashboard((s) => s.link);
  const note = questionnaireNote(results?.quality?.questionnaire_issues);
  const [info, setInfo] = useState<QuestionnaireInfo | null>(null);
  const [formOpen, setFormOpen] = useState(false);
  const [saved, setSaved] = useState<SavedQuestionnaire | null>(null);
  const [saves, setSaves] = useState(0);

  // The backend's numbers change only when a trial or rest ends, so that is when to ask again.
  useEffect(() => {
    const abort = new AbortController();
    fetchEvaluation(abort.signal)
      .then((data) => {
        setResults(data);
        setError(null);
      })
      .catch((err: unknown) => {
        if (!abort.signal.aborted) setError(err instanceof Error ? err.message : "Could not load the results");
      });
    return () => abort.abort();
  }, [finished, link, saves]);

  // Who is already saved and which participant IDs exist, for the questionnaire form.
  useEffect(() => {
    const abort = new AbortController();
    fetchQuestionnaires(abort.signal)
      .then(setInfo)
      .catch(() => undefined);
    return () => abort.abort();
  }, [link, saves]);

  return (
    <div className="eval">
      <Header />

      <section className="eval-hero">
        <div>
          <h2 className="eval-title">Evaluation</h2>
          <p className="eval-lede" role="status">
            {error ?? (results?.data_available
              ? "Mean and spread across participants, computed from every session log in this folder. Practice and excluded trials are left out."
              : "Results appear here after the first measured trial. Every number is computed from the session logs, so it can be recomputed and checked.")}
          </p>
        </div>
        <blockquote className="eval-question">
          <p>
            Can preference-ranked, confidence-adaptive grip menus reduce EMG command burden and selection time
            without increasing incorrect choices or reducing perceived control?
          </p>
          <cite>Research question</cite>
        </blockquote>
      </section>

      <div className="eval-grid">
        <Panel area="eval-metrics" title="Interaction metrics" subtitle="Mean and standard deviation per condition">
          <ResultTable rows={METRICS} results={results} />
        </Panel>
        <Panel area="eval-questionnaires" title="Questionnaires" subtitle="After each condition block">
          <div className="qd-bar">
            <button type="button" className="qd-open" onClick={() => setFormOpen(true)}>
              Enter questionnaire
            </button>
            <p className="qd-saved" role="status">
              {saved ? `Saved for ${saved.participant}.` : ""}
            </p>
          </div>
          <ResultTable rows={QUESTIONNAIRES} results={results} />
          {note && <p className="eval-note" role="status">{note}</p>}
          {saved?.warnings.map((warning) => (
            <p key={warning} className="eval-note">{warning}</p>
          ))}
        </Panel>
        <Panel area="eval-analysis" title="Analysis" subtitle="Figures for the report">
          <div className="ghosts">
            {FIGURES.map((f) =>
              results && f.ready(results) ? (
                <figure key={f.title} className="ghost">
                  <span className="ghost-title">{f.title}</span>
                  {f.chart(results)}
                </figure>
              ) : (
                <Ghost key={f.title} title={f.title} sketch={f.sketch} />
              ),
            )}
          </div>
        </Panel>
      </div>

      {formOpen && (
        <QuestionnaireDialog
          info={info}
          onClose={() => setFormOpen(false)}
          onSaved={(result) => {
            setSaved(result);
            setSaves((count) => count + 1);
          }}
        />
      )}
    </div>
  );
}

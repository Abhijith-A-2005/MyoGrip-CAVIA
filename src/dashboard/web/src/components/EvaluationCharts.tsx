import { useState, type ReactNode } from "react";
import { axisTop, CONDITIONS, pairedCommands, type AdaptationRow, type ParticipantRow, type SeriesMetric } from "../state/evaluation";
import "./EvaluationCharts.css";

const SHORT: Record<string, string> = { C1_MANUAL: "Manual", C2_STATIC: "Static", C3_ADAPTIVE: "Adaptive" };

// Plot box inside the 260 x 150 viewBox.
const LEFT = 30;
const RIGHT = 252;
const TOP = 12;
const BASE = 126;

const columnX = (condition: string) => LEFT + ((CONDITIONS.indexOf(condition) + 0.5) * (RIGHT - LEFT)) / 3;
const mean = (values: number[]) => values.reduce((a, b) => a + b, 0) / values.length;

type Readout = (text: string | null) => void;

/** Axis from zero, plus a line below the plot that reads out the hovered or focused mark. */
function Plot({ values, label, rest, children }: {
  values: number[];
  label: string;
  rest: string;
  children: (y: (v: number) => number, read: Readout) => ReactNode;
}) {
  const [text, setText] = useState<string | null>(null);
  const top = axisTop(values);
  const y = (v: number) => BASE - (v / top) * (BASE - TOP);
  return (
    <>
      <svg className="ec" viewBox="0 0 260 150" role="group" aria-label={label}>
        {[0, top / 2, top].map((tick) => (
          <g key={tick}>
            <line className="ec-grid" x1={LEFT} x2={RIGHT} y1={y(tick)} y2={y(tick)} />
            <text className="ec-tick" x={LEFT - 6} y={y(tick) + 4} textAnchor="end">{Number(tick.toPrecision(2))}</text>
          </g>
        ))}
        {children(y, setText)}
      </svg>
      <span className="ghost-wait">{text ?? rest}</span>
    </>
  );
}

/** A mark with a hit area larger than itself, readable by pointer and keyboard. */
function Mark({ x, y, text, read, children }: { x: number; y: number; text: string; read: Readout; children: ReactNode }) {
  return (
    <g
      className="ec-mark"
      tabIndex={0}
      role="img"
      aria-label={text}
      onPointerEnter={() => read(text)}
      onPointerLeave={() => read(null)}
      onFocus={() => read(text)}
      onBlur={() => read(null)}
    >
      <circle cx={x} cy={y} r="12" fill="transparent" />
      {children}
    </g>
  );
}

function ConditionNames() {
  return CONDITIONS.map((c) => (
    <text key={c} className="ec-name" x={columnX(c)} y={BASE + 17} textAnchor="middle">{SHORT[c]}</text>
  ));
}

/** One dot per participant and a bar at the mean, per condition. */
export function ConditionChart({ rows, metric, unit }: { rows: ParticipantRow[]; metric: SeriesMetric; unit: string }) {
  const points = rows.flatMap((r) => (r[metric] == null ? [] : [{ ...r, value: r[metric] }]));
  return (
    <Plot values={points.map((p) => p.value)} label={`${unit} per condition`} rest={`${unit === "s" ? "Seconds" : "Gestures"}. Dot: participant, bar: mean`}>
      {(y, read) => (
        <>
          <ConditionNames />
          {CONDITIONS.map((c) => {
            const own = points.filter((p) => p.condition === c);
            if (own.length === 0) return null;
            const average = mean(own.map((p) => p.value));
            return (
              <g key={c} data-cond={c}>
                <line className="ec-mean" x1={columnX(c) - 24} x2={columnX(c) + 24} y1={y(average)} y2={y(average)} />
                {own.map((p, i) => {
                  const x = columnX(c) + (own.length > 1 ? (i / (own.length - 1) - 0.5) * 32 : 0);
                  return (
                    <Mark key={p.participant} x={x} y={y(p.value)} read={read}
                      text={`${p.value.toFixed(1)} ${unit} · ${p.participant}, ${SHORT[c]} (mean ${average.toFixed(1)})`}>
                      <circle className="ec-dot" cx={x} cy={y(p.value)} r="4" />
                    </Mark>
                  );
                })}
              </g>
            );
          })}
        </>
      )}
    </Plot>
  );
}

/** One line per participant across the conditions they did (EMG commands). */
export function PairedChart({ rows }: { rows: ParticipantRow[] }) {
  const lines = pairedCommands(rows);
  return (
    <Plot values={lines.flatMap(([, points]) => points.map((p) => p.value))} label="EMG commands per participant"
      rest="EMG commands, one line per participant">
      {(y, read) => (
        <>
          <ConditionNames />
          {lines.map(([participant, points]) => (
            <g key={participant} className="ec-person">
              <polyline className="ec-line" points={points.map((p) => `${columnX(p.condition)},${y(p.value)}`).join(" ")} />
              {points.map((p) => (
                <g key={p.condition} data-cond={p.condition}>
                  <Mark x={columnX(p.condition)} y={y(p.value)} read={read}
                    text={`${participant}: ${points.map((q) => `${SHORT[q.condition]} ${q.value.toFixed(1)}`).join(", ")}`}>
                    <circle className="ec-dot" cx={columnX(p.condition)} cy={y(p.value)} r="4" />
                  </Mark>
                </g>
              ))}
            </g>
          ))}
        </>
      )}
    </Plot>
  );
}

/** Mean EMG commands at each measured Adaptive trial. */
export function AdaptationChart({ rows }: { rows: AdaptationRow[] }) {
  const points = rows.flatMap((r) => (r.commands == null ? [] : [{ ...r, value: r.commands }]));
  const last = Math.max(2, ...points.map((p) => p.trial_index));
  const x = (index: number) => LEFT + 8 + ((index - 1) / (last - 1)) * (RIGHT - LEFT - 16);
  return (
    <Plot values={points.map((p) => p.value)} label="EMG commands per Adaptive trial" rest="Mean EMG commands, Adaptive only">
      {(y, read) => (
        <g data-cond="C3_ADAPTIVE">
          {[1, last].map((index) => (
            <text key={index} className="ec-name" x={x(index)} y={BASE + 17} textAnchor={index === 1 ? "start" : "end"}>
              Trial {index}
            </text>
          ))}
          <polyline className="ec-line" points={points.map((p) => `${x(p.trial_index)},${y(p.value)}`).join(" ")} />
          {points.map((p) => (
            <Mark key={p.trial_index} x={x(p.trial_index)} y={y(p.value)} read={read}
              text={`${p.value.toFixed(1)} commands · trial ${p.trial_index} (n = ${p.n})`}>
              <circle className="ec-dot" cx={x(p.trial_index)} cy={y(p.value)} r={points.length > 12 ? 3 : 4} />
            </Mark>
          ))}
        </g>
      )}
    </Plot>
  );
}

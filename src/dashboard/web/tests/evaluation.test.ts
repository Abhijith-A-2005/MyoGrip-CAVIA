import assert from "node:assert/strict";
import { axisTop, finishedRuns, formatMetric, pairedCommands, questionnaireNote } from "../src/state/evaluation.ts";

// Rates arrive as 0-1: the mean and its spread are both shown in percent.
assert.equal(formatMetric({ n: 4, mean: 0.8, sd: 0.1 }, "percent"), "80% ± 10");
assert.equal(formatMetric({ n: 1, mean: 0.25, sd: null }, "percent"), "25%");
assert.equal(formatMetric({ n: 4, mean: 3.456, sd: 0.5 }, "number"), "3.5 ± 0.5");
// No data is never shown as zero, and a real zero is never shown as no data.
assert.equal(formatMetric(undefined, "number"), "--");
assert.equal(formatMetric({ n: 0, mean: null, sd: null }, "percent"), "--");
assert.equal(formatMetric({ n: 2, mean: 0, sd: 0 }, "number"), "0.0 ± 0.0");

// Axes start at zero and end on a round number at or above the data.
assert.deepEqual([0.4, 1, 3.2, 7, 12, 41].map((v) => axisTop([v])), [0.5, 1, 5, 10, 20, 50]);
assert.equal(axisTop([]), 1);

// A running trial or rest does not count as finished, so it does not trigger a reload.
const session = { trial: 3, trial_active: true, rest: 1, rest_active: false };
assert.equal(finishedRuns(session), "2/1");
assert.equal(finishedRuns({ ...session, trial_active: false }), "3/1");
assert.equal(finishedRuns(null), "0/0");

// Paired lines need two conditions from the same person, in study order whatever the row order.
const row = (participant: string, condition: string, commands: number | null) => ({ participant, condition, commands, selection_time_s: 1 });
assert.deepEqual(pairedCommands([row("P01", "C3_ADAPTIVE", 1), row("P02", "C1_MANUAL", 4), row("P01", "C1_MANUAL", 3), row("P02", "C2_STATIC", null)]),
  [["P01", [{ condition: "C1_MANUAL", value: 3 }, { condition: "C3_ADAPTIVE", value: 1 }]]]);

// A problem in the typed-in answers is shown, and the rest are counted.
assert.equal(questionnaireNote(undefined), null);
assert.equal(questionnaireNote([]), null);
assert.equal(questionnaireNote(["row 2: missing sus_1"]), "Check questionnaires.csv: row 2: missing sus_1");
assert.equal(questionnaireNote(["a", "b", "c"]), "Check questionnaires.csv: a (and 2 more)");
console.log("Metric formatting, chart axes and reload trigger passed");

// Wording follows docs/questionnaire_form.md. The NASA-TLX prompts are the standard NASA-TLX questions.

export type LikertItem = { key: string; text: string };
export type TlxItem = { key: string; label: string; prompt: string; low: string; high: string };

export const CONDITION_OPTIONS = [
  { value: "C1_MANUAL", label: "Manual" },
  { value: "C2_STATIC", label: "Static" },
  { value: "C3_ADAPTIVE", label: "Adaptive" },
] as const;

export const TLX: TlxItem[] = [
  { key: "tlx_mental", label: "Mental demand", prompt: "How mentally demanding was the task?", low: "Very low", high: "Very high" },
  { key: "tlx_physical", label: "Physical demand", prompt: "How physically demanding was the task?", low: "Very low", high: "Very high" },
  { key: "tlx_temporal", label: "Temporal demand", prompt: "How hurried or rushed was the pace of the task?", low: "Very low", high: "Very high" },
  { key: "tlx_performance", label: "Performance", prompt: "How successful were you in accomplishing what you were asked to do?", low: "Perfect", high: "Failure" },
  { key: "tlx_effort", label: "Effort", prompt: "How hard did you have to work to accomplish your level of performance?", low: "Very low", high: "Very high" },
  { key: "tlx_frustration", label: "Frustration", prompt: "How insecure, discouraged, irritated, stressed and annoyed were you?", low: "Very low", high: "Very high" },
];

const SUS_TEXT = [
  "I think that I would like to use this system frequently.",
  "I found the system unnecessarily complex.",
  "I thought the system was easy to use.",
  "I think that I would need the support of a technical person to be able to use this system.",
  "I found the various functions in this system were well integrated.",
  "I thought there was too much inconsistency in this system.",
  "I would imagine that most people would learn to use this system very quickly.",
  "I found the system very cumbersome to use.",
  "I felt very confident using the system.",
  "I needed to learn a lot of things before I could get going with this system.",
];
export const SUS: LikertItem[] = SUS_TEXT.map((text, i) => ({ key: `sus_${i + 1}`, text }));

export const CONTROL: LikertItem[] = [
  "I felt in control of which grip the hand used.",
  "The system never chose a grip I did not intend.",
  "I could easily override the suggestions when I wanted something else.",
  "The suggestions felt like help, not like decisions made for me.",
].map((text, i) => ({ key: `control_${i + 1}`, text }));

export const CONFIDENCE: LikertItem[] = [
  "I was confident the grip I confirmed was the right one.",
  "I trusted the system's suggestions.",
  "I would feel confident using this system for daily tasks.",
].map((text, i) => ({ key: `confidence_${i + 1}`, text }));

export const TOTAL_QUESTIONS = TLX.length + SUS.length + CONTROL.length + CONFIDENCE.length;

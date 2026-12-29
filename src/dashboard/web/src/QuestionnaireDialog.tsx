import { useEffect, useRef, useState } from "react";
import type { ChangeEvent, FormEvent, PointerEvent } from "react";
import { QuestionnaireRejected, saveQuestionnaire } from "./state/connect";
import type { QuestionnaireInfo, SavedQuestionnaire } from "./state/connect";
import { CONDITION_OPTIONS, CONFIDENCE, CONTROL, SUS, TLX, TOTAL_QUESTIONS } from "./questionnaireItems";
import type { LikertItem } from "./questionnaireItems";
import "./QuestionnaireDialog.css";

type Answers = Record<string, number>;

function Scale({
  item, min, max, value, onPick,
}: {
  item: LikertItem;
  min: number;
  max: number;
  value: number | undefined;
  onPick: (key: string, value: number) => void;
}) {
  const options: number[] = [];
  for (let n = min; n <= max; n += 1) options.push(n);
  return (
    <fieldset className="qd-item">
      <legend>{item.text}</legend>
      <div className="qd-scale">
        {options.map((n) => (
          <label key={n} className={value === n ? "qd-pick qd-pick-on" : "qd-pick"}>
            <input type="radio" name={item.key} value={n} checked={value === n} onChange={() => onPick(item.key, n)} />
            <span>{n}</span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}

export function QuestionnaireDialog({
  info, onClose, onSaved,
}: {
  info: QuestionnaireInfo | null;
  onClose: () => void;
  onSaved: (saved: SavedQuestionnaire) => void;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [participant, setParticipant] = useState(info?.default_participant ?? "");
  const [condition, setCondition] = useState("C3_ADAPTIVE");
  const [answers, setAnswers] = useState<Answers>({});
  const [busy, setBusy] = useState(false);
  const [errors, setErrors] = useState<string[]>([]);

  useEffect(() => {
    const element = dialog.current;
    if (element && !element.open) element.showModal();
  }, []);

  const pick = (key: string, value: number) => setAnswers((prev) => ({ ...prev, [key]: value }));
  const answered = Object.keys(answers).length;
  const id = participant.trim();
  const alreadySaved = info?.entries.some((e) => e.participant === id && e.condition === condition) ?? false;
  const ready = id !== "" && answered === TOTAL_QUESTIONS && !alreadySaved && !busy;

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    if (!ready) return;
    setBusy(true);
    setErrors([]);
    try {
      onSaved(await saveQuestionnaire({ participant: id, condition, ...answers }));
      dialog.current?.close();
    } catch (err) {
      setErrors(err instanceof QuestionnaireRejected ? err.issues : ["Could not reach the server. Check that it is still running."]);
    } finally {
      setBusy(false);
    }
  };

  return (
    <dialog ref={dialog} className="qd" aria-labelledby="qd-title" onClose={onClose}>
      <form className="qd-form" onSubmit={submit}>
        <header className="qd-head">
          <h2 id="qd-title">Questionnaire</h2>
          <p>Fill this in once for each condition the participant has finished. Use their anonymous ID.</p>
        </header>

        <div className="qd-who">
          <label>
            <span>Participant ID</span>
            <input list="qd-participants" value={participant} onChange={(e: ChangeEvent<HTMLInputElement>) => setParticipant(e.target.value)}
              autoComplete="off" maxLength={64} required />
            <datalist id="qd-participants">
              {(info?.participants ?? []).map((name) => <option key={name} value={name} />)}
            </datalist>
          </label>
          <label>
            <span>Condition</span>
            <select value={condition} onChange={(e: ChangeEvent<HTMLSelectElement>) => setCondition(e.target.value)}>
              {CONDITION_OPTIONS.map((c) => <option key={c.value} value={c.value}>{c.label}</option>)}
            </select>
          </label>
        </div>
        <p className="qd-hint">The ID must match the one used in the dashboard exactly, including capitals.</p>
        {alreadySaved && (
          <p className="qd-problem" role="alert">
            {id} already has a questionnaire for this condition. To correct it, edit the saved file.
          </p>
        )}

        <section className="qd-section">
          <h3>Workload (NASA-TLX)</h3>
          <p className="qd-hint">Rate each scale from 0 to 100 in steps of 5. For Performance, 0 is perfect and 100 is failure.</p>
          {TLX.map((item) => {
            const value = answers[item.key];
            return (
              <div className="qd-item" key={item.key}>
                <label htmlFor={item.key}>
                  <span className="qd-tlx-name">{item.label}</span>
                  <span className="qd-tlx-prompt">{item.prompt}</span>
                </label>
                <div className="qd-slider">
                  <span>{item.low}</span>
                  <input id={item.key} type="range" min={0} max={100} step={5} value={value ?? 50}
                    className={value === undefined ? "qd-unrated" : undefined}
                    onChange={(e: ChangeEvent<HTMLInputElement>) => pick(item.key, Number(e.target.value))}
                    onPointerUp={(e: PointerEvent<HTMLInputElement>) => pick(item.key, Number(e.currentTarget.value))} />
                  <span>{item.high}</span>
                  <output htmlFor={item.key}>{value === undefined ? "Not rated" : value}</output>
                </div>
              </div>
            );
          })}
        </section>

        <section className="qd-section">
          <h3>System usability (SUS)</h3>
          <p className="qd-hint">1 is strongly disagree and 5 is strongly agree.</p>
          {SUS.map((item) => <Scale key={item.key} item={item} min={1} max={5} value={answers[item.key]} onPick={pick} />)}
        </section>

        <section className="qd-section">
          <h3>Perceived control</h3>
          <p className="qd-hint">1 is strongly disagree and 7 is strongly agree.</p>
          {CONTROL.map((item) => <Scale key={item.key} item={item} min={1} max={7} value={answers[item.key]} onPick={pick} />)}
        </section>

        <section className="qd-section">
          <h3>Confidence</h3>
          <p className="qd-hint">1 is strongly disagree and 7 is strongly agree.</p>
          {CONFIDENCE.map((item) => <Scale key={item.key} item={item} min={1} max={7} value={answers[item.key]} onPick={pick} />)}
        </section>

        {errors.length > 0 && (
          <ul className="qd-problem" role="alert">
            {errors.map((text) => <li key={text}>{text}</li>)}
          </ul>
        )}

        <footer className="qd-foot">
          <span className="qd-count" role="status">{answered} of {TOTAL_QUESTIONS} answered</span>
          <button type="button" className="qd-cancel" onClick={() => dialog.current?.close()}>Cancel</button>
          <button type="submit" className="qd-save" disabled={!ready}>{busy ? "Saving..." : "Save questionnaire"}</button>
        </footer>
      </form>
    </dialog>
  );
}

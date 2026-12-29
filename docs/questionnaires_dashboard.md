# Entering questionnaires in the dashboard

The Evaluation page has an "Enter questionnaire" button. It asks for the participant ID and the condition,
then NASA-TLX (6 scales, 0 to 100 in steps of 5), SUS (10 items, 1 to 5), perceived control (4 items,
1 to 7) and confidence (3 items, 1 to 7). Every answer is required.

Answers are checked with the evaluation package's own scoring and appended to `questionnaires.csv` in the
`--log-dir` folder (default `data/arbitration/sessions`), with the columns of
`docs/questionnaires_template.csv`. That is the file the Evaluation page already reads, so the scores
appear as soon as one is saved. The folder is git-ignored; do not commit participant answers.

- The participant ID must match the ID used in the trials exactly, capitals included. The form suggests
  the IDs found in the session logs and warns after saving when none matches.
- A participant and condition can be saved once. To correct an entry, edit the CSV.
- Scores appear once that participant also has a recorded, non-practice trial in the same condition.
- The open end-of-study questions in `docs/questionnaire_form.md` (ranking the conditions and so on) have no
  column in the evaluation, so the form does not ask them.
- Saving needs the `eval` packages (`pip install -e ".[eval]"`); without them the form reports that.

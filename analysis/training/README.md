# PoE training

Run from the repository root in the project environment. Install the optional
training dependencies with `python -m pip install -r requirements-training.txt`.
The desktop inference path uses only the Python standard library.

## Windows tracker experiment

The tracker loads [abb-minute-1.0](minute_activity.json) locally. Its separate
[held-out evaluation](minute_evaluation.json) covers the public
[ABB Visual Studio interaction logs](https://abb-iss.github.io/DeveloperInteractionLogs/).
See Damevski et al., *Mining Sequences of Developer Interactions in Visual
Studio for Usage Smells* and Snipes et al., *Experiences Gamifying Developer
Adoption of Practices and Tools*. The input is edit timing. The target is
whether separate navigation or debugging commands occur in at least three
of six ten-second intervals within a minute. This is a research proxy for
sustained IDE activity. ABB provides no human versus agent ground truth.

To reproduce from the repository root with the training dependencies installed

```powershell
python -m analysis.training.fetch_minutes
python -m analysis.training.train_minutes
```

The downloader checks the Git blob IDs of the 145 CSVs in the pinned
snapshot and caches only per-minute edit masks and navigation bin counts.
Training includes 98,795 eligible minutes from 102 developers. Another
22 developers supply 22,917 minutes for sigmoid calibration. The test set
has 17,780 minutes from 21 other developers. The standalone predictor is
checked against scikit-learn on every held-out example.

The test ROC AUC was 0.627. Brier loss was 0.2114 compared with 0.2204
for the training prevalence predictor and 0.2109 before calibration. The
calibration step slightly worsened held-out Brier loss. Ten-bin expected
calibration error was 0.0265. All predictions exceeded 0.5, so accuracy
at that cutoff merely matched the 67.31% majority class. A diagnostic cutoff
from the calibration set gave macro F1 of 0.580. Neither cutoff drives
tracker decisions.

In PoE we use file writes in place of IDE edit commands. This transfer
has not been validated. Complete one-minute windows count back from stop,
discarding any partial minute at the beginning. At least two distinct
write seconds are required per eligible window. The report shows the
mean of eligible probabilities and their count. It is not a probability
of human input, agent use, or productive work. Automation flags, incomplete
or synthetic sessions and missing models suppress this output.

The [Crowd-Code release](https://pdoom.org/crowd_code_2.html) describes
different attribution capabilities in versions 1 and 2. [SWE-chat](https://github.com/SALT-NLP/SWE-chat)
requires access approval and describes agent interactions and code
contributions. Neither supplies a validated mapping from this tracker's
write timestamps to author identity. Do not combine unrelated human and
agent recording sources as if differences in instrumentation were labels.

## Earlier ten-minute activity experiment

The experimental [ABB activity model](abb_activity.json) estimates sustained
IDE interaction from edit timing. [Evaluation results](abb_evaluation.json)
include two comparisons, class metrics and developer-level uncertainty.
This binary experiment is separate from the three-class model used for
session reports. No CSV labels are needed for this experiment.

To analyze a completed local recording from the repository root, run

```powershell
python -m analysis.activity_proxy "$HOME/.poe/sessions/<session-id>.jsonl"
```

This reads only the local session and prints a summary. It leaves reports
and blockchain submissions unchanged. It uses file creation and modification
times as an approximation of IDE edit commands. Autosave, generated files,
builds, reading and planning can all weaken that approximation. No changes
in a window means no estimate. Neither a low estimate nor missing evidence
establishes idleness. Do not use this estimate to rank individuals.

### Method and reproducibility

The source is [ABB's Visual Studio interaction logs](https://abb-iss.github.io/DeveloperInteractionLogs/),
specifically the 145 developer CSVs in [this snapshot](https://github.com/abb-iss/DeveloperInteractionLogs/tree/66ec72511c4ea55f2184b058b77d220f1769d772).
See Damevski et al., *Mining Sequences of Developer Interactions in Visual
Studio for Usage Smells* and Snipes et al., *Experiences Gamifying Developer
Adoption of Practices and Tools*, cited on the dataset page.

1. Partition each developer's events into non-overlapping ten-minute clock
   intervals. Keep intervals with at least one selected edit command. Collapse
   edits within a second. Include both interval edges when measuring gaps.
2. Use separate navigation and debugging actions as a weak label. Five or
   more distinct minutes with these signals count as sustained interaction.
   Fewer minutes mean limited evidence. The two command lists in
   [fetch_abb.py](fetch_abb.py) are disjoint. These actions can co-occur,
   so this measures association within a window, not future behavior.
3. Split whole developers with seed 42. Fit the scaler and balanced logistic
   regression on training developers only. Choose regularization, developer
   weighting and the decision threshold by validation macro F1. Calculate
   test intervals from 2,000 bootstrap samples of held-out developers.
4. Compare with a validation-tuned count threshold and a projection of the
   original PoE baseline. For the latter, map each edit second to one file
   modification plus two bookends per window. The baseline predicts active
   from eight modifications onward. This comparison uses a different target
   from PoE's original task and cannot establish accuracy on Windows recordings.

Reproduce the model and evaluation locally with

```powershell
python -m analysis.training.fetch_abb
python -m analysis.training.train_abb
```

The first command downloads about 351 MB once. Only aggregate counts and gap
statistics are cached by source file under the ignored `abb_cache` directory.
The second command runs single-threaded. The exported model contains no raw
events or developer IDs.

## Real sessions

Use the app's original `<uuid>.jsonl` files in `~/.poe/sessions`. Create
`labels.csv` with a `session_id,label` header and one independently reviewed
label for each session. Use the UUID without the file extension.

| Label | Evidence |
| --- | --- |
| `likely_human_driven_activity` | Engaged work, including AI-assisted work |
| `possible_automation` | Known repetitive automation |
| `inconclusive` | Short, incomplete or ambiguous recording |

Avoid deriving labels from existing model predictions. The classifier cannot
establish identity, authorship or the value of work. Keep raw events, labels
and aggregate session records private.

```powershell
python analysis/training/collect_training_data.py --labels-file labels.csv
python analysis/training/validate_training_data.py --input analysis/training/training_data.jsonl
python analysis/training/train_model.py --input analysis/training/training_data.jsonl --seed 42 --model-version logistic-trained-1.0
python analysis/training/evaluate_model.py --weights analysis/training/model_weights.json --scaler analysis/training/scaler_params.json --test-data analysis/training/training_data.jsonl
```

Training defaults replace the model files under `analysis/training` and
`analysis/model_metadata.json`. Restart the app to load new weights. For a
staged run, redirect all four output paths as in the demo below.

Feature version 2.0 has 19 entries in `analysis.features.feature_vector`.
Splits are approximately 70/15/15 within each class, with at least one
session per class per split. Three per class is the technical minimum.
Use substantially more independent sessions for a meaningful estimate.
Evaluation selects the exact held-out records by fingerprint and fails if
any are missing or changed. The main metrics include PoE's inconclusive
rules. The raw classifier metrics describe the model before those rules.

## Reproducible synthetic check

These fixtures have scenario labels so that training exercises all three
outputs. Every synthetic session must still receive an inconclusive report
with zero confidence. Demo metrics cannot estimate real performance.

```powershell
$d = 'analysis/training/demo'
python -m analysis.training.generate_demo
python analysis/training/collect_training_data.py --sessions-dir "$d/sessions" --labels-file "$d/labels.csv" --output "$d/training_data.jsonl" --include-synthetic
python analysis/training/validate_training_data.py --input "$d/training_data.jsonl"
python analysis/training/train_model.py --input "$d/training_data.jsonl" --weights-out "$d/model_weights.json" --scaler-out "$d/scaler_params.json" --metadata-out "$d/model_metadata.json" --eval-out "$d/evaluation_metrics.json" --model-version logistic-demo-1.0 --seed 42
python analysis/training/evaluate_model.py --weights "$d/model_weights.json" --scaler "$d/scaler_params.json" --test-data "$d/training_data.jsonl" --report-out "$d/evaluation_report.json"
```

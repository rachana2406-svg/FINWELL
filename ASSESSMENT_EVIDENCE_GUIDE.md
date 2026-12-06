# Program Outcome Evidence Guide

This guide maps the current project artifacts to the program outcomes and identifies evidence that the software cannot provide by itself. It is an evidence index for the student and evaluator, not a claim that every outcome has been achieved. The evaluator determines the final outcome ratings.

## PO1 — Engineering Knowledge

**Application evidence:** The project implements a frozen LightGBM prediction pipeline, a fixed live decision threshold, feature validation and engineering, offline comparisons of Logistic Regression, calibrated linear SVM, Decision Tree, and two Random Forest configurations, plus precision–recall and threshold-cost analysis. See `MODEL_FREEZE.md`, `backend/model_config.py`, `evaluate_classifier_comparison.py`, and `CLASSIFIER_COMPARISON_NOTE.md`.

**Evidence still needed:** The student should explain the selected metrics, preprocessing, feature engineering, calibration, class imbalance, and why the offline candidates are not the live model. Be ready to justify assumptions mathematically.

## PO2 — Problem Analysis

**Application evidence:** The system distinguishes missed defaults from false alarms, shows an explicit cost matrix, compares thresholds, and separates application workflow statuses from actual repayment outcomes.

**Evidence still needed:** The current cost scenarios are hypothetical and not stakeholder-approved. The student should document the NBFC stakeholder’s actual objective, constraints, and approved cost assumptions before presenting any threshold as a business choice. No approval should be claimed until obtained.

## PO3 — Design and Development of Solutions

**Application evidence:** The app provides a FastAPI/MySQL backend, a vanilla JavaScript SPA, application and prediction workflows, audit records, model provenance, status-reason tracking, and human-review language. Prediction generation does not set final application status.

**Evidence still needed:** Record usability feedback from intended users and explain how feedback changed the design. Do not claim that a local academic prototype has been accepted for operational NBFC use.

## PO4 — Conduct Investigations of Complex Problems

**Application evidence:** Reproducible candidate evaluation artifacts document a disjoint training, validation, and held-out split; saved classifier metrics; threshold curves; cost scenarios; and exploratory subgroup diagnostics with small-group suppression. See `evaluate_classifier_comparison.py`, `evaluate_classifier_holdout.py`, `CLASSIFIER_COMPARISON_NOTE.md`, and `CLASSIFIER_COMPARISON_HOLDOUT_NOTE.md`.

**Evidence still needed:** Explain the experiment design, uncertainty and limitations, and why held-out results do not prove future NBFC performance. The project has no verified repayment outcomes from its live database and no external validation on NBFC data. Do not report simulated costs as realized savings.

## PO5 — Engineering Tool Usage

**Application evidence:** The project uses FastAPI, MySQL, SQLAlchemy, Alembic, scikit-learn pipelines, a frozen model integrity/runtime guard, HTML/CSS/vanilla JavaScript, and automated validation. The documentation distinguishes SQLite checks from live MySQL checks and records runtime limitations.

**Evidence still needed:** Describe why each tool was selected, which limitations were encountered, and how the student verified the final runtime and MySQL migration. Keep the actual command output or test report with the submission.

## PO6 — The Engineer and the World

**Application evidence:** The Analytics view now describes population mismatch, human review, subgroup-diagnostic limits, privacy/legal review needs, hypothetical economic assumptions, and the absence of measured environmental impact.

**Evidence still needed:** Obtain qualified review of social and lending impacts; investigate representation and disparate effects on appropriate, sufficiently supported data; document accessibility and environmental/resource measurements. The present subgroup analysis is exploratory and is not a fairness assessment or certification. Energy, compute, storage, and emissions have not been measured.

## PO7 — Ethics

**Application evidence:** The project includes authenticated role controls, CSRF protection, audit logging, validation, small-group suppression, data-minimizing audit details, and clear statements that the app is not for lending decisions.

**Evidence still needed:** A security feature set does not establish legal compliance or ethical suitability. The student and responsible organization must document data provenance, consent or other lawful basis where applicable, access/retention policy, privacy review, security review, explainability expectations, and qualified legal review before any real customer use. No compliance certification is claimed here.

## PO8 — Individual and Collaborative Team Work

**Application evidence:** The software does not establish who collaborated or what each person contributed.

**Student evidence to attach:** Complete the contribution record below with the actual team and review it with the members. Do not assign work retrospectively without confirmation.

| Team member | Actual contribution | Artifact or evidence | Reviewer/member confirmation |
|---|---|---|---|
| Fill in | Fill in | Fill in | Fill in |
| Fill in | Fill in | Fill in | Fill in |
| Fill in | Fill in | Fill in | Fill in |

## PO9 — Communication

**Application evidence:** The SPA includes plain-language explanations, a guided Analytics narrative, a glossary, methodology disclosures, and this evidence index.

**Student evidence to attach:** Final technical report, architecture/data-flow diagram, presentation slides, and a short demo script. Explain live predictions versus offline candidates, the threshold/cost assumptions, and the prototype limitations consistently. The app cannot demonstrate oral presentation skill by itself.

## PO10 — Project Management and Finance

**Application evidence:** The offline analysis makes the trade-off between missed-default and false-alarm costs explicit, and the project has reproducible scripts, migrations, tests, and release packaging tools.

**Evidence still needed:** Provide the actual project schedule, milestones, responsibilities, risks, time/cost estimate, and change record. Obtain stakeholder approval before presenting hypothetical cost assumptions as a financial decision. The simulated dataset-unit costs are not an NBFC budget or realized financial result.

## PO11 — Life-Long Learning

**Application evidence:** The project records technical constraints and limitations, including the frozen model, runtime compatibility, independent holdout protocol, and lack of MySQL evidence where applicable. Iterative code history alone does not establish the student’s learning outcome.

**Student evidence to attach:** A brief reflection that names a specific technical challenge, sources consulted, alternatives considered, what changed in the student’s understanding, and what they would investigate next. Include citations to the references actually used.

## Submission Readiness Checklist

- [ ] Student verifies that each cited artifact exists in the final submitted project and can explain it.
- [ ] Actual team contribution and confirmation records are complete (PO8).
- [ ] Report, architecture diagram, presentation, and demo script are prepared (PO9).
- [ ] Project plan, milestones, risks, and cost estimate are documented (PO10).
- [ ] Reflection and references are complete (PO11).
- [ ] Any stakeholder cost approval is recorded accurately; otherwise assumptions remain labeled hypothetical.
- [ ] Any legal, privacy, fairness, accessibility, or environmental claim has supporting review or measurement; otherwise it is explicitly marked unverified.
- [ ] No public deployment or publication is made without the project owner’s approval.


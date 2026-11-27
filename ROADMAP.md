# Roadmap

runboard is a **dashboard and working environment for machine-learning training runs**: start them on this
computer, Kaggle, a machine over SSH or a SLURM cluster, follow them live, queue, compare and edit them, and see the
results in one place. Pre-registered experiments (hypotheses decided with confidence intervals, a locked plan, paper
output) are an optional part for projects that need them.

Principles that do not change:

1. **Everything is a readable file** in the project folder and goes into git. No hidden database, no account.
2. **No hidden code.** Templates (and, later, AI help) write ordinary files anyone can read.
3. **Local first.** No server, account or subscription.
4. **For pre-registered projects:** a lock is a lock (every later change is a recorded deviation), and the test split
   is sealed (it never goes to the cloud, and every use of it is written down).

Stages RB-0 to RB-9 were planned around pre-registration; their design is in [docs/design-v2.md](docs/design-v2.md).

| Stage | What | Release |
|---|---|---|
| **RB-0** · groundwork ✓ | `plan.yaml` (manifest v2) with migration, plan and manifest editable from the dashboard, page script in separate files, CI on Linux, macOS and Windows | 0.2 |
| **RB-1** · pre-registration core ✓ | hypotheses with machine-checked criteria, the evaluation format with a shared resampling plan, verdicts (*supported*, *refuted*, *indistinguishable*) with confidence intervals, seed groups, the lock record, deviations, the test ledger | 0.2 |
| **RB-2** · code templates ✓ | split and leakage check, evaluation, conversion, packaging and subsets, speed; tracked templates that never overwrite a file you changed | 0.2 |
| **RB-3** · research wizard ✓ | questions → hypotheses → data pipeline → experiment designs (domain transfer, data-size curve, architecture, ablation, seeds) → protocol → lock | 0.2 |
| **RB-4** · code in the dashboard ✓ | view and edit the project's code (this computer only), smoke test before a run uses cloud quota | 0.2 |
| **RB-5** · provenance and paper output ✓ | per-run commit, data and template fingerprints; LaTeX/Markdown tables (figures still to come), methods and deviations sections, a reproducibility checklist, a registered-report page, an archive for Zenodo | 0.2 |
| **RB-6** · where research computes ✓ | SSH and SLURM backends; full Linux and macOS support | 0.2 |
| **RB-7** · AI help (optional) | a script from a description, written only after the diff is approved, saved with its prompt | later |
| **RB-8** · first contact ✓ | `runboard demo`: a five-minute pre-registered study on any CPU; the step-by-step tutorial with screenshots | 0.2 |
| **RB-9** · PyPI ✓ | published as `runboard-ml` (the name `runboard` is taken); a version tag tests, builds and publishes it through trusted publishing (RELEASING.md) | 0.2 |
| **RB-10** · the dashboard ✓ | dark by default with a theme switch, one colour system, a forest plot and bootstrap histograms of the verdicts, seed plots, per-class panels, a run timeline and the Kaggle week, the study's steps, quick search, comparing runs; a review of the whole project and its security fix | 0.3 |
| **RB-11** · on real machines ✓ | SSH and SLURM tested against a real sshd and a one-node SLURM cluster with accounting in a container, on every change (it found two SLURM bugs); start with the computer on Linux (systemd, tested under real systemd) and macOS (launchd, checked with `plutil`) as on Windows; Windows notifications when a run ends or fails, with no page open | 0.4 |
| **RB-12** · a wizard that says what it does ✓ | every step says what is decided in it; each kind of project lists what it does, does not do and needs; designs show their runs live, models from a list; your own script shows its command, how to follow it and where the score comes from; every file to be written is listed with its purpose (the part on projects that are not YOLO moved to RB-13) | 0.4 |
| **RB-13** · any training code ✓ | a chart for every metric a run reports, under its own name; every run told its output folder (`rb.out()`, `rb.report()`) on every backend; any CSV of curves read without a column map; a pre-registered experiment around your own code (your evaluation writes with `rb.write_samples`) | 0.4 |
| **RB-14** · a setup that reads the project | the scan reads packages, splits, the same frames prepared several ways, existing plans and git; the wizard fills its defaults from it and has a design for preparations; it writes the resampling plans and `.gitignore`; a readiness list before the lock; the lock covers the training script; job logs read like a terminal; unused Kaggle datasets listed (DEVELOPMENT_PLAN_RB14.md) | 0.5 |
| later | a documentation site, `CITATION.cff`; for pre-registered projects, training seeds inside the interval, a correction for several hypotheses, equivalence margins and a lock stamped outside the computer | — |

Not planned: a hosted service, accounts, multi-user lab features (unless real users ask for them).

Reference project: Ground2Air-LWIR, a thermal-detection study whose fourteen Kaggle runs were managed with runboard.
On its held-out test, the pre-registration part reproduces the study's own numbers exactly (10 of 10 comparisons: both
sides' intervals and the paired differences, to two decimals). With the rule the study was pre-registered on
(non-overlapping separate intervals, `protocol: {rule: separate}`), runboard also gives its verdicts, 10 of 10; with
the default paired rule four of them differ (`scripts/12_runboard_check.py` in that study).

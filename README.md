# KineticMechanismBench

KineticMechanismBench is a benchmark for proactive experimental design in kinetic mechanism identification. Given a hidden kinetic mechanism and simulated time-course observations, an experimental-design method selects the next experimental condition, the oracle generates data, and the fitter ranks candidate mechanisms by likelihood.

This repository contains the benchmark code, COPASI model files, sampled kinetic-constant instances, archived experiment outputs used for the paper, and scripts for reproducing the main analyses and figures.

## Repository Structure

```text
bench/
  config.py                  # Shared benchmark configuration
  environment.py             # Propose-observe-fit loop environment
  evaluation.py              # Experiment logging and accuracy metrics
  models/                    # COPASI mechanism files M1-M20
  oracle/                    # Kinetic-constant sampling and kinetic oracle
  fitters/                   # CMA-ES based mechanism fitting
  proposers/                 # LLM and baseline experimental-design methods
  judge/                     # LLM-as-a-judge rubric evaluation

ground_truths_200_samples_v2/
  M*_ground_truth_*.json     # Sampled kinetic constants used in the paper

results/
  *.tar                      # Archived experiment outputs used for paper figures

plotting_scripts/
  neurips/                   # Paper figure generation scripts
  proposal_metrics.py        # Shared proposal-space metrics
  styling.py                 # Shared plotting style
```

Top-level entry points:

```text
generate_ground_truths.py    # Sample kinetic constants for benchmark instances
run_experiment.py            # Run design/oracle/fitter experiments
judge_reasoning_traces.py    # Run LLM-as-a-judge scoring
human_judge_reasoning_traces.py
```

## Environment Setup

The code was developed for Python 3.11.

```bash
conda create -n kineticmechanismbench python=3.11
conda activate kineticmechanismbench
pip install poetry
poetry env use "$(which python)"
poetry install --no-root
```

All commands below should be run from the repository root with `poetry run`.

For LLM-based experimental-design methods and judge reruns, create a local `.env` file:

```text
OPENROUTER_API_KEY=your_openrouter_api_key
WANDB_API_KEY=your_wandb_or_weave_api_key
```

`OPENROUTER_API_KEY` is required for the LLM method and LLM-as-a-judge reruns. `WANDB_API_KEY` is required only when Weights & Biases Weave logging is enabled. Add `--no-weave` to `run_experiment.py` commands to disable Weave logging entirely; this mode does not require a Weave/W&B account and was used for local offline verification. Baseline methods do not call LLM APIs.

## Data and Results

The sampled kinetic constants used for the benchmark instances in the paper are included in:

```text
ground_truths_200_samples_v2/
```

The archived experiment outputs used to generate the paper figures are included as tar files in:

```text
results/
```

These archives are used directly by the NeurIPS plotting scripts. They are included because exact LLM reruns depend on external API availability, provider routing, and model versioning.

LLM-as-a-judge outputs are included under:

```text
bench/judge/runs/
bench/judge/human_runs/
```

The human-annotation files use anonymized annotator labels.

## Main Experiment Commands

Sample kinetic constants for benchmark instances:

```bash
poetry run python generate_ground_truths.py \
  --models M1 M2 M3 M4 M5 M6 M7 M8 M9 M10 M11 M12 M13 M14 M15 M16 M17 M18 M19 M20 \
  --num-ground-truths 10 \
  --jobs 4
```

Run the Maximin LHS baseline on all included kinetic-constant samples:

```bash
poetry run python run_experiment.py \
  --mode sample-parallel \
  --jobs 8 \
  --steps 5 \
  --gt-dir ground_truths_200_samples_v2 \
  --proposer maximin-lhs \
  --no-weave
```

Run the Bayes baseline:

```bash
poetry run python run_experiment.py \
  --mode sample-parallel \
  --jobs 8 \
  --steps 5 \
  --gt-dir ground_truths_200_samples_v2 \
  --proposer bayes \
  --no-weave
```

Run the EIG Reference baseline:

```bash
poetry run python run_experiment.py \
  --mode sample-parallel \
  --jobs 8 \
  --steps 5 \
  --gt-dir ground_truths_200_samples_v2 \
  --proposer map-eig \
  --no-weave
```

Run an LLM experimental-design method:

```bash
poetry run python run_experiment.py \
  --mode sample-parallel \
  --jobs 8 \
  --steps 5 \
  --gt-dir ground_truths_200_samples_v2 \
  --proposer agent \
  --proposer-model gemini-3.1-pro \
  --feedback-mode nll \
  --agent-prompt-variant standard \
  --no-weave
```

## Reproduce Paper Figures

The NeurIPS figure scripts read the archived runs in `results/` and write outputs to `plotting_scripts/neurips/imgs_for_paper/`.

Main accuracy results from the archived runs:

| Method | Accuracy at iteration 5 | 95% CI |
| --- | ---: | ---: |
| Gemini 3.1 Pro | 0.610 | [0.540, 0.680] |
| Gemini 2.5 Pro | 0.575 | [0.505, 0.645] |
| Claude 4.7 Opus | 0.520 | [0.450, 0.590] |
| DeepSeek V3.2 | 0.470 | [0.405, 0.540] |
| GPT-5.4 | 0.470 | [0.400, 0.535] |
| Maximin LHS baseline | 0.465 | [0.395, 0.535] |
| Claude 4.5 Haiku | 0.435 | [0.370, 0.505] |
| Mistral Large 3 | 0.430 | [0.360, 0.500] |
| Bayes baseline | 0.425 | [0.355, 0.490] |
| Llama 4 Maverick | 0.425 | [0.355, 0.495] |
| GPT-4o | 0.420 | [0.355, 0.490] |
| Qwen3-32B | 0.395 | [0.330, 0.465] |

Figure reproduction commands:

| Output figure | Command |
| --- | --- |
| `plotting_scripts/neurips/imgs_for_paper/baseline_accuracy_entropy_comparison.png` | `poetry run python plotting_scripts/neurips/baseline_accuracy_entropy_comparison.py` |
| `plotting_scripts/neurips/imgs_for_paper/model_accuracy_at_iteration5.png` | `poetry run python plotting_scripts/neurips/model_accuracy_at_iteration5.py` |
| `plotting_scripts/neurips/imgs_for_paper/judge_rubric_scores_by_model.png` | `poetry run python plotting_scripts/neurips/judge_rubric_scores_by_model.py` |
| `plotting_scripts/neurips/imgs_for_paper/judge_score_accuracy_scatter.png` | `poetry run python plotting_scripts/neurips/judge_score_accuracy_scatter.py` |

## Judge Evaluation

Create a balanced judge manifest:

```bash
poetry run python bench/judge/create_manifest.py \
  --gt-dir ground_truths_200_samples_v2 \
  --sample-indices 0 1 \
  --iterations 3 \
  --tag-label 20260417_031934.tar "Gemini 3.1 Pro with Mechanism Info" \
  --output bench/judge/manifests/example_manifest.csv
```

Run automated judge scoring from a manifest:

```bash
poetry run python judge_reasoning_traces.py \
  --manifest bench/judge/manifests/example_manifest.csv \
  --output-dir bench/judge/runs/example_judge_run \
  --judge-model gpt-5.4
```

The archived judge outputs used by the paper are already included, so the paper judge figures can be regenerated without rerunning the judge API calls.

## Notes on Reproducibility

Baseline reruns are deterministic up to numerical optimizer and platform differences. LLM method and LLM-as-a-judge reruns require external model APIs and may vary if providers update or reroute models. For this reason, the repository includes the archived experiment outputs and judge result CSVs used for the reported paper figures.

## License

This repository is released under the Creative Commons Attribution 4.0 International license (`CC-BY-4.0`). See `LICENSE` for details.

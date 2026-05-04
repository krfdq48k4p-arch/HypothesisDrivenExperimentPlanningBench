from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from bench.judge.prompts import build_judge_prompt
from bench.judge.rubrics import RUBRIC_ORDER
from bench.judge.runner import JudgeBackendConfig, run_judge_with_retries
from bench.judge.schema import JudgeResult, TraceRecord
from bench.judge.trace_fetch import fetch_trace_record


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Fetch reasoning traces from Weave and prepare rubric-level judge prompts/results."
    )
    parser.add_argument(
        "--manifest",
        type=str,
        required=True,
        help=(
            "CSV manifest describing which traces to judge. Required columns: "
            "tag,sample_id,iteration. Optional: model_label"
        ),
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        required=True,
        help="Directory to write fetched traces, prompts, and score tables.",
    )
    parser.add_argument(
        "--rubrics",
        nargs="+",
        default=RUBRIC_ORDER,
        help=f"Rubric keys to score. Default: {' '.join(RUBRIC_ORDER)}",
    )
    parser.add_argument(
        "--dump-prompts-only",
        action="store_true",
        help="Fetch traces and save prompts without calling any judge model.",
    )
    parser.add_argument(
        "--judge-model",
        type=str,
        default="gpt-5.4",
        help=(
            "Exact judge model name to use once API execution is implemented. "
            "For now this is stored in metadata only."
        ),
    )
    return parser.parse_args()


def read_manifest(path: str) -> List[Dict[str, str]]:
    with open(path, "r", newline="") as f:
        reader = csv.DictReader(f)
        rows = list(reader)

    required = {"tag", "sample_id", "iteration"}
    missing = required.difference(reader.fieldnames or [])
    if missing:
        raise ValueError(f"Manifest is missing required columns: {sorted(missing)}")
    return rows


def ensure_output_layout(output_dir: str) -> Dict[str, Path]:
    base = Path(output_dir)
    traces_dir = base / "traces"
    prompts_dir = base / "prompts"
    results_dir = base / "results"
    traces_dir.mkdir(parents=True, exist_ok=True)
    prompts_dir.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    return {
        "base": base,
        "traces": traces_dir,
        "prompts": prompts_dir,
        "results": results_dir,
    }


def trace_slug(row: Dict[str, str]) -> str:
    tag = row["tag"].replace("/", "_")
    sample_id = row["sample_id"]
    iteration = row["iteration"]
    return f"{tag}__{sample_id}__iter{iteration}"


def save_trace_record(record: TraceRecord, out_path: Path) -> None:
    with open(out_path, "w") as f:
        json.dump(record.to_dict(), f, indent=2, ensure_ascii=False)


def save_prompt_dump(prompt_payload: Dict[str, str], out_path: Path) -> None:
    with open(out_path, "w") as f:
        json.dump(prompt_payload, f, indent=2, ensure_ascii=False)


def save_results_jsonl(results: Iterable[JudgeResult], out_path: Path) -> None:
    with open(out_path, "w") as f:
        for result in results:
            f.write(json.dumps(result.__dict__, ensure_ascii=False) + "\n")


def save_results_csv(results: Iterable[JudgeResult], out_path: Path) -> None:
    rows = [result.to_row() for result in results]
    if not rows:
        return
    fieldnames = list(rows[0].keys())
    with open(out_path, "w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def append_result_jsonl(result: JudgeResult, out_path: Path) -> None:
    with open(out_path, "a") as f:
        f.write(json.dumps(result.__dict__, ensure_ascii=False) + "\n")


def append_result_csv(result: JudgeResult, out_path: Path) -> None:
    row = result.to_row()
    file_exists = out_path.exists()
    with open(out_path, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if not file_exists:
            writer.writeheader()
        writer.writerow(row)


def main() -> None:
    args = parse_args()
    rows = read_manifest(args.manifest)
    layout = ensure_output_layout(args.output_dir)
    backend_config = JudgeBackendConfig(judge_model=args.judge_model)

    shutil.copyfile(args.manifest, layout["base"] / "manifest.csv")
    with open(layout["base"] / "run_config.json", "w") as f:
        json.dump(
            {
                "judge_model": backend_config.judge_model,
                "rubrics": args.rubrics,
                "dump_prompts_only": args.dump_prompts_only,
            },
            f,
            indent=2,
        )

    jsonl_path = layout["results"] / "judge_results.jsonl"
    csv_path = layout["results"] / "judge_results.csv"
    if not args.dump_prompts_only:
        for path in (jsonl_path, csv_path):
            if path.exists():
                path.unlink()

    for row in rows:
        record = fetch_trace_record(
            tag=row["tag"],
            sample_id=row["sample_id"],
            iteration=int(row["iteration"]),
            model_label=row.get("model_label"),
        )
        slug = trace_slug(row)

        save_trace_record(record, layout["traces"] / f"{slug}.json")

        for rubric_key in args.rubrics:
            prompt_parts = build_judge_prompt(
                rubric_key=rubric_key,
                trace_payload=record.to_prompt_payload(),
            )
            save_prompt_dump(
                {
                    "system_prompt": prompt_parts.system_prompt,
                    "user_prompt": prompt_parts.user_prompt,
                },
                layout["prompts"] / f"{slug}__{rubric_key}.json",
            )

            if args.dump_prompts_only:
                continue

            result = run_judge_with_retries(
                trace_record=record,
                rubric_key=rubric_key,
                backend_config=backend_config,
            )
            append_result_jsonl(result, jsonl_path)
            append_result_csv(result, csv_path)


if __name__ == "__main__":
    main()

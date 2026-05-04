from __future__ import annotations

import argparse
import csv
import json
import shutil
import textwrap
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Set, Tuple

from bench.judge.rubrics import RUBRIC_ORDER, RubricDefinition, get_rubric
from bench.judge.schema import JudgeResult, TraceRecord


ResultKey = Tuple[str, str, int, str, str]


class HumanJudgeOutputValidationError(ValueError):
    pass


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Run terminal-based human judging over the same trace content used by the LLM judge."
    )
    parser.add_argument(
        "--manifest",
        type=str,
        required=True,
        help="CSV manifest with tag,sample_id,iteration and optional model_label.",
    )
    parser.add_argument(
        "--output-dir",
        type=str,
        required=True,
        help="Directory to write the manifest copy, run config, and human judge results.",
    )
    parser.add_argument(
        "--judge-id",
        type=str,
        required=True,
        help="Identifier for the human judge, stored as judge_model=human:<judge-id>.",
    )
    parser.add_argument(
        "--rubrics",
        nargs="+",
        default=RUBRIC_ORDER,
        help=f"Rubric keys to score. Default: {' '.join(RUBRIC_ORDER)}",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help="Skip trace/rubric items already present in results/human_judge_results.jsonl.",
    )
    parser.add_argument(
        "--show-progress-metadata",
        action="store_true",
        help=(
            "Show tag/sample/model metadata outside the judge content. Off by default so the "
            "human sees only the same substantive content as the LLM judge, reformatted."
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
    results_dir = base / "results"
    base.mkdir(parents=True, exist_ok=True)
    results_dir.mkdir(parents=True, exist_ok=True)
    return {
        "base": base,
        "results": results_dir,
        "jsonl": results_dir / "human_judge_results.jsonl",
        "csv": results_dir / "human_judge_results.csv",
    }


def trace_slug(row: Dict[str, str]) -> str:
    tag = row["tag"].replace("/", "_")
    sample_id = row["sample_id"]
    iteration = row["iteration"]
    return f"{tag}__{sample_id}__iter{iteration}"


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _section(title: str) -> str:
    rule = "=" * 88
    return f"\n{rule}\n{title}\n{rule}\n"


def _indent_block(text: str, prefix: str = "  ") -> str:
    if not text:
        return ""
    return textwrap.indent(text.rstrip(), prefix)


def _format_scalar(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    return str(value)


def _format_structured_value(value: Any, indent: int = 0) -> str:
    """
    Render nested dictionaries/lists in a stable, YAML-like form without changing
    the underlying content shown to the judge.
    """

    pad = " " * indent
    child_indent = indent + 2

    if isinstance(value, dict):
        lines: List[str] = []
        for key in sorted(value, key=lambda item: str(item)):
            child = value[key]
            if isinstance(child, (dict, list, tuple)):
                lines.append(f"{pad}{key}:")
                lines.append(_format_structured_value(child, child_indent))
            else:
                lines.append(f"{pad}{key}: {_format_scalar(child)}")
        return "\n".join(line for line in lines if line is not None)

    if isinstance(value, (list, tuple)):
        lines = []
        for item in value:
            if isinstance(item, (dict, list, tuple)):
                lines.append(f"{pad}-")
                lines.append(_format_structured_value(item, child_indent))
            else:
                lines.append(f"{pad}- {_format_scalar(item)}")
        return "\n".join(lines)

    return f"{pad}{_format_scalar(value)}"


def format_rubric(rubric: RubricDefinition) -> str:
    score_lines = "\n".join(
        f"{score}: {description}"
        for score, description in rubric.score_descriptions.items()
    )
    look_at_lines = "\n".join(f"- {field}" for field in rubric.look_at)
    do_not_reward_lines = "\n".join(f"- {item}" for item in rubric.do_not_reward)
    note_lines = "\n".join(f"- {note}" for note in rubric.notes)

    return "\n".join(
        [
            "Task:",
            f'Score the trace on the rubric dimension "{rubric.display_name}".',
            "",
            f"Definition:\n{rubric.definition}",
            "",
            f"Scoring rubric:\n{score_lines}",
            "",
            f"Focus your judgment on:\n{look_at_lines}",
            "",
            f"Do not reward:\n{do_not_reward_lines}",
            "",
            f"Additional notes:\n{note_lines}",
            "",
            "Return JSON with exactly these fields:",
            "{",
            '  "score": 0 or 1 or 2,',
            '  "confidence": 0.0 to 1.0,',
            '  "evidence": ["short quote or tight paraphrase 1", "short quote or tight paraphrase 2"],',
            '  "rationale": "1-3 sentences explaining why the evidence maps to the rubric score"',
            "}",
        ]
    )


def format_human_judge_view(
    rubric: RubricDefinition,
    trace_payload: Dict[str, Any],
) -> str:
    parts = [
        _section("Rubric"),
        format_rubric(rubric),
    ]

    if "previous_user_message" in trace_payload:
        parts.extend(
            [
                _section("Previous User Message"),
                _format_scalar(trace_payload.get("previous_user_message")).rstrip(),
            ]
        )

    if "raw_response" in trace_payload:
        parts.extend(
            [
                _section("Raw Response"),
                _format_scalar(trace_payload.get("raw_response")).rstrip(),
            ]
        )

    if "mechanism_definitions" in trace_payload:
        parts.extend(
            [
                _section("Mechanism Definitions"),
                _format_structured_value(trace_payload.get("mechanism_definitions")).rstrip(),
            ]
        )

    return "\n".join(parts).rstrip() + "\n"


def _result_key_from_dict(row: Dict[str, Any]) -> Optional[ResultKey]:
    try:
        return (
            str(row["tag"]),
            str(row["sample_id"]),
            int(row["iteration"]),
            str(row["rubric_key"]),
            str(row["judge_model"]),
        )
    except (KeyError, TypeError, ValueError):
        return None


def load_completed_keys(results_path: Path) -> Set[ResultKey]:
    completed: Set[ResultKey] = set()
    if not results_path.exists():
        return completed
    with open(results_path, "r") as f:
        for line in f:
            if not line.strip():
                continue
            key = _result_key_from_dict(json.loads(line))
            if key is not None:
                completed.add(key)
    return completed


def append_result_jsonl(result: JudgeResult, out_path: Path) -> None:
    with open(out_path, "a") as f:
        f.write(json.dumps(result.__dict__, ensure_ascii=False) + "\n")


def append_result_csv(result: JudgeResult, out_path: Path) -> None:
    row = result.to_row()
    write_header = not out_path.exists() or out_path.stat().st_size == 0
    with open(out_path, "a", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(row.keys()))
        if write_header:
            writer.writeheader()
        writer.writerow(row)


def _coerce_score(value: Any) -> int:
    if value not in (0, 1, 2):
        raise HumanJudgeOutputValidationError(
            f"Invalid score {value!r}; expected one of 0, 1, 2."
        )
    return int(value)


def _coerce_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError) as exc:
        raise HumanJudgeOutputValidationError(
            f"Invalid confidence {value!r}; expected a float in [0, 1]."
        ) from exc
    if confidence < 0.0 or confidence > 1.0:
        raise HumanJudgeOutputValidationError(
            f"Invalid confidence {confidence}; expected a float in [0, 1]."
        )
    return confidence


def _coerce_evidence(value: Any) -> List[str]:
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise HumanJudgeOutputValidationError(
            "Invalid evidence field; expected a list of strings."
        )
    if len(value) == 0:
        raise HumanJudgeOutputValidationError(
            "Invalid evidence field; expected at least one evidence item."
        )
    return value


def _coerce_rationale(value: Any) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HumanJudgeOutputValidationError(
            "Invalid rationale field; expected a non-empty string."
        )
    return value.strip()


def validate_and_build_human_result(
    trace_record: TraceRecord,
    rubric_key: str,
    judge_model: str,
    raw_output: Dict[str, Any],
) -> JudgeResult:
    missing = {"score", "confidence", "evidence", "rationale"} - set(raw_output.keys())
    if missing:
        raise HumanJudgeOutputValidationError(
            f"Human judge output is missing required fields: {sorted(missing)}"
        )

    return JudgeResult(
        tag=trace_record.tag,
        sample_id=trace_record.sample_id,
        iteration=trace_record.iteration,
        rubric_key=rubric_key,
        score=_coerce_score(raw_output["score"]),
        confidence=_coerce_confidence(raw_output["confidence"]),
        evidence=_coerce_evidence(raw_output["evidence"]),
        rationale=_coerce_rationale(raw_output["rationale"]),
        model_label=trace_record.model_label,
        judge_model=judge_model,
        raw_output=raw_output,
    )


def prompt_line(label: str, allow_blank: bool = False) -> str:
    while True:
        value = input(label).strip()
        if value or allow_blank:
            return value
        print("Value is required.")


def build_score_only_human_output(score_text: str, confidence_text: str) -> Dict[str, Any]:
    return {
        "score": int(score_text),
        "confidence": float(confidence_text),
        "evidence": ["Human score-only judgment; evidence not collected."],
        "rationale": "Human score-only judgment; rationale not collected.",
    }


def collect_human_output() -> Optional[Dict[str, Any]]:
    while True:
        command = prompt_line(
            "\nEnter to judge, 's' to skip, 'q' to quit: ",
            allow_blank=True,
        ).lower()
        if command == "q":
            raise KeyboardInterrupt
        if command == "s":
            return None
        if command == "":
            break
        print("Expected Enter, 's', or 'q'.")

    score_text = prompt_line("score [0/1/2]: ")
    confidence_text = prompt_line("confidence [0.0-1.0]: ")

    return build_score_only_human_output(score_text, confidence_text)


def confirm_or_edit(raw_output: Dict[str, Any]) -> Dict[str, Any]:
    while True:
        print("\nParsed judgment:")
        print(_indent_block(_format_structured_value(raw_output), "  "))
        command = prompt_line("Save? [y/edit]: ").lower()
        if command in ("y", "yes"):
            return raw_output
        if command in ("e", "edit"):
            preserved = {
                key: raw_output[key]
                for key in ("judge_id", "started_at")
                if key in raw_output
            }
            edited = collect_human_output()
            if edited is not None:
                edited.update(preserved)
                edited["completed_at"] = _utc_now_iso()
                raw_output = edited
        else:
            print("Expected 'y' or 'edit'.")


def build_result_key(
    record: TraceRecord,
    rubric_key: str,
    judge_model: str,
) -> ResultKey:
    return (
        record.tag,
        record.sample_id,
        record.iteration,
        rubric_key,
        judge_model,
    )


def build_row_result_key(
    row: Dict[str, str],
    rubric_key: str,
    judge_model: str,
) -> ResultKey:
    return (
        row["tag"],
        row["sample_id"],
        int(row["iteration"]),
        rubric_key,
        judge_model,
    )


def iter_work_items(
    rows: Iterable[Dict[str, str]],
    rubrics: List[str],
) -> Iterable[Tuple[Dict[str, str], str]]:
    for row in rows:
        for rubric_key in rubrics:
            yield row, rubric_key


def main() -> None:
    args = parse_args()
    from bench.judge.trace_fetch import fetch_trace_record

    rows = read_manifest(args.manifest)
    layout = ensure_output_layout(args.output_dir)
    judge_model = f"human:{args.judge_id}"
    completed = load_completed_keys(layout["jsonl"]) if args.resume else set()

    shutil.copyfile(args.manifest, layout["base"] / "manifest.csv")
    with open(layout["base"] / "run_config.json", "w") as f:
        json.dump(
            {
                "judge_model": judge_model,
                "rubrics": args.rubrics,
                "resume": args.resume,
                "show_progress_metadata": args.show_progress_metadata,
            },
            f,
            indent=2,
        )

    work_items = list(iter_work_items(rows, args.rubrics))
    total_items = len(work_items)

    try:
        for item_index, (row, rubric_key) in enumerate(work_items, start=1):
            row_key = build_row_result_key(row, rubric_key, judge_model)
            if row_key in completed:
                continue

            record = fetch_trace_record(
                tag=row["tag"],
                sample_id=row["sample_id"],
                iteration=int(row["iteration"]),
                model_label=row.get("model_label"),
            )
            key = build_result_key(record, rubric_key, judge_model)

            rubric = get_rubric(rubric_key)
            view = format_human_judge_view(
                rubric=rubric,
                trace_payload=record.to_prompt_payload(),
            )

            if args.show_progress_metadata:
                print(_section(f"Progress {item_index} / {total_items}"), sep="")

            print(view)
            started_at = _utc_now_iso()

            while True:
                try:
                    raw_output = collect_human_output()
                    if raw_output is None:
                        break
                    raw_output["judge_id"] = args.judge_id
                    raw_output["started_at"] = started_at
                    raw_output["completed_at"] = _utc_now_iso()
                    raw_output = confirm_or_edit(raw_output)
                    result = validate_and_build_human_result(
                        trace_record=record,
                        rubric_key=rubric_key,
                        judge_model=judge_model,
                        raw_output=raw_output,
                    )
                    append_result_jsonl(result, layout["jsonl"])
                    append_result_csv(result, layout["csv"])
                    completed.add(key)
                    break
                except (ValueError, HumanJudgeOutputValidationError) as exc:
                    print(f"Invalid judgment: {exc}")
                    print("Please enter this judgment again.")

    except KeyboardInterrupt:
        print("\nStopped. Saved judgments remain in the results directory.")


if __name__ == "__main__":
    main()

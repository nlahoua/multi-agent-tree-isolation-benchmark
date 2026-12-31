#!/usr/bin/env python3
"""Deterministic JSONL telemetry logger & transcript extractor for SEHG-Core benchmark.

Extracts 100% authentic API token metrics, cache reads, output tokens, timestamps,
tool call counts, and explicit [ASSUMPTION] markers directly from Antigravity
conversation transcripts (`transcript.jsonl` / `transcript_full.jsonl`).
"""

from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import jsonschema
import tiktoken

REPO_ROOT = Path(__file__).resolve().parent.parent
SCHEMA_PATH = REPO_ROOT / "telemetry" / "schema_trace_event.json"
DEFAULT_BRAIN_DIR = Path.home() / ".gemini" / "antigravity" / "brain"

_ENCODER: tiktoken.Encoding | None = None


def get_encoder() -> tiktoken.Encoding:
    global _ENCODER
    if _ENCODER is None:
        _ENCODER = tiktoken.get_encoding("o200k_base")
    return _ENCODER


def count_text_tokens(text: str) -> int:
    if not text:
        return 0
    return len(get_encoder().encode(text))


def count_file_tokens(path: Path) -> int:
    if not path.exists() or not path.is_file():
        return 0
    return count_text_tokens(path.read_text(encoding="utf-8", errors="replace"))


def count_directory_artifact_tokens(paths: list[Path]) -> int:
    total = 0
    seen: set[Path] = set()
    for p in paths:
        if not p.exists():
            continue
        if p.is_file():
            rp = p.resolve()
            if rp not in seen:
                seen.add(rp)
                total += count_file_tokens(rp)
        elif p.is_dir():
            for child in sorted(p.rglob("*")):
                if child.is_file() and "__pycache__" not in child.parts and "snapshots" not in child.parts:
                    if child.suffix in {".py", ".md", ".txt", ".json", ".toml", ".cfg"}:
                        rp = child.resolve()
                        if rp not in seen:
                            seen.add(rp)
                            total += count_file_tokens(rp)
    return total


def parse_iso(ts: str) -> datetime:
    cleaned = ts.replace("Z", "+00:00")
    dt = datetime.fromisoformat(cleaned)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def load_schema() -> dict[str, Any]:
    with SCHEMA_PATH.open("r", encoding="utf-8") as fh:
        data: dict[str, Any] = json.load(fh)
        return data


def validate_event(event: dict[str, Any], schema: dict[str, Any] | None = None) -> None:
    sch = schema if schema is not None else load_schema()
    jsonschema.validate(instance=event, schema=sch)


def load_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    rows: list[dict[str, Any]] = []
    with path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if stripped:
                rows.append(json.loads(stripped))
    return rows


def extract_assumptions(text: str) -> list[str]:
    """Parse `- [ASSUMPTION] ...` lines from all EXPLICIT_ASSUMPTIONS blocks (or anywhere)."""
    assumptions: list[str] = []
    seen: set[str] = set()
    block_pattern = re.compile(
        r"===\s*EXPLICIT_ASSUMPTIONS\s*===(.*?)(?:===\s*END_ASSUMPTIONS\s*===|===|\Z)",
        flags=re.DOTALL | re.IGNORECASE,
    )
    matches = list(block_pattern.finditer(text))
    targets = [m.group(1) for m in matches] if matches else [text]
    for target in targets:
        for line in target.splitlines():
            m = re.match(r"^\s*[-*]\s*\[ASSUMPTION\]\s*(.+?)\s*$", line, flags=re.IGNORECASE)
            if m:
                item = m.group(1).strip()
                if item and item not in seen:
                    seen.add(item)
                    assumptions.append(item)
    if not assumptions and matches:
        for line in text.splitlines():
            m = re.match(r"^\s*[-*]\s*\[ASSUMPTION\]\s*(.+?)\s*$", line, flags=re.IGNORECASE)
            if m:
                item = m.group(1).strip()
                if item and item not in seen:
                    seen.add(item)
                    assumptions.append(item)
    return assumptions


def get_full_step_text(transcript_full_path: Path, target_step_indices: list[int] | None = None) -> str:
    """Return concatenated assistant response text from transcript_full.jsonl."""
    if not transcript_full_path.exists():
        return ""
    texts: list[str] = []
    idx_set = set(target_step_indices) if target_step_indices is not None else None
    with transcript_full_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped:
                continue
            row = json.loads(stripped)
            idx = row.get("step_index")
            if idx_set is not None and idx not in idx_set:
                continue
            if row.get("type") == "PLANNER_RESPONSE":
                content = row.get("content")
                if isinstance(content, str) and content.strip():
                    texts.append(content)
    return "\n\n".join(texts)


def _maybe_unquote_str(val: Any) -> str:
    if not isinstance(val, str):
        return ""
    s = val
    if s.startswith('"') and s.endswith('"'):
        try:
            decoded = json.loads(s)
            if isinstance(decoded, str):
                return decoded
        except Exception:
            pass
    return s


def get_final_assistant_text(transcript_full_path: Path, min_step: int | None = None, max_step: int | None = None) -> str:
    """Return the last PLANNER_RESPONSE (or IPC send_message/finish payload) containing artifacts/assumptions."""
    last_any = ""
    last_payload = ""
    if not transcript_full_path.exists():
        return last_any
    with transcript_full_path.open("r", encoding="utf-8") as fh:
        for line in fh:
            stripped = line.strip()
            if not stripped:
                continue
            row = json.loads(stripped)
            idx = row.get("step_index", -1)
            if min_step is not None and idx < min_step:
                continue
            if max_step is not None and idx > max_step:
                continue
            if row.get("type") == "PLANNER_RESPONSE":
                content = row.get("content")
                if isinstance(content, str) and content.strip():
                    last_any = content
                    if ("=== FILE:" in content and "=== END_FILE ===" in content) or ("=== EXPLICIT_ASSUMPTIONS ===" in content and "=== END_ASSUMPTIONS ===" in content):
                        last_payload = content
                tcs = row.get("tool_calls")
                if isinstance(tcs, list):
                    for tc in tcs:
                        if isinstance(tc, dict) and tc.get("name") in {"send_message", "finish"}:
                            args = tc.get("args", {})
                            if isinstance(args, dict):
                                for key in ("Message", "result", "message"):
                                    val = _maybe_unquote_str(args.get(key))
                                    if val.strip():
                                        last_any = val
                                        if ("=== FILE:" in val and "=== END_FILE ===" in val) or ("=== EXPLICIT_ASSUMPTIONS ===" in val and "=== END_ASSUMPTIONS ===" in val):
                                            last_payload = val
    return last_payload or last_any


def extract_file_blocks(text: str, out_root: Path, *, allow_overwrite: bool = True) -> list[str]:
    """Parse `=== FILE: relative/path.ext === ... === END_FILE ===` blocks and write to out_root."""
    pattern = re.compile(
        r"===\s*FILE:\s*([^\r\n=]+?)\s*===\r?\n(.*?)\r?\n===\s*END_FILE\s*===",
        flags=re.DOTALL,
    )
    written: list[str] = []
    out_resolved = out_root.resolve()
    for match in pattern.finditer(text):
        rel = match.group(1).strip().replace("\\", "/").lstrip("/")
        body = match.group(2)
        # Strip surrounding single markdown code fence if the model wrapped the file content
        fence_match = re.match(r"^```[a-zA-Z0-9_+-]*\r?\n(.*?)\r?\n```\s*$", body, flags=re.DOTALL)
        if fence_match:
            body = fence_match.group(1)
        if not body.endswith("\n"):
            body += "\n"
        dest = (out_resolved / rel).resolve()
        try:
            dest.relative_to(out_resolved)
        except ValueError as exc:
            raise ValueError(f"Refusing path traversal outside {out_resolved}: {rel}") from exc
        if dest.exists() and not allow_overwrite:
            continue
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(body, encoding="utf-8")
        written.append(rel)
    return written


def read_transcript_metrics(
    conversation_id: str,
    *,
    brain_dir: Path = DEFAULT_BRAIN_DIR,
    min_step: int | None = None,
    max_step: int | None = None,
    explicit_steps: list[int] | None = None,
) -> dict[str, Any]:
    logs_dir = brain_dir / conversation_id / ".system_generated" / "logs"
    compact_path = logs_dir / "transcript.jsonl"
    full_path = logs_dir / "transcript_full.jsonl"
    if not compact_path.exists():
        raise FileNotFoundError(f"Transcript not found: {compact_path}")

    rows = load_jsonl(compact_path)
    step_set = set(explicit_steps) if explicit_steps is not None else None

    selected_rows: list[dict[str, Any]] = []
    for r in rows:
        idx = r.get("step_index")
        if not isinstance(idx, int):
            continue
        if step_set is not None and idx not in step_set:
            continue
        if min_step is not None and idx < min_step:
            continue
        if max_step is not None and idx > max_step:
            continue
        selected_rows.append(r)

    if not selected_rows:
        raise ValueError(
            f"No transcript steps matched for {conversation_id} "
            f"(min_step={min_step}, max_step={max_step}, explicit_steps={explicit_steps})"
        )

    input_tokens = 0
    cached_tokens = 0
    output_tokens = 0
    peak_window = 0
    tool_calls_count = 0
    models_seen: list[str] = []
    step_indices: list[int] = []
    timestamps: list[datetime] = []

    for r in selected_rows:
        step_indices.append(int(r["step_index"]))
        ts_str = r.get("created_at")
        if isinstance(ts_str, str) and ts_str:
            timestamps.append(parse_iso(ts_str))

        if r.get("type") == "PLANNER_RESPONSE":
            in_tok = int(r.get("input_tokens") or 0)
            ca_tok = int(r.get("cache_read_tokens") or 0)
            out_tok = int(r.get("output_tokens") or 0)
            input_tokens += in_tok
            cached_tokens += ca_tok
            output_tokens += out_tok
            if in_tok + ca_tok > peak_window:
                peak_window = in_tok + ca_tok
            mdl = r.get("model")
            if isinstance(mdl, str) and mdl:
                models_seen.append(mdl)
            tcs = r.get("tool_calls")
            if isinstance(tcs, list):
                tool_calls_count += len(tcs)

    started_dt = min(timestamps) if timestamps else datetime.now(timezone.utc)
    completed_dt = max(timestamps) if timestamps else started_dt
    if explicit_steps is not None and selected_rows:
        # Sum per-step active durations to avoid counting idle wall-clock gaps between disjoint steps.
        active_ms = 0.0
        for sel in selected_rows:
            sel_idx = int(sel["step_index"])
            sel_ts = sel.get("created_at")
            if not (isinstance(sel_ts, str) and sel_ts):
                continue
            sel_dt = parse_iso(sel_ts)
            next_rows = [
                nr for nr in rows
                if isinstance(nr.get("step_index"), int)
                and nr["step_index"] > sel_idx
                and isinstance(nr.get("created_at"), str)
                and nr["created_at"]
            ]
            if next_rows:
                next_dt = parse_iso(next_rows[0]["created_at"])
                if next_dt >= sel_dt:
                    active_ms += (next_dt - sel_dt).total_seconds() * 1000.0
        wall_ms = max(0.0, active_ms)
    else:
        wall_ms = max(0.0, (completed_dt - started_dt).total_seconds() * 1000.0)

        # For single-step turns, measure delta against immediate next row if present in compact transcript
        if wall_ms == 0.0 and selected_rows:
            last_idx = max(step_indices)
            next_rows = [r for r in rows if isinstance(r.get("step_index"), int) and r["step_index"] > last_idx]
            if next_rows and isinstance(next_rows[0].get("created_at"), str):
                next_dt = parse_iso(next_rows[0]["created_at"])
                if next_dt >= started_dt:
                    completed_dt = next_dt
                    wall_ms = (completed_dt - started_dt).total_seconds() * 1000.0

    # Parse assumptions from full transcript (untruncated)
    full_text = get_full_step_text(full_path, step_indices)
    if not full_text:
        full_text = "\n\n".join(
            str(r.get("content", "")) for r in selected_rows if r.get("type") == "PLANNER_RESPONSE"
        )
    # Also scan final send_message/finish payloads if assumptions live inside a tool call argument
    if full_path.exists() and explicit_steps is None:
        final_txt = get_final_assistant_text(
            full_path,
            min_step=min(step_indices),
            max_step=max(step_indices),
        )
        if final_txt and final_txt not in full_text:
            full_text = full_text + "\n\n" + final_txt

    assumptions = extract_assumptions(full_text)
    model_name = models_seen[-1] if models_seen else "unknown"

    return {
        "step_indices": step_indices,
        "model": model_name,
        "started_at_iso": started_dt.isoformat(),
        "completed_at_iso": completed_dt.isoformat(),
        "wall_clock_ms": round(wall_ms, 2),
        "input_tokens": input_tokens,
        "cached_tokens": cached_tokens,
        "output_tokens": output_tokens,
        "total_tokens": input_tokens + cached_tokens + output_tokens,
        "uncached_plus_output_tokens": input_tokens + output_tokens,
        "peak_context_window_tokens": peak_window,
        "tool_calls_count": tool_calls_count,
        "assumptions_logged": assumptions,
        "missing_context_events": len(assumptions),
    }


def append_trace_event(
    *,
    arm: str,
    run_id: str,
    event_id: str,
    tree_depth: int,
    agent_id: str,
    parent_agent_id: str | None,
    conversation_id: str,
    se_phase: int,
    repair_iteration: int,
    parallel_wave_id: str,
    ipc_payload_text: str = "",
    ipc_payload_file: Path | None = None,
    shm_icd_file: Path | None = None,
    artifact_paths: list[Path] | None = None,
    min_step: int | None = None,
    max_step: int | None = None,
    explicit_steps: list[int] | None = None,
    extra_assumptions: list[str] | None = None,
    notes: str | None = None,
    out_jsonl: Path | None = None,
    brain_dir: Path = DEFAULT_BRAIN_DIR,
) -> dict[str, Any]:
    metrics = read_transcript_metrics(
        conversation_id,
        brain_dir=brain_dir,
        min_step=min_step,
        max_step=max_step,
        explicit_steps=explicit_steps,
    )

    ipc_tokens = count_file_tokens(ipc_payload_file) if ipc_payload_file else count_text_tokens(ipc_payload_text)
    shm_tokens = count_file_tokens(shm_icd_file) if shm_icd_file else 0
    pool_tokens = count_directory_artifact_tokens(artifact_paths or [])

    target_path = out_jsonl if out_jsonl is not None else (REPO_ROOT / "data" / "raw_traces" / f"{arm}_events.jsonl")
    prior_events = load_jsonl(target_path)
    cumulative_prior_total = sum(int(e.get("total_tokens", 0)) for e in prior_events)
    cum_total_including_self = max(1, cumulative_prior_total + int(metrics["total_tokens"]))

    if extra_assumptions:
        combined = list(metrics["assumptions_logged"])
        for a in extra_assumptions:
            if a not in combined:
                combined.append(a)
        metrics["assumptions_logged"] = combined
        metrics["missing_context_events"] = len(combined)

    denom_pool = max(1, pool_tokens if pool_tokens > 0 else (ipc_tokens + shm_tokens))
    ctx_comp = round((ipc_tokens + shm_tokens) / denom_pool, 6)
    api_comp = round(int(metrics["peak_context_window_tokens"]) / cum_total_including_self, 6)

    event: dict[str, Any] = {
        "run_id": run_id,
        "event_id": event_id,
        "architecture_arm": arm,
        "tree_depth": tree_depth,
        "agent_id": agent_id,
        "parent_agent_id": parent_agent_id,
        "conversation_id": conversation_id,
        "step_indices": metrics["step_indices"],
        "model": metrics["model"],
        "se_phase": se_phase,
        "repair_iteration": repair_iteration,
        "parallel_wave_id": parallel_wave_id,
        "started_at_iso": metrics["started_at_iso"],
        "completed_at_iso": metrics["completed_at_iso"],
        "wall_clock_ms": metrics["wall_clock_ms"],
        "input_tokens": metrics["input_tokens"],
        "cached_tokens": metrics["cached_tokens"],
        "output_tokens": metrics["output_tokens"],
        "total_tokens": metrics["total_tokens"],
        "uncached_plus_output_tokens": metrics["uncached_plus_output_tokens"],
        "peak_context_window_tokens": metrics["peak_context_window_tokens"],
        "ipc_payload_tokens": ipc_tokens,
        "shm_icd_tokens": shm_tokens,
        "project_artifact_pool_tokens": pool_tokens,
        "context_compression_ratio": ctx_comp,
        "api_window_compression_ratio": api_comp,
        "missing_context_events": metrics["missing_context_events"],
        "assumptions_logged": metrics["assumptions_logged"],
        "tool_calls_count": metrics["tool_calls_count"],
    }
    if notes:
        event["notes"] = notes

    validate_event(event)
    target_path.parent.mkdir(parents=True, exist_ok=True)
    with target_path.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(event, ensure_ascii=False) + "\n")
    return event


def compute_timing_summary(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Compute cumulative agent time and critical path latency across parallel waves."""
    cumulative_ms = sum(float(e["wall_clock_ms"]) for e in events)
    waves: dict[tuple[int, int, str], list[dict[str, Any]]] = defaultdict(list)
    for e in events:
        key = (int(e["se_phase"]), int(e["repair_iteration"]), str(e["parallel_wave_id"]))
        waves[key].append(e)

    # Order waves chronologically by earliest started_at_iso inside each wave
    ordered = sorted(
        waves.items(),
        key=lambda kv: (kv[0][0], kv[0][1], min(e["started_at_iso"] for e in kv[1]), kv[0][2]),
    )
    critical_path_ms = 0.0
    wave_breakdown: list[dict[str, Any]] = []
    for (phase, rep_iter, wave_id), evs in ordered:
        w_max = max(float(e["wall_clock_ms"]) for e in evs)
        w_sum = sum(float(e["wall_clock_ms"]) for e in evs)
        critical_path_ms += w_max
        wave_breakdown.append(
            {
                "se_phase": phase,
                "repair_iteration": rep_iter,
                "parallel_wave_id": wave_id,
                "agent_count": len(evs),
                "wave_max_ms": round(w_max, 2),
                "wave_sum_ms": round(w_sum, 2),
            }
        )
    return {
        "cumulative_agent_time_ms": round(cumulative_ms, 2),
        "critical_path_latency_ms": round(critical_path_ms, 2),
        "parallelism_speedup_ratio": round(cumulative_ms / max(1.0, critical_path_ms), 3),
        "waves": wave_breakdown,
    }


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def validate_all_traces(traces_dir: Path | None = None) -> tuple[bool, int]:
    tdir = traces_dir if traces_dir is not None else (REPO_ROOT / "data" / "raw_traces")
    schema = load_schema()
    files = sorted(tdir.glob("*_events.jsonl"))
    if not files:
        print(f"ERROR: No *_events.jsonl files found in {tdir}", file=sys.stderr)
        return False, 0
    total_events = 0
    for f in files:
        rows = load_jsonl(f)
        for i, row in enumerate(rows, start=1):
            try:
                validate_event(row, schema)
            except jsonschema.ValidationError as exc:
                print(f"VALIDATION ERROR in {f.name} line {i}: {exc.message}", file=sys.stderr)
                return False, total_events
            total_events += 1
        print(f"OK: {f.name} ({len(rows)} valid events)")
    return True, total_events


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="SEHG-Core Multi-Agent Telemetry Logger")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_log = sub.add_parser("log-event", help="Extract metrics from a transcript and append a JSONL event")
    p_log.add_argument("--arm", required=True, choices=["A_flat", "B_strict_tree", "C_hybrid_shm"])
    p_log.add_argument("--run-id", required=True)
    p_log.add_argument("--event-id", required=True)
    p_log.add_argument("--tree-depth", required=True, type=int)
    p_log.add_argument("--agent-id", required=True)
    p_log.add_argument("--parent-agent-id", default=None)
    p_log.add_argument("--conversation-id", required=True)
    p_log.add_argument("--se-phase", required=True, type=int)
    p_log.add_argument("--repair-iteration", required=True, type=int)
    p_log.add_argument("--parallel-wave-id", required=True)
    p_log.add_argument("--ipc-payload-file", type=Path, default=None)
    p_log.add_argument("--shm-icd-file", type=Path, default=None)
    p_log.add_argument("--artifact-paths", type=Path, nargs="*", default=[])
    p_log.add_argument("--min-step", type=int, default=None)
    p_log.add_argument("--max-step", type=int, default=None)
    p_log.add_argument("--explicit-steps", type=int, nargs="*", default=None)
    p_log.add_argument("--notes", default=None)

    p_ext = sub.add_parser("extract-files", help="Extract === FILE: ... === blocks from transcript_full.jsonl")
    p_ext.add_argument("--conversation-id", required=True)
    p_ext.add_argument("--out-root", required=True, type=Path)
    p_ext.add_argument("--min-step", type=int, default=None)
    p_ext.add_argument("--max-step", type=int, default=None)
    p_ext.add_argument("--save-full-response", type=Path, default=None)

    p_val = sub.add_parser("validate-all", help="Validate all *_events.jsonl files against JSON schema")
    p_val.add_argument("--traces-dir", type=Path, default=None)

    p_sum = sub.add_parser("summarize", help="Print timing and token summary for an arm")
    p_sum.add_argument("--arm", required=True, choices=["A_flat", "B_strict_tree", "C_hybrid_shm"])

    p_hash = sub.add_parser("sha256", help="Print SHA-256 digest of a file")
    p_hash.add_argument("path", type=Path)

    return p


def main() -> int:
    args = _build_parser().parse_args()
    if args.cmd == "log-event":
        parent = None if args.parent_agent_id in (None, "", "null", "None") else args.parent_agent_id
        ev = append_trace_event(
            arm=args.arm,
            run_id=args.run_id,
            event_id=args.event_id,
            tree_depth=args.tree_depth,
            agent_id=args.agent_id,
            parent_agent_id=parent,
            conversation_id=args.conversation_id,
            se_phase=args.se_phase,
            repair_iteration=args.repair_iteration,
            parallel_wave_id=args.parallel_wave_id,
            ipc_payload_file=args.ipc_payload_file,
            shm_icd_file=args.shm_icd_file,
            artifact_paths=args.artifact_paths,
            min_step=args.min_step,
            max_step=args.max_step,
            explicit_steps=args.explicit_steps,
            notes=args.notes,
        )
        print(json.dumps(ev, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "extract-files":
        full_path = DEFAULT_BRAIN_DIR / args.conversation_id / ".system_generated" / "logs" / "transcript_full.jsonl"
        text = get_final_assistant_text(full_path, min_step=args.min_step, max_step=args.max_step)
        if not text:
            print(f"ERROR: No assistant text found in {full_path}", file=sys.stderr)
            return 1
        if args.save_full_response is not None:
            args.save_full_response.parent.mkdir(parents=True, exist_ok=True)
            args.save_full_response.write_text(text, encoding="utf-8")
        written = extract_file_blocks(text, args.out_root)
        assumptions = extract_assumptions(text)
        print(json.dumps({"written_files": written, "assumptions_count": len(assumptions), "assumptions": assumptions}, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "validate-all":
        ok, total = validate_all_traces(args.traces_dir)
        if ok:
            print(f"ALL_TRACES_VALID total_events={total}")
            return 0
        return 1
    if args.cmd == "summarize":
        path = REPO_ROOT / "data" / "raw_traces" / f"{args.arm}_events.jsonl"
        evs = load_jsonl(path)
        timing = compute_timing_summary(evs)
        summary = {
            "arm": args.arm,
            "events": len(evs),
            "total_tokens": sum(int(e["total_tokens"]) for e in evs),
            "input_tokens": sum(int(e["input_tokens"]) for e in evs),
            "cached_tokens": sum(int(e["cached_tokens"]) for e in evs),
            "output_tokens": sum(int(e["output_tokens"]) for e in evs),
            "ipc_payload_tokens": sum(int(e["ipc_payload_tokens"]) for e in evs),
            "missing_context_events": sum(int(e["missing_context_events"]) for e in evs),
            "tool_calls_total": sum(int(e["tool_calls_count"]) for e in evs),
            "timing": timing,
        }
        print(json.dumps(summary, indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "sha256":
        print(sha256_file(args.path))
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())

import importlib.util
import json
import statistics
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("ask_api", ROOT / "api" / "ask.py")
ask = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ask)

questions = json.loads((Path("work/eval") / "questions.json").read_text(encoding="utf-8"))["questions"]
index = ask.load_index()

results = []
for item in questions:
    date_text, posts = ask.select_evidence(index, item["question"])
    prompt = ask.build_prompt(item["question"], posts, date_text) if posts else ""

    started = time.perf_counter()
    error = None
    try:
        raw = ask.call_solar(prompt) if posts else ""
        parsed = ask.parse_json(raw) or {}
    except Exception as exc:
        raw = ""
        parsed = {}
        error = f"{type(exc).__name__}: {exc}"
    latency = time.perf_counter() - started

    matched = [str(value) for value in parsed.get("matched_ids", []) if str(value)]
    valid_matched = ask.matched_post_ids(parsed, posts)
    expected = [str(value) for value in item["expected_ids"]]
    hit = len(set(expected) & set(valid_matched))
    precision = hit / len(valid_matched) if valid_matched else None
    recall = hit / len(expected) if expected else None
    f1 = None
    if precision is not None and recall is not None:
        f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0

    answer = str(parsed.get("answer") or raw)
    abstained = (
        not posts
        or "확인되지 않아요" in answer
        or "수집된 게시물이 없어요" in answer
        or "확인된 내용이 없" in answer
    )

    results.append({
        "id": item["id"],
        "question": item["question"],
        "note": item["note"],
        "expected_action": item["expected_action"],
        "expected_ids": expected,
        "candidate_ids": [post["id"] for post in posts],
        "prompt_bytes": len(prompt.encode("utf-8")),
        "matched_ids": matched,
        "valid_matched_ids": valid_matched,
        "evidence_recall": recall,
        "evidence_precision": precision,
        "evidence_f1": f1,
        "abstained": abstained,
        "latency_sec": round(latency, 3),
        "raw_response": raw,
        "interpretation": str(parsed.get("interpretation") or ""),
        "answer": answer,
        "error": error,
    })

Path("work/eval/results.json").write_text(
    json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8"
)

answered = [row for row in results if not row["abstained"]]
print(f"questions={len(results)} answered={len(answered)} abstained={len(results) - len(answered)}")
print(f"latency_avg={statistics.mean(row['latency_sec'] for row in results):.2f}s")
print(f"latency_p50={statistics.median(row['latency_sec'] for row in results):.2f}s")
if len(results) > 1:
    ordered = sorted(row["latency_sec"] for row in results)
    print(f"latency_p95={ordered[max(0, int(len(ordered) * 0.95) - 1)]:.2f}s")
print(f"format_ok={sum(1 for row in results if row['answer'] and not row['error'])}/{len(results)}")
print()
for row in results:
    print(
        f"{row['id']} f1={row['evidence_f1'] if row['evidence_f1'] is not None else '-'} "
        f"matched={row['matched_ids']} expected={row['expected_ids']} "
        f"abstain={row['abstained']} {row['latency_sec']}s"
    )
    print(f"  {row['answer'][:220].replace(chr(10), ' ')}")

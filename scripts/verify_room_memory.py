"""Reuse the frozen local R001 suite against this checkout in fresh processes."""
import argparse
import importlib.util
import json
from pathlib import Path
import sqlite3
import subprocess
import sys
from urllib.request import urlopen

SOURCE = Path(__file__).resolve().parents[1]


def load_runner(path):
    spec = importlib.util.spec_from_file_location("room_r001_runner", path)
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return runner


def review_restart(archive, out, runner):
    sys.path.insert(0, str(archive))
    from assess import EXPECTED, source_rows, verify_turn
    cases = [json.loads(line) for line in runner.CASES.read_text(encoding="utf8").splitlines()]
    phases = [json.loads((out / f"candidate-{phase}.json").read_text(encoding="utf8"))
              for phase in ("write", "read")]
    before, after = phases
    outcomes = []
    for case, written, recalled in zip(cases, before["cases"], after["cases"], strict=True):
        key = case["id"]
        assert key == written["id"] == recalled["id"]
        sources = source_rows(written)
        active = [s for s in sources if s["status"] == "active"]
        expected = case["expected"]
        turns = [verify_turn(turn, reply, sources) for turn, reply in
                 zip(recalled["turns"], EXPECTED[key], strict=True)]
        restart = (before["pid"] != after["pid"] and written["sha256"] == recalled["pre_open_sha256"])
        db = (out / "candidate" / key / "memory.db").as_uri() + "?mode=ro"
        connection = sqlite3.connect(db, uri=True)
        try:
            intact = connection.execute("PRAGMA quick_check").fetchone()[0] == "ok"
        finally:
            connection.close()
        withdrawn = key not in ("C03", "C04") or any(
            s["status"] == "invalidated" and s["invalidated_by"] for s in sources)
        passed = (restart and intact and withdrawn and all(t["attribution_ok"] for t in turns)
                  and len(active) == len(expected["valid"])
                  and all(any(word in s["content"] for s in active) for word in expected["valid"])
                  and not any(word in s["content"] for s in active for word in expected["excluded"]))
        outcomes.append(dict(id=key, category=case["category"], sources=sources, turns=turns, restart=restart,
                             quick_check=intact, withdrawal_checked=withdrawn, pass_all=passed))
    runner.write(out / "review.json", dict(write_pid=before["pid"], read_pid=after["pid"], outcomes=outcomes))
    return all(o["pass_all"] for o in outcomes)


def replay_retention(archive, out, runner):
    out.mkdir(parents=True, exist_ok=False)
    runner.isolate(out / "bootstrap")
    sys.path[:0] = [str(SOURCE), str(archive), str(archive.parent / "R001_M0.4")]
    import ai
    import memory
    from core.research_memory_governance import observe
    from experiment import deterministic
    import review
    runner.write(out / "replay-results.json", deterministic(out, ai, memory, observe))
    review.ROOT = out
    totals = review.replay()
    runner.write(out / "summary.json", totals)
    return (totals["legal_total"] == totals["legal_written"] == 22 and totals["denied_total"] == 42
            and totals["denied_retained"] == totals["denied_write_returned"] == 0)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("archive", type=Path, help="Local R001_M0.6 directory")
    parser.add_argument("output", type=Path)
    parser.add_argument("--phase", choices=("write", "read"))
    parser.add_argument("--retention", action="store_true")
    parser.add_argument("--review-only", action="store_true")
    args = parser.parse_args()
    archive, out = args.archive.resolve(), args.output.resolve()
    runner = load_runner(archive / "run.py")
    if args.retention:
        sys.exit(0 if replay_retention(archive, out, runner) else 1)
    if args.review_only:
        sys.exit(0 if review_restart(archive, out, runner) else 1)
    if args.phase:
        # Pin the implementation before the historical worker adds its own
        # lookup directory. All data paths below are independent of the archive.
        runner.isolate(out / "bootstrap")
        sys.path.insert(0, str(SOURCE))
        import ai
        import memory
        assert Path(ai.__file__).resolve().parent == SOURCE
        runner.ROOT = out  # no historical checkout in the module search path
        runner.worker("candidate", args.phase, out)
    else:
        out.mkdir(parents=True, exist_ok=False)
        with urlopen(runner.URL + "/api/tags", timeout=5) as response:
            model = next(m for m in json.load(response)["models"] if m["name"] == runner.MODEL)
        if model["digest"] != runner.DIGEST or model["details"]["quantization_level"] != "Q8_0":
            raise ValueError("pinned model unavailable")
        with urlopen(runner.URL + "/api/version", timeout=5) as response:
            version = json.load(response)
        runner.write(out / "model.json", dict(model=model, server=version, options=runner.OPTIONS,
                                              implementation=str(SOURCE), scenarios=str(runner.CASES)))
        for phase in ("write", "read"):
            subprocess.run([sys.executable, "-X", "utf8", __file__, str(archive), str(out), "--phase", phase], check=True)
        sys.exit(0 if review_restart(archive, out, runner) else 1)

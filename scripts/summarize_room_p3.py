"""Extract auditable outcomes from the visible app runs without opening the app for writing."""
import argparse
import json
from pathlib import Path


def summarize(folder):
    entries = [json.loads(line) for line in (folder/"trace.jsonl").read_text(encoding="utf8").splitlines()]
    observations = [r for r in entries if r["kind"]=="observation"]
    last = observations[-1]
    poses = []
    transcript = {}
    statuses = {}
    for state in observations:
        for mid, kind, body in state["visible"]:
            transcript.setdefault(mid,dict(id=mid,kind=kind,text=body,elapsed=state["elapsed"]))
        if state["pose"] and (not poses or poses[-1]["pose"]!=state["pose"]):
            poses.append(dict(elapsed=state["elapsed"],pose=state["pose"]))
        for thought in state["thoughts"]:
            row = statuses.setdefault(thought["id"],[])
            item = [thought["status"],thought["reason"],thought["attempts"]]
            if not row or row[-1][1:]!=item:
                row.append([state["elapsed"],*item])
    delivered = []
    for e in last["events"]:
        for receipt in last["ledger"]:
            if receipt["send_key"]==e["shared_send_key"] and receipt["message_id"] in transcript:
                delivered.append(dict(event=e["id"],activity=e["activity_id"],kind=e["kind"],**receipt))
    return dict(run=folder.name,pid=entries[0]["pid"],elapsed=entries[-1]["elapsed"],closed=entries[-1]["kind"]=="stop",
                model_calls=sum(r["kind"]=="model" for r in entries),errors=[r for r in entries if r["kind"] in ("model_error","tk_error")],
                inputs=[r for r in entries if r["kind"]=="chat_input"],transcript=list(transcript.values()),poses=poses,
                activities=last["activities"],events=last["events"],links=last["links"],contracts=last["contracts"],
                pages=last["pages"],delivered=delivered,thought_history=statuses,last_runtime_status=last["runtime_status"])


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("evidence",type=Path)
    args=parser.parse_args()
    results=[]
    for trace in sorted(args.evidence.glob("*/trace.jsonl")):
        results.append(summarize(trace.parent))
    (args.evidence/"room-runs.json").write_text(json.dumps(results,ensure_ascii=False,indent=2),encoding="utf8")


"""Where self-promotion goes wrong: for every well-voted crowd selfpromo segment in the held-out
sets, what sbjev drafted there and the transcript around it; plus every selfpromo draft that
matches no crowd segment. Replays from cache (SBJEV_CACHE_ONLY=1), so it's free.

    python eval/selfpromo_diag.py            -> eval/selfpromo_diag.json + summary
"""

import argparse
import json
import os
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
os.environ.setdefault("SBJEV_CACHE_ONLY", "1")
import sbjev  # noqa: E402
from e2e_eval import CATS, CORPUS, iou, match  # noqa: E402

HERE = Path(__file__).parent
SETS = {"set1": (60, 30), "set2": (96, 20), "setC": (115, 97)}


def text_between(words, a, b, pad=0.0):
    return " ".join(w.text for w in words if a - pad <= w.t < b + pad)


def main():
    args = argparse.Namespace(categories=CATS, threshold=0.5, review_below=0.75, no_refine=False,
                              no_audio=True, no_scene_cuts=True, no_scan=False, open=False,
                              cookies_from_browser=None, audio_idle=30, ignore_existing=True)
    jev = sbjev.Jev(os.environ.get("SBJEV_MODEL", "jev-1.14.0"))
    items = list(CORPUS.items())
    seen, out = set(), {"missed": [], "edge_off": [], "matched": [], "false_pos": []}
    for name, (skip, n) in SETS.items():
        for vid, info in items[skip:skip + n]:
            if vid in seen:
                continue
            seen.add(vid)
            crowd = [s for s in info["segments"] if s["category"] in CATS]
            try:
                r = sbjev.process(jev, vid, args)
            except Exception as e:
                print(vid, "ERR", e, file=sys.stderr)
                continue
            words = sbjev.fetch_subs(vid, None)[0]
            title = r.get("title", "")
            channel = info["channel"]
            ours = [(s["category"], s["segment"]) for s in r["segments"]]
            notes = [s["notes"] for s in r["segments"]]
            m = match(crowd, ours)
            mc = {ci: (oi, v) for ci, oi, v in m}
            mo = {oi for _, oi, _ in m}
            for ci, c in enumerate(crowd):
                if c["category"] != "selfpromo":
                    continue
                a, b = c["segment"]
                near = [{"category": cat, "segment": [round(x, 1) for x in seg], "iou": round(iou(seg, c["segment"]), 2),
                         "notes": notes[oi]}
                        for oi, (cat, seg) in enumerate(ours) if seg[1] > a - 20 and seg[0] < b + 20]
                row = {"set": name, "vid": vid, "channel": channel, "title": title,
                       "crowd": [round(a, 1), round(b, 1)], "votes": c["votes"], "locked": c["locked"],
                       "crowd_text": text_between(words, a, b),
                       "before": text_between(words, a - 15, a), "after": text_between(words, b, b + 10),
                       "drafts_near": near}
                if ci in mc:
                    out["matched"].append(row)
                elif any(d["category"] == "selfpromo" and d["iou"] > 0 for d in near):
                    out["edge_off"].append(row)
                else:
                    out["missed"].append(row)
            for oi, (cat, seg) in enumerate(ours):
                if cat == "selfpromo" and oi not in mo:
                    out["false_pos"].append({
                        "set": name, "vid": vid, "channel": channel, "title": title,
                        "draft": [round(x, 1) for x in seg], "notes": notes[oi],
                        "text": text_between(words, *seg),
                        "crowd_near": [{"category": c["category"], "segment": c["segment"]}
                                       for c in crowd if c["segment"][1] > seg[0] - 20 and c["segment"][0] < seg[1] + 20]})
    (HERE / "selfpromo_diag.json").write_text(json.dumps(out, indent=1, ensure_ascii=False), encoding="utf-8")
    for k, v in out.items():
        print(f"{k}: {len(v)}")
    miss_as = Counter(d["category"] for r in out["missed"] for d in r["drafts_near"] if d["iou"] > 0.3)
    print("missed selfpromo covered by a draft of another category:", dict(miss_as))


if __name__ == "__main__":
    main()

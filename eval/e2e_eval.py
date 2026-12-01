"""End-to-end: what does the pipeline find vs well-rated crowd segments, and what does it cost?

Runs process() (no audio snapping, captions from cache) on corpus videos in a
given mode and reports recall of crowd segments, extra segments, and Jev spend
per video minute. Costs Jev credit.

usage: python eval/e2e_eval.py scan|noscan [n_videos] [skip]"""

import argparse
import os
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import sbjev  # noqa: E402

HERE = Path(__file__).parent
CORPUS = json.loads((HERE / "corpus.json").read_text())
CATS = ["sponsor", "selfpromo", "interaction", "outro"]


def overlap(a, b):
    """Old, loose score: intersection over the SHORTER interval. One oversized draft can get
    full credit against several crowd segments with it, so it's only reported for comparison."""
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    return inter / max(1e-6, min(a[1] - a[0], b[1] - b[0]))


def iou(a, b):
    inter = max(0.0, min(a[1], b[1]) - max(a[0], b[0]))
    return inter / max(1e-6, max(a[1], b[1]) - min(a[0], b[0]))


IOU_MIN = 0.5  # a draft twice as long as the crowd segment (or half as long) still counts


def match(crowd, ours):
    """One-to-one matching per category, best IoU first. Returns [(crowd_i, ours_i, iou)]."""
    pairs = sorted(((iou(o[1], c["segment"]), ci, oi) for ci, c in enumerate(crowd)
                    for oi, o in enumerate(ours) if o[0] == c["category"]), reverse=True)
    used_c, used_o, out = set(), set(), []
    for v, ci, oi in pairs:
        if v < IOU_MIN:
            break
        if ci not in used_c and oi not in used_o:
            used_c.add(ci)
            used_o.add(oi)
            out.append((ci, oi, v))
    return out


def main():
    mode = sys.argv[1]
    n = int(sys.argv[2]) if len(sys.argv) > 2 else 20
    skip = int(sys.argv[3]) if len(sys.argv) > 3 else 40  # gate_eval used the first 40
    args = argparse.Namespace(categories=CATS, threshold=0.5, review_below=0.75, no_refine=False,
                              no_audio=os.environ.get("SBJEV_AUDIO") != "1",
                              no_scene_cuts=os.environ.get("SBJEV_SCENES") != "1",
                              no_scan=(mode == "noscan"), open=False, cookies_from_browser=None, audio_idle=30,
                              ignore_existing=True)  # the crowd segments ARE the answer key
    jev = sbjev.Jev(os.environ.get("SBJEV_MODEL", "jev-latest"))
    found = total = extra = loose = merged = split = 0
    failed, minutes, rows, ious = [], 0.0, [], []
    starts, ends = [], []
    per_cat = {c: [0, 0] for c in CATS}  # found, total
    for vid, info in list(CORPUS.items())[skip:skip + n]:
        crowd = [s for s in info["segments"] if s["category"] in CATS]
        before = jev.cost
        try:
            r = sbjev.process(jev, vid, args)
        except Exception as e:
            print(vid, "ERR", e, file=sys.stderr)
            failed.append(vid)  # counted: a crash is a miss for every crowd segment, not a skipped video
            total += len(crowd)
            for s in crowd:
                per_cat[s["category"]][1] += 1
            continue
        ours = [(s["category"], s["segment"]) for s in r["segments"]]
        m = match(crowd, ours)
        hit = len(m)
        for ci, oi, v in m:
            c, seg = crowd[ci], ours[oi][1]
            ious.append(v)
            per_cat[c["category"]][0] += 1
            if c["category"] in ("sponsor", "selfpromo"):
                starts.append(seg[0] - c["segment"][0])
                if c["segment"][1] < info["duration"] - 2:
                    ends.append(seg[1] - c["segment"][1])
        for c in crowd:
            per_cat[c["category"]][1] += 1
        # how the misses happened: one draft swallowing several crowd segments, or one crowd
        # segment cut into several drafts
        merged += sum(sum(o[0] == c["category"] and overlap(o[1], c["segment"]) > 0.5 for c in crowd) > 1
                      for o in ours)
        split += sum(sum(o[0] == c["category"] and overlap(o[1], c["segment"]) > 0.5 for o in ours) > 1
                     for c in crowd)
        loose += sum(any(cat == c["category"] and overlap(seg, c["segment"]) > 0.5 for cat, seg in ours)
                     for c in crowd)
        matched_o = {oi for _, oi, _ in m}
        ext = len(ours) - len(matched_o)
        found, total, extra = found + hit, total + len(crowd), extra + ext
        minutes += info["duration"] / 60
        rows.append({"vid": vid, "crowd": len(crowd), "found": hit, "extra": ext, "cost": jev.cost - before,
                     "extras": [(c, [round(x) for x in seg]) for i, (c, seg) in enumerate(ours)
                                if i not in matched_o],
                     "missed": [(c["category"], [round(x) for x in c["segment"]]) for i, c in enumerate(crowd)
                                if i not in {ci for ci, _, _ in m}]})
    (HERE / f"e2e_{mode}.json").write_text(json.dumps({"failed": failed, "videos": rows}, indent=1))
    print(f"{mode}: {len(rows) + len(failed)} videos ({len(failed)} failed), {minutes:.0f} min of video | "
          f"crowd segments found {found}/{total} ({found / max(1, total):.0%}, one-to-one, IoU>={IOU_MIN}) | "
          f"extra drafts {extra} | spend ${jev.cost:.4f} = ${jev.cost / max(1, minutes) * 10:.5f} per 10 min")
    print(f"   old loose score {loose}/{total} ({loose / max(1, total):.0%}) | drafts covering 2+ crowd "
          f"segments {merged} | crowd segments split over 2+ drafts {split}"
          + (f" | median IoU of matches {sorted(ious)[len(ious) // 2]:.2f}" if ious else ""))
    print("   by category: " + "  ".join(f"{c} {f}/{t}" for c, (f, t) in per_cat.items() if t))
    import numpy as np
    for name, xs in (("start", starts), ("end", ends)):
        a = np.abs(xs)
        if len(a):
            print(f"   sponsor/selfpromo {name} error n={len(a)}: median {np.median(a):.2f}s  <=0.5s {np.mean(a <= .5):.0%}  "
                  f"<=1s {np.mean(a <= 1):.0%}  <=3s {np.mean(a <= 3):.0%}  (late/early {np.mean(np.array(xs) > 0):.0%} late)  "
                  f"| <=0.1s {np.mean(a <= .1):.0%}  <=0.25s {np.mean(a <= .25):.0%}")


if __name__ == "__main__":
    main()

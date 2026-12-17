"""AI-insert timing rules, measured from the approved v1 video. v2 was rejected for long holds.

v1 inserts: 2.27, 2.57, 2.27, 2.27, 1.97, 2.27 s (two of them back to back). v2: up to 7.3 s - rejected.
"""

DEFAULT = {"min_s": 1.95, "max_s": 2.6, "target_s": 2.3, "max_count": 6, "max_share": 0.27,
           "max_run_s": 5.0, "merge_gap_s": 1.0, "no_insert_first_s": 1.5, "no_insert_last_s": 1.5}


def check(inserts, clip, rules=None):
    r = {**DEFAULT, **(rules or {})}
    errs = []
    ins = sorted((float(a), float(b), n) for n, a, b in inserts)
    if len(ins) > r["max_count"]:
        errs.append(f"{len(ins)} inserts > {r['max_count']}")
    for a, b, n in ins:
        d = b - a
        if not r["min_s"] <= d <= r["max_s"]:
            errs.append(f"{n}: {d:.2f}s outside {r['min_s']}-{r['max_s']}s")
        if a < r["no_insert_first_s"]:
            errs.append(f"{n}: covers the hook (starts {a:.2f}s)")
        if b > clip - r["no_insert_last_s"]:
            errs.append(f"{n}: runs into the ending (ends {b:.2f}s, clip {clip:.2f}s)")
    total = sum(b - a for a, b, _ in ins)
    if clip and total / clip > r["max_share"]:
        errs.append(f"inserts cover {total / clip:.0%} of the clip > {r['max_share']:.0%}")
    run_a = run_b = None
    for a, b, _ in ins:
        if run_b is not None and a - run_b <= r["merge_gap_s"]:
            run_b = b
        else:
            run_a, run_b = a, b
        if run_b - run_a > r["max_run_s"]:
            errs.append(f"continuous AI imagery {run_b - run_a:.2f}s from {run_a:.2f}s > {r['max_run_s']}s")
    return errs


def plan(timeline, clip, names, rules=None):
    """Place len(names) inserts of target length at line starts, spread across the clip."""
    r = {**DEFAULT, **(rules or {})}
    starts = [o["start"] + 0.3 for o in timeline
              if r["no_insert_first_s"] + 1.5 <= o["start"] + 0.3 <= clip - r["no_insert_last_s"] - r["target_s"]]
    out, last_end = [], -99.0
    for k, n in enumerate(names[:r["max_count"]]):
        ideal = clip * (k + 1) / (len(names) + 1)
        opts = [s for s in starts if s >= last_end + 2.0] or []
        if not opts:
            break
        s = min(opts, key=lambda x: abs(x - ideal))
        out.append([n, round(s, 2), round(s + r["target_s"], 2)])
        last_end = s + r["target_s"]
    return out

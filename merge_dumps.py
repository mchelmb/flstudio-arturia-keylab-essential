#!/usr/bin/env python3
"""
Merge FL Studio parameter dumps into vst_default_maps.json WITHOUT touching
curated content.

For every dumped plugin that matches an entry in the map, this adds a "scan"
block (exact FL parameter names, counts, date) to that entry and checks each
knob/slider name already listed in the entry against the scan. For plugins
not in the map, a stub entry is added under "scanned_unmapped" (never into
your curated plugin list). A report is written next to the output.

Usage:
  python merge_dumps.py --dumps <dumps folder> --map vst_default_maps.json
                        [--out vst_default_maps.merged.json] [--in-place]

By default the output is a NEW file; --in-place overwrites the map after
saving a timestamped .bak copy.

Supported map shapes (auto-detected):
  {"PluginName": {...}, ...}
  {"plugins": {"PluginName": {...}, ...}, ...}
  {"plugins": [{"name": "PluginName", ...}, ...], ...}
  [{"name": "PluginName", ...}, ...]
"""

import argparse
import glob
import json
import os
import re
import shutil
import sys
import time

KEY_HINT = re.compile(r"(knob|slider)", re.I)


def norm(s):
    return re.sub(r"[^a-z0-9]", "", (s or "").lower())


def load_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def save_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, path)


def locate_entries(doc):
    """Return (container, kind) where kind is 'dict' or 'list'."""
    if isinstance(doc, list):
        return doc, "list"
    if isinstance(doc, dict):
        pl = doc.get("plugins")
        if isinstance(pl, dict):
            return pl, "dict"
        if isinstance(pl, list):
            return pl, "list"
        # top-level dict of name -> dict entries (keys like "_comment" hold plain strings)
        if any(isinstance(v, dict) for k, v in doc.items() if not str(k).startswith("_")):
            return doc, "dict"
    raise SystemExit("Unrecognised map layout; expected a dict or list of plugin entries.")


def iter_entries(container, kind):
    if kind == "dict":
        for k, v in container.items():
            # "_comment" / "_example_..._TEMPLATE" style keys are never real plugins
            if isinstance(v, dict) and not str(k).startswith("_"):
                yield k, v
    else:
        for v in container:
            if isinstance(v, dict):
                yield (v.get("name") or v.get("plugin") or ""), v


def names_in_entry(entry):
    """Collect every string listed under keys containing 'knob' or 'slider'."""
    out = []

    def walk(o, hint):
        if isinstance(o, dict):
            for k, v in o.items():
                if k == "scan":
                    continue
                walk(v, hint or bool(KEY_HINT.search(k)))
        elif isinstance(o, list):
            for v in o:
                walk(v, hint)
        elif isinstance(o, str) and hint:
            out.append(o)

    walk(entry, False)
    return out


def match_plugin(scan_name, entries):
    """Exact normalised match first, then containment either way."""
    n = norm(scan_name)
    if not n:
        return None
    by_norm = {norm(k): (k, e) for k, e in entries}
    if n in by_norm:
        return by_norm[n]
    for nk, pair in by_norm.items():
        if nk and (nk in n or n in nk) and min(len(nk), len(n)) >= 4:
            return pair
    return None


OCC_RE = re.compile(r"^(.*?)\s*#\s*(\d+)$")


def name_status(wanted, scanned_names):
    """exact | truncated (FL name is a prefix of the wanted one) | missing.
    Understands the auto-mapper's spec forms: "Name#2" (2nd parameter with that name) and
    "@39" (raw index, not checkable by name)."""
    text = str(wanted).strip()
    if text.startswith("@"):
        return "exact"
    exact_list = [norm(s) for s in scanned_names]
    exact = set(exact_list)
    if norm(text) in exact:
        return "exact"
    m = OCC_RE.match(text)
    if m:
        base, n = m.group(1), int(m.group(2))
        count = sum(1 for e in exact_list if e == norm(base))
        if count >= n:
            return "exact"
        if count:
            return "missing (scan has only %d x '%s')" % (count, base)
        text = base
    w = norm(text)
    if w in exact:
        return "exact"
    for s in scanned_names:
        ns = norm(s)
        if ns and len(ns) >= 4 and (w.startswith(ns) or ns.startswith(w)):
            return "truncated:" + s
    return "missing"


def load_dumps(folder):
    dumps = []
    for p in sorted(glob.glob(os.path.join(folder, "*.json"))):
        if os.path.basename(p).startswith("_"):
            continue
        try:
            d = load_json(p)
        except Exception as e:
            print("skip unreadable", p, e)
            continue
        if isinstance(d, dict) and "params" in d:
            d["_file"] = os.path.basename(p)
            # Accept both dump formats: device_ParamDump.py ("plugin", "i") and the auto-mapper's
            # own scan export in arturia_auto_mapper.py ("plugin_name", "index").
            if not d.get("plugin"):
                d["plugin"] = d.get("plugin_name")
            for prm in d["params"]:
                if "i" not in prm and "index" in prm:
                    prm["i"] = prm["index"]
            d.setdefault("kept_param_count", len(d["params"]))
            d.setdefault("reported_param_count", len(d["params"]))
            dumps.append(d)
    return dumps


def best_dump_per_plugin(dumps):
    """Keep the instance with the most parameters for each plugin name."""
    best = {}
    for d in dumps:
        key = norm(d.get("plugin") or d.get("user_name"))
        if not key:
            continue
        if key not in best or d.get("kept_param_count", 0) > best[key].get("kept_param_count", 0):
            best[key] = d
    return list(best.values())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dumps", required=True)
    ap.add_argument("--map", required=True)
    ap.add_argument("--out")
    ap.add_argument("--in-place", action="store_true")
    a = ap.parse_args()

    doc = load_json(a.map)
    container, kind = locate_entries(doc)
    entries = list(iter_entries(container, kind))
    dumps = best_dump_per_plugin(load_dumps(a.dumps))
    if not dumps:
        sys.exit("No dump files found in " + a.dumps)

    stamp = time.strftime("%Y-%m-%d")
    report = ["Merge report %s" % time.strftime("%Y-%m-%d %H:%M:%S"),
              "map entries: %d   dumped plugins: %d" % (len(entries), len(dumps)), ""]
    unmapped = {}
    matched = 0

    for d in dumps:
        pname = d.get("plugin") or d.get("user_name")
        scanned = [p["name"] for p in d["params"]]
        scan_block = {
            "scanned_on": stamp,
            "fl_plugin_name": pname,
            "kind": d.get("kind"),
            "reported_param_count": d.get("reported_param_count"),
            "param_count": len(scanned),
            "stub_count": d.get("stub_count", 0),
            "param_names": [{"i": p["i"], "name": p["name"]} for p in d["params"]],
        }
        hit = match_plugin(pname, entries)
        if hit is None:
            unmapped[pname] = {"scan": scan_block, "source_file": d.get("_file")}
            report.append("NEW (not in map): %s  (%d params)" % (pname, len(scanned)))
            continue
        key, entry = hit
        matched += 1
        entry["scan"] = scan_block
        report.append("MATCHED: %s -> map entry '%s'  (%d params)" % (pname, key, len(scanned)))
        if d.get("alt_name_differences"):
            report.append("   note: %d params had a different name via plugins.getName(FPN_Param); "
                          "see alt_name in %s" % (d["alt_name_differences"], d.get("_file")))
        seen = set()
        for w in names_in_entry(entry):
            if w in seen:
                continue
            seen.add(w)
            st = name_status(w, scanned)
            if st != "exact":
                report.append("   %-28s %s" % (w, st))

    if unmapped:
        base = doc if isinstance(doc, dict) else None
        if base is not None:
            base.setdefault("scanned_unmapped", {}).update(unmapped)
        else:
            doc = {"plugins": doc, "scanned_unmapped": unmapped}

    report.append("")
    report.append("matched %d, new %d" % (matched, len(unmapped)))

    if a.in_place:
        bak = a.map + "." + time.strftime("%Y%m%d-%H%M%S") + ".bak"
        shutil.copy2(a.map, bak)
        out = a.map
        report.append("backup: " + bak)
    else:
        out = a.out or os.path.splitext(a.map)[0] + ".merged.json"
    save_json(out, doc)
    rep_path = os.path.splitext(out)[0] + ".report.txt"
    with open(rep_path, "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
    print("\n".join(report))
    print("\nwrote", out)
    print("report", rep_path)


if __name__ == "__main__":
    main()

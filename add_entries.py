#!/usr/bin/env python3
"""Add/replace curated plugin entries in your vst_default_maps.json without touching the rest.
Usage: python add_entries.py "<path>/vst_default_maps.json" [new_entries.json]
A .bak copy of your map is written first. Existing keys keep their position."""
import json, os, shutil, sys

target = sys.argv[1]
src = sys.argv[2] if len(sys.argv) > 2 else os.path.join(os.path.dirname(os.path.abspath(__file__)), 'new_entries.json')
with open(target, encoding='utf-8') as f:
    doc = json.load(f)
with open(src, encoding='utf-8') as f:
    new = json.load(f)
shutil.copy2(target, target + '.bak')
for k, v in new.items():
    print(('replaced ' if k in doc else 'added    ') + k)
    doc[k] = v
with open(target, 'w', encoding='utf-8') as f:
    json.dump(doc, f, indent=2, ensure_ascii=False)
    f.write('\n')
print('done; backup:', target + '.bak')

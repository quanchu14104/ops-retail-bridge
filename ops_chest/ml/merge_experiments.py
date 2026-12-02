"""Gop ket qua 2 lan chay Kaggle cua experiments_frn.py (CPU: 5 bien the LightGBM; GPU: base + CatBoost + XGBoost)
thanh mot bang so sanh, chon cau hinh thang tren VAL roi doc diem TEST cua no.

    python ml/merge_experiments.py cpu_brief.json gpu_brief.json > ml/experiments_result.json

Dau vao: doan JSON in giua =====BRIEF===== va =====END===== trong log moi lan chay.
"""
from __future__ import annotations

import json
import sys


def load(path: str) -> dict:
    t = open(path, encoding="utf-8").read()
    if "=====BRIEF=====" in t:
        t = t.split("=====BRIEF=====", 1)[1].split("=====END=====", 1)[0]
    return json.loads(t)


def main() -> None:
    runs = [load(p) for p in sys.argv[1:]]
    merged: dict[str, dict] = {}
    for r in runs:
        for key, methods in r["brief"].items():
            merged.setdefault(key, {}).update(methods)
    # base co o ca hai lan chay (cung seed, cung du lieu): ghi lai do lech de chung minh hai lan chay so sanh duoc
    base_check = {}
    for key in merged:
        vals = [r["brief"].get(key, {}).get("base", {}).get("wape") for r in runs]
        base_check[key] = vals
    val = merged.get("dev_bt", {})
    cand = {m: v["wape"] for m, v in val.items() if m != "ewma_oc"}
    winner = min(cand, key=cand.get) if cand else None
    out = {
        "selection_rule": "WAPE nho nhat tren VAL (100 diem dev, cuon chieu 37 ngay); TEST chi doc sau khi chon",
        "val_bt_wape": dict(sorted(cand.items(), key=lambda x: x[1])),
        "winner_on_val": winner,
        "base_wape_each_run": base_check,
        "selections": [r.get("selection") for r in runs],
        "train": {k: v for r in runs for k, v in r.get("train", {}).items()},
        "table": merged,
        "importance_cross": next((r["importance_cross"] for r in runs if r.get("importance_cross")), {}),
    }
    print(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()

"""Thu nghiem phia DAT HANG (khong hoc lai mo hinh): san muc phuc vu x cach lay sigma, tren 50 tap giu lai.

    uv run python -m app.sim.order_exp --workers 14

Cau hoi: B-gate lai hon B-EWMA nho dung sigma EWMA (hep hon thuc te). Vay cai that su can chinh la DU BAO hay
CHINH SACH DAT HANG (san muc phuc vu 95% / 90% / 50%)? Cach do: chay luoi chinh sach
  sigma  : ewma (engine cu) | ml_ewma_sigma (q50 LightGBM + sigma EWMA, cach dang dung)
           | ml_sym (q50 + sigma tu q10-q90) | ml_split (phan phoi lech q10/q50/q90)
  san    : F95_90 (dang dung) | F90_80 | F85_70 | F80_60 | F0 (bo san, newsvendor thuan)
roi ve duong bien lai gop - ty le het hang. ML dung o MOI mat hang (khong loc nhom) de so cong bang giua cac cach.
Chon chinh sach NGOAI MAU: kiem cheo 2 lan theo diem ban (cung cach chia voi backtest.json) - chon tren nua nay,
bao cao tren nua kia. Mo hinh bt_q* chi thay du lieu den T0, giong backtest.json.
Ket qua: app/sim/data/frn/order_exp.json
"""
from __future__ import annotations

import argparse
import json
import os
import time
from pathlib import Path

from app.sim.backtest import FRN_FILE, _class_a, _kpis, _pct, _pmap, _run, _summary, fold_split, frn_base
from app.sim.policies import BaselineGoldenHourPolicy, OpsChestPolicy

OUT = Path(__file__).parent / "data" / "frn" / "order_exp.json"
FLOORS = {
    "F95_90": {"traffic": 0.95, "A": 0.90, "other": 0.50},
    "F90_80": {"traffic": 0.90, "A": 0.80, "other": 0.50},
    "F85_70": {"traffic": 0.85, "A": 0.70, "other": 0.50},
    "F80_60": {"traffic": 0.80, "A": 0.60, "other": 0.50},
    "F0": None,
}
SIGMAS = ("ewma", "ml_ewma_sigma", "ml_sym", "ml_split")
CURRENT = "ewma@F95_90"  # = B-EWMA cua backtest.json


def make_policy(sigma: str, floor_key: str) -> OpsChestPolicy:
    fl = FLOORS[floor_key]
    kw = {"service_floors": fl is not None, "floors": fl}
    if sigma == "ewma":
        return OpsChestPolicy(ml_model=None, **kw)
    variant = {"ml_ewma_sigma": "ewma_sigma", "ml_sym": "sym", "ml_split": "split"}[sigma]
    return OpsChestPolicy(ml_model="bt_", gate={"variant": variant, "size_cut": None, "use_ml": "all"}, **kw)


def run_store(sid: int, t0: int) -> dict:
    base, dates = frn_base(sid, t0)
    start, days = dates[t0 + 1], len(dates) - t0 - 1
    class_a = _class_a(base)
    k = {"a": _kpis(_run(base, start, days, BaselineGoldenHourPolicy(), class_a))}
    for s in SIGMAS:
        for f in FLOORS:
            k[f"{s}@{f}"] = _kpis(_run(base, start, days, make_policy(s, f), class_a))
    return {"store_id": sid, "products": len(base.products), "kpis": k}


def _value(rows: list[dict], pol: str) -> float:
    """Gia tri cua mot chinh sach tren tap diem: trung binh % lai so voi B-EWMA hien tai (moi diem tinh theo %)."""
    return sum(r["kpis"][pol]["gross_profit"] / r["kpis"][CURRENT]["gross_profit"] - 1 for r in rows) / len(rows)


def _median(rows, f):
    return _summary([f(r) for r in rows]).get("median")


def choose(rows: list[dict], pols: list[str], max_oos: float | None = None) -> str:
    ok = [p for p in pols if max_oos is None or _median(rows, lambda r, p=p: r["kpis"][p]["oos_rate"]) <= max_oos + 1e-9]
    return max(ok or [CURRENT], key=lambda p: _value(rows, p))


def main() -> None:
    from app.sim import frn

    ap = argparse.ArgumentParser()
    ap.add_argument("--workers", type=int, default=max(1, (os.cpu_count() or 2) - 2))
    ap.add_argument("--stores", type=int, default=None)
    args = ap.parse_args()
    meta = frn.meta()
    t0 = int(meta.get("t0_day", 59))
    ids = [int(s) for s in meta["heldout_stores"]][:args.stores]
    t = time.perf_counter()
    rows = _pmap(run_store, [(sid, t0) for sid in ids], args.workers, print, "order_exp")
    pols = [f"{s}@{f}" for s in SIGMAS for f in FLOORS]

    # B-gate hien tai (ngoai mau) tu backtest.json de doi chieu
    bt = json.loads(FRN_FILE.read_text(encoding="utf-8")) if FRN_FILE.exists() else {"per_store": []}
    gate_gp = {r["store_id"]: r for r in bt["per_store"]}

    grid = {}
    for p in ["a"] + pols:
        grid[p] = {
            "gain_vs_a": _median(rows, lambda r, p=p: _pct(r["kpis"]["a"]["gross_profit"], r["kpis"][p]["gross_profit"])),
            "vs_current_ewma": _median(rows, lambda r, p=p: _pct(r["kpis"][CURRENT]["gross_profit"], r["kpis"][p]["gross_profit"])),
            "waste": _median(rows, lambda r, p=p: r["kpis"][p]["waste_rate"]),
            "oos": _median(rows, lambda r, p=p: r["kpis"][p]["oos_rate"]),
            "oos_traffic": _median(rows, lambda r, p=p: r["kpis"][p]["oos_traffic"]),
            "share_better_than_current": round(sum(r["kpis"][p]["gross_profit"] > r["kpis"][CURRENT]["gross_profit"]
                                                   for r in rows) / len(rows), 4),
        }

    fold = fold_split({r["store_id"]: r["products"] for r in rows}, 0)
    oos_cur = {f: _median([r for r in rows if fold[r["store_id"]] != f], lambda r: r["kpis"][CURRENT]["oos_rate"])
               for f in (0, 1)}
    selections = {}
    for name, cap in (("max_profit", None), ("oos_not_worse", "current")):
        picks, per = {}, []
        for f in (0, 1):
            learn = [r for r in rows if fold[r["store_id"]] != f]
            picks[f] = choose(learn, pols, oos_cur[f] if cap else None)
            for r in rows:
                if fold[r["store_id"]] == f:
                    k = r["kpis"][picks[f]]
                    g = gate_gp.get(r["store_id"], {})
                    per.append({"store_id": r["store_id"], "policy": picks[f],
                                "gain_vs_a": _pct(r["kpis"]["a"]["gross_profit"], k["gross_profit"]),
                                "vs_current_ewma": _pct(r["kpis"][CURRENT]["gross_profit"], k["gross_profit"]),
                                "vs_b_gate": _pct(g["gp_b_gate"], k["gross_profit"]) if g.get("gp_b_gate") else None,
                                "waste": k["waste_rate"], "oos": k["oos_rate"], "oos_traffic": k["oos_traffic"]})
        selections[name] = {
            "picks": {f"fold{f}": p for f, p in picks.items()},
            **{m: _summary([x[m] for x in per if x[m] is not None])
               for m in ("gain_vs_a", "vs_current_ewma", "vs_b_gate", "waste", "oos", "oos_traffic")},
            "share_better_than_b_gate": round(sum(1 for x in per if (x["vs_b_gate"] or 0) > 0) / len(per), 4),
            "store_18": next((x for x in per if x["store_id"] == 18), None),
        }
    out = {"stores": len(rows), "t0_date": meta.get("t0_date"), "floors": FLOORS, "sigmas": SIGMAS,
           "reference": CURRENT, "grid": grid, "selections": selections,
           "b_gate_from_backtest": {k: bt.get("summary", {}).get(k, {}).get("median") for k in
                                    ("gain_gate", "gate_vs_ewma", "waste_b_gate", "oos_b_gate", "oos_traffic_b_gate")},
           "per_store": rows, "runtime_s": round(time.perf_counter() - t)}
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"{'chinh sach':<22}{'lai/A':>8}{'/EWMA':>8}{'huy':>7}{'het':>7}{'keo':>7}{'thang':>7}")
    for p, g in grid.items():
        print(f"{p:<22}{(g['gain_vs_a'] or 0):>+8.1%}{(g['vs_current_ewma'] or 0):>+8.1%}{g['waste']:>7.1%}"
              f"{g['oos']:>7.1%}{g['oos_traffic']:>7.1%}{g['share_better_than_current']:>7.0%}")
    print(json.dumps({k: {m: (v[m]["median"] if isinstance(v.get(m), dict) and "median" in v[m] else v.get(m)) for m in
                          ("picks", "gain_vs_a", "vs_current_ewma", "vs_b_gate", "waste", "oos", "share_better_than_b_gate")}
                      for k, v in selections.items()}, ensure_ascii=False, indent=1))
    print("B-gate (backtest.json):", out["b_gate_from_backtest"])


if __name__ == "__main__":
    main()

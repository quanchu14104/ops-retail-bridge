"""Vong 2: tim mo hinh du bao tot nhat trong kha nang (Kaggle GPU, ~8-10 gio). Dung lai ham cua experiments_frn.py.

    python experiments_r2.py --feat cross --weighted 0 --xgb-trials 30 --lgb-trials 10 --seeds 3

Cung cach chia voi vong 1 (TEST = 50 diem giu lai, VAL = 100 diem dev, TRAIN = 748 diem; seed 2026).
  1) Do sieu tham so tren TRAIN (moc bt, hoc den ngay 59), cham bang WAPE cuon chieu 37 ngay tren VAL:
       XGBoost (GPU, Optuna), LightGBM (CPU, Optuna), CatBoost (GPU, luoi nho depth x l2).
  2) LightGBM tot nhat: trung binh nhieu seed (bagging) - giam phuong sai.
  3) Ensemble: trong so khong am tren {LightGBM, XGBoost, CatBoost} chon theo WAPE tren VAL.
  4) Hoc lai moi thanh phan (tham so da chon) tren TRAIN + VAL (848 diem) cho ca moc bt va op, cham TEST MOT LAN,
     so voi final_base (29 dac trung, tham so dang chay) hoc lai cung dieu kien.
Vong 3 (--xgb-only --mcw-max 50000): chi XGBoost; vong 2 cho thay min_child_weight tot nhat cham bien 3000 nen mo
rong vung tim, khoi dau tu cau hinh tot nhat vong 2; so XGBoost 1 seed / trung binh nhieu seed / nhieu seed + eta 0,025
tren VAL, roi hoc lai tren TRAIN + VAL va cham TEST nhu tren.
Ket qua: /kaggle/working/r2_summary.json, tom tat in giua =====BRIEF===== va =====END=====.
"""
from __future__ import annotations

import argparse
import itertools
import json
import os
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import experiments_frn as E  # noqa: E402
from experiments_frn import T  # noqa: E402

CATEGORICAL = E.CATEGORICAL
LOG = E.LOG


def cols_for(feat: str) -> list[int]:
    return E.ALL_IDX if feat == "cross" else E.BASE_IDX


# ---------------------------------------------------------------- hoc voi tham so tuy chon
def fit_lgb(S, cols, rows_ok, weighted, valid_from, params, budget_s, seed=7):
    import lightgbm as lgb
    X, y, w, _, td = S
    names = [E.FEAT_X[i] for i in cols]
    tr, va = rows_ok & (td < valid_from), rows_ok & (td >= valid_from)
    mb = int(params.get("max_bin", 255))
    dtr = lgb.Dataset(X[tr][:, cols], y[tr], weight=w[tr] if weighted else None, feature_name=names,
                      categorical_feature=[names.index(c) for c in CATEGORICAL], params={"max_bin": mb})
    dva = lgb.Dataset(X[va][:, cols], y[va], weight=w[va] if weighted else None, reference=dtr)
    t0 = time.time()

    def guard(env):
        if time.time() - t0 > budget_s:
            raise lgb.callback.EarlyStopException(env.iteration, env.evaluation_result_list)

    p = {**T.BASE_PARAMS, "objective": "quantile", "alpha": 0.5, "num_threads": os.cpu_count(), **params,
         "seed": seed, "bagging_seed": seed, "feature_fraction_seed": seed}
    m = lgb.train(p, dtr, num_boost_round=20000, valid_sets=[dva],
                  callbacks=[lgb.early_stopping(300, verbose=False), lgb.log_evaluation(0), guard])
    best = m.best_iteration or m.current_iteration()
    return (lambda Xe: m.predict(Xe[:, cols], num_iteration=best)), {"rounds": int(best), "seconds": round(time.time() - t0)}


def fit_xgb(S, cols, rows_ok, valid_from, params, budget_s, seed=7):
    import xgboost as xgb
    X, y, _, _, td = S
    tr, va = rows_ok & (td < valid_from), rows_ok & (td >= valid_from)
    t0 = time.time()

    class Guard(xgb.callback.TrainingCallback):
        def after_iteration(self, model, epoch, evals_log):
            return time.time() - t0 > budget_s

    mb = int(params.get("max_bin", 256))
    p = {"objective": "reg:quantileerror", "quantile_alpha": 0.5, "tree_method": "hist",
         "device": "cuda" if E.GPU else "cpu", "grow_policy": "lossguide", "max_depth": 0, "eval_metric": "quantile",
         "seed": seed, "nthread": os.cpu_count(), **params, "max_bin": mb}
    dtr = xgb.QuantileDMatrix(X[tr][:, cols], y[tr], max_bin=mb)
    dva = xgb.QuantileDMatrix(X[va][:, cols], y[va], ref=dtr, max_bin=mb)
    m = xgb.train(p, dtr, num_boost_round=20000, evals=[(dva, "valid")], early_stopping_rounds=300,
                  verbose_eval=False, callbacks=[Guard()])
    best = int(getattr(m, "best_iteration", m.num_boosted_rounds() - 1))
    m.set_param({"device": "cpu"})  # du doan tren CPU: tranh canh bao lech thiet bi, du lieu danh gia nho
    return (lambda Xe: m.inplace_predict(Xe[:, cols], iteration_range=(0, best + 1))), {"rounds": best + 1, "seconds": round(time.time() - t0)}


def fit_cat(S, cols, rows_ok, valid_from, params, seed=7):
    import pandas as pd
    from catboost import CatBoostRegressor, Pool
    X, y, _, _, td = S
    names = [E.FEAT_X[i] for i in cols]
    tr, va = np.where(rows_ok & (td < valid_from))[0], np.where(rows_ok & (td >= valid_from))[0]

    def frame(A):
        df = pd.DataFrame(A[:, cols], columns=names)
        for c in CATEGORICAL:
            df[c] = df[c].astype(np.int64)
        return df

    t0 = time.time()
    kw = dict(loss_function="Quantile:alpha=0.5", iterations=10000, learning_rate=0.08, border_count=254,
              od_type="Iter", od_wait=300, verbose=1000, allow_writing_files=False, random_seed=seed, **params)
    dtr, dva = Pool(frame(X[tr]), y[tr], cat_features=CATEGORICAL), Pool(frame(X[va]), y[va], cat_features=CATEGORICAL)
    try:
        m = CatBoostRegressor(task_type="GPU" if E.GPU else "CPU", **kw)
        m.fit(dtr, eval_set=dva, use_best_model=True)
    except Exception as e:
        LOG(f"catboost GPU loi ({e}); chay CPU")
        m = CatBoostRegressor(task_type="CPU", thread_count=os.cpu_count(), **kw)
        m.fit(dtr, eval_set=dva, use_best_model=True)
    return (lambda Xe: m.predict(frame(Xe))), {"rounds": int(m.get_best_iteration() or m.tree_count_), "seconds": round(time.time() - t0)}


def avg(fns):
    return lambda Xe: np.mean([f(Xe) for f in fns], axis=0)


# ---------------------------------------------------------------- ensemble
def best_weights(Ev, names, step=0.1):
    """Trong so khong am, tong = 1, tren luoi `step`: WAPE nho nhat tren tap Ev."""
    grid = np.round(np.arange(0, 1 + 1e-9, step), 3)
    best = (9.0, None)
    for w in itertools.product(grid, repeat=len(names)):
        if abs(sum(w) - 1) > 1e-6:
            continue
        p = sum(wi * Ev.pred[n] for wi, n in zip(w, names))
        s = float(np.abs(p - Ev.y).sum() / Ev.y.sum())
        if s < best[0]:
            best = (s, dict(zip(names, map(float, w))))
    return best[1], best[0]


# ---------------------------------------------------------------- main
def main() -> None:
    import optuna
    optuna.logging.set_verbosity(optuna.logging.WARNING)
    ap = argparse.ArgumentParser()
    ap.add_argument("--data-dir", default="/kaggle/working/frn_raw")
    ap.add_argument("--out", default="/kaggle/working")
    ap.add_argument("--hours", type=float, default=11.3)
    ap.add_argument("--feat", default="cross", choices=["base", "cross"])
    ap.add_argument("--weighted", type=int, default=0)
    ap.add_argument("--xgb-trials", type=int, default=30)
    ap.add_argument("--lgb-trials", type=int, default=10)
    ap.add_argument("--seeds", type=int, default=3)
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--xgb-only", action="store_true",
                    help="vong 3: chi XGBoost, vung tim rong hon (min_child_weight den --mcw-max), bagging seed, eta thap")
    ap.add_argument("--mcw-max", type=float, default=3000)
    args = ap.parse_args()
    t_start = time.time()
    deadline = t_start + args.hours * 3600
    out = Path(args.out)
    rng = np.random.default_rng(2026)
    T.HF = os.environ.get("THANH_LAM_DATA_URL", E.HF_URL)
    cols, weighted = cols_for(args.feat), bool(args.weighted)
    xo = args.xgb_only
    LOG(f"GPU {E.GPU}; dac trung {args.feat}, trong so {weighted}, chi XGBoost {xo}, mcw toi da {args.mcw_max}")

    # ---- du lieu va cach chia: GIONG HET vong 1
    df = T.load(Path(args.data_dir), args.smoke)
    P = T.Panel(df)
    del df
    stores = np.unique(P.store)
    held = np.array([s for s in E.HELDOUT if s in set(stores.tolist())])
    rest = np.array([s for s in stores if s not in set(held.tolist())])
    dev = rng.choice(rest, size=min(E.N_DEV, len(rest) // 3), replace=False)
    train_st = np.array([s for s in rest if s not in set(dev.tolist())])
    held_s, dev_s = np.where(np.isin(P.store, held))[0], np.where(np.isin(P.store, dev))[0]
    train_s = np.where(np.isin(P.store, train_st))[0]
    trdev_s = np.concatenate([train_s, dev_s])
    LOG(f"TEST {len(held)} ({len(held_s)} chuoi), VAL {len(dev)} ({len(dev_s)}), TRAIN {len(train_st)} ({len(train_s)})")
    prof = T.hour_profiles(P)
    D, share = T.recover(P, prof)
    lvl = P.sale[:, :T.CUTOFF + 1].mean(1)
    zero = (P.sale[:, :T.CUTOFF + 1] <= 0).mean(1)
    cuts = np.quantile(lvl[train_s], [1 / 3, 2 / 3])
    vol = np.where(lvl <= cuts[0], "ban_it", np.where(lvl <= cuts[1], "ban_vua", "ban_chay"))
    segments = np.char.add(np.char.add(vol.astype(str), "|"), np.where(zero > 0.3, "lat_nhat", "deu").astype(str))
    step = 3 if args.smoke else 1
    tr_origins = sorted(set(range(E.WINDOW - 1, T.CUTOFF, step)))
    bt_eval = list(range(T.T0, P.T - 1, 3 if args.smoke else 1))
    eval_s = np.concatenate([dev_s, held_s])
    ew_trdev = T.ewma_all(P, trdev_s, tr_origins)
    ew_eval = T.ewma_all(P, eval_s, sorted(set([T.CUTOFF] + bt_eval)))
    sp = lambda ew, idx: {t: (m[idx], s[idx]) for t, (m, s) in ew.items()}  # noqa: E731
    ew_train = sp(ew_trdev, slice(0, len(train_s)))
    nd = len(dev_s)
    ew_dev, ew_held = sp(ew_eval, slice(0, nd)), sp(ew_eval, slice(nd, None))
    g_train, g_trdev = E.groups(P, train_s), E.groups(P, trdev_s)
    sets = {}
    for mode, origins in (("op", [T.CUTOFF]), ("bt", bt_eval)):
        sets[("dev", mode)] = E.EvalSet("dev", P, dev_s, origins, ew_dev, E.groups(P, dev_s), segments)
        sets[("held", mode)] = E.EvalSet("held", P, held_s, origins, ew_held, E.groups(P, held_s), segments)
    LOG("du lieu san sang")
    summary = {"config": vars(args), "tuning": {}, "train": {}}

    def dump():
        summary["results"] = {f"{n}_{m}": E.summarize(Ev, np.random.default_rng(0)) for (n, m), Ev in sets.items()}
        summary["runtime_min"] = round((time.time() - t_start) / 60, 1)
        (out / "r2_summary.json").write_text(json.dumps(summary, indent=1))

    def left():
        return deadline - time.time()

    Ev = sets[("dev", "bt")]
    ok5 = None
    # ---- 1) do sieu tham so tren moc bt
    S = E.build_samples(P, D, share, train_s, [t for t in tr_origins if t < T.T0], T.T0, ew_train, g_train)
    ok5 = S[3] >= 0.5
    vf = T.T0 - 6
    LOG(f"[bt] TRAIN {ok5.sum()} dong")

    def score(fn, name):
        Ev.add(name, fn)
        return E.wape(Ev, name)

    base_fn, info = fit_lgb(S, E.BASE_IDX, ok5, False, vf, {"num_leaves": 127, "min_data_in_leaf": 200,
                                                            "learning_rate": 0.05}, 3600)
    ref = score(base_fn, "tune_ref")
    LOG(f"tham chieu (29 dac trung, lr 0,05): VAL WAPE {ref:.5f} {info}")
    summary["tuning"]["ref_val_wape"] = ref

    # XGBoost (GPU) - Optuna
    def xgb_obj(trial):
        p = {"eta": 0.05, "max_leaves": trial.suggest_int("max_leaves", 15 if xo else 31, 255 if xo else 1023, log=True),
             "min_child_weight": trial.suggest_float("min_child_weight", 100 if xo else 10, args.mcw_max, log=True),
             "subsample": trial.suggest_float("subsample", 0.5, 1.0),
             "colsample_bytree": trial.suggest_float("colsample_bytree", 0.4, 1.0),
             "lambda": trial.suggest_float("lambda", 0.1, 100, log=True),
             "max_bin": trial.suggest_categorical("max_bin", [128, 256, 512])}
        fn, inf = fit_xgb(S, cols, ok5, vf, p, 1800)
        s = score(fn, "tune_xgb")
        LOG(f"xgb trial {trial.number}: {s:.5f} {inf} {p}")
        return s

    xs = optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=7))
    if xo:  # khoi dau tu cau hinh tot nhat vong 2 (V5, 29 dac trung: VAL 0.32849)
        xs.enqueue_trial({"max_leaves": 42, "min_child_weight": 2282.765718381879, "subsample": 0.5250753305197762,
                          "colsample_bytree": 0.6367139059393958, "lambda": 7.55815123258653, "max_bin": 128})
    else:
        xs.enqueue_trial({"max_leaves": 127, "min_child_weight": 200, "subsample": 0.7, "colsample_bytree": 0.8,
                          "lambda": 1.0, "max_bin": 256})
    xs.optimize(xgb_obj, n_trials=2 if args.smoke else args.xgb_trials,
                callbacks=[lambda st, tr: st.stop() if left() < (4 if xo else 8) * 3600 else None])
    xgb_p = {"eta": 0.05, **xs.best_params}
    summary["tuning"]["xgb"] = {"best": xgb_p, "val_wape": xs.best_value, "trials": len(xs.trials)}
    LOG(f"XGB tot nhat: {xs.best_value:.5f} {xgb_p}")
    dump()

    # LightGBM (CPU) - Optuna
    def lgb_obj(trial):  # (bo qua khi --xgb-only)
        p = {"learning_rate": 0.05, "num_leaves": trial.suggest_int("num_leaves", 31, 1023, log=True),
             "min_data_in_leaf": trial.suggest_int("min_data_in_leaf", 20, 3000, log=True),
             "feature_fraction": trial.suggest_float("feature_fraction", 0.4, 1.0),
             "bagging_fraction": trial.suggest_float("bagging_fraction", 0.5, 1.0),
             "lambda_l2": trial.suggest_float("lambda_l2", 0.1, 100, log=True),
             "max_bin": trial.suggest_categorical("max_bin", [127, 255, 511])}
        fn, inf = fit_lgb(S, cols, ok5, weighted, vf, p, 2400)
        s = score(fn, "tune_lgb")
        LOG(f"lgb trial {trial.number}: {s:.5f} {inf} {p}")
        return s

    ls = None if xo else optuna.create_study(direction="minimize", sampler=optuna.samplers.TPESampler(seed=7))
    xo or ls.enqueue_trial({"num_leaves": 127, "min_data_in_leaf": 200, "feature_fraction": 0.8, "bagging_fraction": 0.7,
                      "lambda_l2": 1.0, "max_bin": 255})
    if not xo:
        ls.optimize(lgb_obj, n_trials=2 if args.smoke else args.lgb_trials,
                    callbacks=[lambda st, tr: st.stop() if left() < 6.5 * 3600 else None])
        lgb_p = {**ls.best_params, "learning_rate": 0.03}  # ban cuoi: toc do hoc thap hon, nhu mo hinh dang chay
        summary["tuning"]["lgb"] = {"best": lgb_p, "val_wape": ls.best_value, "trials": len(ls.trials)}
        LOG(f"LGB tot nhat: {ls.best_value:.5f} {lgb_p}")
        dump()

    # CatBoost (GPU) - luoi nho
    cat_res = []
    for depth, l2 in ([] if xo else [(8, 3)] if args.smoke else [(6, 3), (8, 3), (10, 3), (8, 20)]):
        if left() < 5.5 * 3600:
            break
        fn, inf = fit_cat(S, cols, ok5, vf, {"depth": depth, "l2_leaf_reg": l2})
        s = score(fn, "tune_cat")
        cat_res.append({"depth": depth, "l2_leaf_reg": l2, "val_wape": s, **inf})
        LOG(f"cat depth {depth} l2 {l2}: {s:.5f} {inf}")
    if cat_res:
        cat_p = {k: v for k, v in min(cat_res, key=lambda r: r["val_wape"]).items() if k in ("depth", "l2_leaf_reg")}
        summary["tuning"]["cat"] = {"best": cat_p, "grid": cat_res}
    for k in ("tune_ref", "tune_xgb", "tune_lgb", "tune_cat"):
        Ev.pred.pop(k, None)
    del S
    dump()

    # ---- 2-4) cac thanh phan da chon: hoc tren TRAIN (de chon trong so ensemble tren VAL), roi tren TRAIN+VAL (cham TEST)
    seeds = list(range(7, 7 + (1 if args.smoke else args.seeds)))
    budget = lambda k=1: min(3 * 3600, max(600, left() - 1800) / k)  # noqa: E731  khong vuot gioi han 12 gio
    comps = {  # base truoc: final_base la moc so sanh, khong duoc thieu neu het gio
        "base": lambda S, ok, vf: fit_lgb(S, E.BASE_IDX, ok, False, vf, {"num_leaves": 127, "min_data_in_leaf": 200,
                                                                           "learning_rate": 0.03}, budget())[0],
        "xgb_tuned": lambda S, ok, vf: fit_xgb(S, cols, ok, vf, xgb_p, budget())[0],
        "lgb_bag": lambda S, ok, vf: avg([fit_lgb(S, cols, ok, weighted, vf, lgb_p, budget(len(seeds)), seed=s)[0]
                                          for s in seeds]),
        "cat_tuned": lambda S, ok, vf: fit_cat(S, cols, ok, vf, cat_p)[0],
    }
    if xo:  # vong 3: XGBoost 1 seed / trung binh nhieu seed / nhieu seed + eta thap; VAL quyet dinh
        slow = {**xgb_p, "eta": 0.025}
        comps = {
            "base": comps["base"],
            "xgb_tuned": comps["xgb_tuned"],
            "xgb_bag": lambda S, ok, vf: avg([fit_xgb(S, cols, ok, vf, xgb_p, budget(len(seeds)), seed=s)[0]
                                              for s in seeds]),
            "xgb_bag_slow": lambda S, ok, vf: avg([fit_xgb(S, cols, ok, vf, slow, budget(len(seeds)), seed=s)[0]
                                                   for s in seeds]),
        }
    weights = None
    for stage, series, ew, grp, targets_side in (("val", train_s, ew_train, g_train, ("dev",)),
                                                 ("final", trdev_s, ew_trdev, g_trdev, ("held",))):
        for mode, cutoff, origins in (("bt", T.T0, [t for t in tr_origins if t < T.T0]), ("op", T.CUTOFF, tr_origins)):
            if stage == "val" and mode == "op":
                continue  # trong so chon tren VAL cuon chieu (bt) la du; tiet kiem gio cho buoc cuoi
            S = E.build_samples(P, D, share, series, origins, cutoff, ew, grp)
            ok = S[3] >= 0.5
            for name, make in comps.items():
                if left() < (6000 if name == "cat_tuned" and mode == "op" and not args.smoke else 1200):
                    LOG(f"het gio, bo qua {stage} {mode} {name}")  # CatBoost khong co chan thoi gian: can du gio
                    continue
                t0 = time.time()
                fn = make(S, ok, cutoff - 6)
                pref = "final_" if stage == "final" else ""
                for side in targets_side:
                    sets[(side, mode)].add(pref + name, fn)
                summary["train"][f"{stage}_{mode}_{name}"] = round(time.time() - t0)
                LOG(f"[{stage} {mode}] {name}: {time.time() - t0:.0f}s")
                dump()
            if stage == "val":
                names = [n for n in ("lgb_bag", "xgb_tuned", "cat_tuned", "xgb_bag", "xgb_bag_slow") if n in Ev.pred]
                weights, w_val = best_weights(Ev, names)
                summary["ensemble"] = {"weights": weights, "val_bt_wape": w_val,
                                       "components_val_bt_wape": {n: E.wape(Ev, n) for n in names + ["base"] if n in Ev.pred}}
                Ev.pred["ens_w"] = sum(w * Ev.pred[n] for n, w in weights.items())
                LOG(f"trong so ensemble (VAL): {weights}, WAPE {w_val:.5f}")
            else:
                Et = sets[("held", mode)]
                if weights and all("final_" + n in Et.pred for n in weights):
                    Et.pred["final_ens_w"] = sum(w * Et.pred["final_" + n] for n, w in weights.items())
            del S
            dump()

    dump()
    brief = {}
    for key, r in summary["results"].items():
        brief[key] = {m: {"wape": round(x["all"]["wape"], 4), "bias": round(x["all"]["bias"], 4),
                          **({"d_vs_base": round(x["vs_base"]["delta_wape"], 4),
                              "ci90": [round(c, 4) for c in x["vs_base"]["ci90"]],
                              "better": round(x["vs_base"]["share_stores_better"], 2)} if "vs_base" in x else {}),
                          **({"s18": round(x["store_18"]["wape"], 4)} if "store_18" in x else {})}
                      for m, x in r["methods"].items()}
    LOG(f"xong trong {(time.time() - t_start) / 60:.1f} phut")
    print("=====BRIEF=====")
    print(json.dumps({"tuning": summary["tuning"], "ensemble": summary.get("ensemble"), "train": summary["train"],
                      "brief": brief}))
    print("=====END=====")


if __name__ == "__main__":
    main()

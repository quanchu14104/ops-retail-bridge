"""Thu nghiem so sanh cac huong cai tien mo hinh du bao tren FRN (Kaggle GPU T4/P100, ~7-9 gio).

    python experiments_frn.py            # chay day du
    python experiments_frn.py --smoke    # chay thu tren mau nho

Chia du lieu (train / val / test):
  - TEST  = 50 diem trong HELDOUT ben duoi. Chi cham diem cuoi, khong dung de chon.
    LUU Y (01/12/2026): HELDOUT chi trung 27/50 diem voi meta.json cua mo hinh dang chay (27 phan tu dau);
    23 diem sau bi chep sai. Giu nguyen de tai lap ket qua da chay; xem docs/du-bao-ml.md muc 5.9.
  - VAL   = 100 diem dev lay ngau nhien tu 848 diem huan luyen cu: so sanh va CHON bien the.
  - TRAIN = 748 diem con lai. Trong TRAIN, 7 ngay cuoi truoc moc cat lam tap dung som (early stopping) theo thoi gian.
  - Buoc cuoi: cau hinh thang tren VAL duoc HOC LAI tren TRAIN + VAL (848 diem, dung nhu mo hinh dang chay) roi cham
    tren TEST, so voi "final_base" (29 dac trung hien tai, hoc lai cung dieu kien).
Hai moc thoi gian (giong report.json):
  - "op": hoc den ngay 89, danh gia tuan 90-96;
  - "bt": hoc den ngay 59, danh gia cuon chieu moi moc 59..95 (37 ngay) - nhieu diem hon, dung de chon.
Bien the (q50, tham so nhu mo hinh dang chay: num_leaves 127, min_data_in_leaf 200, lr 0,03):
  base      29 dac trung hien tai
  cross     + 9 dac trung CHEO CHUOI trong cung cua hang (luu luong ca cua hang, het hang cung nhom cat1)
  weight    base + trong so mau = muc nen 28 ngay (loss pinball tuong duong WAPE)
  censor03  base + nhan ca ngay het hang vua (ty trong gio con hang 0,3-0,5) lam dich (bot lech chon mau)
  cross_w   cross + weight
  catboost  CatBoost q50 (GPU, toan bo du lieu) tren 29 dac trung
  xgb       XGBoost q50 (GPU) tren 29 dac trung
  ens = TB(base, catboost); ens3 = TB(base, catboost, xgb)
Danh gia tren ngay CON HANG DU GIO (so ban = nhu cau that), giong muc "obs" cua report.json.
Ket qua: /kaggle/working/exp_summary.json (tom tat in cuoi log) va exp_points.npz (tung diem du bao).
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import time
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import train_frn as T  # noqa: E402  (tu dung goi app.engines tu cac file dat canh)

from app.engines.ml_features import CATEGORICAL, FEATURES, MAX_H, WINDOW, build_features, impute_stockouts  # noqa: E402

HF_URL = "https://huggingface.co/datasets/Dingdong-Inc/FreshRetailNet-50K/resolve/main/data/{}.parquet"
# TEST cua thi nghiem. Dinh lay tu meta.json nhung chep sai tu phan tu thu 28: chi 27/50 diem trung (co diem 18)
HELDOUT = [18, 488, 786, 399, 114, 552, 432, 192, 298, 867, 193, 420, 243, 40, 415, 407, 710, 494, 390, 583, 264, 753,
           143, 449, 752, 258, 620, 168, 59, 99, 706, 381, 659, 319, 617, 155, 836, 577, 393, 92, 656, 9, 376, 80, 527,
           160, 316, 858, 509, 434]
N_DEV = 100
CROSS = ["st_trend3", "st_trend7", "st_same_wd", "st_so7", "st_so1", "c1_trend7", "c1_so7", "c1_so1", "st_log_items"]
FEAT_X = list(FEATURES) + CROSS
BASE_IDX = list(range(len(FEATURES)))
ALL_IDX = list(range(len(FEAT_X)))
LGB_PARAMS = {**T.BASE_PARAMS, "num_leaves": 127, "min_data_in_leaf": 200, "objective": "quantile", "alpha": 0.5}
LGB_SPEC = {  # ten: (cot, trong so, nguong ty trong con hang cua dich)
    "base": (BASE_IDX, False, 0.5), "cross": (ALL_IDX, False, 0.5), "weight": (BASE_IDX, True, 0.5),
    "censor03": (BASE_IDX, False, 0.3), "cross_w": (ALL_IDX, True, 0.5),
}
GPU = shutil.which("nvidia-smi") is not None
LOG = T.log


# ---------------------------------------------------------------- dac trung cheo chuoi
def groups(P, series: np.ndarray):
    """Ma nhom (cua hang) va (cua hang, cat1) cho cac chuoi; so mat hang cua moi cua hang."""
    _, st = np.unique(P.store[series], return_inverse=True)
    _, c1 = np.unique(np.stack([P.store[series], P.statics[series, 1]], 1), axis=0, return_inverse=True)
    n_st = np.bincount(st)
    return st, c1.ravel(), n_st


def cross_features(P, series: np.ndarray, t: int, grp) -> np.ndarray:
    """Dac trung chi dung du lieu cua CHINH cua hang do tai moc t (tinh duoc cho mot cua hang doc lap moi).
    Tra ve (n * MAX_H, len(CROSS)), hang xep theo h roi theo chuoi (giong build_features)."""
    st, c1, n_st = grp
    lo = t - WINDOW + 1
    wd = P.weekday[lo:t + 1]
    Yi = impute_stockouts(P.sale[series, lo:t + 1], P.S[series, lo:t + 1], wd)
    Sw = P.S[series, lo:t + 1].astype(float)
    n = len(series)
    den = Yi.mean(1)
    ones = np.ones(n)

    def ratio(code, num, d):
        a = np.bincount(code, weights=num)
        b = np.bincount(code, weights=d)
        return (a / np.maximum(b, 1e-9))[code]

    base = {
        "st_trend3": ratio(st, Yi[:, -3:].mean(1), den),
        "st_trend7": ratio(st, Yi[:, -7:].mean(1), den),
        "st_so7": ratio(st, Sw[:, -7:].mean(1), ones),
        "st_so1": ratio(st, Sw[:, -1], ones),
        "c1_trend7": ratio(c1, Yi[:, -7:].mean(1), den),
        "c1_so7": ratio(c1, Sw[:, -7:].mean(1), ones),
        "c1_so1": ratio(c1, Sw[:, -1], ones),
        "st_log_items": np.log(n_st[st].astype(float)),
    }
    rows = []
    for h in range(1, MAX_H + 1):
        tw = P.weekday[t + h]
        f = dict(base)
        f["st_same_wd"] = ratio(st, Yi[:, wd == tw].mean(1), den)
        rows.append(np.column_stack([f[c] for c in CROSS]))
    return np.vstack(rows).astype(np.float32)


def features(P, series, t, ew, grp):
    X, level = build_features(P.sale[series], P.S[series], t, range(1, MAX_H + 1), P.weekday, P.holiday,
                              P.statics[series], ewma=ew[t])
    return np.hstack([X, cross_features(P, series, t, grp)]), level


# ---------------------------------------------------------------- tap mau (giu ca ngay het hang vua de bien the censor03)
def build_samples(P, D, share, series, origins, target_max, ew, grp):
    Xs, ys, ws, shs, tds = [], [], [], [], []
    n = len(series)
    for t in origins:
        X, level = features(P, series, t, ew, grp)
        for h in range(1, MAX_H + 1):
            d = t + h
            if d > target_max:
                continue
            sh = share[series, d]
            ok = (level > 0) & (sh >= 0.3)
            Xs.append(X[(h - 1) * n:h * n][ok])
            ys.append((D[series, d] / np.where(level > 0, level, 1))[ok])
            ws.append(level[ok])
            shs.append(sh[ok])
            tds.append(np.full(ok.sum(), d, dtype=np.int16))
    return (np.vstack(Xs), np.concatenate(ys).astype(np.float32), np.concatenate(ws).astype(np.float32),
            np.concatenate(shs).astype(np.float32), np.concatenate(tds))


# ---------------------------------------------------------------- hoc
def fit_lgb(S, cols, rows_ok, weighted, valid_from, lr, smoke, budget_s):
    import lightgbm as lgb
    X, y, w, _, td = S
    names = [FEAT_X[i] for i in cols]
    cat_idx = [names.index(c) for c in CATEGORICAL]
    tr = rows_ok & (td < valid_from)
    va = rows_ok & (td >= valid_from)
    dtr = lgb.Dataset(X[tr][:, cols], y[tr], weight=w[tr] if weighted else None, feature_name=names,
                      categorical_feature=cat_idx, params={"max_bin": 255})
    dva = lgb.Dataset(X[va][:, cols], y[va], weight=w[va] if weighted else None, reference=dtr)
    t0 = time.time()

    def guard(env):
        if time.time() - t0 > budget_s:
            raise lgb.callback.EarlyStopException(env.iteration, env.evaluation_result_list)

    p = {**LGB_PARAMS, "learning_rate": lr, "num_threads": os.cpu_count()}
    m = lgb.train(p, dtr, num_boost_round=40 if smoke else 20000, valid_sets=[dva],
                  callbacks=[lgb.early_stopping(300, verbose=False), lgb.log_evaluation(0), guard])
    best = m.best_iteration or m.current_iteration()
    info = {"rounds": int(best), "seconds": round(time.time() - t0), "train_rows": int(tr.sum()),
            "valid_rows": int(va.sum()), "valid_pinball": float(m.best_score["valid_0"]["quantile"])}
    return (lambda Xe: m.predict(Xe[:, cols], num_iteration=best)), info, m


def fit_cat(S, rows_ok, valid_from, smoke, budget_s, rng, cpu_rows=5_000_000):
    """CatBoost q50. Co GPU: toan bo du lieu; khong co: mau con `cpu_rows` dong."""
    import pandas as pd
    from catboost import CatBoostRegressor, Pool
    X, y, _, _, td = S
    names = list(FEATURES)
    tr = np.where(rows_ok & (td < valid_from))[0]
    va = np.where(rows_ok & (td >= valid_from))[0]
    if not GPU and len(tr) > cpu_rows:
        tr = np.sort(rng.choice(tr, cpu_rows, replace=False))
        va = np.sort(rng.choice(va, min(len(va), cpu_rows // 5), replace=False))

    def frame(A):
        df = pd.DataFrame(A[:, BASE_IDX], columns=names)
        for c in CATEGORICAL:
            df[c] = df[c].astype(np.int64)
        return df

    t0 = time.time()
    kw = dict(loss_function="Quantile:alpha=0.5", iterations=60 if smoke else 8000, learning_rate=0.08, depth=8,
              l2_leaf_reg=3, border_count=254, od_type="Iter", od_wait=300, verbose=500, allow_writing_files=False,
              random_seed=7)
    dtr, dva = Pool(frame(X[tr]), y[tr], cat_features=CATEGORICAL), Pool(frame(X[va]), y[va], cat_features=CATEGORICAL)
    device = "GPU" if GPU else "CPU"
    try:
        m = CatBoostRegressor(task_type=device, **({"devices": "0"} if GPU else {"thread_count": os.cpu_count()}), **kw)
        m.fit(dtr, eval_set=dva, use_best_model=True)
    except Exception as e:  # GPU khong ho tro / loi bo nho: lui ve CPU
        LOG(f"catboost {device} loi ({e}); chay CPU")
        device = "CPU"
        m = CatBoostRegressor(task_type="CPU", thread_count=os.cpu_count(), **kw)
        m.fit(dtr, eval_set=dva, use_best_model=True)
    info = {"rounds": int(m.get_best_iteration() or m.tree_count_), "seconds": round(time.time() - t0),
            "train_rows": int(len(tr)), "valid_rows": int(len(va)), "device": device,
            "valid_pinball": float(m.get_best_score().get("validation", {}).get("Quantile:alpha=0.5", np.nan))}
    return (lambda Xe: m.predict(frame(Xe))), info


def fit_xgb(S, rows_ok, valid_from, smoke, budget_s):
    import xgboost as xgb
    X, y, _, _, td = S
    tr = rows_ok & (td < valid_from)
    va = rows_ok & (td >= valid_from)
    t0 = time.time()

    class Guard(xgb.callback.TrainingCallback):
        def after_iteration(self, model, epoch, evals_log):
            return time.time() - t0 > budget_s

    p = {"objective": "reg:quantileerror", "quantile_alpha": 0.5, "tree_method": "hist",
         "device": "cuda" if GPU else "cpu", "grow_policy": "lossguide", "max_leaves": 127, "max_depth": 0,
         "min_child_weight": 200, "subsample": 0.7, "colsample_bytree": 0.8, "lambda": 1.0, "eta": 0.05,
         "max_bin": 256, "eval_metric": "quantile", "seed": 7, "nthread": os.cpu_count()}
    dtr = xgb.QuantileDMatrix(X[tr][:, BASE_IDX], y[tr], max_bin=256)
    dva = xgb.QuantileDMatrix(X[va][:, BASE_IDX], y[va], ref=dtr)
    m = xgb.train(p, dtr, num_boost_round=40 if smoke else 20000, evals=[(dva, "valid")],
                  early_stopping_rounds=300, verbose_eval=False, callbacks=[Guard()])
    best = int(getattr(m, "best_iteration", m.num_boosted_rounds() - 1))
    info = {"rounds": best + 1, "seconds": round(time.time() - t0), "train_rows": int(tr.sum()),
            "valid_rows": int(va.sum()), "device": p["device"], "valid_pinball": float(getattr(m, "best_score", np.nan))}
    return (lambda Xe: m.inplace_predict(Xe[:, BASE_IDX], iteration_range=(0, best + 1))), info


# ---------------------------------------------------------------- danh gia
class EvalSet:
    """Cache dac trung + dich cua mot tap diem ban o cac moc du bao; luu du bao cua tung bien the."""

    def __init__(self, name, P, series, origins, ew, grp, segments):
        self.name, self.origins = name, origins
        self.cache = {t: features(P, series, t, ew, grp) for t in origins}
        st, y, seg, hh, tt, ewm, keep = [], [], [], [], [], [], []
        n = len(series)
        for t in origins:
            for h in range(1, MAX_H + 1):
                d = t + h
                if d >= P.T:
                    keep.append(np.zeros(n, bool))
                    continue
                ok = P.stock_hours[series, d] == 0
                keep.append(ok)
                st.append(P.store[series][ok])
                y.append(P.sale[series, d][ok])
                seg.append(segments[series][ok])
                hh.append(np.full(ok.sum(), h, np.int8))
                tt.append(np.full(ok.sum(), t, np.int16))
                ewm.append(ew[t][0][ok, h - 1])
        self.keep = keep
        self.store, self.y, self.seg = np.concatenate(st), np.concatenate(y), np.concatenate(seg)
        self.h, self.t = np.concatenate(hh), np.concatenate(tt)
        self.pred = {"ewma_oc": np.concatenate(ewm)}
        self.n = n

    def add(self, name, predict_fn):
        out, k = [], 0
        for t in self.origins:
            X, level = self.cache[t]
            r = np.maximum(predict_fn(X), 0).reshape(MAX_H, self.n).T * level[:, None]
            for h in range(1, MAX_H + 1):
                ok = self.keep[k]
                k += 1
                if ok.any():
                    out.append(r[ok, h - 1])
        self.pred[name] = np.concatenate(out)

    def ensembles(self, prefix=""):
        p = self.pred
        b, c, x = p.get(prefix + "base"), p.get(prefix + "catboost"), p.get(prefix + "xgb")
        if b is not None and c is not None:
            p[prefix + "ens"] = 0.5 * (b + c)
            if x is not None:
                p[prefix + "ens3"] = (b + c + x) / 3


def wape(E: EvalSet, name: str) -> float:
    return float(np.abs(E.pred[name] - E.y).sum() / E.y.sum())


def metrics(y, p):
    s = float(y.sum())
    return {"wape": float(np.abs(p - y).sum() / s), "bias": float((p - y).sum() / s), "n": int(y.size)}


def paired(E: EvalSet, name: str, ref: str, rng, B: int = 1000) -> dict:
    """Chenh lech WAPE (bien the - ref) va khoang tin cay 90% bootstrap theo DIEM BAN (cap doi)."""
    stores, inv = np.unique(E.store, return_inverse=True)
    ys = np.bincount(inv, weights=E.y)
    a = np.bincount(inv, weights=np.abs(E.pred[name] - E.y))
    b = np.bincount(inv, weights=np.abs(E.pred[ref] - E.y))
    diff = (a.sum() - b.sum()) / ys.sum()
    boots = []
    for _ in range(B):
        k = rng.integers(0, len(stores), len(stores))
        boots.append((a[k].sum() - b[k].sum()) / ys[k].sum())
    better = float(np.mean(a / np.maximum(ys, 1e-9) < b / np.maximum(ys, 1e-9)))
    return {"delta_wape": float(diff), "ci90": [float(np.percentile(boots, 5)), float(np.percentile(boots, 95))],
            "share_stores_better": better, "stores": int(len(stores))}


def summarize(E: EvalSet, rng) -> dict:
    out = {"points": int(E.y.size), "stores": int(len(np.unique(E.store))), "methods": {}}
    for name, p in E.pred.items():
        r = {"all": metrics(E.y, p)}
        for s in np.unique(E.seg):
            m = E.seg == s
            r[str(s)] = metrics(E.y[m], p[m])
        if (E.store == 18).any():
            m = E.store == 18
            r["store_18"] = metrics(E.y[m], p[m])
        ref = "final_base" if name.startswith("final_") else "base"
        if name not in ("base", "final_base", "ewma_oc") and ref in E.pred:
            r["vs_base"] = paired(E, name, ref, rng)
        if name != "ewma_oc":
            r["vs_ewma"] = paired(E, name, "ewma_oc", rng)
        out["methods"][name] = r
    return out


# ---------------------------------------------------------------- main
def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--smoke", action="store_true")
    ap.add_argument("--data-dir", default="/kaggle/working/frn_raw")
    ap.add_argument("--out", default="/kaggle/working")
    ap.add_argument("--hours", type=float, default=11.3)
    ap.add_argument("--lr", type=float, default=0.03)
    ap.add_argument("--variants", default="base,cross,weight,censor03,cross_w,catboost,xgb")
    args = ap.parse_args()
    t_start = time.time()
    deadline = t_start + args.hours * 3600
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(2026)
    T.HF = os.environ.get("THANH_LAM_DATA_URL", HF_URL)
    LOG(f"GPU: {GPU}, CPU: {os.cpu_count()}")

    df = T.load(Path(args.data_dir), args.smoke)
    P = T.Panel(df)
    del df
    LOG(f"panel {P.n} chuoi x {P.T} ngay")
    stores = np.unique(P.store)
    held = np.array([s for s in HELDOUT if s in set(stores.tolist())])
    rest = np.array([s for s in stores if s not in set(held.tolist())])
    dev = rng.choice(rest, size=min(N_DEV, len(rest) // 3), replace=False)
    train_st = np.array([s for s in rest if s not in set(dev.tolist())])
    held_s, dev_s = np.where(np.isin(P.store, held))[0], np.where(np.isin(P.store, dev))[0]
    train_s = np.where(np.isin(P.store, train_st))[0]
    trdev_s = np.concatenate([train_s, dev_s])
    LOG(f"TEST {len(held)} diem ({len(held_s)} chuoi), VAL {len(dev)} ({len(dev_s)}), TRAIN {len(train_st)} ({len(train_s)})")

    prof = T.hour_profiles(P)
    D, share = T.recover(P, prof)
    P.fullprice = (P.discount >= 0.98) & (P.activity == 0)
    lvl = P.sale[:, :T.CUTOFF + 1].mean(1)
    zero = (P.sale[:, :T.CUTOFF + 1] <= 0).mean(1)
    cuts = np.quantile(lvl[train_s], [1 / 3, 2 / 3])
    vol = np.where(lvl <= cuts[0], "ban_it", np.where(lvl <= cuts[1], "ban_vua", "ban_chay"))
    segments = np.char.add(np.char.add(vol.astype(str), "|"), np.where(zero > 0.3, "lat_nhat", "deu").astype(str))

    step = 3 if args.smoke else 1
    tr_origins = sorted(set(range(WINDOW - 1, T.CUTOFF, step)))
    bt_eval_origins = list(range(T.T0, P.T - 1, 3 if args.smoke else 1))
    eval_s = np.concatenate([dev_s, held_s])
    t0 = time.time()
    ew_trdev = T.ewma_all(P, trdev_s, tr_origins)
    ew_eval = T.ewma_all(P, eval_s, sorted(set([T.CUTOFF] + bt_eval_origins)))
    LOG(f"EWMA xong: {time.time() - t0:.0f}s")

    def split_ew(ew, idx):
        return {t: (m[idx], s[idx]) for t, (m, s) in ew.items()}

    ew_train = split_ew(ew_trdev, slice(0, len(train_s)))
    nd = len(dev_s)
    ew_dev, ew_held = split_ew(ew_eval, slice(0, nd)), split_ew(ew_eval, slice(nd, None))
    g_train, g_trdev, g_dev, g_held = groups(P, train_s), groups(P, trdev_s), groups(P, dev_s), groups(P, held_s)

    sets = {}
    for mode, origins in (("op", [T.CUTOFF]), ("bt", bt_eval_origins)):
        sets[("dev", mode)] = EvalSet("dev", P, dev_s, origins, ew_dev, g_dev, segments)
        sets[("held", mode)] = EvalSet("held", P, held_s, origins, ew_held, g_held, segments)
    LOG("cache danh gia xong")

    summary = {"config": {"lr": args.lr, "params": {k: v for k, v in LGB_PARAMS.items() if k != "verbose"},
                          "gpu": GPU, "test_stores": len(held), "val_stores": len(dev), "train_stores": len(train_st),
                          "val_store_ids": [int(s) for s in dev], "smoke": args.smoke},
               "train": {}, "importance_cross": {}, "selection": {}}

    def dump():
        res = {}
        for (name, mode), E in sets.items():
            res[f"{name}_{mode}"] = summarize(E, np.random.default_rng(0))
        summary["results"] = res
        summary["runtime_min"] = round((time.time() - t_start) / 60, 1)
        (out / "exp_summary.json").write_text(json.dumps(summary, indent=1))
        np.savez_compressed(out / "exp_points.npz", **{f"{n}_{m}__{k}": v for (n, m), E in sets.items()
                                                       for k, v in [("store", E.store), ("y", E.y), ("h", E.h),
                                                                    ("t", E.t), ("seg", E.seg)] + list(E.pred.items())})

    def budget():
        return max(600.0, min(3 * 3600.0, deadline - time.time() - 3600))

    def train_one(v, S, cutoff, targets, prefix=""):
        """Hoc bien the v tren tap mau S, them du bao vao cac tap danh gia `targets` voi ten prefix + v."""
        if deadline - time.time() < 1800:
            LOG(f"het gio, bo qua {prefix}{v}")
            return None
        if v == "catboost":
            fn, info = fit_cat(S, S[3] >= 0.5, cutoff - 6, args.smoke, budget(), rng)
        elif v == "xgb":
            fn, info = fit_xgb(S, S[3] >= 0.5, cutoff - 6, args.smoke, budget())
        else:
            cols, weighted, thr = LGB_SPEC[v]
            fn, info, model = fit_lgb(S, cols, S[3] >= thr, weighted, cutoff - 6, args.lr, args.smoke, budget())
            if v == "cross" and not prefix and cutoff == T.CUTOFF:
                imp = model.feature_importance("gain")
                summary["importance_cross"] = {FEAT_X[i]: round(float(x / imp.sum()), 4) for i, x in
                                               sorted(zip(cols, imp), key=lambda z: -z[1])}
        for E in targets:
            E.add(prefix + v, fn)
            E.ensembles(prefix)
        return info

    variants = args.variants.split(",")
    modes = (("bt", T.T0, [t for t in tr_origins if t < T.T0]), ("op", T.CUTOFF, tr_origins))
    # ---- 1) hoc tren TRAIN, so tren VAL (va ghi lai TEST de tham khao)
    for mode, cutoff, origins in modes:
        S = build_samples(P, D, share, train_s, origins, cutoff, ew_train, g_train)
        LOG(f"[{mode}] TRAIN {len(S[1])} dong ({(S[3] >= 0.5).sum()} dong voi nguong 0,5)")
        for v in variants:
            info = train_one(v, S, cutoff, [sets[("dev", mode)], sets[("held", mode)]])
            if info:
                summary["train"][f"{mode}_{v}"] = info
                LOG(f"[{mode}] {v}: {info}")
                dump()
        del S

    # ---- 2) chon tren VAL (cuon chieu 37 ngay, nhieu diem nhat): LightGBM tot nhat, co dung ensemble khong
    Ev = sets[("dev", "bt")]
    lgb_scores = {v: wape(Ev, v) for v in LGB_SPEC if v in Ev.pred}
    best_lgb = min(lgb_scores, key=lambda v: (round(lgb_scores[v], 4), v != "base")) if lgb_scores else "base"
    ens_scores = {v: wape(Ev, v) for v in ("ens", "ens3") if v in Ev.pred}
    use_ens = bool(ens_scores) and min(ens_scores.values()) < lgb_scores.get(best_lgb, 1) - 0.001
    summary["selection"] = {"rule": "WAPE nho nhat tren VAL, danh gia cuon chieu (bt); hoa thi giu base",
                            "val_bt_wape": {k: round(v, 5) for k, v in {**lgb_scores, **ens_scores}.items()},
                            "best_lgb": best_lgb, "use_ensemble": use_ens}
    LOG(f"chon tren VAL: {summary['selection']}")

    # ---- 3) hoc lai tren TRAIN + VAL (848 diem) roi cham tren TEST
    final = ["base"] + ([best_lgb] if best_lgb != "base" else []) + (["catboost", "xgb"] if use_ens else [])
    for mode, cutoff, origins in modes:
        S = build_samples(P, D, share, trdev_s, origins, cutoff, ew_trdev, g_trdev)
        LOG(f"[final {mode}] TRAIN+VAL {len(S[1])} dong")
        for v in final:
            info = train_one(v, S, cutoff, [sets[("held", mode)]], prefix="final_")
            if info:
                summary["train"][f"final_{mode}_{v}"] = info
                LOG(f"[final {mode}] {v}: {info}")
                dump()
        del S

    dump()
    LOG(f"xong trong {(time.time() - t_start) / 60:.1f} phut")
    brief = {}
    for key, r in summary["results"].items():
        brief[key] = {m: {"wape": round(x["all"]["wape"], 4), "bias": round(x["all"]["bias"], 4),
                          **({"d_vs_base": round(x["vs_base"]["delta_wape"], 4),
                              "ci90": [round(c, 4) for c in x["vs_base"]["ci90"]],
                              "better": round(x["vs_base"]["share_stores_better"], 2)} if "vs_base" in x else {}),
                          **({"s18": round(x["store_18"]["wape"], 4)} if "store_18" in x else {})}
                      for m, x in r["methods"].items()}
    print("=====BRIEF=====")
    print(json.dumps({"selection": summary["selection"], "train": summary["train"], "brief": brief,
                      "importance_cross": summary["importance_cross"]}))
    print("=====END=====")


if __name__ == "__main__":
    main()

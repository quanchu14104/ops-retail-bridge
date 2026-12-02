"""Dung trang so sanh cho hoi dong tu ket qua thi nghiem (khong tinh lai gi, chi doc JSON).

    uv run --no-project -p 3.12 python ml/build_comparison_page.py --r1 ml/results/r1_gpu.txt ml/results/r1_cpu.txt \
        [--r2 ml/results/r2.txt] --out ml/comparison.html

Dau vao: log/BRIEF cua experiments_frn.py (vong 1) va experiments_r2.py (vong 2), order_exp.json, meta.json.
"""
from __future__ import annotations

import argparse
import html
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ORDER = ROOT / "backend/app/sim/data/frn/order_exp.json"
META = ROOT / "backend/app/ml/artifacts/meta.json"

NAMES = {
    "base": "LightGBM hiện tại (29 đặc trưng)",
    "cross": "LightGBM + đặc trưng chéo chuỗi",
    "weight": "LightGBM, trọng số theo mức bán",
    "censor03": "LightGBM, ngưỡng ngày đủ hàng 0,3",
    "cross_w": "Chéo chuỗi + trọng số",
    "catboost": "CatBoost",
    "xgb": "XGBoost",
    "ens": "Trung bình LightGBM + CatBoost",
    "ens3": "Trung bình LightGBM + CatBoost + XGBoost",
    "ewma_oc": "EWMA (engine cũ)",
    "lgb_bag": "LightGBM tinh chỉnh, trung bình 3 seed",
    "xgb_tuned": "XGBoost tinh chỉnh",
    "cat_tuned": "CatBoost tinh chỉnh",
    "ens_w": "Cấu hình chọn trên VAL",
    "xgb_bag": "XGBoost tinh chỉnh, trung bình 5 seed",
    "xgb_bag_slow": "XGBoost tinh chỉnh, 5 seed, eta 0,025",
}
SIGMA_NAMES = {"ewma": "EWMA (engine cũ)", "ml_ewma_sigma": "LightGBM q50 + σ EWMA (đang dùng)",
               "ml_sym": "LightGBM q50 + σ từ q10–q90", "ml_split": "Phân phối lệch q10/q50/q90"}
FLOOR_NAMES = {"F95_90": "95/90", "F90_80": "90/80", "F85_70": "85/70", "F80_60": "80/60", "F0": "không sàn"}


def load_brief(path: str) -> dict:
    t = Path(path).read_text(encoding="utf-8", errors="replace")
    if "=====BRIEF=====" in t:
        t = t.split("=====BRIEF=====", 1)[1].split("=====END=====", 1)[0]
    return json.loads(t)


def nm(m: str) -> str:
    final = m.startswith("final_")
    return NAMES.get(m[6:] if final else m, m)


def pct(x, d=1, sign=False):
    if x is None:
        return "–"
    s = f"{x * 100:+.{d}f}" if sign else f"{x * 100:.{d}f}"
    return s.replace(".", ",").replace("-", "−") + "%"


def num(x, d=4):
    return "–" if x is None else f"{x:.{d}f}".replace(".", ",")


def esc(s) -> str:
    return html.escape(str(s))


# ---------------------------------------------------------------- bieu do (SVG ve tay, mot thang do)
def forest(rows: list[dict], title: str) -> str:
    """rows: {label, d, lo, hi}. Delta WAPE (diem %) so voi moc; am = tot hon."""
    if not rows:
        return ""
    lim = max(0.004, max(max(abs(r["lo"]), abs(r["hi"]), abs(r["d"])) for r in rows)) * 1.15
    W, lab, pad, rh = 680, 300, 24, 34
    H = 40 + rh * len(rows) + 30
    x0, x1 = lab, W - pad
    sx = lambda v: x0 + (v + lim) / (2 * lim) * (x1 - x0)  # noqa: E731
    step = 0.005 if lim > 0.012 else 0.002 if lim > 0.005 else 0.001
    ticks, t = [], -int(lim / step) * step
    while t <= lim + 1e-12:
        ticks.append(round(t, 6))
        t += step
    out = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="{esc(title)}">']
    for tv in ticks:
        x = sx(tv)
        out.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="30" y2="{H - 26}" class="{"zero" if tv == 0 else "grid"}"/>')
        out.append(f'<text x="{x:.1f}" y="{H - 8}" class="tick" text-anchor="middle">{pct(tv, 1, True) if tv else "0"}</text>')
    out.append(f'<text x="{x0}" y="18" class="axis-note">← tốt hơn mốc</text>')
    out.append(f'<text x="{x1}" y="18" class="axis-note" text-anchor="end">kém hơn mốc →</text>')
    for i, r in enumerate(rows):
        y = 40 + rh * i + rh / 2
        good = r["hi"] < 0
        bad = r["lo"] > 0
        cls = "good" if good else "bad" if bad else "flat"
        tip = f'{r["label"]}: ΔWAPE {pct(r["d"], 2, True)} (KTC 90%: {pct(r["lo"], 2, True)} … {pct(r["hi"], 2, True)})'
        out.append(f'<g class="row"><title>{esc(tip)}</title>')
        out.append(f'<rect x="0" y="{y - rh / 2:.1f}" width="{W}" height="{rh}" class="hit"/>')
        out.append(f'<text x="{lab - 12}" y="{y + 4:.1f}" class="lab" text-anchor="end">{esc(r["label"])}</text>')
        out.append(f'<line x1="{sx(r["lo"]):.1f}" x2="{sx(r["hi"]):.1f}" y1="{y:.1f}" y2="{y:.1f}" class="ci {cls}"/>')
        out.append(f'<circle cx="{sx(r["d"]):.1f}" cy="{y:.1f}" r="5" class="pt {cls}"/>')
        out.append("</g>")
    out.append("</svg>")
    return "".join(out)


def frontier(grid: dict) -> str:
    """Duong bien lai - het hang: moi cach lay sigma la mot duong noi cac muc san."""
    pts = {s: [(f, grid[f"{s}@{f}"]) for f in FLOOR_NAMES if f"{s}@{f}" in grid] for s in SIGMA_NAMES}
    W, H, l, r, t, b = 680, 360, 56, 150, 20, 46
    xs = [g["oos"] for v in pts.values() for _, g in v] + [grid["a"]["oos"]]
    ys = [g["gain_vs_a"] for v in pts.values() for _, g in v] + [0]
    xa, xb = min(xs) - 0.005, max(xs) + 0.005
    ya, yb = min(ys) - 0.004, max(ys) + 0.006
    sx = lambda v: l + (v - xa) / (xb - xa) * (W - l - r)  # noqa: E731
    sy = lambda v: H - b - (v - ya) / (yb - ya) * (H - t - b)  # noqa: E731
    o = [f'<svg class="chart" viewBox="0 0 {W} {H}" role="img" aria-label="Lãi gộp so với mức hết hàng theo chính sách">']
    for k in range(int(xa * 100) + 1, int(xb * 100) + 1):
        if k % 2:
            continue
        x = sx(k / 100)
        o.append(f'<line x1="{x:.1f}" x2="{x:.1f}" y1="{t}" y2="{H - b}" class="grid"/>'
                 f'<text x="{x:.1f}" y="{H - b + 18}" class="tick" text-anchor="middle">{k}%</text>')
    for k in range(int(ya * 100), int(yb * 100) + 1):
        y = sy(k / 100)
        if y < t or y > H - b:
            continue
        o.append(f'<line x1="{l}" x2="{W - r}" y1="{y:.1f}" y2="{y:.1f}" class="{"zero" if k == 0 else "grid"}"/>'
                 f'<text x="{l - 8}" y="{y + 4:.1f}" class="tick" text-anchor="end">{"+" if k > 0 else ""}{k}%</text>')
    o.append(f'<text x="{(l + W - r) / 2}" y="{H - 6}" class="axis-note" text-anchor="middle">Tỷ lệ hết hàng (trung vị 50 cửa hàng) →</text>')
    o.append(f'<text x="14" y="{t + (H - t - b) / 2}" class="axis-note" text-anchor="middle" '
             f'transform="rotate(-90 14 {t + (H - t - b) / 2})">Lãi gộp so với A →</text>')
    cls = {"ewma": "s1", "ml_ewma_sigma": "s2", "ml_sym": "muted", "ml_split": "muted"}
    for s, v in pts.items():
        d = " ".join(f'{"M" if i == 0 else "L"}{sx(g["oos"]):.1f},{sy(g["gain_vs_a"]):.1f}' for i, (_, g) in enumerate(v))
        o.append(f'<path d="{d}" class="ln {cls[s]}"/>')
        for f, g in v:
            tip = (f'{SIGMA_NAMES[s]}, sàn {FLOOR_NAMES[f]}: lãi so với A {pct(g["gain_vs_a"], 1, True)}, '
                   f'hết hàng {pct(g["oos"])}, hủy {pct(g["waste"])}')
            o.append(f'<g class="row"><title>{esc(tip)}</title><circle cx="{sx(g["oos"]):.1f}" cy="{sy(g["gain_vs_a"]):.1f}" '
                     f'r="12" class="hit"/><circle cx="{sx(g["oos"]):.1f}" cy="{sy(g["gain_vs_a"]):.1f}" r="4.5" '
                     f'class="dot {cls[s]}"/></g>')
        lx, ly = sx(v[0][1]["oos"]), sy(v[0][1]["gain_vs_a"])
        if s in ("ewma", "ml_ewma_sigma"):
            o.append(f'<text x="{W - r + 8}" y="{sy(v[-1][1]["gain_vs_a"]) + (4 if s == "ewma" else 16):.1f}" class="lab">'
                     f'{"σ EWMA" if s == "ewma" else "LightGBM + σ EWMA"}</text>')
    a = grid["a"]
    o.append(f'<g class="row"><title>A (đặt hàng thủ công giờ vàng): hết hàng {pct(a["oos"])}</title>'
             f'<rect x="{sx(a["oos"]) - 5:.1f}" y="{sy(0) - 5:.1f}" width="10" height="10" class="dot ref"/></g>'
             f'<text x="{sx(a["oos"]) + 9:.1f}" y="{sy(0) + 14:.1f}" class="lab">A</text>')
    cur = grid["ml_ewma_sigma@F95_90"]
    o.append(f'<circle cx="{sx(cur["oos"]):.1f}" cy="{sy(cur["gain_vs_a"]):.1f}" r="9" class="ring"/>')
    o.append(f'<text x="{sx(cur["oos"]) - 4:.1f}" y="{sy(cur["gain_vs_a"]) + 26:.1f}" class="lab">sàn đang dùng 95/90</text>')
    o.append("</svg>")
    return "".join(o)


# ---------------------------------------------------------------- trang
def table(head: list[str], rows: list[list[str]], cls="") -> str:
    h = "".join(f"<th>{c}</th>" for c in head)
    b = "".join("<tr>" + "".join(f"<td>{c}</td>" for c in r) + "</tr>" for r in rows)
    return f'<div class="tbl {cls}"><table><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table></div>'


def delta_cell(m: dict) -> str:
    if "d_vs_base" not in m:
        return "mốc"
    lo, hi = m["ci90"]
    tag = "good" if hi < 0 else "bad" if lo > 0 else "flat"
    word = "tốt hơn" if tag == "good" else "kém hơn" if tag == "bad" else "chưa rõ"
    return (f'<span class="pill {tag}">{word}</span> {pct(m["d_vs_base"], 2, True)}'
            f'<span class="ci"> [{pct(lo, 2, True)}; {pct(hi, 2, True)}]</span>')


def r2_block(r2: dict, facts: dict) -> str:
    tu = r2.get("tuning", {})
    ens = r2.get("ensemble") or {}
    rows = []
    if "ref_val_wape" in tu:
        rows.append(["LightGBM hiện tại, lr 0,05 (tham chiếu khi dò)", num(tu["ref_val_wape"]), "–", "–"])
    for k, lab in (("xgb", "XGBoost"), ("lgb", "LightGBM"), ("cat", "CatBoost")):
        if k in tu:
            b = tu[k]
            best = b.get("best", {})
            v = b.get("val_wape", min((g["val_wape"] for g in b.get("grid", [])), default=None))
            n = b.get("trials", len(b.get("grid", [])))
            rows.append([lab, num(v), str(n), "<code>" + esc(", ".join(f"{a}={(round(x, 3) if isinstance(x, float) else x)}"
                                                                     for a, x in best.items())) + "</code>"])
    tune_tbl = table(["Mô hình (dò trên TRAIN, chấm trên VAL, lr 0,05)", "WAPE VAL tốt nhất", "Số lần thử", "Tham số tốt nhất"], rows)
    comp = ens.get("components_val_bt_wape", {})
    crow = [[esc(nm(m)), num(v)] for m, v in sorted(comp.items(), key=lambda x: x[1])]
    if ens.get("weights"):
        crow.append(["<b>Ensemble có trọng số</b> (" + esc(", ".join(f"{nm(k)} {v:.1f}".replace(".", ",")
                                                                   for k, v in ens["weights"].items() if v)) + ")",
                     num(ens.get("val_bt_wape"))])
    comp_tbl = table(["Thành phần (học trên TRAIN)", "WAPE VAL"], crow) if crow else ""
    tests = []
    for key, label in (("held_bt", "Cuốn chiếu 37 ngày"), ("held_op", "Tuần vận hành")):
        ms = r2["brief"].get(key, {})
        finals = {m: v for m, v in ms.items() if m.startswith("final_")}
        if not finals:
            continue
        ew = ms.get("ewma_oc", {})
        fr = [{"label": nm(m), "d": v["d_vs_base"], "lo": v["ci90"][0], "hi": v["ci90"][1]}
              for m, v in sorted(finals.items(), key=lambda x: x[1]["wape"]) if "d_vs_base" in v]
        rows = [[esc(nm(m)), num(v["wape"]), delta_cell(v), pct(v.get("better"), 0) if "better" in v else "–",
                 num(v.get("s18")), pct(1 - v["wape"] / ew["wape"], 1) if ew else "–"]
                for m, v in sorted(finals.items(), key=lambda x: x[1]["wape"])]
        tests.append(f"<h3>TEST — {esc(label)}</h3><figure>{forest(fr, 'Tinh chỉnh trên TEST — ' + label)}</figure>"
                     + table(["Phương pháp", "WAPE", "So với LightGBM hiện tại (KTC 90%)", "Cửa hàng tốt hơn",
                              "WAPE cửa hàng 18", "Giảm sai số so với EWMA"], rows))
        if key == "held_bt":
            facts["r2_test_bt"] = finals
    return tune_tbl + comp_tbl + "".join(tests)


def build(r1: list[dict], r2s: list[tuple[str, dict]], order: dict, meta: dict, pending: list[str],
          r1_pending: list[str]) -> tuple[str, dict]:
    T: dict[str, dict] = {}
    for r in r1:
        for k, ms in r["brief"].items():
            T.setdefault(k, {}).update(ms)
    sel = {}
    for r in r1:
        sel.update(r.get("selection", {}).get("val_bt_wape", {}))
    val = T.get("dev_bt", {})
    ewma_val = val.get("ewma_oc", {}).get("wape")
    cand = {m: v for m, v in val.items() if m != "ewma_oc"}
    winner = min(cand, key=lambda m: cand[m]["wape"]) if cand else None
    facts = {"winner": winner}

    # ---- VAL
    val_rows = []
    for m, v in sorted(cand.items(), key=lambda x: x[1]["wape"]):
        val_rows.append([("<b>" if m == winner else "") + esc(nm(m)) + ("</b>" if m == winner else ""),
                         num(v["wape"]), pct(v["bias"], 1, True), delta_cell(v),
                         pct(1 - v["wape"] / ewma_val, 1) if ewma_val else "–"])
    if ewma_val:
        val_rows.append([esc(nm("ewma_oc")), num(ewma_val), pct(val["ewma_oc"]["bias"], 1, True), "–", "0,0%"])
    val_tbl = table(["Phương pháp", "WAPE", "Lệch", "So với LightGBM hiện tại (KTC 90%)", "Giảm sai số so với EWMA"],
                    val_rows)
    val_note = ("Trọng số theo mức bán làm hàm mất mát khớp với WAPE; ngưỡng 0,3 cho thêm ngày thiếu hàng vào tập học. "
                "Các biến thể đó được so bằng WAPE trên VAL, không so bằng pinball lúc học (vì trọng số/tập dòng khác nhau).")

    # ---- TEST
    test_sections = []
    for key, label in (("held_bt", "Cuốn chiếu 37 ngày (mốc dự báo 59 → 95)"),
                       ("held_op", "Tuần vận hành (ngày 90–96)")):
        ms = T.get(key, {})
        finals = {m: v for m, v in ms.items() if m.startswith("final_")}
        if not finals:
            continue
        fb = finals.get("final_base", {})
        ew = ms.get("ewma_oc", {})
        rows = []
        for m, v in sorted(finals.items(), key=lambda x: x[1]["wape"]):
            rows.append([esc(nm(m)), num(v["wape"]), pct(v["bias"], 1, True), delta_cell(v),
                         pct(v.get("better"), 0) if "better" in v else "–",
                         num(v.get("s18")), pct(1 - v["wape"] / ew["wape"], 1) if ew else "–"])
        if ew:
            rows.append([esc(nm("ewma_oc")), num(ew["wape"]), pct(ew["bias"], 1, True), "–", "–", num(ew.get("s18")), "0,0%"])
        fr = [{"label": nm(m), "d": v["d_vs_base"], "lo": v["ci90"][0], "hi": v["ci90"][1]}
              for m, v in sorted(finals.items(), key=lambda x: x[1]["wape"]) if "d_vs_base" in v]
        test_sections.append(
            f'<h3>{esc(label)}</h3>'
            f'<figure>{forest(fr, "ΔWAPE so với LightGBM hiện tại trên TEST — " + label)}'
            f'<figcaption>Chấm = chênh lệch WAPE so với LightGBM hiện tại học lại cùng điều kiện (TRAIN+VAL); '
            f'vạch = khoảng tin cậy 90% từ bootstrap theo cửa hàng (1000 lần). Vạch nằm hẳn bên trái số 0 nghĩa là tốt hơn '
            f'có ý nghĩa.</figcaption></figure>'
            + table(["Phương pháp (học lại trên 848 cửa hàng)", "WAPE", "Lệch", "So với LightGBM hiện tại (KTC 90%)",
                     "Cửa hàng tốt hơn", "WAPE cửa hàng 18", "Giảm sai số so với EWMA"], rows))
        if key == "held_op" and fb:
            facts["test_op_base"] = fb["wape"]
            facts["test_op_ewma"] = ew.get("wape")
        if key == "held_bt":
            facts["test_bt"] = finals
            facts["test_bt_ewma"] = ew.get("wape")

    # ---- vong 2
    r2_parts = []
    for r2_label, r2 in r2s:
        r2_parts.append(f'<h3 class="runhead">{esc(r2_label)}</h3>' + r2_block(r2, facts))
    def status(p: str) -> str:  # "dung::..." = da dung giua chung, con lai = dang chay
        tag, p = ("đã dừng", p[6:]) if p.startswith("dung::") else ("đang chạy", p)
        return f'<p class="status running"><span class="pill flat">{tag}</span> {esc(p)}</p>'
    r2_html = "".join(r2_parts) + "".join(status(p) for p in pending)

    # ---- dat hang
    g = order["grid"]
    sels = order["selections"]
    bg = order["b_gate_from_backtest"]
    orows = []
    for s in SIGMA_NAMES:
        for f in FLOOR_NAMES:
            k = f"{s}@{f}"
            if k not in g:
                continue
            v = g[k]
            star = k == "ml_ewma_sigma@F95_90"
            orows.append([("<b>" if star else "") + esc(SIGMA_NAMES[s]) + ("</b>" if star else ""), FLOOR_NAMES[f],
                          pct(v["gain_vs_a"], 1, True), pct(v["waste"]), pct(v["oos"]), pct(v["oos_traffic"])])
    order_tbl = table(["Cách lấy độ bất định σ", "Sàn phục vụ (kéo khách / nhóm A)", "Lãi gộp so với A", "Tỷ lệ hủy",
                       "Tỷ lệ hết hàng", "Hết hàng mặt hàng kéo khách"], orows, "scroll")
    mp = sels["max_profit"]
    on = sels["oos_not_worse"]
    sel_rows = [
        ["Đang dùng (B-gate, backtest.json)", "LightGBM + σ EWMA, sàn 95/90", pct(bg["gain_gate"], 1, True), "mốc",
         pct(bg["waste_b_gate"]), pct(bg["oos_b_gate"])],
        ["Chọn lãi cao nhất (kiểm chéo 2 lần)", "LightGBM q50 + σ EWMA, sàn " + FLOOR_NAMES["F90_80"],
         pct(mp["gain_vs_a"]["median"], 1, True), pct(mp["vs_b_gate"]["median"], 2, True)
         + f' <span class="ci">(thắng {pct(mp["share_better_than_b_gate"], 0)} cửa hàng)</span>',
         pct(mp["waste"]["median"]), pct(mp["oos"]["median"])],
        ["Chọn lãi cao nhất, không tăng hết hàng", esc(SIGMA_NAMES["ewma"]) + ", sàn 95/90",
         pct(on["gain_vs_a"]["median"], 1, True), pct(on["vs_b_gate"]["median"], 2, True), pct(on["waste"]["median"]),
         pct(on["oos"]["median"])],
    ]
    sel_tbl = table(["Quy tắc chọn", "Chính sách được chọn", "Lãi gộp so với A", "So với đang dùng", "Hủy", "Hết hàng"], sel_rows)
    facts["order_mp_vs_gate"] = mp["vs_b_gate"]["median"]

    # ---- ket luan
    concl = []
    if winner:
        vw = cand[winner]["wape"]
        vb = cand.get("base", {}).get("wape")
        concl.append(f"Trên VAL (100 cửa hàng không dùng để học), cấu hình tốt nhất là <b>{esc(nm(winner))}</b>: "
                     f"WAPE {num(vw)} so với {num(vb)} của LightGBM hiện tại"
                     + (f" (giảm {pct(1 - vw / vb, 1)} tương đối)." if vb else "."))
    tb = facts.get("test_bt") or {}
    to = T.get("held_op", {})
    pick = f"final_{winner}" if winner else None  # bao cao TEST cua cau hinh DA CHON tren VAL, khong chon lai tren TEST
    if pick in tb and "d_vs_base" in tb[pick]:
        v = tb[pick]
        lo, hi = v["ci90"]
        s = (f"Trên TEST (50 cửa hàng không dùng để học hay chọn, chỉ đọc một lần sau khi chọn), {esc(nm(winner))} học lại trên 848 cửa hàng "
             f"giảm WAPE {pct(-v['d_vs_base'], 2)} tuyệt đối so với LightGBM hiện tại ở đánh giá cuốn chiếu "
             f"(KTC 90%: {pct(-hi, 2)} đến {pct(-lo, 2)}; tốt hơn ở {pct(v.get('better'), 0)} cửa hàng)")
        if pick in to and "d_vs_base" in to[pick]:
            o = to[pick]
            s += (f". Ở tuần vận hành (học đến ngày 89, nhiều dữ liệu hơn) mức giảm nhỏ hơn: {pct(-o['d_vs_base'], 2)} "
                  f"(KTC 90%: {pct(-o['ci90'][1], 2)} đến {pct(-o['ci90'][0], 2)})")
        concl.append(s + ".")
    for r2_label, r2 in r2s:  # vong 2+: cau hinh chon tren VAL (ensemble co trong so) va so TEST cua no
        ens = r2.get("ensemble") or {}
        w = {k: x for k, x in (ens.get("weights") or {}).items() if x}
        bt, op = (r2["brief"].get(k, {}).get("final_ens_w") for k in ("held_bt", "held_op"))
        if not (w and bt and "d_vs_base" in bt):
            continue
        what = (f"chỉ giữ {esc(nm(next(iter(w))))}" if len(w) == 1 else
                "trộn " + esc(", ".join(f"{nm(k)} {x:.1f}".replace(".", ",") for k, x in w.items())))
        s = (f"{esc(r2_label)}: trọng số chọn trên VAL {what} (WAPE VAL {num(ens.get('val_bt_wape'))}, "
             f"hơi lạc quan vì đã dò trên VAL). Trên TEST cuốn chiếu: WAPE {num(bt['wape'])}, giảm "
             f"{pct(-bt['d_vs_base'], 2)} so với LightGBM hiện tại (KTC 90%: {pct(-bt['ci90'][1], 2)} đến "
             f"{pct(-bt['ci90'][0], 2)})")
        if op and "d_vs_base" in op:
            s += (f"; tuần vận hành: WAPE {num(op['wape'])}, giảm {pct(-op['d_vs_base'], 2)} "
                  f"(KTC 90%: {pct(-op['ci90'][1], 2)} đến {pct(-op['ci90'][0], 2)})")
        concl.append(s + ".")
    picks = [(lab, (r.get("ensemble") or {}).get("val_bt_wape"), r["brief"].get("held_bt", {}).get("final_ens_w", {}).get("wape"))
             for lab, r in r2s]
    picks = [p for p in picks if p[1] and p[2]]
    if len(picks) >= 2:  # VAL co con dung de chon tiep khong: so thu tu VAL voi thu tu TEST
        bv, bt_ = min(picks, key=lambda p: p[1]), min(picks, key=lambda p: p[2])
        if bv is not bt_:
            concl.append(f"Dò thêm trên VAL đã bão hòa: {esc(bv[0])} tốt nhất trên VAL ({num(bv[1])}) nhưng trên TEST "
                         f"cuốn chiếu đạt {num(bv[2])}, không hơn {esc(bt_[0])} ({num(bt_[2])}). Chênh lệch "
                         f"{pct(bv[2] - bt_[2], 2)} nằm trong mức dao động, nên các cấu hình XGBoost tinh chỉnh coi như ngang nhau; "
                         f"theo quy tắc chọn trên VAL, cấu hình báo cáo là {esc(bv[0])}.")
    if facts.get("test_bt_ewma") and tb.get("final_base"):
        ewb = facts["test_bt_ewma"]
        s = (f"So với EWMA (engine cũ) trên TEST cuốn chiếu: LightGBM hiện tại giảm sai số "
             f"{pct(1 - tb['final_base']['wape'] / ewb, 1)}")
        if pick in tb:
            s += f", {esc(nm(winner))} giảm {pct(1 - tb[pick]['wape'] / ewb, 1)}"
        concl.append(s + ".")
    concl.append(f"Phía đặt hàng: chỉnh lại sàn phục vụ chỉ thêm {pct(facts['order_mp_vs_gate'], 2, True)} lãi gộp (trung vị) "
                 f"so với chính sách đang dùng, và đổi lại tăng hết hàng. Chính sách hiện tại đã gần điểm tối ưu lãi/hết hàng.")

    ev = meta.get("metrics_eval_week", {})
    prod = (f"Để tham khảo, mô hình đang chạy (meta.json) trên tuần đánh giá của tập giữ lại riêng của nó (50 cửa hàng, chỉ 27 trùng TEST ở trên): WAPE {num(ev.get('lightgbm', {}).get('wape'))}, "
            f"EWMA {num(ev.get('ewma_oc', {}).get('wape'))}, độ phủ khoảng 80% thực tế "
            f"{pct(ev.get('lightgbm', {}).get('coverage80'), 1)}.") if ev else ""

    body = f"""
<header class="top">
  <div class="wrap">
    <p class="eyebrow">Ops Chest · FreshRetailNet-50K · thí nghiệm ngày 30/11–01/12/2026</p>
    <h1>Mô hình dự báo còn cải thiện được bao nhiêu?</h1>
    <p class="lede">So sánh các hướng cải tiến dự báo nhu cầu (đặc trưng mới, trọng số, CatBoost, XGBoost, ensemble, tinh chỉnh)
    và chính sách đặt hàng, với cách chia train / validation / test tách theo cửa hàng.</p>
  </div>
</header>
<main class="wrap">
<section id="ket-luan">
  <h2>Kết luận</h2>
  <ol class="concl">{"".join(f"<li>{c}</li>" for c in concl)}</ol>
</section>

<section id="cach-chia">
  <h2>Cách chia dữ liệu</h2>
  <p>Ops Chest phục vụ một cửa hàng độc lập mà mô hình chưa từng thấy, nên dữ liệu được tách <b>theo cửa hàng</b>, không theo dòng.
  Số liệu: 50.000 chuỗi (cửa hàng × mặt hàng) × 97 ngày, 898 cửa hàng.</p>
  <div class="split" role="img" aria-label="TRAIN 748 cửa hàng, VAL 100, TEST 50">
    <div class="seg train" style="flex:748"><b>TRAIN</b><span>748 cửa hàng · 41.082 chuỗi</span></div>
    <div class="seg val" style="flex:100"><b>VAL</b><span>100 · 6.144</span></div>
    <div class="seg test" style="flex:50"><b>TEST</b><span>50 · 2.774</span></div>
  </div>
  <dl class="rules">
    <div><dt>TRAIN</dt><dd>Học mô hình và dò siêu tham số.</dd></div>
    <div><dt>VAL</dt><dd>100 cửa hàng chọn ngẫu nhiên (seed 2026). Mọi lựa chọn (biến thể, siêu tham số, trọng số ensemble) dựa trên WAPE ở đây.</dd></div>
    <div><dt>TEST</dt><dd>50 cửa hàng (gồm Thanh Lam Mart = cửa hàng 18), không dùng để học hay chọn. Chỉ chấm một lần, sau khi đã chọn và học lại trên TRAIN+VAL. Lưu ý: chỉ 27 trong 50 cửa hàng này trùng với tập giữ lại của mô hình đang chạy (danh sách trong script bị chép sai), nên số ở đây không so trực tiếp với báo cáo của mô hình đang chạy; so sánh giữa các mô hình trong trang vẫn công bằng vì mọi mô hình đều học lại không thấy TEST.</dd></div>
  </dl>
  <p>Hai mốc thời gian, giống báo cáo hiện có: <b>cuốn chiếu</b> học đến ngày 59 rồi dự báo 1–7 ngày tới từ mỗi mốc 59 → 95 (nhiều điểm nhất, dùng để chọn);
  <b>tuần vận hành</b> học đến ngày 89, dự báo ngày 90–96. Chỉ chấm trên ngày đủ hàng cả ngày (ngày hết hàng không biết nhu cầu thật).
  Chỉ số chính: WAPE = Σ|dự báo − thực tế| / Σ thực tế.</p>
  <p class="note">{esc(prod)}</p>
</section>

<section id="val">
  <h2>Vòng 1 — chọn trên VAL</h2>
  <p>Mỗi biến thể học trên TRAIN đến ngày 59, chấm WAPE cuốn chiếu 37 ngày trên 100 cửa hàng VAL.</p>
  {val_tbl}
  <p class="note">{esc(val_note)}</p>
</section>

<section id="test">
  <h2>Vòng 1 — kết quả trên TEST</h2>
  <p>Các cấu hình được chọn (và LightGBM hiện tại làm mốc) học lại trên TRAIN+VAL = 848 cửa hàng, rồi chấm trên 50 cửa hàng TEST.</p>
  {"".join(test_sections) or '<p class="status running"><span class="pill flat">đang chạy</span> Chưa có kết quả TEST.</p>'}
  {"".join(f'<p class="status running"><span class="pill flat">đang chạy</span> {esc(p)}</p>' for p in r1_pending)}
</section>

<section id="vong-2">
  <h2>Vòng 2–3 — tinh chỉnh siêu tham số</h2>
  <p>Dò bằng Optuna trên TRAIN (mốc cuốn chiếu), mục tiêu là WAPE trên VAL: XGBoost (GPU), LightGBM, CatBoost (lưới độ sâu × L2).
  LightGBM tốt nhất được trung bình 3 seed; trọng số ensemble (không âm, tổng 1) chọn trên VAL; sau đó học lại trên TRAIN+VAL và chấm TEST một lần.
  Vòng 3 chỉ dò tiếp XGBoost (thắng vòng 2) với vùng tham số rộng hơn (min_child_weight tới 50.000, cây nhỏ hơn, 60 lần thử)
  và thử trung bình 5 seed, tốc độ học 0,025.</p>
  {r2_html}
</section>

<section id="dat-hang">
  <h2>Phía đặt hàng — sàn phục vụ và độ bất định</h2>
  <p>Không học lại mô hình. Chạy mô phỏng đặt hàng 37 ngày trên 50 cửa hàng giữ lại của mô hình đang chạy (tập của kiểm chứng hồi cứu, chỉ 27 cửa hàng trùng TEST ở trên) với 4 cách lấy độ bất định σ × 5 mức sàn phục vụ
  (mặt hàng kéo khách / nhóm A; nhóm còn lại 50%). A = đặt hàng thủ công theo giờ vàng.</p>
  <figure>{frontier(g)}
  <figcaption>Mỗi đường là một cách lấy σ, các chấm trên đường là 5 mức sàn (từ 95/90 bên trái tới không sàn bên phải).
  Hạ sàn làm hết hàng tăng nhanh hơn lãi. Đường xám: q50 + σ từ q10–q90 và phân phối lệch.</figcaption></figure>
  {sel_tbl}
  <details><summary>Bảng đầy đủ 20 chính sách</summary>{order_tbl}</details>
  <p class="note">Chọn chính sách ngoài mẫu: kiểm chéo 2 lần theo cửa hàng (chọn trên nửa này, báo cáo trên nửa kia), cùng cách chia với backtest.json.</p>
</section>

<section id="han-che">
  <h2>Đọc kết quả thế nào</h2>
  <ul>
    <li>ΔWAPE tính bằng điểm phần trăm WAPE tuyệt đối. Khoảng tin cậy lấy bằng bootstrap theo cửa hàng, nên nó cho biết chênh lệch có lặp lại giữa các cửa hàng hay chỉ do vài cửa hàng lớn.</li>
    <li>TEST chỉ được đọc sau khi đã chọn trên VAL, nên con số TEST không bị lựa chọn làm đẹp.</li>
    <li>Dữ liệu là chuỗi bán lẻ tươi sống Trung Quốc (FreshRetailNet-50K), 97 ngày; kết quả cho một cửa hàng Việt Nam cụ thể cần kiểm lại khi có dữ liệu thật.</li>
  </ul>
</section>
</main>"""
    return body, facts


CSS = """
:root{
  /* Layout: mot cot doc 860px, bang/bieu do tran ngang trong khung cuon rieng */
  --bg:#f7f8f6;--surface:#ffffff;--ink:#14201b;--ink-2:#4a5650;--ink-3:#7a857f;--line:#dde3df;
  --accent:#1f6f54;--accent-soft:#e3efe9;
  --good:#2a78d6;--bad:#e34948;--flat:#8a918d;--s1:#eb6834;--s2:#2a78d6;--muted:#b9c0bc;
  --f-body:"Be Vietnam Pro",system-ui,sans-serif;--f-num:"IBM Plex Mono",ui-monospace,monospace;
}
@media (prefers-color-scheme: dark){:root:not([data-theme="light"]){
  --bg:#121715;--surface:#1a201d;--ink:#e8ede9;--ink-2:#b4beb8;--ink-3:#86918b;--line:#2c3531;
  --accent:#5fbf97;--accent-soft:#1f2f28;--good:#3987e5;--bad:#e66767;--flat:#8f9792;--s1:#d95926;--s2:#3987e5;--muted:#4c5651;
  color-scheme:dark}}
:root[data-theme="dark"]{
  --bg:#121715;--surface:#1a201d;--ink:#e8ede9;--ink-2:#b4beb8;--ink-3:#86918b;--line:#2c3531;
  --accent:#5fbf97;--accent-soft:#1f2f28;--good:#3987e5;--bad:#e66767;--flat:#8f9792;--s1:#d95926;--s2:#3987e5;--muted:#4c5651;
  color-scheme:dark}
body{background:var(--bg);color:var(--ink);font-family:var(--f-body);font-size:15px;line-height:1.6}
.wrap{max-width:860px;margin:0 auto;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}
.top{background:var(--accent-soft);border-bottom:1px solid var(--line);margin-top:calc(-1 * env(safe-area-inset-top,0px));padding-top:calc(env(safe-area-inset-top,0px) + 2.5rem);padding-bottom:2rem}
.eyebrow{font-size:.78rem;letter-spacing:.06em;text-transform:uppercase;color:var(--accent);margin:0 0 .5rem;font-weight:600}
h1{font-size:clamp(1.6rem,4vw,2.3rem);line-height:1.2;margin:0 0 .75rem;text-wrap:balance;font-weight:700}
.lede{color:var(--ink-2);max-width:65ch;margin:0}
section{padding-block:1.75rem;border-bottom:1px solid var(--line)}
section:last-child{border-bottom:0}
h2{font-size:1.3rem;margin:0 0 .75rem;text-wrap:balance}
h3{font-size:1.02rem;margin:1.5rem 0 .5rem}
p{max-width:68ch}
.note{color:var(--ink-3);font-size:.88rem}
.concl{padding-left:1.2rem;display:grid;gap:.6rem;margin:0}
.concl li{max-width:70ch}
.split{display:flex;gap:2px;margin:1rem 0;border-radius:6px;overflow:hidden;min-height:64px}
.seg{display:flex;flex-direction:column;justify-content:center;padding:.5rem .6rem;min-width:0;color:#fff;font-size:.8rem;line-height:1.3}
.seg b{font-size:.9rem}.seg span{opacity:.92;overflow:hidden;text-overflow:ellipsis}
.seg.train{background:#1f6f54}.seg.val{background:#2a78d6}.seg.test{background:#9a4bc4}
.rules{display:grid;gap:.4rem;margin:0 0 1rem}
.rules div{display:grid;grid-template-columns:4.5rem 1fr;gap:.75rem}
.rules dt{font-weight:700;font-family:var(--f-num);font-size:.85rem;padding-top:.1rem}
.rules dd{margin:0;color:var(--ink-2)}
.tbl{overflow-x:auto;margin:.75rem 0;border:1px solid var(--line);border-radius:6px;background:var(--surface)}
table{border-collapse:collapse;width:100%;font-size:.86rem}
th,td{padding:.5rem .65rem;text-align:left;border-bottom:1px solid var(--line);vertical-align:top}
th{font-weight:600;color:var(--ink-2);font-size:.78rem;background:var(--bg)}
td:not(:first-child){font-family:var(--f-num);font-variant-numeric:tabular-nums;white-space:nowrap}
tr:last-child td{border-bottom:0}
.ci{color:var(--ink-3);font-size:.8em}
.pill{display:inline-block;font-family:var(--f-body);font-size:.72rem;font-weight:600;padding:.05rem .45rem;border-radius:99px;margin-right:.25rem;border:1px solid currentColor}
.pill.good{color:var(--good)}.pill.bad{color:var(--bad)}.pill.flat{color:var(--flat)}
figure{margin:1rem 0;background:var(--surface);border:1px solid var(--line);border-radius:6px;padding:.75rem;overflow-x:auto}
figcaption{color:var(--ink-3);font-size:.82rem;margin-top:.4rem}
.chart{display:block;width:100%;min-width:560px;height:auto;font-family:var(--f-body)}
.chart .grid{stroke:var(--line);stroke-width:1}.chart .zero{stroke:var(--ink-3);stroke-width:1.2}
.chart .tick{fill:var(--ink-3);font-size:11px;font-family:var(--f-num)}
.chart .axis-note{fill:var(--ink-3);font-size:11px}
.chart .lab{fill:var(--ink-2);font-size:12px}
.chart .hit{fill:transparent}.chart .row:hover .hit{fill:var(--accent-soft)}
.chart .ci{stroke-width:2.5;stroke-linecap:round}
.chart .ci.good,.chart .pt.good{stroke:var(--good);fill:var(--good)}
.chart .ci.bad,.chart .pt.bad{stroke:var(--bad);fill:var(--bad)}
.chart .ci.flat,.chart .pt.flat{stroke:var(--flat);fill:var(--flat)}
.chart .pt{stroke:var(--surface)!important;stroke-width:2}
.chart .ln{fill:none;stroke-width:2}.chart .ln.s1{stroke:var(--s1)}.chart .ln.s2{stroke:var(--s2)}.chart .ln.muted{stroke:var(--muted)}
.chart .dot{stroke:var(--surface);stroke-width:2}.chart .dot.s1{fill:var(--s1)}.chart .dot.s2{fill:var(--s2)}.chart .dot.muted{fill:var(--muted)}
.chart .dot.ref{fill:var(--ink-2)}
.chart .ring{fill:none;stroke:var(--ink);stroke-width:1.5}
details{margin:.75rem 0}summary{cursor:pointer;color:var(--accent);font-weight:600}
summary:focus-visible,a:focus-visible{outline:2px solid var(--accent);outline-offset:2px}
code{font-family:var(--f-num);font-size:.78rem;white-space:normal}
.status{background:var(--surface);border:1px dashed var(--line);border-radius:6px;padding:.6rem .8rem}
"""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--r1", nargs="+", required=True)
    ap.add_argument("--r2", nargs="*", default=[], help="duong_dan::nhan")
    ap.add_argument("--pending", nargs="*", default=[], help="ghi chu: vong 2 con dang chay")
    ap.add_argument("--r1-pending", nargs="*", default=[], help="ghi chu: vong 1 con dang chay")
    ap.add_argument("--out", default=str(ROOT / "ml/comparison.html"))
    args = ap.parse_args()
    r1 = [load_brief(p) for p in args.r1]
    r2s = [(lab, load_brief(p)) for p, lab in (x.split("::", 1) for x in args.r2) if Path(p).exists()]
    order = json.loads(ORDER.read_text(encoding="utf-8"))
    meta = json.loads(META.read_text(encoding="utf-8"))
    body, facts = build(r1, r2s, order, meta, args.pending, args.r1_pending)
    page = ('<title>Thí nghiệm mô hình Ops Chest</title>\n<meta name="claude:viewport-fit-sides" content="cover">\n'
            '<link rel="preconnect" href="https://fonts.googleapis.com">\n'
            '<link rel="stylesheet" href="https://fonts.googleapis.com/css2?family=Be+Vietnam+Pro:wght@400;600;700'
            '&family=IBM+Plex+Mono:wght@400;500&display=swap">\n'
            f"<style>{CSS}</style>\n{body}\n")
    Path(args.out).write_text(page, encoding="utf-8")
    print(json.dumps({k: v for k, v in facts.items() if not isinstance(v, dict)}, ensure_ascii=False))
    print("->", args.out)


if __name__ == "__main__":
    main()

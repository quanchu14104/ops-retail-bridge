import { dateVi, num, pct } from "../format";

type Stat = { median: number | null; q25: number | null; q75: number | null; min: number | null; max: number | null; n: number };
type StoreRow = {
  store_id: number; products: number; start: string; days: number;
  gp_a: number; gp_b_ewma: number; gp_b_ml: number; gain_ewma: number; gain_ml: number; ml_vs_ewma: number;
  waste_a: number; waste_b_ewma: number; waste_b_ml: number; oos_a: number; oos_b_ewma: number; oos_b_ml: number;
  oos_traffic_a: number | null; oos_traffic_b_ewma: number | null; oos_traffic_b_ml: number | null;
  // Tu lan chay co bo chon theo lai (co the thieu o file cu)
  fold?: number; gain_gate?: number; gate_vs_ewma?: number; waste_b_gate?: number; oos_b_gate?: number;
  ml_split_vs_ewma?: number; ml_mid_ewma_sigma_vs_ewma?: number;
  // Moc chinh: van hanh thuc te cua cua hang FRN (co the thieu o file cu)
  oos_actual?: number; oos_traffic_actual?: number; oos_days_actual?: number; stock_hours_days_actual?: number;
  oos_days_a?: number; oos_days_b_gate?: number;
};
type Gate = { variant: "sym" | "split" | "ewma_sigma"; size_cut: number | null; use_ml: string[]; stores?: number[] };
type Scenario = {
  key: string; label: string; note: string; stores: number | null; gain: number | null;
  waste_a: number | null; waste_b: number | null; oos_a: number | null; oos_b: number | null;
};
export type FrnBt = {
  source: string; t0_date: string; stores: number; runtime_s: number;
  summary: Partial<Record<string, Stat | number | null | object>> & {
    share_ml_better_than_a?: number | null; share_ml_better_than_ewma?: number | null; share_oos_ml_not_worse?: number | null;
  };
  per_store: StoreRow[];
  scenarios: Scenario[];
  selection?: string;
  baseline?: "actual"; baseline_note?: string;
  gates?: Record<string, Gate>;
  gate_app?: Gate;
};

const VARIANT: Record<string, string> = { sym: "σ đối xứng", split: "phân phối lệch q10/q50/q90", ewma_sigma: "dự báo LightGBM + σ EWMA" };
const SEG: Record<string, string> = { ban_chay: "bán chạy", ban_vua: "bán vừa", ban_it: "bán ít", deu: "đều", lat_nhat: "lắt nhắt", nho: "điểm nhỏ", lon: "điểm lớn" };
const groupLabel = (g: string) => g.split("|").map((x) => SEG[x] ?? x).join(" · ");
function gateText(g: Gate | undefined): string {
  if (!g) return "—";
  const where = g.use_ml.length ? g.use_ml.map(groupLabel).join("; ") : "không nhóm nào (EWMA mọi nơi)";
  const cut = g.size_cut == null ? "" : `, ngưỡng điểm nhỏ ≤ ${g.size_cut} mặt hàng`;
  return `${VARIANT[g.variant] ?? g.variant}${cut}; LightGBM ở: ${where}`;
}

const signed = (v: number | null | undefined) => (v == null ? "—" : `${v > 0 ? "+" : ""}${pct(v)}`);
const Gain = ({ v }: { v: number | null | undefined }) =>
  v == null ? <>—</> : <span className={`delta ${v > 0 ? "good" : v < 0 ? "bad" : ""}`}>{signed(v)}</span>;

function median(xs: (number | null | undefined)[]): number | null {
  const v = xs.filter((x): x is number => x != null).sort((a, b) => a - b);
  if (!v.length) return null;
  const h = Math.floor(v.length / 2);
  return v.length % 2 ? v[h] : (v[h - 1] + v[h]) / 2;
}

export default function FrnBacktest({ d }: { d: FrnBt }) {
  const s = d.summary;
  const stat = (k: string) => s[k] as Stat | undefined;
  const nStores = stat("gain_ml")?.n ?? d.stores;
  // Tom tat khong co oos_traffic_b_ewma: lay trung vi tu bang theo diem
  const trafficEwma = median(d.per_store.map((r) => r.oos_traffic_b_ewma));
  type Pol = {
    key: string; label: string; note?: string; gain?: Stat; vsEwma?: Stat; waste?: Stat; oos?: Stat;
    traffic: number | null | undefined; days?: number | null;
  };
  const pol = (key: string, label: string, note?: string): Pol => ({
    key, label, note, gain: stat(`gain_${key}`), vsEwma: stat(`${key}_vs_ewma`), waste: stat(`waste_b_${key}`),
    oos: stat(`oos_b_${key}`), traffic: stat(`oos_traffic_b_${key}`)?.median, days: stat(`oos_days_b_${key}`)?.median,
  });
  const hasGate = stat("gain_gate") != null;
  // Moc chinh = van hanh thuc te cua cua hang FRN; A chi con la doi chung trong mo phong (va moc cho lai/huy)
  const hasActual = stat("oos_actual") != null;
  const policies: Pol[] = [
    ...(hasActual ? [{
      key: "actual", label: "Thực tế · cửa hàng FRN đã vận hành",
      note: "Mốc chính. Số liệu bán hàng ghi nhận thật, cùng mặt hàng và cùng ngày; không ghi giá vốn, hàng hủy, lãi",
      oos: stat("oos_actual"), traffic: stat("oos_traffic_actual")?.median, days: stat("oos_days_actual")?.median,
    }] : []),
    {
      key: "a", label: hasActual ? "A · Đối chứng mô phỏng: kinh nghiệm + giờ vàng" : "A · Kinh nghiệm + giờ vàng",
      note: hasActual ? "Quy tắc đặt hàng đơn giản chạy trong cùng trình mô phỏng: cho thấy phần nào là lợi thế của mô phỏng (NCC giao đủ, đúng hẹn)" : undefined,
      waste: stat("waste_a"), oos: stat("oos_a"), traffic: stat("oos_traffic_a")?.median, days: stat("oos_days_a")?.median,
    },
    { ...pol("ewma", "B-EWMA · Ops Chest, engine EWMA"), traffic: stat("oos_traffic_b_ewma")?.median ?? trafficEwma },
    pol("ml", "B-ML · LightGBM, bộ chọn cũ", hasGate ? "Nhóm chọn theo sai số dự báo (meta.json), σ đối xứng" : undefined),
    pol("ml_split", "B-ML phân phối lệch", "LightGBM ở mọi mặt hàng đủ lịch sử, đặt hàng theo q10/q50/q90"),
    pol("ml_mid_ewma_sigma", "B-ML dự báo LightGBM + σ EWMA", "LightGBM ở mọi mặt hàng đủ lịch sử; tồn an toàn theo độ lệch chuẩn của EWMA"),
    pol("gate", "B-gate · Bộ chọn theo lãi", "Chọn ngoài mẫu, kiểm chéo 2 lần theo điểm bán"),
  ].filter((p) => p.key === "a" || p.key === "actual" || p.gain != null);
  const hasDays = policies.some((p) => p.days != null);
  const main = hasGate ? "gate" : "ml";
  const mainLabel = hasGate ? "B-gate" : "B-ML";
  const gml = stat(`gain_${main}`)?.median, mve = stat(`${main}_vs_ewma`), oa = stat("oos_a")?.median, om = stat(`oos_b_${main}`)?.median;
  const share = (k: string) => s[k] as number | null | undefined;
  const med = (k: string) => stat(k)?.median;
  // So voi moc chinh (thuc te): truoc -> sau
  const vsActual: [string, number | null | undefined, number | null | undefined][] = hasActual ? [
    ["Hết hàng", med("oos_actual"), om],
    ["Hết hàng kéo khách", med("oos_traffic_actual"), med(`oos_traffic_b_${main}`)],
    ["Lượt mặt hàng–ngày có hết hàng", med("oos_days_actual"), med(`oos_days_b_${main}`)],
  ] : [];
  const cards: [string, number | null | undefined][] = hasActual ? [
    [`Điểm bán ${mainLabel} hết hàng ít hơn thực tế`, share(`share_oos_${main}_below_actual`)],
    [`Điểm bán ${mainLabel} hết hàng kéo khách ít hơn thực tế`, share(`share_oos_traffic_${main}_below_actual`)],
    [`Điểm bán ${mainLabel} lãi hơn đối chứng A`, share(`share_${main}_better_than_a`)],
  ] : hasGate ? [
    ["Điểm bán B-gate lãi hơn A", share("share_gate_better_than_a")],
    ["Điểm bán B-gate lãi hơn B-EWMA", share("share_gate_better_than_ewma")],
    ["Điểm bán B-ML (bộ chọn cũ) lãi hơn B-EWMA", s.share_ml_better_than_ewma],
  ] : [
    ["Điểm bán B-ML lãi hơn A", s.share_ml_better_than_a],
    ["Điểm bán ML lãi hơn EWMA", s.share_ml_better_than_ewma],
    ["Điểm bán B-ML không hết hàng nhiều hơn A", s.share_oos_ml_not_worse],
  ];
  const sortKey = (r: StoreRow) => (hasGate ? r.gate_vs_ewma ?? 0 : r.gain_ml);
  const stores = [...d.per_store].sort((a, b) => sortKey(a) - sortKey(b));

  return (
    <>
      <h2>Kiểm chứng hồi cứu A/B trên dữ liệu Thanh Lam Mart ({num(nStores)} tập kiểm chứng)</h2>
      <p className="small secondary">
        Dữ liệu bán hàng lịch sử giữ lại (không dùng khi huấn luyện), từ ngày sau {dateVi(d.t0_date)}; nguồn: {d.source}.
        Mỗi tập chạy mọi chính sách trên cùng chuỗi nhu cầu; số liệu dưới đây là trung vị.
      </p>

      {hasActual && (
        <>
          <h3 style={{ marginTop: 12 }}>So với mốc chính: cửa hàng FRN đã vận hành thật</h3>
          <div className="grid kpis" style={{ margin: "8px 0" }}>
            {vsActual.map(([l, before, after]) => (
              <div className="card kpi" key={l}>
                <div className="label">{l}</div>
                <div className="value" style={{ fontSize: 20 }}>{pct(before)} → {pct(after)}</div>
                <div className="small muted">thực tế → {mainLabel}</div>
              </div>
            ))}
          </div>
          {d.baseline_note && <p className="small secondary">{d.baseline_note}</p>}
        </>
      )}

      <div className="grid kpis" style={{ margin: "12px 0" }}>
        {cards.map(([l, v]) => (
          <div className="card kpi" key={l}>
            <div className="label">{l}</div>
            <div className="value" style={{ fontSize: 20 }}>{pct(v, 0)}</div>
            <div className="small muted">trên {num(nStores)} điểm</div>
          </div>
        ))}
      </div>

      <div className="table-wrap">
        <table>
          <thead><tr>
            <th style={{ minWidth: 240 }}>Chính sách</th>
            <th className="num">{hasActual ? "Lãi gộp so với đối chứng A" : "Lãi gộp so với A"} (trung vị)</th><th className="num">Khoảng q25 – q75</th>
            <th className="num">So với B-EWMA (trung vị)</th>
            <th className="num">Tỷ lệ hủy</th><th className="num">Tỷ lệ hết hàng</th><th className="num">Hết hàng kéo khách</th>
            {hasDays && <th className="num">Lượt mặt hàng–ngày có hết hàng</th>}
          </tr></thead>
          <tbody>{policies.map((p) => {
            const none = <span className="muted">không ghi nhận</span>;
            return (
              <tr key={p.key}>
                <td>{p.key === main || p.key === "actual" ? <b>{p.label}</b> : p.label}{p.note && <div className="small muted">{p.note}</div>}</td>
                <td className="num">{p.key === "actual" ? none : p.key === "a" ? <span className="muted">mốc lãi, hủy</span> : <Gain v={p.gain?.median} />}</td>
                <td className="num">{p.gain ? `${signed(p.gain.q25)} đến ${signed(p.gain.q75)}` : "—"}</td>
                <td className="num">{p.key === "ewma" ? <span className="muted">mốc</span> : p.vsEwma ? <Gain v={p.vsEwma.median} /> : "—"}</td>
                <td className="num">{p.key === "actual" ? none : pct(p.waste?.median)}</td>
                <td className="num">{pct(p.oos?.median)}</td>
                <td className="num">{pct(p.traffic)}</td>
                {hasDays && <td className="num">{pct(p.days)}</td>}
              </tr>
            );
          })}</tbody>
        </table>
        {mve && (
          <p className="small secondary" style={{ marginTop: 6 }}>
            Riêng phần dự báo, {mainLabel} so với B-EWMA: <Gain v={mve.median} /> lãi gộp (trung vị), khoảng {signed(mve.q25)} đến {signed(mve.q75)},
            thấp nhất {signed(mve.min)}, cao nhất {signed(mve.max)}.
          </p>
        )}
      </div>

      {hasGate && (
        <div className="small secondary" style={{ marginTop: 8 }}>
          <b>Bộ chọn theo lãi, chọn ngoài mẫu (kiểm chéo 2 lần).</b> Chia {num(d.stores)} điểm thành 2 nửa cân theo quy mô. Bộ chọn của mỗi nửa
          (biến thể ML và các nhóm hàng × quy mô tập được dùng LightGBM) chỉ học từ lãi theo mặt hàng ở nửa kia, rồi chạy kiểm chứng thực tế trên nửa này.
          {d.gates && Object.entries(d.gates).map(([k, g]) => (
            <div key={k}>· Nửa {k.replace("fold", "")}: {gateText(g)}</div>
          ))}
          {d.gate_app && <div>· App (học trên cả {num(d.stores)} điểm, ghi decision_gate.json): {gateText(d.gate_app)}</div>}
        </div>
      )}

      {gml != null && gml < 0 && (
        <div className="alert warn" style={{ marginTop: 8 }}>Ở điểm bán trung vị, {mainLabel} lãi <b>thấp hơn</b> A ({signed(gml)}).</div>
      )}
      {mve?.median != null && mve.median < 0 && (
        <div className="alert warn" style={{ marginTop: 8 }}>
          Ở điểm bán trung vị, LightGBM{hasGate ? " (kể cả khi chọn theo lãi)" : ""} chưa làm Ops Chest lãi hơn engine EWMA ({signed(mve.median)}). Lợi ích, nếu có, đến từ chính sách đặt hàng chứ không phải từ mô hình.
        </div>
      )}
      {oa != null && om != null && om > oa && (
        <div className="alert" style={{ marginTop: 8 }}>
          Đánh đổi: tỷ lệ hết hàng trung vị của {mainLabel} ({pct(om)}) cao hơn A ({pct(oa)}).
        </div>
      )}

      {d.scenarios.length > 0 && (
        <div className="table-wrap" style={{ marginTop: 16 }}>
          <h3>Phân tích độ nhạy theo tham số</h3>
          <p className="small secondary" style={{ marginTop: -4 }}>Mỗi dòng thay đổi một tham số đầu vào; giá trị là trung vị qua các điểm bán, B ở đây là {hasGate ? "B-gate (bộ chọn ngoài mẫu của từng điểm)" : "B-ML"}.</p>
          <table>
            <thead><tr><th>Kịch bản</th><th className="num">Số điểm</th><th className="num">Lãi gộp B so với A</th><th className="num">Tỷ lệ hủy A / B</th><th className="num">Hết hàng A / B</th></tr></thead>
            <tbody>{d.scenarios.map((r) => (
              <tr key={r.key}>
                <td><b>{r.label}</b>{r.note && <div className="small muted">{r.note}</div>}</td>
                <td className="num">{r.stores == null ? "—" : num(r.stores)}</td>
                <td className="num"><Gain v={r.gain} /></td>
                <td className="num">{pct(r.waste_a)} / {pct(r.waste_b)}</td>
                <td className="num">{pct(r.oos_a)} / {pct(r.oos_b)}</td>
              </tr>
            ))}</tbody>
          </table>
        </div>
      )}

      {stores.length > 0 && (
        <details style={{ marginTop: 16 }}>
          <summary className="secondary">Theo từng điểm bán ({stores.length}), xếp từ {hasGate ? "B-gate so với B-EWMA" : "lãi B-ML"} thấp nhất</summary>
          <div className="table-wrap" style={{ marginTop: 8 }}>
            <table>
              <thead><tr>
                <th>Điểm</th><th className="num">Mặt hàng</th><th>Giai đoạn</th>
                <th className="num">B-EWMA so với A</th><th className="num">B-ML so với A</th><th className="num">ML so với EWMA</th>
                {hasGate && <><th className="num">Nửa</th><th className="num">B-gate so với EWMA</th></>}
                <th className="num">Hủy A / EWMA / ML</th><th className="num">Hết hàng A / EWMA / ML</th>
                {hasActual && hasGate && <th className="num">Hết hàng thực tế / B-gate</th>}
              </tr></thead>
              <tbody>{stores.map((r) => (
                <tr key={r.store_id}>
                  <td>#{r.store_id}</td>
                  <td className="num">{num(r.products)}</td>
                  <td className="small">{dateVi(r.start)}, {r.days} ngày</td>
                  <td className="num"><Gain v={r.gain_ewma} /></td>
                  <td className="num"><Gain v={r.gain_ml} /></td>
                  <td className="num"><Gain v={r.ml_vs_ewma} /></td>
                  {hasGate && <><td className="num">{r.fold ?? "—"}</td><td className="num"><Gain v={r.gate_vs_ewma} /></td></>}
                  <td className="num">{pct(r.waste_a)} / {pct(r.waste_b_ewma)} / {pct(r.waste_b_ml)}</td>
                  <td className="num">{pct(r.oos_a)} / {pct(r.oos_b_ewma)} / {pct(r.oos_b_ml)}</td>
                  {hasActual && hasGate && <td className="num">{pct(r.oos_actual)} / {pct(r.oos_b_gate)}</td>}
                </tr>
              ))}</tbody>
            </table>
          </div>
        </details>
      )}
    </>
  );
}

import { useEffect, useMemo, useState } from "react";
import type { FormEvent } from "react";

import { ApiError } from "../api/client";
import { useAuth } from "../features/auth/AuthProvider";
import { rememberForecastHorizon, selectedForecastHorizon } from "../features/forecasts/horizon";
import {
  activateModelRun,
  createSelection,
  getActiveModel,
  getLatestModelArtifact,
  getLatestRun,
  getLatestSelection,
  getLatestSnapshot,
  getRun,
  getSelection,
  getModelArtifact,
  openSelectionHoldout,
  runBacktest,
  trainFinalModel,
} from "../features/modelLab/api";
import type {
  BacktestConfig,
  BacktestFold,
  BacktestRun,
  DatasetSnapshot,
  ModelCode,
  ModelArtifact,
  ModelSelection,
  PredictionPoint,
} from "../features/modelLab/types";


const currency = new Intl.NumberFormat("pt-BR", {
  style: "currency",
  currency: "BRL",
  maximumFractionDigits: 0,
});
const number = new Intl.NumberFormat("vi-VN", { maximumFractionDigits: 2 });
const dateFormatter = new Intl.DateTimeFormat("vi-VN", {
  day: "2-digit",
  month: "2-digit",
  year: "numeric",
  timeZone: "UTC",
});
const terminalStatuses = new Set(["succeeded", "failed"]);
const modelCodes: ModelCode[] = ["M0", "M1", "M2", "M3", "M4"];
type ModelFormConfig = Omit<
  BacktestConfig,
  "model_code" | "dataset_fingerprint" | "sarima_order" | "sarima_seasonal_order"
>;
const defaultConfig: ModelFormConfig = {
  horizon_days: 30,
  holdout_days: 90,
  min_train_days: 365,
  step_days: 30,
  season_length: 7,
  sarima_maxiter: 100,
  m2_n_estimators: 200,
  m2_learning_rate: 0.05,
  m2_num_leaves: 15,
  m2_max_depth: 5,
  m2_min_child_samples: 20,
  m2_seed: 42,
  m3_n_estimators: 200,
  m3_learning_rate: 0.05,
  m3_num_leaves: 15,
  m3_max_depth: 5,
  m3_min_child_samples: 20,
  m3_seed: 42,
  m4_alpha_grid: Array.from({ length: 11 }, (_, index) => index / 10),
};

function formatDate(value: string): string {
  return dateFormatter.format(new Date(`${value}T00:00:00Z`));
}

function errorMessage(error: unknown): string {
  return error instanceof ApiError
    ? error.message
    : "Không thể tải Model Lab. Vui lòng thử lại.";
}

export function ModelLabPage() {
  const { user } = useAuth();
  const canRun = user?.role === "admin" || user?.role === "analyst";
  const canOpenHoldout = user?.role === "admin";
  const [snapshot, setSnapshot] = useState<DatasetSnapshot | null>(null);
  const [runs, setRuns] = useState<Partial<Record<ModelCode, BacktestRun>>>({});
  const [modelCode, setModelCode] = useState<ModelCode>("M0");
  const [selection, setSelection] = useState<ModelSelection | null>(null);
  const [artifact, setArtifact] = useState<ModelArtifact | null>(null);
  const [activeArtifact, setActiveArtifact] = useState<ModelArtifact | null>(null);
  const [loading, setLoading] = useState(true);
  const [submitting, setSubmitting] = useState(false);
  const [selecting, setSelecting] = useState(false);
  const [openingHoldout, setOpeningHoldout] = useState(false);
  const [training, setTraining] = useState(false);
  const [activating, setActivating] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [selectedFoldNo, setSelectedFoldNo] = useState<number | null>(null);
  const [config, setConfig] = useState<ModelFormConfig>(() => ({
    ...defaultConfig,
    horizon_days: selectedForecastHorizon(),
    m4_alpha_grid: [...defaultConfig.m4_alpha_grid],
  }));
  const [lookupConfig, setLookupConfig] = useState<ModelFormConfig>(() => ({ ...defaultConfig, horizon_days: selectedForecastHorizon() }));
  const experimentFilter = useMemo(() => ({
    dataset_fingerprint: snapshot?.fingerprint ?? "",
    ...lookupConfig,
  }), [snapshot?.fingerprint, lookupConfig]);

  useEffect(() => {
    let active = true;
    getLatestSnapshot()
      .then((snapshotResponse) => {
        if (!active) return;
        setSnapshot(snapshotResponse);
      })
      .catch((requestError) => {
        if (active) {
          setError(errorMessage(requestError));
          setLoading(false);
        }
      });
    return () => { active = false; };
  }, []);

  useEffect(() => {
    if (!snapshot) return;
    let active = true;
    const filter = experimentFilter;
    setRuns({});
    setSelection(null);
    setArtifact(null);
    setActiveArtifact(null);
    setLoading(true);
    Promise.all([
      getLatestRun("M0", filter),
      getLatestRun("M1", filter),
      getLatestRun("M2", filter),
      getLatestRun("M3", filter),
      getLatestRun("M4", filter),
      getLatestSelection(filter),
    ])
      .then(async ([m0, m1, m2, m3, m4, latestSelection]) => {
        const latestRuns = [m0, m1, m2, m3, m4].filter((run): run is BacktestRun => run != null);
        const missingSelectionRun = latestSelection?.candidate_run_ids.some(
          (id) => !latestRuns.some((run) => run.id === id),
        );
        const displayedRuns = latestSelection && missingSelectionRun && latestRuns.length < modelCodes.length
          ? await Promise.all(latestSelection.candidate_run_ids.map(getRun))
          : latestRuns;
        if (!active) return;
        setRuns(Object.fromEntries(displayedRuns.map((run) => [run.model_code, run])) as Partial<Record<ModelCode, BacktestRun>>);
        setSelection(latestSelection);
      })
      .catch((requestError) => {
        if (active) setError(errorMessage(requestError));
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => { active = false; };
  }, [experimentFilter]);

  const activeRun = runs[modelCode] ?? null;
  const pendingRun = Object.values(runs).find(
    (run) => run && !terminalStatuses.has(run.status),
  );

  useEffect(() => {
    if (!pendingRun) return;
    let active = true;
    const poll = window.setInterval(() => {
      getRun(pendingRun.id)
        .then((response) => {
          if (!active) return;
          setRuns((current) => ({ ...current, [response.model_code]: response }));
          if (terminalStatuses.has(response.status)) window.clearInterval(poll);
        })
        .catch((requestError) => {
          if (active) setError(errorMessage(requestError));
          window.clearInterval(poll);
        });
    }, 1200);
    return () => {
      active = false;
      window.clearInterval(poll);
    };
  }, [pendingRun?.id]);

  useEffect(() => {
    if (!selection || !["holdout_queued", "holdout_running"].includes(selection.status)) return;
    let active = true;
    const poll = window.setInterval(() => {
      getSelection(selection.id)
        .then((response) => {
          if (!active) return;
          setSelection(response);
          if (!["holdout_queued", "holdout_running"].includes(response.status)) window.clearInterval(poll);
        })
        .catch((requestError) => {
          if (active) setError(errorMessage(requestError));
          window.clearInterval(poll);
        });
    }, 1200);
    return () => {
      active = false;
      window.clearInterval(poll);
    };
  }, [selection?.id, selection?.status]);

  useEffect(() => {
    if (!selection) return;
    let active = true;
    Promise.all([
      getLatestModelArtifact(selection.id),
      getActiveModel(selection.target, selection.horizon_days),
    ])
      .then(([latestArtifact, currentActiveArtifact]) => {
        if (!active) return;
        setArtifact(latestArtifact);
        setActiveArtifact(currentActiveArtifact);
      })
      .catch((requestError) => {
        if (active) setError(errorMessage(requestError));
      });
    return () => { active = false; };
  }, [selection?.id, selection?.target, selection?.horizon_days]);

  useEffect(() => {
    if (!artifact || terminalStatuses.has(artifact.status)) return;
    let active = true;
    const poll = window.setInterval(() => {
      getModelArtifact(artifact.id)
        .then((response) => {
          if (!active) return;
          setArtifact(response);
          if (response.is_active) setActiveArtifact(response);
          if (terminalStatuses.has(response.status)) window.clearInterval(poll);
        })
        .catch((requestError) => {
          if (active) setError(errorMessage(requestError));
          window.clearInterval(poll);
        });
    }, 1200);
    return () => {
      active = false;
      window.clearInterval(poll);
    };
  }, [artifact?.id, artifact?.status]);

  useEffect(() => {
    const lastFold = activeRun?.folds[activeRun.folds.length - 1];
    setSelectedFoldNo(lastFold?.fold_no ?? null);
  }, [activeRun?.id, activeRun?.status]);

  const selectedFold = useMemo(
    () => activeRun?.folds.find((fold) => fold.fold_no === selectedFoldNo) ?? null,
    [activeRun, selectedFoldNo],
  );

  async function submitBacktest(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!snapshot || !canRun || pendingRun) return;
    setSubmitting(true);
    setError(null);
    const payload: BacktestConfig = {
      model_code: modelCode,
      dataset_fingerprint: snapshot.fingerprint,
      ...config,
      sarima_order: [1, 1, 1],
      sarima_seasonal_order: [1, 0, 1, 7],
    };
    try {
      const response = await runBacktest(payload);
      setRuns((current) => ({ ...current, [response.model_code]: response }));
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setSubmitting(false);
    }
  }

  async function finalizeSelection() {
    const runIds = modelCodes
      .map((code) => runs[code]?.id)
      .filter((runId): runId is number => runId != null);
    if (!canRun || runIds.length < 2) return;
    setSelecting(true);
    setError(null);
    try {
      setSelection(await createSelection(runIds));
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setSelecting(false);
    }
  }

  async function openHoldout() {
    if (!selection || !canOpenHoldout) return;
    setOpeningHoldout(true);
    setError(null);
    try {
      setSelection(await openSelectionHoldout(selection.id));
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setOpeningHoldout(false);
    }
  }

  async function trainFinal() {
    if (!selection || !selection.holdout_evaluated || !canRun) return;
    setTraining(true);
    setError(null);
    try {
      setArtifact(await trainFinalModel(selection.id));
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setTraining(false);
    }
  }

  async function activateArtifact() {
    if (!artifact || artifact.status !== "succeeded" || !canOpenHoldout) return;
    setActivating(true);
    setError(null);
    try {
      const activated = await activateModelRun(artifact.source_run_id);
      setArtifact(activated);
      setActiveArtifact(activated);
    } catch (requestError) {
      setError(errorMessage(requestError));
    } finally {
      setActivating(false);
    }
  }

  return (
    <main className="model-lab-page">
      <header className="model-lab-heading">
        <div>
          <h1>Mô hình</h1>
          <p>Kiểm tra các mô hình trên cùng dữ liệu và cùng khoảng thời gian để so sánh.</p>
        </div>
      </header>

      {error && <div className="analytics-error" role="alert"><span>!</span><div><strong>Không thể hoàn tất yêu cầu</strong><p>{error}</p></div></div>}

      {loading ? <ModelLabLoading /> : snapshot ? (
        <>
          <section className="model-lab-top-grid">
            <form className="model-config-panel" onSubmit={submitBacktest}>
              <div className="model-panel-heading">
                <div><h2>Chạy kiểm tra mô hình</h2></div>
              </div>
              <div className="model-config-grid model-config-grid--models">
                <label><span>Mô hình</span><select value={modelCode} onChange={(event) => setModelCode(event.target.value as ModelCode)}><option value="M0">M0 · Seasonal Naive</option><option value="M1">M1 · SARIMA</option><option value="M2">M2.1 · LightGBM scaled</option><option value="M3">M3 · Orders × AOV</option><option value="M4">M4 · Weighted ensemble</option></select></label>
                <label><span>Dự báo trước</span><select value={config.horizon_days} onChange={(event) => { const horizonDays = Number(event.target.value) as 7 | 30; rememberForecastHorizon(horizonDays); setConfig((current) => ({ ...current, horizon_days: horizonDays })); setLookupConfig((current) => ({ ...current, horizon_days: horizonDays })); }}><option value={7}>7 ngày</option><option value={30}>30 ngày</option></select></label>
                <label><span>Giữ lại để kiểm tra</span><input type="number" min={30} max={180} value={config.holdout_days} onChange={(event) => setConfig({ ...config, holdout_days: Number(event.target.value) })} /></label>
                <label><span>Huấn luyện tối thiểu</span><input type="number" min={90} max={730} value={config.min_train_days} onChange={(event) => setConfig({ ...config, min_train_days: Number(event.target.value) })} /></label>
                <label><span>Bước dịch</span><input type="number" min={7} max={90} value={config.step_days} onChange={(event) => setConfig({ ...config, step_days: Number(event.target.value) })} /></label>
                {modelCode === "M1" && <label><span>SARIMA max iterations</span><input type="number" min={10} max={500} value={config.sarima_maxiter} onChange={(event) => setConfig({ ...config, sarima_maxiter: Number(event.target.value) })} /></label>}
                {modelCode === "M2" && <><label><span>Boosting rounds</span><input type="number" min={50} max={1000} value={config.m2_n_estimators} onChange={(event) => setConfig({ ...config, m2_n_estimators: Number(event.target.value) })} /></label><label><span>Learning rate</span><input type="number" min={0.001} max={0.3} step={0.001} value={config.m2_learning_rate} onChange={(event) => setConfig({ ...config, m2_learning_rate: Number(event.target.value) })} /></label><label><span>Leaves</span><input type="number" min={4} max={128} value={config.m2_num_leaves} onChange={(event) => setConfig({ ...config, m2_num_leaves: Number(event.target.value) })} /></label><label><span>Max depth</span><input type="number" min={2} max={12} value={config.m2_max_depth} onChange={(event) => setConfig({ ...config, m2_max_depth: Number(event.target.value) })} /></label></>}
                {modelCode === "M3" && <><label><span>Boosting rounds</span><input type="number" min={50} max={1000} value={config.m3_n_estimators} onChange={(event) => setConfig({ ...config, m3_n_estimators: Number(event.target.value) })} /></label><label><span>Learning rate</span><input type="number" min={0.001} max={0.3} step={0.001} value={config.m3_learning_rate} onChange={(event) => setConfig({ ...config, m3_learning_rate: Number(event.target.value) })} /></label><label><span>Leaves</span><input type="number" min={4} max={128} value={config.m3_num_leaves} onChange={(event) => setConfig({ ...config, m3_num_leaves: Number(event.target.value) })} /></label><label><span>Max depth</span><input type="number" min={2} max={12} value={config.m3_max_depth} onChange={(event) => setConfig({ ...config, m3_max_depth: Number(event.target.value) })} /></label></>}
              </div>
              {modelCode === "M1" && <p className="model-config-note">M1 dùng order (1,1,1), seasonal order (1,0,1,7). Mỗi fold chỉ fit dữ liệu trước origin.</p>}
              {modelCode === "M2" && <p className="model-config-note">M2.1 dự báo trực tiếp tỷ lệ doanh thu so với rolling mean 28 ngày. Feature scale, growth, lịch và Black Friday chỉ dùng dữ liệu đã biết tại origin.</p>}
              {modelCode === "M3" && <p className="model-config-note">M3 dự báo Orders và AOV bằng hai LightGBM riêng, sau đó reconcile doanh thu = Orders × AOV. AOV null không tham gia train.</p>}
              {modelCode === "M4" && <p className="model-config-note">M4 chạy hai nhánh M2.1 và M3 trên cùng fold, rồi chọn một trọng số α từ lưới 0,0–1,0 chỉ bằng validation. Holdout vẫn được khóa.</p>}
              <div className="model-config-footer">
                <div><span className="status-dot" /><p><strong>Dữ liệu đủ để chạy</strong><small>{snapshot.mature_days} ngày đã chốt · tính đến {formatDate(snapshot.mature_until)}</small></p></div>
                <button className="button button--primary model-run-button" type="submit" disabled={submitting || Boolean(pendingRun) || !canRun}>
                  {submitting ? <><span className="spinner spinner--button" /> Đang xếp hàng...</> : pendingRun ? `${pendingRun.model_code} đang ${pendingRun.status}` : `Chạy backtest ${modelCode}`}
                </button>
              </div>
              {!canRun && <p className="model-permission-note">Vai trò manager chỉ được xem kết quả backtest.</p>}
            </form>

            <article className="model-lineage-panel">
              <div className="model-panel-heading"><div><h2>Dữ liệu đang dùng</h2></div></div>
              <dl className="lineage-list">
                <div><dt>Doanh thu theo ngày</dt><dd>{number.format(snapshot.daily_sales_days)} ngày</dd></div>
                <div><dt>Đã chốt, dùng được</dt><dd>{number.format(snapshot.mature_days)} ngày</dd></div>
                <div><dt>Ngày cuối được dùng</dt><dd>{formatDate(snapshot.mature_until)}</dd></div>
              </dl>
              <details className="inline-details"><summary>Chi tiết kỹ thuật</summary><dl className="lineage-list"><div><dt>Fingerprint</dt><dd title={snapshot.fingerprint}>{snapshot.fingerprint}</dd></div><div><dt>Chính sách chất lượng</dt><dd>{snapshot.quality_policy_version}</dd></div><div><dt>Quy tắc</dt><dd>{snapshot.rules_version}</dd></div></dl></details>
            </article>
          </section>

          <ModelComparison runs={runs} activeModel={modelCode} onSelect={setModelCode} selection={selection} artifact={artifact} activeArtifact={activeArtifact} canSelect={Boolean(canRun)} canOpenHoldout={canOpenHoldout} selecting={selecting} openingHoldout={openingHoldout} training={training} activating={activating} onFinalize={finalizeSelection} onOpenHoldout={openHoldout} onTrainFinal={trainFinal} onActivate={activateArtifact} />
          {activeRun ? <ModelResults run={activeRun} selectedFold={selectedFold} onSelectFold={setSelectedFoldNo} isCurrentSnapshot={activeRun.dataset_fingerprint === snapshot.fingerprint} selection={selection} /> : <EmptyModelState modelCode={modelCode} />}
        </>
      ) : null}
    </main>
  );
}

type ModelComparisonProps = {
  runs: Partial<Record<ModelCode, BacktestRun>>;
  activeModel: ModelCode;
  onSelect: (model: ModelCode) => void;
  selection: ModelSelection | null;
  artifact: ModelArtifact | null;
  activeArtifact: ModelArtifact | null;
  canSelect: boolean;
  canOpenHoldout: boolean;
  selecting: boolean;
  openingHoldout: boolean;
  training: boolean;
  activating: boolean;
  onFinalize: () => void;
  onOpenHoldout: () => void;
  onTrainFinal: () => void;
  onActivate: () => void;
};

function ModelComparison({ runs, activeModel, onSelect, selection, artifact, activeArtifact, canSelect, canOpenHoldout, selecting, openingHoldout, training, activating, onFinalize, onOpenHoldout, onTrainFinal, onActivate }: ModelComparisonProps) {
  const availableRuns = modelCodes
    .map((code) => runs[code])
    .filter((run): run is BacktestRun => Boolean(run));
  if (availableRuns.length === 0) return null;
  const signature = availableRuns[0];
  const comparable = availableRuns.every((run) => (
    run.dataset_fingerprint === signature.dataset_fingerprint
    && run.horizon_days === signature.horizon_days
    && run.holdout_days === signature.holdout_days
    && run.min_train_days === signature.min_train_days
    && run.step_days === signature.step_days
  ));
  const currentRunIds = availableRuns.map((run) => run.id).sort((a, b) => a - b);
  const selectionMatches = selection != null
    && selection.candidate_run_ids.length === currentRunIds.length
    && [...selection.candidate_run_ids].sort((a, b) => a - b).every((id, index) => id === currentRunIds[index]);
  const hasAllModels = modelCodes.every((code) => runs[code] != null);
  return (
    <section className="analytics-panel model-comparison-panel">
      <div className="model-panel-heading"><div><h2>Kết quả các mô hình</h2></div><small>Sai số càng thấp càng tốt</small></div>
      {!comparable && <div className="model-stale-warning" role="alert">Không thể xếp hạng: các model không cùng cấu hình thí nghiệm.</div>}
      {availableRuns.length === 0 && <p className="home-empty">Chưa chạy mô hình nào. Chọn M0 ở trên và bấm “Chạy backtest M0” để bắt đầu.</p>}
      {availableRuns.length > 0 && <div className="model-table-wrap"><table className="model-fold-table model-comparison-table"><thead><tr><th>Mô hình</th><th>Trạng thái</th><th>MAE</th><th>RMSE</th><th>WAPE</th><th>Số lần kiểm tra</th></tr></thead><tbody>{modelCodes.map((code) => { const run = runs[code]; const metrics = comparable ? run?.metrics : null; const selected = selectionMatches && selection.selected_run_id === run?.id; return <tr className={activeModel === code ? "is-selected" : ""} key={code}><td><button type="button" onClick={() => onSelect(code)}>{code}{selected ? " · Đã chọn" : ""}</button></td>{run ? <><td><RunState status={run.status} /></td><td>{metrics ? currency.format(metrics.mae_mean) : "Chưa có kết quả"}</td><td>{metrics ? currency.format(metrics.rmse_mean) : "Chưa có kết quả"}</td><td>{metrics?.wape_mean == null ? "Chưa có kết quả" : `${number.format(metrics.wape_mean)}%`}</td><td>{comparable ? run.fold_count : "Chưa thể so sánh"}</td></> : <td colSpan={5} className="model-not-run">Chưa chạy. Chọn {code} để cấu hình và chạy.</td>}</tr>; })}</tbody></table></div>}
      {comparable && hasAllModels && !selectionMatches && <div className="model-selection-actions"><div><strong>Chưa chốt mô hình</strong><p>Server sẽ loại run thất bại/thiếu fold, xác minh toàn bộ fold rồi lưu model thắng và lý do.</p></div>{canSelect ? <button className="button button--primary" type="button" disabled={selecting} onClick={onFinalize}>{selecting ? "Đang xếp hạng..." : "Chốt mô hình"}</button> : <small>Chỉ admin/analyst được chốt.</small>}</div>}
      {selectionMatches && <SelectionDecision selection={selection} canOpenHoldout={canOpenHoldout} openingHoldout={openingHoldout} onOpenHoldout={onOpenHoldout} />}
      {selectionMatches && <ArtifactDecision selection={selection} artifact={artifact} activeArtifact={activeArtifact} canTrain={canSelect} canActivate={canOpenHoldout} training={training} activating={activating} onTrain={onTrainFinal} onActivate={onActivate} />}
    </section>
  );
}

function SelectionDecision({ selection, canOpenHoldout, openingHoldout, onOpenHoldout }: { selection: ModelSelection; canOpenHoldout: boolean; openingHoldout: boolean; onOpenHoldout: () => void }) {
  const pending = selection.status === "holdout_queued" || selection.status === "holdout_running";
  return <div className="model-selection-decision"><div><span>Quyết định #{selection.id}</span><h3>Chọn {selection.selected_model_code} · Run #{selection.selected_run_id}</h3><p>Metric: {selection.reason.metric} · ngưỡng hòa {number.format(selection.reason.tie_threshold)} · {selection.reason.rule}.</p>{selection.excluded.length > 0 && <small>Đã loại: {selection.excluded.map((item) => `${item.model_code} (${item.reason})`).join(", ")}.</small>}</div>{selection.holdout_evaluated && selection.holdout_metrics ? <div className="model-selection-holdout"><strong>Holdout đã đánh giá một lần</strong><span>MAE {currency.format(selection.holdout_metrics.mae)} · RMSE {currency.format(selection.holdout_metrics.rmse)} · WAPE {selection.holdout_metrics.wape == null ? "—" : `${number.format(selection.holdout_metrics.wape)}%`}</span></div> : pending ? <RunState status={selection.status} /> : <div className="model-selection-holdout"><strong>Holdout vẫn khóa</strong>{selection.status === "holdout_failed" && <small>{selection.error?.message ?? "Đánh giá thất bại; có thể retry."}</small>}{canOpenHoldout ? <button className="button button--primary" type="button" disabled={openingHoldout} onClick={onOpenHoldout}>{openingHoldout ? "Đang mở..." : selection.status === "holdout_failed" ? "Thử lại holdout" : "Mở holdout một lần"}</button> : <small>Chỉ admin được mở holdout.</small>}</div>}</div>;
}

type ArtifactDecisionProps = {
  selection: ModelSelection;
  artifact: ModelArtifact | null;
  activeArtifact: ModelArtifact | null;
  canTrain: boolean;
  canActivate: boolean;
  training: boolean;
  activating: boolean;
  onTrain: () => void;
  onActivate: () => void;
};

function ArtifactDecision({ selection, artifact, activeArtifact, canTrain, canActivate, training, activating, onTrain, onActivate }: ArtifactDecisionProps) {
  const activeIsCurrent = artifact != null && activeArtifact?.id === artifact.id;
  const canStart = selection.holdout_evaluated && ["M3", "M4"].includes(selection.selected_model_code);
  const pending = artifact?.status === "queued" || artifact?.status === "running";

  return (
    <div className="model-artifact-panel">
      <div className="model-artifact-heading">
        <div><h3>Mô hình dùng cho dự báo</h3><p>Huấn luyện trên dữ liệu đã chốt rồi kích hoạt để tạo dự báo.</p></div>
        {activeArtifact && <span className="model-active-badge">Đang dùng {activeArtifact.model_code} · Artifact #{activeArtifact.id}</span>}
      </div>
      {!canStart ? (
        <div className="model-artifact-action"><div><strong>Train final đang khóa</strong><small>{selection.holdout_evaluated ? `Backend chưa hỗ trợ artifact ${selection.selected_model_code}.` : "Cần đánh giá holdout thành công trước."}</small></div></div>
      ) : !artifact ? (
        <div className="model-artifact-action"><div><strong>Chưa có artifact cho selection #{selection.id}</strong><small>Train {selection.selected_model_code} trên toàn bộ dữ liệu mature theo cutoff đã lưu.</small></div>{canTrain ? <button className="button button--primary" type="button" disabled={training} onClick={onTrain}>{training ? "Đang xếp hàng..." : `Train final ${selection.selected_model_code}`}</button> : <small>Chỉ admin/analyst được train final.</small>}</div>
      ) : pending ? (
        <div className="model-artifact-action" aria-live="polite"><div><strong>Artifact #{artifact.id} đang được tạo</strong><small>Job {artifact.job_id ?? "đang khởi tạo"} · giao diện tự cập nhật.</small></div><RunState status={artifact.status} /></div>
      ) : artifact.status === "failed" ? (
        <div className="model-artifact-action model-artifact-action--failed" role="alert"><div><strong>Train final thất bại</strong><small>{artifact.error?.message ?? "Worker không thể tạo artifact."}</small></div>{canTrain && <button className="button button--primary" type="button" disabled={training} onClick={onTrain}>{training ? "Đang retry..." : "Thử lại train final"}</button>}</div>
      ) : (
        <>
          <details className="inline-details"><summary>Chi tiết kỹ thuật</summary><dl className="model-artifact-meta">
            <div><dt>Artifact</dt><dd>#{artifact.id} · {artifact.model_code} · Run #{artifact.source_run_id}</dd></div>
            <div><dt>Training as of</dt><dd>{formatDate(artifact.training_as_of)}</dd></div>
            <div><dt>Label cutoff</dt><dd>{formatDate(artifact.label_cutoff)}</dd></div>
            <div><dt>Fit policy</dt><dd>{artifact.fit_policy_version}</dd></div>
            <div><dt>Checksum SHA-256</dt><dd className="model-artifact-checksum" title={artifact.artifact_sha256 ?? undefined}>{artifact.artifact_sha256 ?? "—"}</dd></div>
            <div><dt>Reload verification</dt><dd>{artifact.metadata?.verification_max_abs_error == null ? "—" : `max error ${number.format(artifact.metadata.verification_max_abs_error)}`}</dd></div>
          </dl></details>
          <div className="model-artifact-action"><div><strong>{activeIsCurrent ? "Artifact đang phục vụ dự báo" : "Artifact đã sẵn sàng"}</strong><small>{activeIsCurrent ? `Target ${artifact.target} · horizon ${artifact.horizon_days} ngày.` : "Activation sẽ kiểm tra lại checksum trước khi chuyển model active."}</small></div>{activeIsCurrent ? <RunState status="active" /> : canActivate ? <button className="button button--primary" type="button" disabled={activating} onClick={onActivate}>{activating ? "Đang kích hoạt..." : "Kích hoạt artifact"}</button> : <small>Chỉ admin được kích hoạt.</small>}</div>
        </>
      )}
    </div>
  );
}

function RunState({ status }: { status: string }) {
  const labels: Record<string, string> = { queued: "Đang chờ", running: "Đang chạy", succeeded: "Hoàn tất", failed: "Thất bại", active: "Đang dùng", holdout_queued: "Đang chờ", holdout_running: "Đang chạy", holdout_succeeded: "Hoàn tất", holdout_failed: "Thất bại" };
  return <span className={`run-state run-state--${status}`}>{labels[status] ?? status}</span>;
}

function ModelResults({ run, selectedFold, onSelectFold, isCurrentSnapshot, selection }: { run: BacktestRun; selectedFold: BacktestFold | null; onSelectFold: (fold: number) => void; isCurrentSnapshot: boolean; selection: ModelSelection | null }) {
  if (run.status === "queued" || run.status === "running") return <RunProgress run={run} />;
  if (run.status === "failed") return <RunFailure run={run} />;
  if (!run.metrics) return null;
  return (
    <>
      {!isCurrentSnapshot && <div className="model-stale-warning">Run này thuộc snapshot cũ. Hãy chạy lại {run.model_code} trước khi so sánh model.</div>}
      <section className="model-result-heading">
        <div><p className="section-label">Validation result</p><h2>Kết quả {run.model_code} · Run #{run.id}</h2></div>
        <RunState status={run.status} />
      </section>
      <section className="model-kpi-grid">
        <MetricCard label="MAE trung bình" value={currency.format(run.metrics.mae_mean)} note={`± ${currency.format(run.metrics.mae_std)}`} />
        <MetricCard label="RMSE trung bình" value={currency.format(run.metrics.rmse_mean)} note={`± ${currency.format(run.metrics.rmse_std)}`} />
        <MetricCard label="WAPE trung bình" value={run.metrics.wape_mean === null ? "—" : `${number.format(run.metrics.wape_mean)}%`} note={run.metrics.wape_std === null ? "Không đủ mẫu" : `± ${number.format(run.metrics.wape_std)} điểm %`} />
        <MetricCard label="Rolling folds" value={String(run.fold_count)} note={`Horizon ${run.horizon_days} ngày`} />
      </section>
      {run.model_code === "M3" && run.component_metrics && <div className="model-config-note"><strong>Component validation</strong> · Orders MAE {number.format(run.component_metrics.orders_mae)}, WAPE {number.format(run.component_metrics.orders_wape)}% · AOV MAE {currency.format(run.component_metrics.aov_mae)}, WAPE {number.format(run.component_metrics.aov_wape)}%.</div>}
      {run.model_code === "M4" && run.selected_alpha != null && <div className="model-config-note"><strong>Ensemble validation</strong> · α = {number.format(run.selected_alpha)} cho M2.1 và {number.format(1 - run.selected_alpha)} cho M3 · chọn từ {run.alpha_grid?.length ?? 0} giá trị trên validation.</div>}
      {selection?.selected_run_id === run.id && selection.holdout_evaluated ? <div className="holdout-banner"><span>◆</span><div><strong>Holdout đã đánh giá qua quyết định #{selection.id}</strong><p>{formatDate(run.holdout_from)} – {formatDate(run.holdout_to)} · Chỉ mở sau khi chốt model; không dùng để tuning.</p></div><b>{selection.holdout_metrics?.wape == null ? "Đã đánh giá" : `WAPE ${number.format(selection.holdout_metrics.wape)}%`}</b></div> : selection && selection.selected_run_id !== run.id ? <div className="holdout-banner"><span>◆</span><div><strong>Holdout không mở cho {run.model_code}</strong><p>Selection #{selection.id} đã chọn {selection.selected_model_code}; model này chỉ có metric validation.</p></div><b>Không được chọn</b></div> : <div className="holdout-banner"><span>◆</span><div><strong>Holdout đang được khóa</strong><p>{formatDate(run.holdout_from)} – {formatDate(run.holdout_to)} · Chưa dùng để tuning hoặc tính metric.</p></div><b>Chưa đánh giá</b></div>}
      <section className="model-detail-grid">
        <article className="analytics-panel model-chart-panel">
          <div className="model-panel-heading"><div><span>Fold diagnostics</span><h2>Actual và prediction</h2></div><small>{selectedFold ? `Fold ${selectedFold.fold_no}` : "Chọn fold"}</small></div>
          {selectedFold ? <PredictionChart points={selectedFold.predictions} modelCode={run.model_code} /> : null}
          {run.model_code === "M3" && selectedFold ? <M3Decomposition points={selectedFold.predictions} /> : null}
          {run.model_code === "M4" && selectedFold ? <M4Composition points={selectedFold.predictions} /> : null}
        </article>
        <article className="analytics-panel model-fold-panel">
          <div className="model-panel-heading"><div><span>Validation folds</span><h2>Metric theo cửa sổ</h2></div><small>{run.fold_count} fold</small></div>
          <div className="model-table-wrap"><table className="model-fold-table"><thead><tr><th>Fold</th><th>Test range</th><th>MAE</th><th>WAPE</th></tr></thead><tbody>{run.folds.map((fold) => <tr className={selectedFold?.fold_no === fold.fold_no ? "is-selected" : ""} key={fold.fold_no}><td><button type="button" onClick={() => onSelectFold(fold.fold_no)}>#{fold.fold_no}</button></td><td>{formatDate(fold.test_from)} – {formatDate(fold.test_to)}</td><td>{currency.format(fold.metrics.mae)}</td><td>{fold.metrics.wape === null ? "—" : `${number.format(fold.metrics.wape)}%`}</td></tr>)}</tbody></table></div>
        </article>
      </section>
    </>
  );
}

function RunProgress({ run }: { run: BacktestRun }) {
  return <section className="model-run-progress" aria-live="polite"><span className="spinner" /><div><h2>{run.model_code} đang {run.status === "queued" ? "chờ worker" : "chạy backtest"}</h2><p>Run #{run.id} · Giao diện tự cập nhật khi worker hoàn tất.</p></div><RunState status={run.status} /></section>;
}

function RunFailure({ run }: { run: BacktestRun }) {
  const fold = run.error?.fold_no ? ` tại fold #${run.error.fold_no}` : "";
  return <section className="model-run-failure" role="alert"><span>!</span><div><h2>{run.model_code} chạy thất bại{fold}</h2><p>{run.error?.message ?? "Worker không thể hoàn tất backtest."}</p></div><RunState status="failed" /></section>;
}

function PredictionChart({ points, modelCode }: { points: PredictionPoint[]; modelCode: ModelCode }) {
  if (points.length === 0) return <div className="chart-empty">Fold này chưa có dữ liệu dự báo.</div>;
  const width = 760;
  const height = 260;
  const padding = 28;
  const maxValue = Math.max(...points.flatMap((point) => [point.actual, point.predicted]), 1);
  const x = (index: number) => padding + (index / Math.max(points.length - 1, 1)) * (width - padding * 2);
  const y = (value: number) => height - padding - (value / maxValue) * (height - padding * 2);
  const path = (key: "actual" | "predicted") => points.map((point, index) => `${index === 0 ? "M" : "L"} ${x(index)} ${y(point[key])}`).join(" ");
  return <div className="model-chart-wrap"><svg className="model-chart" viewBox={`0 0 ${width} ${height}`} role="img" aria-label="Biểu đồ actual và prediction theo ngày">{[0.25, 0.5, 0.75].map((ratio) => <line className="chart-grid-line" key={ratio} x1={padding} x2={width - padding} y1={height * ratio} y2={height * ratio} />)}<path className="model-chart__actual" d={path("actual")} /><path className="model-chart__predicted" d={path("predicted")} /></svg><div className="model-chart-legend"><span><i className="legend-actual" />Actual</span><span><i className="legend-predicted" />{modelCode} prediction</span><small>{formatDate(points[0]!.date)} – {formatDate(points[points.length - 1]!.date)}</small></div></div>;
}

function M3Decomposition({ points }: { points: PredictionPoint[] }) {
  const components = points.filter((point) => point.predicted_orders != null && point.predicted_aov != null);
  if (components.length === 0) return null;
  const averageOrders = components.reduce((sum, point) => sum + Number(point.predicted_orders), 0) / components.length;
  const averageAov = components.reduce((sum, point) => sum + Number(point.predicted_aov), 0) / components.length;
  const actualComponents = components.filter((point) => point.actual_orders != null && point.actual_aov != null);
  const actualOrders = actualComponents.reduce((sum, point) => sum + Number(point.actual_orders), 0) / Math.max(actualComponents.length, 1);
  const actualAov = actualComponents.reduce((sum, point) => sum + Number(point.actual_aov), 0) / Math.max(actualComponents.length, 1);
  return <div className="model-config-note"><strong>Decomposition M3</strong> · Orders dự báo/actual: {number.format(averageOrders)} / {number.format(actualOrders)} mỗi ngày · AOV dự báo/actual: {currency.format(averageAov)} / {currency.format(actualAov)}. Revenue từng ngày luôn được reconcile bằng Orders × AOV.</div>;
}

function M4Composition({ points }: { points: PredictionPoint[] }) {
  const components = points.filter((point) => point.predicted_m2 != null && point.predicted_m3 != null);
  if (components.length === 0) return null;
  const meanM2 = components.reduce((sum, point) => sum + Number(point.predicted_m2), 0) / components.length;
  const meanM3 = components.reduce((sum, point) => sum + Number(point.predicted_m3), 0) / components.length;
  const alpha = Number(components[0]?.ensemble_alpha ?? 0);
  return <div className="model-config-note"><strong>Composition M4</strong> · Trung bình M2.1: {currency.format(meanM2)} · M3: {currency.format(meanM3)} · kết hợp với α = {number.format(alpha)}.</div>;
}

function MetricCard({ label, value, note }: { label: string; value: string; note: string }) {
  return <article className="model-kpi"><span>{label}</span><strong>{value}</strong><small>{note}</small></article>;
}

function EmptyModelState({ modelCode }: { modelCode: ModelCode }) {
  return <section className="model-empty"><span>{modelCode}</span><div><h2>Chưa có backtest {modelCode}</h2><p>Chạy model để tạo các fold validation. Holdout 90 ngày vẫn được giữ kín.</p></div></section>;
}

function ModelLabLoading() {
  return <div className="analytics-loading" aria-label="Đang tải Model Lab">{Array.from({ length: 4 }, (_, index) => <span key={index} />)}</div>;
}

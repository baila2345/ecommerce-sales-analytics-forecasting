import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { StrictMode } from "react";
import { beforeEach, describe, expect, it, vi } from "vitest";

import App from "./App";


const userProfile = {
  id: 1,
  email: "admin@example.com",
  role: "admin",
  is_active: true,
  created_at: "2026-11-04T00:00:00",
};

function jsonResponse(body: unknown, status = 200): Response {
  return {
    ok: status >= 200 && status < 300,
    status,
    json: async () => body,
  } as Response;
}

describe("authentication flow", () => {
  beforeEach(() => {
    window.history.replaceState({}, "", "/");
  });

  it("redirects anonymous users to login", async () => {
    render(<App />);

    expect(await screen.findByRole("heading", { name: "Đăng nhập" })).toBeInTheDocument();
  });

  it("logs in, loads the profile, and stores only the token", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse({ access_token: "test-token", token_type: "bearer", expires_in: 3600 }))
      .mockResolvedValueOnce(jsonResponse(userProfile));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);
    await user.type(await screen.findByLabelText("Email"), "admin@example.com");
    await user.type(screen.getByLabelText("Mật khẩu"), "valid-test-password");
    await user.click(screen.getByRole("button", { name: "Đăng nhập" }));

    expect(await screen.findByRole("heading", { name: "Tổng quan" })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Nhập dữ liệu" })).toBeInTheDocument();
    expect(await screen.findByText("Doanh thu tháng gần nhất")).toBeInTheDocument();
    expect(sessionStorage.getItem("sales_analytics_access_token")).toBe("test-token");
    expect(JSON.stringify(sessionStorage)).not.toContain("valid-test-password");
  });

  it("shows the backend message when credentials are invalid", async () => {
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse({
      error: { code: "INVALID_CREDENTIALS", message: "Email or password is incorrect" },
      request_id: "request-1",
    }, 401)));
    const user = userEvent.setup();

    render(<App />);
    await user.type(await screen.findByLabelText("Email"), "admin@example.com");
    await user.type(screen.getByLabelText("Mật khẩu"), "wrong-password");
    await user.click(screen.getByRole("button", { name: "Đăng nhập" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Email or password is incorrect");
    expect(sessionStorage.getItem("sales_analytics_access_token")).toBeNull();
  });

  it("restores a session and clears it on logout", async () => {
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    vi.stubGlobal("fetch", vi.fn().mockResolvedValue(jsonResponse(userProfile)));
    const user = userEvent.setup();

    render(<App />);
    expect(await screen.findByRole("heading", { name: "Tổng quan" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Đăng xuất" }));

    await waitFor(() => {
      expect(screen.getByRole("heading", { name: "Đăng nhập" })).toBeInTheDocument();
    });
    expect(sessionStorage.getItem("sales_analytics_access_token")).toBeNull();
  });
});

describe("product category import flow", () => {
  it("previews the selected CSV before confirming the import", async () => {
    window.history.replaceState({}, "", "/imports");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const fetchMock = vi.fn()
      .mockResolvedValueOnce(jsonResponse(userProfile))
      .mockResolvedValueOnce(jsonResponse([
        {
          dataset_type: "product_categories",
          route_slug: "product-categories",
          display_name: "Danh mục sản phẩm",
          expected_filename: "product_category_name_translation.csv",
          columns: ["product_category_name", "product_category_name_english"],
          max_file_size_mb: 5,
        },
      ]))
      .mockResolvedValueOnce(jsonResponse({
        batch_id: 12,
        dataset_type: "product_categories",
        filename: "product_category_name_translation.csv",
        columns: ["product_category_name", "product_category_name_english"],
        total_rows: 2,
        valid_rows: 2,
        rejected_rows: 0,
        preview_rows: [
          {
            product_category_name: "beleza_saude",
            product_category_name_english: "health_beauty",
          },
          {
            product_category_name: "informatica_acessorios",
            product_category_name_english: "computers_accessories",
          },
        ],
        errors: [],
        can_import: true,
      }))
      .mockResolvedValueOnce(jsonResponse({
        batch_id: 12,
        dataset_type: "product_categories",
        status: "completed",
        imported_rows: 2,
      }));
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    const file = new File(
      [
        "product_category_name,product_category_name_english\n" +
        "beleza_saude,health_beauty\n",
      ],
      "product_category_name_translation.csv",
      { type: "text/csv" },
    );

    render(<App />);
    await user.upload(await screen.findByLabelText(/Chọn file CSV/), file);
    await user.click(screen.getByRole("button", { name: "Kiểm tra & xem trước" }));

    expect(await screen.findByText("health_beauty")).toBeInTheDocument();
    expect(screen.getByText("Có thể nhập")).toBeInTheDocument();
    expect(screen.queryByText("Nhập dữ liệu thành công")).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Xác nhận nhập" }));

    expect(await screen.findByText("Nhập dữ liệu thành công")).toBeInTheDocument();
    expect(screen.getByText(/Đã lưu 2 dòng/)).toBeInTheDocument();
    expect(fetchMock).toHaveBeenCalledTimes(4);
    const previewOptions = fetchMock.mock.calls[2][1] as RequestInit;
    expect(previewOptions.body).toBeInstanceOf(FormData);
    expect((previewOptions.headers as Headers).has("Content-Type")).toBe(false);
  });
});

describe("analytics dashboard", () => {
  it("loads KPI, charts, and business analysis from the analytics API", async () => {
    window.history.replaceState({}, "", "/analytics");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/analytics/filters")) {
        return Promise.resolve(jsonResponse({
          min_date: "2018-01-01",
          max_date: "2018-12-31",
          states: ["SP"],
          categories: ["beleza_saude"],
          sellers: [{ id: "seller-1", label: "campinas, SP · seller-1" }],
        }));
      }
      return Promise.resolve(jsonResponse({
        filters: {},
        overview: {
          revenue: 1500,
          orders: 12,
          customers: 10,
          average_order_value: 125,
          items_sold: 15,
          freight_value: 120,
          delivered_rate: 92.3,
          average_delivery_days: 5,
        },
        revenue_trend: [{ period: "2018-01", revenue: 1500, orders: 12 }],
        order_statuses: [{ label: "delivered", value: 12, orders: 12 }],
        top_categories: [{ label: "health_beauty", value: 1500, orders: 12 }],
        top_products: [{ product_id: "product-123456", category: "health_beauty", revenue: 900, units: 8, orders: 7 }],
        top_sellers: [{ seller_id: "seller-123456", location: "campinas, SP", revenue: 1500, orders: 12 }],
        regions: [{ state: "SP", revenue: 1500, orders: 12, customers: 10 }],
        delivery: [{ state: "SP", average_days: 5, on_time_rate: 95, delivered_orders: 12 }],
      }));
    });
    vi.stubGlobal("fetch", fetchMock);

    render(<StrictMode><App /></StrictMode>);

    expect(await screen.findByRole("heading", { name: "Phân tích doanh thu" })).toBeInTheDocument();
    expect((await screen.findAllByText("health_beauty")).length).toBeGreaterThan(0);
    expect(screen.getAllByText("5 ngày").length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: /Export CSV/ })).toBeInTheDocument();
    await userEvent.setup().keyboard("/");
    expect(screen.getByRole("searchbox", { name: "Tìm sản phẩm" })).toHaveFocus();
    expect(fetchMock).toHaveBeenCalledTimes(4);
    expect(fetchMock.mock.calls.filter(
      ([url]) => String(url).includes("/analytics/dashboard"),
    )).toHaveLength(1);
    expect(fetchMock.mock.calls.filter(
      ([url]) => String(url).includes("/analytics/filters"),
    )).toHaveLength(1);
  });
});

describe("M0 Model Lab", () => {
  const snapshot = {
      id: 2,
      fingerprint: "a".repeat(64),
      status: "ready",
      source_checksums: {},
      rules_version: "daily-sales-v2",
      quality_policy_version: "olist-ml-quality-v1",
      source_timezone: "source-local-brazil",
      maturity_days: 30,
      source_min_date: "2016-09-04",
      source_max_date: "2018-10-17",
      mature_until: "2018-08-29",
      daily_sales_days: 725,
      mature_days: 725,
      sales_value: 1000000,
      orders_count: 90000,
      customer_days: 90000,
      items_count: 100000,
      created_at: "2026-11-12T00:00:00",
      completed_at: "2026-11-12T00:01:00",
  };
  const makeRun = (
    id: number,
    status = "succeeded",
    overrides: Record<string, unknown> = {},
  ) => ({
      id,
      model_code: "M0",
      status,
      dataset_fingerprint: snapshot.fingerprint,
      snapshot_id: snapshot.id,
      horizon_days: 30,
      holdout_days: 90,
      min_train_days: 365,
      step_days: 30,
      experiment_key: "c".repeat(64),
      model_version: "seasonal-naive-v2-asof",
      feature_schema_hash: null,
      holdout_from: "2018-06-01",
      holdout_to: "2018-08-29",
      holdout_evaluated: false,
      fold_count: 1,
      metrics: status === "succeeded" ? {
        mae_mean: 9497.66,
        mae_std: 0,
        rmse_mean: 12441.22,
        rmse_std: 0,
        wape_mean: 34.75,
        wape_std: 0,
      } : null,
      component_metrics: null,
      folds: status === "succeeded" ? [{
        fold_no: 1,
        origin_date: "2018-05-01",
        train_from: "2016-09-04",
        train_to: "2018-04-30",
        test_from: "2018-05-01",
        test_to: "2018-05-30",
        metrics: {
          mae: 9497.66,
          rmse: 12441.22,
          wape: 34.75,
          actual_sum: 100000,
          prediction_sum: 95000,
        },
        predictions: [
          { date: "2018-05-01", actual: 3000, predicted: 2800 },
          { date: "2018-05-02", actual: 3500, predicted: 3200 },
        ],
      }] : [],
      job_id: `job-${id}`,
      error: status === "failed" ? {
        code: "BACKTEST_FOLD_FAILED",
        message: "optimizer failed",
        stage: "fold",
        fold_no: 2,
      } : null,
      created_at: "2026-11-12T00:00:00",
      started_at: status === "queued" ? null : "2026-11-12T00:00:01",
      completed_at: ["succeeded", "failed"].includes(status) ? "2026-11-12T00:00:02" : null,
      ...overrides,
    });

  it("loads the latest run and polls a queued backtest", async () => {
    window.history.replaceState({}, "", "/model-lab");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse(snapshot));
      if (url.includes("/models/runs/latest?model_code=M0")) return Promise.resolve(jsonResponse(makeRun(1)));
      if (url.includes("/models/runs/latest?model_code=M1")) return Promise.resolve(jsonResponse({
        error: { code: "MODEL_RUN_NOT_FOUND", message: "Model run was not found" },
      }, 404));
      if (url.includes("/models/runs/2")) return Promise.resolve(jsonResponse(makeRun(2)));
      if (url.includes("/models/backtests") && init?.method === "POST") {
        return Promise.resolve(jsonResponse(makeRun(2, "queued"), 202));
      }
      return Promise.resolve(jsonResponse({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Mô hình" })).toBeInTheDocument();
    expect(await screen.findByText("Kết quả M0 · Run #1")).toBeInTheDocument();
    expect(screen.getAllByText("34,75%").length).toBeGreaterThan(0);
    expect(screen.getByText("Holdout đang được khóa")).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "M2.1 · LightGBM scaled" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "M3 · Orders × AOV" })).toBeInTheDocument();
    expect(screen.getByRole("option", { name: "M4 · Weighted ensemble" })).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Chạy backtest M0" }));

    expect(await screen.findByText("M0 đang chờ worker")).toBeInTheDocument();
    await waitFor(() => {
      expect(screen.getByText("Kết quả M0 · Run #2")).toBeInTheDocument();
    }, { timeout: 2500 });
    const postCall = fetchMock.mock.calls.find(
      ([url, options]) => String(url).includes("/models/backtests") && options?.method === "POST",
    );
    expect(postCall).toBeDefined();
    expect(JSON.parse(String(postCall?.[1]?.body))).toMatchObject({
      model_code: "M0",
      dataset_fingerprint: snapshot.fingerprint,
      horizon_days: 30,
      holdout_days: 90,
      season_length: 7,
      sarima_order: [1, 1, 1],
      sarima_seasonal_order: [1, 0, 1, 7],
    });
    expect(fetchMock.mock.calls.some(
      ([url]) => String(url).includes("dataset_fingerprint=")
        && String(url).includes("holdout_days=90")
        && String(url).includes("min_train_days=365"),
    )).toBe(true);
    expect(fetchMock.mock.calls.some(
      ([url]) => String(url).includes("model_code=M2")
        && String(url).includes("m2_n_estimators=200")
        && String(url).includes("m2_seed=42"),
    )).toBe(true);
    expect(fetchMock.mock.calls.some(
      ([url]) => String(url).includes("model_code=M3")
        && String(url).includes("m3_n_estimators=200")
        && String(url).includes("m3_seed=42"),
    )).toBe(true);
    expect(fetchMock.mock.calls.some(
      ([url]) => String(url).includes("model_code=M4")
        && String(url).includes("m2_n_estimators=200")
        && String(url).includes("m3_n_estimators=200")
        && String(url).includes("m4_alpha_grid=0.5"),
    )).toBe(true);
  });

  it("does not reload every persisted model while editing M2.1 parameters", async () => {
    window.history.replaceState({}, "", "/model-lab");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse(snapshot));
      if (url.includes("/models/runs/latest?model_code=M0")) return Promise.resolve(jsonResponse(makeRun(1)));
      if (url.includes("/models/backtests") && init?.method === "POST") {
        return Promise.resolve(jsonResponse(makeRun(20, "succeeded", {
          model_code: "M2",
          model_version: "lightgbm-direct-v3-scaled-stable",
        }), 202));
      }
      return Promise.resolve(jsonResponse({
        error: { code: "MODEL_RUN_NOT_FOUND", message: "Model run was not found" },
      }, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByText("Kết quả M0 · Run #1")).toBeInTheDocument();
    const initialLatestCalls = fetchMock.mock.calls.filter(
      ([url]) => String(url).includes("/models/runs/latest"),
    ).length;

    await user.selectOptions(screen.getByRole("combobox", { name: "Mô hình" }), "M2");
    const learningRate = screen.getByRole("spinbutton", { name: "Learning rate" });
    await user.clear(learningRate);
    await user.type(learningRate, "0.1");
    await user.tab();

    expect(learningRate).toHaveValue(0.1);
    expect(fetchMock.mock.calls.filter(
      ([url]) => String(url).includes("/models/runs/latest"),
    )).toHaveLength(initialLatestCalls);

    await user.click(screen.getByRole("button", { name: "Chạy backtest M2" }));
    expect(await screen.findByText("Kết quả M2 · Run #20")).toBeInTheDocument();
    const postCall = fetchMock.mock.calls.find(
      ([url, options]) => String(url).includes("/models/backtests") && options?.method === "POST",
    );
    expect(JSON.parse(String(postCall?.[1]?.body))).toMatchObject({
      model_code: "M2",
      m2_learning_rate: 0.1,
    });
    expect(fetchMock.mock.calls.filter(
      ([url]) => String(url).includes("/models/runs/latest"),
    )).toHaveLength(initialLatestCalls);
  });

  it("renders the persisted fold error from a failed worker run", async () => {
    window.history.replaceState({}, "", "/model-lab");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse(snapshot));
      if (url.includes("model_code=M0")) return Promise.resolve(jsonResponse(makeRun(3, "failed")));
      return Promise.resolve(jsonResponse({ error: { code: "MODEL_RUN_NOT_FOUND", message: "not found" } }, 404));
    }));

    render(<App />);

    expect(await screen.findByRole("alert")).toHaveTextContent("M0 chạy thất bại tại fold #2");
    expect(screen.getByRole("alert")).toHaveTextContent("optimizer failed");
  });

  it("shows the selected M4 alpha and both branch predictions", async () => {
    window.history.replaceState({}, "", "/model-lab");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const m4Run = makeRun(19, "succeeded", {
      model_code: "M4",
      model_version: "weighted-ensemble-v1-validation-grid",
      selected_alpha: 0,
      alpha_grid: [0, 0.5, 1],
      folds: [{
        ...makeRun(19).folds[0],
        predictions: [
          { date: "2018-05-01", actual: 3000, predicted: 2900, predicted_m2: 2700, predicted_m3: 2900, ensemble_alpha: 0 },
          { date: "2018-05-02", actual: 3500, predicted: 3300, predicted_m2: 3100, predicted_m3: 3300, ensemble_alpha: 0 },
        ],
      }],
    });
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse(snapshot));
      if (url.includes("model_code=M4")) return Promise.resolve(jsonResponse(m4Run));
      return Promise.resolve(jsonResponse({ error: { code: "MODEL_RUN_NOT_FOUND", message: "not found" } }, 404));
    }));
    const user = userEvent.setup();

    render(<App />);

    await user.selectOptions(await screen.findByRole("combobox", { name: "Mô hình" }), "M4");
    expect(await screen.findByText("Kết quả M4 · Run #19")).toBeInTheDocument();
    expect(screen.getByText(/α = 0 cho M2\.1 và 1 cho M3/)).toBeInTheDocument();
    expect(screen.getByText(/Composition M4/)).toBeInTheDocument();
  });

  it("persists the winning model before opening and polling holdout once", async () => {
    window.history.replaceState({}, "", "/model-lab");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const runs = ["M0", "M1", "M2", "M3", "M4"].map((modelCode, index) => makeRun(10 + index, "succeeded", {
      model_code: modelCode,
      metrics: {
        mae_mean: modelCode === "M3" || modelCode === "M4" ? 6539.74 : 9000 + index,
        mae_std: 1,
        rmse_mean: modelCode === "M3" || modelCode === "M4" ? 9285.26 : 12000 + index,
        rmse_std: 1,
        wape_mean: modelCode === "M3" || modelCode === "M4" ? 22.15 : 31 + index,
        wape_std: 1,
      },
    }));
    const selection = {
      id: 7,
      status: "selected",
      selection_key: "s".repeat(64),
      dataset_fingerprint: snapshot.fingerprint,
      snapshot_id: snapshot.id,
      target: "revenue",
      horizon_days: 30,
      selected_run_id: 13,
      selected_model_code: "M3",
      candidate_run_ids: [10, 11, 12, 13, 14],
      ranking: [],
      excluded: [],
      reason: {
        metric: "wape_mean",
        best_metric: 22.15,
        selected_metric: 22.15,
        tie_threshold: 0.1,
        tie_run_ids: [13, 14],
        rule: "lowest validation metric; prefer simpler model within tie threshold",
      },
      policy_version: "validation-wape-v1-tie-0.1",
      holdout_from: "2018-06-01",
      holdout_to: "2018-08-29",
      holdout_evaluated: false,
      holdout_metrics: null,
      holdout_predictions: [],
      job_id: null,
      error: null,
      created_at: "2026-11-19T00:00:00",
      holdout_started_at: null,
      holdout_completed_at: null,
    };
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse(snapshot));
      const runIndex = ["M0", "M1", "M2", "M3", "M4"].findIndex((code) => url.includes(`model_code=${code}`));
      if (runIndex >= 0) return Promise.resolve(jsonResponse(runs[runIndex]));
      if (url.includes("/models/selections/latest")) return Promise.resolve(jsonResponse({ error: { code: "MODEL_SELECTION_NOT_FOUND", message: "not found" } }, 404));
      if (url.endsWith("/models/selections") && init?.method === "POST") return Promise.resolve(jsonResponse(selection, 201));
      if (url.endsWith("/models/selections/7/holdout") && init?.method === "POST") return Promise.resolve(jsonResponse({ ...selection, status: "holdout_queued", job_id: "holdout-7" }, 202));
      if (url.endsWith("/models/selections/7")) return Promise.resolve(jsonResponse({
        ...selection,
        status: "holdout_succeeded",
        holdout_evaluated: true,
        holdout_metrics: { mae: 7000, rmse: 9000, wape: 23.5, actual_sum: 100000, prediction_sum: 98000 },
        holdout_completed_at: "2026-11-19T00:01:00",
      }));
      return Promise.resolve(jsonResponse({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);

    await user.click(await screen.findByRole("button", { name: "Chốt mô hình" }));
    expect(await screen.findByText("Chọn M3 · Run #13")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Mở holdout một lần" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Mở holdout một lần" }));
    expect(await screen.findByText("Holdout đã đánh giá một lần", {}, { timeout: 2500 })).toBeInTheDocument();
    expect(screen.getByText(/WAPE 23,5%/)).toBeInTheDocument();
    const selectionPost = fetchMock.mock.calls.find(([url, options]) => String(url).endsWith("/models/selections") && options?.method === "POST");
    expect(JSON.parse(String(selectionPost?.[1]?.body))).toEqual({ run_ids: [10, 11, 12, 13, 14] });
  });

  it.each(["M3", "M4"] as const)("trains, polls, and activates the selected %s final artifact", async (selectedCode) => {
    window.history.replaceState({}, "", "/model-lab");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const horizonDays = selectedCode === "M4" ? 7 : 30;
    sessionStorage.setItem("sales_analytics_forecast_horizon", String(horizonDays));
    const selectedRunId = selectedCode === "M4" ? 14 : 13;
    const runs = ["M0", "M1", "M2", "M3", "M4"].map((code, index) => makeRun(10 + index, "succeeded", {
      model_code: code,
      horizon_days: horizonDays,
      metrics: { mae_mean: code === selectedCode ? 6500 : 9000 + index, mae_std: 1, rmse_mean: 9200, rmse_std: 1, wape_mean: code === selectedCode ? 22 : 31 + index, wape_std: 1 },
    }));
    const selection = {
      id: 7,
      status: "holdout_succeeded",
      selection_key: "s".repeat(64),
      dataset_fingerprint: snapshot.fingerprint,
      snapshot_id: snapshot.id,
      target: "revenue",
      horizon_days: horizonDays,
      selected_run_id: selectedRunId,
      selected_model_code: selectedCode,
      candidate_run_ids: [10, 11, 12, 13, 14],
      ranking: [],
      excluded: [],
      reason: { metric: "wape_mean", best_metric: 22, selected_metric: 22, tie_threshold: 0.1, tie_run_ids: [13], rule: "lowest validation metric" },
      policy_version: "validation-wape-v1-tie-0.1",
      holdout_from: "2018-06-01",
      holdout_to: "2018-08-29",
      holdout_evaluated: true,
      holdout_metrics: { mae: 7000, rmse: 9000, wape: 23.5, actual_sum: 100000, prediction_sum: 98000 },
      holdout_predictions: [],
      job_id: "holdout-7",
      error: null,
      created_at: "2026-11-19T00:00:00",
      holdout_started_at: "2026-11-19T00:00:10",
      holdout_completed_at: "2026-11-19T00:01:00",
    };
    const artifact = {
      id: 21,
      status: "queued",
      selection_id: 7,
      source_run_id: selectedRunId,
      model_code: selectedCode,
      dataset_fingerprint: snapshot.fingerprint,
      snapshot_id: snapshot.id,
      target: "revenue",
      horizon_days: horizonDays,
      fit_policy_version: "final-fit-all-mature-v2-boundary-safe",
      training_as_of: "2018-09-28",
      label_cutoff: "2018-08-29",
      artifact_path: null,
      artifact_sha256: null,
      metadata: null,
      is_active: false,
      job_id: "train-21",
      error: null,
      created_at: "2026-11-19T00:02:00",
      started_at: "2026-11-19T00:02:00",
      completed_at: null,
    };
    const succeeded = {
      ...artifact,
      status: "succeeded",
      artifact_path: `${snapshot.fingerprint}/selection-7/artifact-21`,
      artifact_sha256: "7".repeat(64),
      metadata: { verification_max_abs_error: 0 },
      completed_at: "2026-11-19T00:03:00",
    };
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse(snapshot));
      const runIndex = ["M0", "M1", "M2", "M3", "M4"].findIndex((code) => url.includes(`model_code=${code}`));
      if (selectedCode === "M4" && runIndex === 4) return Promise.resolve(jsonResponse({}, 404));
      if (runIndex >= 0) return Promise.resolve(jsonResponse(runs[runIndex]));
      if (url.includes("/models/selections/latest")) return Promise.resolve(jsonResponse(selection));
      if (url.includes("/models/trains/latest")) return Promise.resolve(jsonResponse({ error: { code: "MODEL_ARTIFACT_NOT_FOUND", message: "not found" } }, 404));
      if (url.includes("/models/active")) return Promise.resolve(jsonResponse({ error: { code: "ACTIVE_MODEL_NOT_FOUND", message: "not found" } }, 404));
      if (url.endsWith("/models/trains") && init?.method === "POST") return Promise.resolve(jsonResponse(artifact, 202));
      if (url.endsWith("/models/trains/21")) return Promise.resolve(jsonResponse(succeeded));
      if (url.endsWith(`/models/runs/${selectedRunId}/activate`) && init?.method === "POST") return Promise.resolve(jsonResponse({ ...succeeded, is_active: true }));
      const candidateRunId = Number(url.match(/\/models\/runs\/(\d+)$/)?.[1]);
      if (selectedCode === "M4" && candidateRunId >= 10 && candidateRunId <= 14) return Promise.resolve(jsonResponse(runs[candidateRunId - 10]));
      return Promise.resolve(jsonResponse({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);

    await user.click(await screen.findByRole("button", { name: `Train final ${selectedCode}` }));
    expect(await screen.findByText("Artifact #21 đang được tạo")).toBeInTheDocument();
    await user.click(await screen.findByRole("button", { name: "Kích hoạt artifact" }, { timeout: 2500 }));
    expect(await screen.findByText(`Đang dùng ${selectedCode} · Artifact #21`)).toBeInTheDocument();
    expect(screen.getByText("Artifact đang phục vụ dự báo")).toBeInTheDocument();
    const trainPost = fetchMock.mock.calls.find(([url, options]) => String(url).endsWith("/models/trains") && options?.method === "POST");
    expect(JSON.parse(String(trainPost?.[1]?.body))).toEqual({ selection_id: 7 });
    expect(fetchMock.mock.calls.some(([url, options]) => String(url).endsWith(`/models/runs/${selectedRunId}/activate`) && options?.method === "POST")).toBe(true);
  });

  it("refuses to rank runs with different experiment signatures", async () => {
    window.history.replaceState({}, "", "/model-lab");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse(snapshot));
      if (url.includes("model_code=M0")) return Promise.resolve(jsonResponse(makeRun(4)));
      if (url.includes("model_code=M1")) return Promise.resolve(jsonResponse(makeRun(5, "succeeded", {
        model_code: "M1",
        horizon_days: 7,
      })));
      return Promise.resolve(jsonResponse({}, 404));
    }));

    render(<App />);

    expect(await screen.findByRole("alert")).toHaveTextContent(
      "Không thể xếp hạng: các model không cùng cấu hình thí nghiệm.",
    );
  });

  it("loads runs and selection for the chosen seven-day experiment", async () => {
    window.history.replaceState({}, "", "/model-lab");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse(snapshot));
      if (url.includes("/models/runs/latest")) {
        const code = new URL(url, "http://localhost").searchParams.get("model_code") as "M0" | "M1" | "M2" | "M3" | "M4";
        return Promise.resolve(jsonResponse(makeRun(url.includes("horizon_days=7") ? 70 : 30, "succeeded", {
          model_code: code, horizon_days: url.includes("horizon_days=7") ? 7 : 30,
        })));
      }
      if (url.includes("/models/selections/latest")) return Promise.resolve(jsonResponse({}, 404));
      if (url.includes("/forecasts/readiness")) return Promise.resolve(jsonResponse({
        dataset_fingerprint: snapshot.fingerprint, target: "revenue", horizon_days: 7,
        ready: false, origin_date: null, feature_cutoff_date: null,
        point_artifact: null, interval_artifact: null, interval_candidate: null,
        blockers: ["ACTIVE_POINT_MODEL_REQUIRED"],
      }));
      if (url.includes("/api/v1/forecasts?")) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<App />);

    expect(await screen.findByText("Kết quả M0 · Run #30")).toBeInTheDocument();
    await user.selectOptions(screen.getByRole("combobox", { name: "Dự báo trước" }), "7");
    expect(await screen.findByText("Kết quả M0 · Run #70")).toBeInTheDocument();
    expect(fetchMock.mock.calls.some(([url]) => String(url).includes("/models/selections/latest") && String(url).includes("horizon_days=7"))).toBe(true);
    await user.click(screen.getByRole("link", { name: "Dự báo" }));
    expect(await screen.findByText("Chưa có lần dự báo 7 ngày.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "7 ngày" })).toHaveClass("is-active");
  });
});

describe("Dự báo doanh thu", () => {
  it("switches to seven-day readiness and ignores a late thirty-day response", async () => {
    window.history.replaceState({}, "", "/forecasts");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const fingerprint = "a".repeat(64);
    let finishThirtyDayReadiness: ((response: Response) => void) | undefined;
    const fetchMock = vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse({ fingerprint }));
      if (url.includes("/forecasts/readiness") && url.includes("horizon_days=30")) {
        return new Promise<Response>((resolve) => { finishThirtyDayReadiness = resolve; });
      }
      if (url.includes("/forecasts/readiness") && url.includes("horizon_days=7")) {
        return Promise.resolve(jsonResponse({
          dataset_fingerprint: fingerprint, target: "revenue", horizon_days: 7,
          ready: false, origin_date: null, feature_cutoff_date: null,
          point_artifact: null, interval_artifact: null, interval_candidate: null,
          blockers: ["ACTIVE_POINT_MODEL_REQUIRED", "ACTIVE_INTERVAL_MODEL_REQUIRED"],
        }));
      }
      if (url.includes("/api/v1/forecasts?")) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();
    render(<App />);

    await waitFor(() => expect(finishThirtyDayReadiness).toBeDefined());
    await user.click(screen.getByRole("button", { name: "7 ngày" }));
    expect(await screen.findByText("Chưa có lần dự báo 7 ngày.")).toBeInTheDocument();
    expect(screen.getByText("Chưa có point model active cho horizon này.")).toBeInTheDocument();
    finishThirtyDayReadiness!(jsonResponse({
      dataset_fingerprint: fingerprint, target: "revenue", horizon_days: 30,
      ready: true, origin_date: "2018-09-28", feature_cutoff_date: "2018-08-29",
      point_artifact: null, interval_artifact: null, interval_candidate: null, blockers: [],
    }));
    await waitFor(() => expect(screen.getByText("Chưa thể tạo dự báo")).toBeInTheDocument());
    expect(screen.getByRole("button", { name: "Tạo dự báo 7 ngày" })).toBeDisabled();
  });

  it("creates, polls, and renders a forecast with point and interval lineage", async () => {
    window.history.replaceState({}, "", "/forecasts");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const fingerprint = "a".repeat(64);
    const snapshot = {
      id: 2,
      fingerprint,
      status: "ready",
      source_checksums: {},
      rules_version: "daily-sales-v2",
      quality_policy_version: "olist-ml-quality-v1",
      source_timezone: "source-local-brazil",
      maturity_days: 30,
      source_min_date: "2016-09-04",
      source_max_date: "2018-10-17",
      mature_until: "2018-08-29",
      daily_sales_days: 725,
      mature_days: 725,
      sales_value: 1000000,
      orders_count: 90000,
      customer_days: 90000,
      items_count: 100000,
      created_at: "2026-11-12T00:00:00",
      completed_at: "2026-11-12T00:01:00",
    };
    const artifact = (id: number, modelCode: string) => ({
      id,
      status: "succeeded",
      selection_id: 7,
      source_run_id: id + 10,
      model_code: modelCode,
      is_active: true,
      training_as_of: "2018-09-28",
      label_cutoff: "2018-08-29",
      error: null,
    });
    const readiness = {
      dataset_fingerprint: fingerprint,
      target: "revenue",
      horizon_days: 30,
      ready: true,
      origin_date: "2018-09-28",
      feature_cutoff_date: "2018-08-29",
      point_artifact: artifact(21, "M3"),
      interval_artifact: artifact(22, "Q1"),
      interval_candidate: artifact(22, "Q1"),
      blockers: [],
    };
    const batch = {
      id: 41,
      status: "queued",
      batch_key: "b".repeat(64),
      snapshot_id: 2,
      dataset_fingerprint: fingerprint,
      target: "revenue",
      horizon_days: 30,
      origin_date: "2018-09-28",
      feature_cutoff_date: "2018-08-29",
      point_model_run_id: 31,
      point_artifact_id: 21,
      interval_model_run_id: 32,
      interval_artifact_id: 22,
      forecast_policy_version: "point-m3+quantile-q1-v1",
      points: [],
      job_id: "forecast-41",
      error: null,
      created_at: "2026-12-02T00:00:00",
      started_at: "2026-12-02T00:00:00",
      generated_at: null,
      completed_at: null,
    };
    const succeeded = {
      ...batch,
      status: "succeeded",
      points: [
        { forecast_date: "2018-09-29", actual_value: null, point_value: 100, p10: 80, p50: 98, p90: 120 },
        { forecast_date: "2018-09-30", actual_value: null, point_value: 110, p10: 85, p50: 105, p90: 130 },
        { forecast_date: "2018-10-01", actual_value: null, point_value: 105, p10: 82, p50: 102, p90: 126 },
      ],
      generated_at: "2026-12-02T00:01:00",
      completed_at: "2026-12-02T00:01:00",
    };
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse(snapshot));
      if (url.includes("/forecasts/readiness")) return Promise.resolve(jsonResponse(readiness));
      if (url.endsWith("/api/v1/forecasts") && init?.method === "POST") return Promise.resolve(jsonResponse(batch, 202));
      if (url.includes("/forecasts/41/explanations")) return Promise.resolve(jsonResponse({
        batch_id: 41,
        forecast_date: "2018-09-29",
        point_model_run_id: 31,
        point_artifact_id: 21,
        model_code: "M3",
        supported: true,
        message: null,
        decomposition: {
          reference_from: "2018-08-02",
          reference_to: "2018-08-29",
          reference_policy: "mature_component_mean_28_v1",
          baseline_revenue: 90,
          predicted_revenue: 100,
          orders_contribution: 6,
          aov_contribution: 4,
          reconciliation_error: 0,
          orders: { predicted_value: 2, baseline_value: 1.8, base_value: 1.7, raw_prediction: 2, contribution_scale: "raw_log_rate", shap_additivity_error: 0, top_contributions: [{ feature_name: "lead_day", feature_value: 1, contribution: 0.3 }] },
          aov: { predicted_value: 50, baseline_value: 50, base_value: 48, raw_prediction: 50, contribution_scale: "normalized_aov_score", shap_additivity_error: 0, top_contributions: [{ feature_name: "aov_growth_7", feature_value: 0.1, contribution: 2 }] },
        },
      }));
      if (url.endsWith("/forecasts/41") && init?.method === "DELETE") return Promise.resolve(jsonResponse({ id: 41 }));
      if (url.endsWith("/forecasts/41")) return Promise.resolve(jsonResponse(succeeded));
      if (url.includes("/api/v1/forecasts?")) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Dự báo doanh thu" })).toBeInTheDocument();
    expect(await screen.findByText("Sẵn sàng tạo dự báo")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Tạo dự báo 30 ngày" }));

    expect(await screen.findByRole("heading", { name: "Chi tiết dự báo theo ngày" }, { timeout: 3000 })).toBeInTheDocument();
    expect(screen.getAllByText("Chưa chốt")).toHaveLength(3);
    expect(screen.getByText("Run #31 · Artifact #21")).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Giải thích" })[0]);
    expect(await screen.findByRole("heading", { name: "Điều gì đóng góp vào dự đoán?" })).toBeInTheDocument();
    expect(screen.getByText(/không phải quan hệ nhân quả/)).toBeInTheDocument();
    const createCall = fetchMock.mock.calls.find(
      ([url, options]) => String(url).endsWith("/api/v1/forecasts") && options?.method === "POST",
    );
    expect(JSON.parse(String(createCall?.[1]?.body))).toMatchObject({
      dataset_fingerprint: fingerprint,
      horizon_days: 30,
      origin_date: "2018-09-28",
    });
    vi.stubGlobal("confirm", vi.fn(() => true));
    await user.click(screen.getByRole("button", { name: "Xóa batch #41" }));
    await waitFor(() => expect(fetchMock).toHaveBeenCalledWith(
      expect.stringContaining("/api/v1/forecasts/41"),
      expect.objectContaining({ method: "DELETE" }),
    ));
    expect(await screen.findByText("Chưa có dự báo")).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Chi tiết dự báo theo ngày" })).not.toBeInTheDocument();
  });
});

describe("Giám sát", () => {
  it("shows mature-only metrics and rule-based alerts", async () => {
    window.history.replaceState({}, "", "/monitoring");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const fingerprint = "a".repeat(64);
    const forecast = {
      id: 41,
      status: "succeeded",
      point_model_run_id: 31,
      horizon_days: 30,
      origin_date: "2018-09-28",
    };
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse({ fingerprint }));
      if (url.includes("/api/v1/forecasts?")) return Promise.resolve(jsonResponse(url.includes("horizon_days=30") ? [forecast] : []));
      if (url.includes("/api/v1/monitoring?")) return Promise.resolve(jsonResponse({
        point_model_run_id: 31,
        dataset_fingerprint: fingerprint,
        horizon_days: 30,
        window_days: 30,
        observed_from: "2018-09-29",
        observed_to: "2018-10-03",
        prediction_count: 5,
        actual_count: 5,
        actual_coverage: 1,
        mae: 10,
        rmse: 12,
        wape: 42,
        mean_bias: 5,
        interval_coverage_p10_p90: 0.6,
        mean_interval_width: 40,
        status: "warning",
        alerts: [{ code: "HIGH_WAPE", severity: "warning", message: "WAPE vượt ngưỡng cảnh báo đã cấu hình.", value: 42, threshold: 35 }],
      }));
      return Promise.resolve(jsonResponse({}, 404));
    }));

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Giám sát" })).toBeInTheDocument();
    expect(await screen.findByText("42%")).toBeInTheDocument();
    expect(screen.getByText("WAPE vượt ngưỡng cảnh báo đã cấu hình.")).toBeInTheDocument();
    expect(screen.getByText("Cần theo dõi")).toBeInTheDocument();
  });
});

describe("Customer Analytics", () => {
  it("creates and renders an idempotent RFM snapshot with lifecycle growth", async () => {
    window.history.replaceState({}, "", "/customers");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    const fingerprint = "a".repeat(64);
    const historyItem = {
      id: 9,
      dataset_fingerprint: fingerprint,
      as_of_date: "2018-08-29",
      window_days: 365,
      window_start_date: "2017-08-30",
      customer_count: 2,
      scoring_version: "rfm-stable-rank-v2",
      segment_rules_version: "rfm-segments-v1",
      created_at: "2026-12-02T14:00:00",
    };
    const report = {
      ...historyItem,
      scoring_method: "stable_rank_quintile_v2",
      cutoff_metadata: {
        method: "stable_rank_quintile_v2",
        tie_policy: "customer_unique_id_ascending",
        metrics: {
          recency: { direction: "lower_is_better", quantile_values: [10, 20, 30, 40], score_ranges: {} },
          frequency: { direction: "higher_is_better", quantile_values: [1, 2, 3, 4], score_ranges: {} },
          monetary: { direction: "higher_is_better", quantile_values: [50, 100, 200, 400], score_ranges: {} },
        },
      },
      segment_rules: { champions: "R>=4 and F>=4 and M>=4" },
      summary: {
        current: { date_from: "2017-08-30", date_to: "2018-08-29", customers: 2, new_customers: 1, returning_customers: 1 },
        previous: { date_from: "2016-08-30", date_to: "2017-08-29", customers: 1, new_customers: 1, returning_customers: 0 },
        growth_percent: { customers: 100, new_customers: 0, returning_customers: null },
      },
      segments: [{ segment: "champions", customers: 1, monetary: 500 }],
      items: [{
        customer_unique_id: "anonymous-customer",
        first_purchase_date: "2017-09-01",
        last_purchase_date: "2018-08-20",
        recency_days: 9,
        frequency: 3,
        monetary: 500,
        r_score: 5,
        f_score: 5,
        m_score: 5,
        segment: "champions",
        lifecycle: "returning",
      }],
      total: 2,
      page: 1,
      page_size: 20,
    };
    let created = false;
    const fetchMock = vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse({ fingerprint, mature_until: "2018-08-29" }));
      if (url.includes("/customers/rfm/history")) return Promise.resolve(jsonResponse(created ? [historyItem] : []));
      if (url.includes("/customers/rfm/snapshots") && init?.method === "POST") {
        created = true;
        return Promise.resolve(jsonResponse(report, 201));
      }
      return Promise.resolve(jsonResponse({}, 404));
    });
    vi.stubGlobal("fetch", fetchMock);
    const user = userEvent.setup();

    render(<App />);

    expect(await screen.findByRole("heading", { name: "Khách hàng" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Cập nhật phân khúc" }));
    expect(await screen.findAllByText("Champions")).toHaveLength(2);
    expect(screen.getByText("anonymous-customer")).toBeInTheDocument();
    expect(screen.getByText(/Không xác định/)).toBeInTheDocument();
    await user.click(screen.getByText("Chi tiết kỹ thuật về cách tính RFM"));
    expect(screen.getByText(/Scoring: rfm-stable-rank-v2/)).toBeInTheDocument();
    const createCall = fetchMock.mock.calls.find(
      ([url, options]) => String(url).includes("/customers/rfm/snapshots") && options?.method === "POST",
    );
    expect(JSON.parse(String(createCall?.[1]?.body))).toEqual({
      dataset_fingerprint: fingerprint,
      as_of_date: "2018-08-29",
      window_days: 365,
    });
  });
});

describe("data-first overview", () => {
  it("shows real month comparison and an explicit empty forecast state", async () => {
    window.history.replaceState({}, "", "/");
    sessionStorage.setItem("sales_analytics_access_token", "existing-token");
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL) => {
      const url = String(input);
      if (url.includes("/auth/me")) return Promise.resolve(jsonResponse(userProfile));
      if (url.includes("/analytics/dashboard")) return Promise.resolve(jsonResponse({
        revenue_trend: [
          { period: "2018-07", revenue: 1000, orders: 10 },
          { period: "2018-08", revenue: 1200, orders: 12 },
        ],
      }));
      if (url.includes("/datasets/snapshots/latest")) return Promise.resolve(jsonResponse({ fingerprint: "a".repeat(64) }));
      if (url.includes("/customers/rfm/history") || url.includes("/api/v1/forecasts?")) return Promise.resolve(jsonResponse([]));
      return Promise.resolve(jsonResponse({}, 404));
    }));
    render(<App />);
    expect(await screen.findByText("+20% so với tháng trước")).toBeInTheDocument();
    expect(screen.getByText("Đang chờ thực tế")).toBeInTheDocument();
    expect(screen.getByText("Chưa có phân khúc khách hàng.")).toBeInTheDocument();
  });
});

import { expect, test, type Page, type Response } from "@playwright/test";

type ForecastPoint = {
  forecast_date: string;
  p10: number;
  p50: number;
  p90: number;
};

type ForecastBatch = {
  id: number;
  status: string;
  horizon_days: number;
  point_model_run_id: number;
  point_artifact_id: number;
  interval_model_run_id: number;
  interval_artifact_id: number;
  points: ForecastPoint[];
};

type HorizonCase = {
  horizon: 7 | 30;
  firstDate: string;
  lastDate: string;
};

type RfmPage = {
  id: number;
  scoring_version: string;
  total: number;
  items: Array<{ customer_unique_id: string }>;
  summary: {
    current: { customers: number; new_customers: number; returning_customers: number };
    growth_percent: { returning_customers: number | null };
  };
};

const adminEmail = process.env.E2E_ADMIN_EMAIL ?? process.env.ADMIN_EMAIL;
const adminPassword = process.env.E2E_ADMIN_PASSWORD ?? process.env.ADMIN_PASSWORD;

async function login(page: Page): Promise<void> {
  await page.goto("/login");
  await page.getByLabel("Email").fill(adminEmail!);
  const passwordInput = page.locator('input[name="password"]');
  await passwordInput.fill(adminPassword!);
  const loginResponsePromise = page.waitForResponse((response) => (
    response.url().endsWith("/api/v1/auth/login")
    && response.request().method() === "POST"
  ));
  let loginResponse: Response | undefined;
  try {
    await page.getByRole("button", { name: "Đăng nhập" }).click();
    loginResponse = await loginResponsePromise;
  } finally {
    await page.evaluate(() => {
      const input = document.querySelector<HTMLInputElement>('input[name="password"]');
      if (input) input.value = "";
    });
  }
  expect(loginResponse?.ok()).toBeTruthy();
  await expect(page).not.toHaveURL(/\/login$/);
}

async function createForecast(page: Page, horizon: 7 | 30): Promise<ForecastBatch> {
  const responsePromise = page.waitForResponse((response) => (
    response.url().endsWith("/api/v1/forecasts")
    && response.request().method() === "POST"
  ));
  await page.getByRole("button", { name: `Tạo dự báo ${horizon} ngày` }).click();
  const response = await responsePromise;
  expect(response.ok()).toBeTruthy();
  return response.json() as Promise<ForecastBatch>;
}

for (const forecastCase of [
  { horizon: 7, firstDate: "2018-09-29", lastDate: "2018-10-05" },
  { horizon: 30, firstDate: "2018-09-29", lastDate: "2018-10-28" },
] satisfies HorizonCase[]) {
  test(`admin creates and reloads a real horizon-${forecastCase.horizon} forecast with complete lineage`, async ({ page }) => {
    test.skip(
      !adminEmail || !adminPassword,
      "Set E2E_ADMIN_EMAIL/E2E_ADMIN_PASSWORD or ADMIN_EMAIL/ADMIN_PASSWORD",
    );

    await login(page);
    await page.goto("/forecasts");
    await expect(page.getByRole("heading", { name: "Dự báo doanh thu" })).toBeVisible();
    await page.getByRole("button", { name: `${forecastCase.horizon} ngày`, exact: true }).click();
    await expect(page.getByText("Sẵn sàng tạo dự báo")).toBeVisible();

    const first = await createForecast(page, forecastCase.horizon);
    expect(["queued", "running", "succeeded"]).toContain(first.status);
    expect(first.horizon_days).toBe(forecastCase.horizon);

    await expect(page.locator("table.forecast-table tbody tr")).toHaveCount(
      forecastCase.horizon,
      { timeout: 30_000 },
    );
    await page.getByText("Chi tiết kỹ thuật").click();
    await expect(page.getByText(
      `Run #${first.point_model_run_id} · Artifact #${first.point_artifact_id}`,
    )).toBeVisible();
    await expect(page.getByText(
      `Run #${first.interval_model_run_id} · Artifact #${first.interval_artifact_id}`,
    )).toBeVisible();

    const duplicate = await createForecast(page, forecastCase.horizon);
    expect(duplicate.id).toBe(first.id);
    expect(duplicate.status).toBe("succeeded");
    expect(duplicate.points).toHaveLength(forecastCase.horizon);
    expect(duplicate.points.every(
      (point) => point.p10 <= point.p50 && point.p50 <= point.p90,
    )).toBe(true);
    expect(duplicate.points[0]?.forecast_date).toBe(forecastCase.firstDate);
    expect(duplicate.points.at(-1)?.forecast_date).toBe(forecastCase.lastDate);

    await page.reload();
    await page.getByRole("button", { name: `${forecastCase.horizon} ngày`, exact: true }).click();
    await expect(page.getByRole("button", { name: new RegExp(`Lần #${first.id}\\b`) })).toBeVisible();
    await expect(page.locator("table.forecast-table tbody tr")).toHaveCount(forecastCase.horizon);
    await page.getByText("Chi tiết kỹ thuật").click();
    await expect(page.getByText(
      `Run #${first.point_model_run_id} · Artifact #${first.point_artifact_id}`,
    )).toBeVisible();
  });
}

test("admin reloads and recreates the real RFM snapshot idempotently", async ({ page }) => {
  test.skip(
    !adminEmail || !adminPassword,
    "Set E2E_ADMIN_EMAIL/E2E_ADMIN_PASSWORD or ADMIN_EMAIL/ADMIN_PASSWORD",
  );

  await login(page);
  await page.goto("/customers");
  await expect(page.getByRole("heading", { name: "RFM & vòng đời khách hàng" })).toBeVisible();
  await expect(page.getByText("Snapshot #2")).toBeVisible();
  await expect(page.getByText("Cutoff quantile và xử lý tie")).toBeVisible();
  await expect(page.getByText("rfm-stable-rank-v2")).toBeVisible();
  await expect(page.locator("table.customer-table tbody tr")).toHaveCount(20);

  const responsePromise = page.waitForResponse((response) => (
    response.url().includes("/api/v1/customers/rfm/snapshots")
    && response.request().method() === "POST"
  ));
  await page.getByRole("button", { name: "Tạo RFM snapshot" }).click();
  const response = await responsePromise;
  expect(response.status()).toBe(201);
  const snapshot = await response.json() as RfmPage;
  expect(snapshot.id).toBe(2);
  expect(snapshot.scoring_version).toBe("rfm-stable-rank-v2");
  expect(snapshot.total).toBe(72_543);
  expect(snapshot.items).toHaveLength(20);
  expect(snapshot.summary.current).toMatchObject({
    customers: 72_543,
    new_customers: 71_990,
    returning_customers: 553,
  });
  expect(snapshot.summary.growth_percent.returning_customers).toBeNull();

  await page.reload();
  await expect(page.getByText("Snapshot #2")).toBeVisible();
  await expect(page.locator("table.customer-table tbody tr")).toHaveCount(20);
});

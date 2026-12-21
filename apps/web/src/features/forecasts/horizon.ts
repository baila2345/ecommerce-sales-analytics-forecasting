const horizonKey = "sales_analytics_forecast_horizon";

export type ForecastHorizon = 7 | 30;

export function selectedForecastHorizon(): ForecastHorizon {
  return sessionStorage.getItem(horizonKey) === "7" ? 7 : 30;
}

export function rememberForecastHorizon(horizon: ForecastHorizon): void {
  sessionStorage.setItem(horizonKey, String(horizon));
}

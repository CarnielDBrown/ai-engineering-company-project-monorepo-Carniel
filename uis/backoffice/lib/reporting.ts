import { authFetch, readApiResponse } from "@/lib/auth";

export type MonthlyClinicSupplyRow = {
  clinic_id: string;
  country: "US" | "UK";
  total_supply_cost: number;
  supply_consumption_count: number;
  critical_stockout_count: number;
  expiry_risk_count: number;
  currency: "USD" | "GBP";
};

export type MonthlyClinicSupplyReport = {
  month_start: string;
  clinics: MonthlyClinicSupplyRow[];
};

export type ReportingPipelineRun = {
  run_id: string;
  started_at: string;
  finished_at: string | null;
  window_start: string;
  window_end: string;
  status: string;
  checkpoint: string;
  records_processed: number;
  rows_loaded: number;
  deduplicated_event_count: number;
  trigger_type: string;
  error: string | null;
};

export async function getMonthlyClinicSupplyReport(monthStart?: string): Promise<MonthlyClinicSupplyReport> {
  const query = monthStart ? `?month_start=${encodeURIComponent(monthStart)}` : "";
  const response = await authFetch(`/reporting/monthly-clinic-supply-performance${query}`);
  return readApiResponse<MonthlyClinicSupplyReport>(
    response,
    "Unable to load monthly supply reporting. Check your connection and try again.",
  );
}

export async function triggerMonthlyClinicSupplyReport(monthStart?: string): Promise<{ task_id: string }> {
  const query = monthStart ? `?month_start=${encodeURIComponent(monthStart)}` : "";
  const response = await authFetch(`/reporting/pipeline-runs${query}`, { method: "POST" });
  return readApiResponse<{ task_id: string }>(
    response,
    "Unable to start the reporting pipeline. Check that the task queue is available and try again.",
  );
}

export async function getLatestReportingPipelineRun(): Promise<ReportingPipelineRun | null> {
  const response = await authFetch("/reporting/pipeline-runs/latest");
  if (response.status === 404) return null;
  return readApiResponse<ReportingPipelineRun>(
    response,
    "Unable to check reporting pipeline status. Try again shortly.",
  );
}

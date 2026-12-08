import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ReportingPage from "./page";
import { getLatestReportingPipelineRun, getMonthlyClinicSupplyReport, triggerMonthlyClinicSupplyReport } from "@/lib/reporting";

vi.mock("@/components/sidebar", () => ({ Sidebar: () => <nav aria-label="Sidebar" /> }));
vi.mock("@/lib/reporting", () => ({
  getLatestReportingPipelineRun: vi.fn(),
  getMonthlyClinicSupplyReport: vi.fn(),
  triggerMonthlyClinicSupplyReport: vi.fn(),
}));

const getReportMock = vi.mocked(getMonthlyClinicSupplyReport);
const getRunMock = vi.mocked(getLatestReportingPipelineRun);
const triggerMock = vi.mocked(triggerMonthlyClinicSupplyReport);

const report = {
  month_start: "2026-12-01",
  clinics: [{
    clinic_id: "austin-north",
    country: "US" as const,
    total_supply_cost: 240.5,
    supply_consumption_count: 2,
    critical_stockout_count: 1,
    expiry_risk_count: 1,
    currency: "USD" as const,
  }],
};

describe("ReportingPage", () => {
  beforeEach(() => {
    vi.useRealTimers();
    getReportMock.mockReset();
    getRunMock.mockReset();
    triggerMock.mockReset();
    getRunMock.mockResolvedValue(null);
  });

  it("loads and displays the latest monthly supply report", async () => {
    getReportMock.mockResolvedValue(report);

    render(<ReportingPage />);

    expect(await screen.findByText("Reporting period: December 2026")).toBeTruthy();
    expect(screen.getByText("austin-north")).toBeTruthy();
    expect(screen.getByText("240.5 USD")).toBeTruthy();
  });

  it("shows an empty state when the report has no clinic rows", async () => {
    getReportMock.mockResolvedValue({ month_start: "2026-12-01", clinics: [] });

    render(<ReportingPage />);

    expect(await screen.findByText("No monthly clinic supply results are available for this period.")).toBeTruthy();
  });

  it("lets the user request a selected reporting month", async () => {
    getReportMock.mockResolvedValue(report);

    render(<ReportingPage />);
    await screen.findByText("Reporting period: December 2026");

    fireEvent.change(screen.getByLabelText("Reporting month"), { target: { value: "2026-11" } });
    fireEvent.click(screen.getByRole("button", { name: "View month" }));

    await waitFor(() => expect(getReportMock).toHaveBeenLastCalledWith("2026-11-01"));
  });

  it("shows a useful message when loading fails", async () => {
    getReportMock.mockRejectedValue(new Error("offline"));

    render(<ReportingPage />);

    expect((await screen.findByRole("alert")).textContent).toContain("Unable to load monthly supply reporting.");
  });

  it("explains missing report data and lets an operator generate it", async () => {
    getReportMock.mockResolvedValue({ month_start: "2026-12-01", clinics: [] });
    triggerMock.mockResolvedValue({ task_id: "task-1" });

    render(<ReportingPage />);

    expect(await screen.findByText("No monthly clinic supply results are available for this period.")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Report data" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Generate report" }));

    await waitFor(() => expect(triggerMock).toHaveBeenCalledWith("2026-12-01"));
    expect(await screen.findByText("Report generation has been queued. This page will refresh when it completes.")).toBeTruthy();
  });

  it("starts generation even when the initial pipeline status is unavailable", async () => {
    getReportMock.mockResolvedValue({ month_start: "2026-12-01", clinics: [] });
    getRunMock.mockRejectedValueOnce(new Error("status unavailable"));
    triggerMock.mockResolvedValue({ task_id: "task-2" });

    render(<ReportingPage />);
    expect(await screen.findByText("No monthly clinic supply results are available for this period.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Generate report" }));

    await waitFor(() => expect(triggerMock).toHaveBeenCalledWith("2026-12-01"));
  });

  it("waits for the newly queued run to finish before reporting success", async () => {
    getReportMock.mockResolvedValue({ month_start: "2026-12-01", clinics: [] });
    getRunMock
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce(null)
      .mockResolvedValueOnce({
        run_id: "run-new",
        started_at: "2026-12-08T12:00:00Z",
        finished_at: null,
        window_start: "2026-12-01T00:00:00Z",
        window_end: "2027-01-01T00:00:00Z",
        status: "Running",
        checkpoint: "extract",
        records_processed: 0,
        rows_loaded: 0,
        deduplicated_event_count: 0,
        trigger_type: "async",
        error: null,
      })
      .mockResolvedValueOnce({
        run_id: "run-new",
        started_at: "2026-12-08T12:00:00Z",
        finished_at: null,
        window_start: "2026-12-01T00:00:00Z",
        window_end: "2027-01-01T00:00:00Z",
        status: "Running",
        checkpoint: "load",
        records_processed: 4,
        rows_loaded: 0,
        deduplicated_event_count: 4,
        trigger_type: "async",
        error: null,
      })
      .mockResolvedValue({
        run_id: "run-new",
        started_at: "2026-12-08T12:00:00Z",
        finished_at: "2026-12-08T12:00:05Z",
        window_start: "2026-12-01T00:00:00Z",
        window_end: "2027-01-01T00:00:00Z",
        status: "Completed",
        checkpoint: "load",
        records_processed: 4,
        rows_loaded: 1,
        deduplicated_event_count: 4,
        trigger_type: "async",
        error: null,
      });
    triggerMock.mockResolvedValue({ task_id: "task-3" });
    vi.useFakeTimers();

    render(<ReportingPage />);
    await act(async () => { await vi.runOnlyPendingTimersAsync(); });
    expect(screen.getByText("No monthly clinic supply results are available for this period.")).toBeTruthy();
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "Generate report" }));
      await Promise.resolve();
      await Promise.resolve();
    });
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });
    await act(async () => { await vi.advanceTimersByTimeAsync(3000); });

    expect(screen.getByText("The report has been generated.")).toBeTruthy();
    vi.useRealTimers();
  });

  it("shows the briefing KPI names when a report is loaded", async () => {
    getReportMock.mockResolvedValue(report);

    render(<ReportingPage />);

    expect(await screen.findByText("Supply Cost per Clinic")).toBeTruthy();
    expect(screen.getByText("Supply Consumption Volume")).toBeTruthy();
    expect(screen.getByText("Critical Stockout Frequency")).toBeTruthy();
    expect(screen.getByText("Expiry Risk Count")).toBeTruthy();
  });
});

"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Sidebar } from "@/components/sidebar";
import { ApiRequestError } from "@/lib/auth";
import {
  getLatestReportingPipelineRun,
  getMonthlyClinicSupplyReport,
  MonthlyClinicSupplyReport,
  ReportingPipelineRun,
  triggerMonthlyClinicSupplyReport,
} from "@/lib/reporting";
import "../operations.css";
import "../workspace-layout.css";
import "./reporting.css";

function formatMonth(value: string): string {
  const date = new Date(`${value}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return value;
  return new Intl.DateTimeFormat("en", { month: "long", year: "numeric", timeZone: "UTC" }).format(date);
}

export default function ReportingPage() {
  const [report, setReport] = useState<MonthlyClinicSupplyReport | null>(null);
  const [pipelineRun, setPipelineRun] = useState<ReportingPipelineRun | null>(null);
  const [monthStart, setMonthStart] = useState("");
  const [loading, setLoading] = useState(true);
  const [triggering, setTriggering] = useState(false);
  const [error, setError] = useState("");
  const [pipelineError, setPipelineError] = useState("");
  const [pipelineNotice, setPipelineNotice] = useState("");
  const [pendingPreviousRunId, setPendingPreviousRunId] = useState<string | null>(null);

  const loadReport = useCallback(async (requestedMonth = "") => {
    setLoading(true);
    setError("");
    try {
      setReport(await getMonthlyClinicSupplyReport(requestedMonth || undefined));
    } catch (cause) {
      setError(cause instanceof ApiRequestError ? cause.message : "Unable to load monthly supply reporting. Check your connection and try again.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void loadReport(), 0);
    return () => window.clearTimeout(timer);
  }, [loadReport]);

  const refreshPipelineStatus = useCallback(async () => {
    try {
      setPipelineRun(await getLatestReportingPipelineRun());
      setPipelineError("");
    } catch (cause) {
      setPipelineError(cause instanceof ApiRequestError ? cause.message : "Unable to check reporting pipeline status.");
    }
  }, []);

  useEffect(() => {
    const timer = window.setTimeout(() => void refreshPipelineStatus(), 0);
    return () => window.clearTimeout(timer);
  }, [refreshPipelineStatus]);

  useEffect(() => {
    if (pendingPreviousRunId === null) return;
    const timer = window.setInterval(() => {
      void (async () => {
        const latest = await getLatestReportingPipelineRun();
        setPipelineRun(latest);
        if (!latest || latest.run_id === pendingPreviousRunId) return;
        if (latest.status.toLowerCase() === "running") return;
        if (latest.status.toLowerCase() === "completed") {
          setPendingPreviousRunId(null);
          setPipelineNotice("The report has been generated.");
          await loadReport(monthStart || undefined);
        } else if (latest.status.toLowerCase() === "failed") {
          setPendingPreviousRunId(null);
          setPipelineError(latest.error || "The reporting pipeline failed. Check the run details and try again.");
        }
      })().catch(() => setPipelineError("Unable to check reporting pipeline status."));
    }, 3000);
    return () => window.clearInterval(timer);
  }, [loadReport, monthStart, pendingPreviousRunId]);

  const runReport = async () => {
    setTriggering(true);
    setPipelineError("");
    setPipelineNotice("");
    const requestedMonth = monthStart || report?.month_start || `${new Date().toISOString().slice(0, 7)}-01`;
    try {
      let previousRun = pipelineRun;
      try {
        previousRun = await getLatestReportingPipelineRun();
        setPipelineRun(previousRun);
      } catch {
        // Status visibility should not prevent an operator from queuing a run.
      }
      await triggerMonthlyClinicSupplyReport(requestedMonth);
      setPendingPreviousRunId(previousRun?.run_id ?? "");
      setPipelineNotice("Report generation has been queued. This page will refresh when it completes.");
      void refreshPipelineStatus();
    } catch (cause) {
      setPipelineError(cause instanceof ApiRequestError ? cause.message : "Unable to start report generation. Check the task queue and try again.");
    } finally {
      setTriggering(false);
    }
  };

  const totals = useMemo(() => {
    if (!report) return { costUsd: 0, costGbp: 0, consumption: 0, stockouts: 0, expiry: 0 };
    return report.clinics.reduce((sum, clinic) => ({
      costUsd: sum.costUsd + (clinic.currency === "USD" ? clinic.total_supply_cost : 0),
      costGbp: sum.costGbp + (clinic.currency === "GBP" ? clinic.total_supply_cost : 0),
      consumption: sum.consumption + clinic.supply_consumption_count,
      stockouts: sum.stockouts + clinic.critical_stockout_count,
      expiry: sum.expiry + clinic.expiry_risk_count,
    }), { costUsd: 0, costGbp: 0, consumption: 0, stockouts: 0, expiry: 0 });
  }, [report]);

  return (
    <div className="workspace-shell reporting-page">
      <Sidebar />
      <main className="workspace-main">
        <header className="operations-header">
          <div>
            <p className="operations-kicker">Operations reporting</p>
            <h1>Monthly Clinic Supply Performance</h1>
          </div>
          <form className="operations-filter" onSubmit={(event) => { event.preventDefault(); void loadReport(monthStart); }}>
            <label htmlFor="report-month">Reporting month</label>
            <input id="report-month" type="month" value={monthStart.slice(0, 7)} onChange={(event) => setMonthStart(event.target.value ? `${event.target.value}-01` : "")} />
            <button type="submit">View month</button>
          </form>
        </header>

        <section className="reporting-pipeline" aria-label="Report generation">
          <div>
            <h2>Report data</h2>
            <p>{pipelineRun ? `Last run ${pipelineRun.status.toLowerCase()} · ${new Date(pipelineRun.started_at).toLocaleString()} · ${pipelineRun.rows_loaded} clinic rows loaded` : "No reporting pipeline run has been recorded yet."}</p>
          </div>
          <div className="reporting-pipeline-actions">
            <button type="button" onClick={() => void runReport()} disabled={triggering || pendingPreviousRunId !== null}>
              {triggering ? "Queueing…" : pendingPreviousRunId !== null ? "Generating…" : "Generate report"}
            </button>
            <button type="button" className="reporting-secondary-button" onClick={() => void refreshPipelineStatus()}>Refresh status</button>
          </div>
        </section>
        {pipelineNotice && <p className="reporting-notice" role="status">{pipelineNotice}</p>}
        {pipelineError && <div className="operations-error" role="alert"><p>{pipelineError}</p><button type="button" onClick={() => void refreshPipelineStatus()}>Try again</button></div>}

        {loading && <p className="operations-loading" role="status">Loading monthly supply reporting...</p>}
        {error && <div className="operations-error" role="alert"><p>{error}</p><button type="button" onClick={() => void loadReport(monthStart)}>Try again</button></div>}
        {!loading && !error && !report && <section className="reporting-empty"><h2>Report data is not available yet</h2><p>Generate the monthly report to process clinic supply telemetry, then refresh the report.</p><button type="button" onClick={() => void runReport()} disabled={triggering || pendingPreviousRunId !== null}>{triggering ? "Queueing…" : "Generate report"}</button></section>}

        {report && !loading && (
          <>
            <p className="operations-period">Reporting period: {formatMonth(report.month_start)}</p>
            <section className="operations-kpi-grid" aria-label="Monthly supply KPIs">
              <article className="operations-kpi-card"><span>Supply Cost per Clinic</span><strong>USD {totals.costUsd.toLocaleString()}</strong><strong>GBP {totals.costGbp.toLocaleString()}</strong><small>Costs remain in clinic country currency</small></article>
              <article className="operations-kpi-card"><span>Supply Consumption Volume</span><strong>{totals.consumption}</strong><small>Outbound supply events</small></article>
              <article className="operations-kpi-card"><span>Critical Stockout Frequency</span><strong>{totals.stockouts}</strong><small>Threshold-triggered events</small></article>
              <article className="operations-kpi-card"><span>Expiry Risk Count</span><strong>{totals.expiry}</strong><small>Expiry-risk batches</small></article>
            </section>

            <section className="operations-table-section">
              <h2>Clinic detail</h2>
              {report.clinics.length === 0 ? (
                <p>No monthly clinic supply results are available for this period.</p>
              ) : (
                <div className="operations-table-wrap">
                  <table className="operations-table">
                    <thead><tr><th>Clinic</th><th>Country</th><th>Total supply cost</th><th>Supply consumption count</th><th>Critical stockout count</th><th>Expiry risk count</th></tr></thead>
                    <tbody>{report.clinics.map((clinic) => (
                      <tr key={clinic.clinic_id}><td>{clinic.clinic_id}</td><td>{clinic.country}</td><td>{clinic.total_supply_cost.toLocaleString()} {clinic.currency}</td><td>{clinic.supply_consumption_count}</td><td>{clinic.critical_stockout_count}</td><td>{clinic.expiry_risk_count}</td></tr>
                    ))}</tbody>
                  </table>
                </div>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}

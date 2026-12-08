"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { Sidebar } from "@/components/sidebar";
import { ApiRequestError, authFetch, readApiResponse } from "@/lib/auth";

type ContractSupplier = {
  id: string;
  name: string;
  country: string;
  category: string;
  currency: string;
  processes_patient_data: boolean;
  contract_id: string | null;
  contract_status: "active" | "no_contract";
  expiry_date: string | null;
  notice_deadline: string | null;
  agreement_status: string;
  annual_value: number | null;
};
type PriceAnalysis = {
  supplier_id: string;
  supplier_name: string;
  product: string;
  currency: string;
  change_percent: number;
  price_alert: boolean;
  annualized_impact: number;
  contract_cap_percent: number | null;
  cap_exceeded: boolean;
  cap_allowed: boolean;
};
type Alert = { type: string; supplier_name: string; owner: string; message: string };
type Dashboard = { loaded_on: string; suppliers: ContractSupplier[]; price_analysis: PriceAnalysis[]; alerts: Alert[]; exchange_rate_gbp_to_usd: number; annual_us_cpi_percent: number };

export default function SupplierContractsPage() {
  const [data, setData] = useState<Dashboard | null>(null);
  const [question, setQuestion] = useState("");
  const [answer, setAnswer] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let mounted = true;
    void authFetch("/supplier-contracts")
      .then((response) => readApiResponse<Dashboard>(response, "Unable to load supplier contracts."))
      .then((result) => { if (mounted) setData(result); })
      .catch((cause) => { if (mounted) setError(cause instanceof ApiRequestError ? cause.message : "Unable to load supplier contracts."); })
      .finally(() => { if (mounted) setLoading(false); });
    return () => { mounted = false; };
  }, []);

  async function ask(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setAnswer("");
    setError("");
    try {
      const response = await authFetch("/supplier-contracts/query", { method: "POST", body: JSON.stringify({ question }) });
      const result = await readApiResponse<{ answer: string; status: string }>(response, "Unable to answer this supplier-contract question.");
      setAnswer(result.answer);
    } catch (cause) {
      setError(cause instanceof ApiRequestError ? cause.message : "Unable to answer this supplier-contract question.");
    }
  }

  return (
    <div className="app-shell">
      <Sidebar />
      <main className="main-content supplier-contracts-page">
        <header className="topbar"><div className="breadcrumb"><Link href="/">HealthCore Digital</Link><span aria-hidden="true">/</span><strong>Supplier contracts</strong></div></header>
        <section className="welcome-section"><div><p className="eyebrow">Procurement · Compliance</p><h1>Supplier contracts.</h1><p className="welcome-copy">Contract dates, aggregate price movements, compliance gates, and human approval requirements.</p></div><div className="welcome-aside"><p><strong>USD/GBP {data?.exchange_rate_gbp_to_usd ?? 1.27}</strong><br /><span>Reference conversion rate</span></p></div></section>
        {error && <p role="alert" className="supplier-error">{error}</p>}
        {loading ? <p role="status">Loading contract register…</p> : data && <>
          <section className="supplier-panel panel" aria-labelledby="contract-register-heading">
            <div className="panel-heading"><div><p className="eyebrow">Contract register</p><h2 id="contract-register-heading">Canonical supplier status</h2></div><span className="panel-count">Loaded {data.loaded_on}</span></div>
            <div className="supplier-table-wrap"><table className="supplier-table"><thead><tr><th>Supplier</th><th>Country · category</th><th>Patient data</th><th>Contract</th><th>Expiry</th><th>Notice deadline</th><th>Agreement</th><th>Annual value</th></tr></thead><tbody>
              {data.suppliers.map((supplier) => <tr key={supplier.id}><td><strong>{supplier.name}</strong><small>{supplier.id}</small></td><td>{supplier.country} · {supplier.category.replaceAll("_", " ")}</td><td>{supplier.processes_patient_data ? "Yes" : "No"}</td><td>{supplier.contract_id ?? <strong>No contract</strong>}</td><td>{supplier.expiry_date ?? "—"}</td><td>{supplier.notice_deadline ?? "—"}</td><td>{supplier.agreement_status.replaceAll("_", " ")}</td><td>{supplier.annual_value === null ? "—" : `${supplier.currency} ${supplier.annual_value.toLocaleString()}`}</td></tr>)}
            </tbody></table></div>
          </section>
          <section className="supplier-panel panel" aria-labelledby="price-analysis-heading"><div className="panel-heading"><div><p className="eyebrow">Monthly aggregate data</p><h2 id="price-analysis-heading">Price changes and cap checks</h2></div></div><div className="supplier-table-wrap"><table className="supplier-table"><thead><tr><th>Supplier</th><th>Product</th><th>Change</th><th>Alert</th><th>Contract cap</th><th>Cap status</th><th>Annualized impact</th></tr></thead><tbody>{data.price_analysis.map((item) => <tr key={item.supplier_id}><td>{item.supplier_name}</td><td>{item.product}</td><td>{item.change_percent.toFixed(2)}%</td><td>{item.price_alert ? "Review required" : "No alert"}</td><td>{item.contract_cap_percent === null ? "No contract cap" : `${item.contract_cap_percent}%`}</td><td>{item.cap_exceeded ? "Exceeded" : item.cap_allowed ? "Within cap" : "No contract"}</td><td>{item.currency} {item.annualized_impact.toLocaleString()}</td></tr>)}</tbody></table></div></section>
          <section className="supplier-panel panel" aria-labelledby="contract-alerts-heading"><div className="panel-heading"><div><p className="eyebrow">Action routing</p><h2 id="contract-alerts-heading">Alerts</h2></div><span className="panel-count">{data.alerts.length}</span></div><ul>{data.alerts.map((item, index) => <li key={`${item.type}-${item.supplier_name}-${index}`}><strong>{item.supplier_name}</strong> · {item.message} <span>Owner: {item.owner}</span></li>)}</ul></section>
          <section className="supplier-panel panel" aria-labelledby="contract-question-heading"><div className="panel-heading"><div><p className="eyebrow">Policy-gated assistance</p><h2 id="contract-question-heading">Ask about supplier contracts</h2></div></div><form className="supplier-form" onSubmit={ask}><label>Question<input value={question} onChange={(event) => setQuestion(event.target.value)} maxLength={1000} required placeholder="e.g. What is ClearPath's latest aggregate price change?" /></label><button className="supplier-small-button" type="submit">Ask</button></form>{answer && <p className="contract-answer" role="status">{answer}</p>}</section>
        </>}
      </main>
    </div>
  );
}

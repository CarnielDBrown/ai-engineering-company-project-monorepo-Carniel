"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { Sidebar } from "@/components/sidebar";
import { ApiRequestError } from "@/lib/auth";
import { getRfpReviewFlags, RfpReviewFlag } from "@/lib/rfp-intake";
import "../../operations.css";
import "../rfp-intake.css";

const PAGE_SIZE = 50;

export default function RfpReviewsPage() {
  const [flags, setFlags] = useState<RfpReviewFlag[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [offset, setOffset] = useState(0);

  useEffect(() => {
    let active = true;
    void getRfpReviewFlags(offset, PAGE_SIZE + 1).then((items) => {
      if (active) setFlags(items);
    }).catch((cause: unknown) => {
      if (active) setError(cause instanceof ApiRequestError ? cause.message : "Unable to load review flags.");
    }).finally(() => {
      if (active) setLoading(false);
    });
    return () => { active = false; };
  }, [offset]);

  return (
    <div className="app-shell">
      <Sidebar />
      <main className="main-content rfp-page">
        <header className="topbar">
          <div className="breadcrumb"><Link href="/">HealthCore Digital</Link><span aria-hidden="true">/</span><Link href="/rfp-intake">RFP intake</Link><span aria-hidden="true">/</span><strong>Review flags</strong></div>
        </header>
        <section className="welcome-section rfp-welcome">
          <div><p className="eyebrow">Compliance and Data Governance</p><h1>Review flags.</h1></div>
        </section>
        <section className="panel" aria-labelledby="review-flags-title">
          <div className="panel-heading"><div><p className="eyebrow">Your compliance queue</p><h2 id="review-flags-title">Flagged tickets</h2></div></div>
          {loading && <p className="rfp-empty" role="status">Loading review flags…</p>}
          {error && <p className="rfp-message rfp-error" role="alert">{error}</p>}
          {!loading && !error && flags.length === 0 && <p className="rfp-empty">No review flags.</p>}
          {!loading && !error && flags.length > 0 && (
            <div className="supplier-table-wrap">
              <table className="supplier-table">
                <thead><tr><th>Ticket reference</th><th>Flagged</th></tr></thead>
                <tbody>{flags.slice(0, PAGE_SIZE).map((flag) => (
                  <tr key={flag.ticket_id}><td><Link href={`/rfp-intake?ticket=${encodeURIComponent(flag.ticket_id)}`}><code>{flag.ticket_id}</code></Link></td><td>{new Date(flag.updated_at).toLocaleString()}</td></tr>
                ))}</tbody>
              </table>
            </div>
          )}
          {!loading && !error && (offset > 0 || flags.length > PAGE_SIZE) && (
            <div className="rfp-review-pagination">
              <button className="rfp-refresh" type="button" disabled={offset === 0} onClick={() => { setLoading(true); setOffset(Math.max(0, offset - PAGE_SIZE)); }}>Previous</button>{" "}
              <button className="rfp-refresh" type="button" disabled={flags.length <= PAGE_SIZE} onClick={() => { setLoading(true); setOffset(offset + PAGE_SIZE); }}>Next</button>
            </div>
          )}
        </section>
      </main>
    </div>
  );
}
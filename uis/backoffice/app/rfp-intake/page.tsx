"use client";

import Link from "next/link";
import { FormEvent, useEffect, useRef, useState } from "react";
import { Sidebar } from "@/components/sidebar";
import { ApiRequestError, authFetch, readApiResponse } from "@/lib/auth";
import {
  getRfpTickets,
  generateRfpResponse,
  getRfpFinalDocument,
  retryRfpTicket,
  RfpTicket,
  RfpFinalDocument,
  submitRfpApproval,
  uploadRfpPdf,
} from "@/lib/rfp-intake";
import "../operations.css";
import "./rfp-intake.css";

const POLL_INTERVAL_MS = 4000;
type CurrentUser = { profile: { name: string | null } | null };

function safeError(cause: unknown): string {
  return cause instanceof ApiRequestError
    ? cause.message
    : "Unable to complete the RFP operation. Check your connection and try again.";
}

function statusLabel(ticket: RfpTicket): string {
  if (ticket.reason_code === "processing_failed") return "Processing failed";
  if (ticket.status === "intake_complete") return "Intake complete";
  if (ticket.status === "drafting") return "Drafting proposal";
  if (ticket.status === "under_evaluation") return "Evaluating proposal";
  if (ticket.status === "needs_human_review") return "Needs human review";
  if (ticket.status === "waiting_for_approval") return "Awaiting department approvals";
  if (ticket.status === "done") return "Approved · complete";
  return ticket.status === "analyzing" ? "Analyzing" : "Discarded";
}

const DEPARTMENT_APPROVERS: Record<string, string> = {
  revenue: "Tom Callahan",
  clinical: "Dr. Marcus Reid",
  compliance: "Claire Whitfield",
};
const APPROVAL_DELEGATES = new Set(["Carniel Brown"]);

function reasonMessage(ticket: RfpTicket): string | null {
  if (ticket.reason_code === "phi_detected") {
    return "Potential patient information detected. Processing stopped and Compliance review was flagged; source text is not displayed.";
  }
  if (ticket.reason_code === "not_rfp") {
    return "This document was not classified as an institutional RFP.";
  }
  if (ticket.reason_code === "processing_failed") {
    return "Processing could not be completed. This is not a classification of the request.";
  }
  return null;
}

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "Date unavailable"
    : new Intl.DateTimeFormat("en", { dateStyle: "medium", timeStyle: "short" }).format(date);
}

export default function RfpIntakePage() {
  const [tickets, setTickets] = useState<RfpTicket[]>([]);
  const [selectedTicketId, setSelectedTicketId] = useState("");
  const [selectedFile, setSelectedFile] = useState<File | null>(null);
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [success, setSuccess] = useState("");
  const [approvalFeedback, setApprovalFeedback] = useState<Record<string, string>>({});
  const [revisionText, setRevisionText] = useState<Record<string, string>>({});
  const [approvalMessages, setApprovalMessages] = useState<Record<string, string>>({});
  const [finalDocument, setFinalDocument] = useState<RfpFinalDocument | null>(null);
  const [currentUserName, setCurrentUserName] = useState("");
  const [refreshSequence, setRefreshSequence] = useState(0);
  const fileInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    void authFetch("/auth/me")
      .then((response) => readApiResponse<CurrentUser>(response, "Unable to load your profile."))
      .then((user) => setCurrentUserName(user.profile?.name ?? ""))
      .catch(() => setCurrentUserName(""));
  }, []);

  useEffect(() => {
    let active = true;
    let timer: number | undefined;

    async function refreshTickets() {
      try {
        const nextTickets = await getRfpTickets();
        if (!active) return;
        setTickets(nextTickets);
        const requestedTicketId = new URLSearchParams(window.location.search).get("ticket");
        setSelectedTicketId((current) =>
          requestedTicketId && nextTickets.some((ticket) => ticket.ticket_id === requestedTicketId)
            ? requestedTicketId
            : current && nextTickets.some((ticket) => ticket.ticket_id === current)
            ? current
            : current || nextTickets[0]?.ticket_id || "",
        );
        setError("");
        if (nextTickets.some((ticket) => ["analyzing", "drafting", "under_evaluation", "waiting_for_approval"].includes(ticket.status))) {
          timer = window.setTimeout(() => void refreshTickets(), POLL_INTERVAL_MS);
        }
      } catch (cause) {
        if (active) setError(safeError(cause));
      } finally {
        if (active) setLoading(false);
      }
    }

    void refreshTickets();
    return () => {
      active = false;
      if (timer) window.clearTimeout(timer);
    };
  }, [refreshSequence]);

  const selectedTicket = tickets.find((ticket) => ticket.ticket_id === selectedTicketId) ?? null;
  const selectedTicketStatus = selectedTicket?.status;
  const selectedTicketKey = selectedTicket?.ticket_id;

  useEffect(() => {
    let active = true;
    if (!selectedTicketKey || selectedTicketStatus !== "done") return () => { active = false; };
    void getRfpFinalDocument(selectedTicketKey)
      .then((document) => { if (active) setFinalDocument(document); })
      .catch((cause) => { if (active) setError(safeError(cause)); });
    return () => { active = false; };
  }, [selectedTicketKey, selectedTicketStatus]);

  async function submitUpload(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");
    setSuccess("");
    if (!selectedFile) {
      setError("Select a PDF document to continue.");
      return;
    }
    if (!selectedFile.name.toLowerCase().endsWith(".pdf") || selectedFile.type !== "application/pdf") {
      setError("Upload a PDF document.");
      return;
    }

    setSaving(true);
    try {
      const accepted = await uploadRfpPdf(selectedFile);
      setSelectedTicketId(accepted.ticket_id);
      setSelectedFile(null);
      if (fileInput.current) fileInput.current.value = "";
      setSuccess("RFP received. Intake is analyzing the document.");
      setRefreshSequence((current) => current + 1);
    } catch (cause) {
      setError(safeError(cause));
    } finally {
      setSaving(false);
    }
  }

  function refreshNow() {
    setLoading(tickets.length === 0);
    setRefreshSequence((current) => current + 1);
  }

  async function retryTicket(ticketId: string) {
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await retryRfpTicket(ticketId);
      setSuccess("RFP intake restarted.");
      setRefreshSequence((current) => current + 1);
    } catch (cause) {
      setError(safeError(cause));
    } finally {
      setSaving(false);
    }
  }

  async function generateResponse(ticketId: string) {
    setSaving(true);
    setError("");
    setSuccess("");
    try {
      await generateRfpResponse(ticketId);
      setSuccess("Proposal generation started from the department handoff.");
      setRefreshSequence((current) => current + 1);
    } catch (cause) {
      setError(safeError(cause));
    } finally {
      setSaving(false);
    }
  }

  async function decideApproval(
    departmentId: "revenue" | "clinical" | "compliance",
    decision: "approve" | "reject" | "request_changes",
  ) {
    if (!selectedTicket) return;
    const feedback = approvalFeedback[departmentId]?.trim() ?? "";
    if (decision === "request_changes" && !feedback) {
      setApprovalMessages((current) => ({
        ...current,
        [departmentId]: "Provide concise feedback for requested changes.",
      }));
      return;
    }
    if (decision === "reject" && !feedback) {
      setApprovalMessages((current) => ({
        ...current,
        [departmentId]: "Provide a reason for rejection.",
      }));
      return;
    }
    setSaving(true);
    setError("");
    setSuccess("");
    setApprovalMessages((current) => ({ ...current, [departmentId]: "Submitting decision…" }));
    try {
      const department = selectedTicket.departments.find((item) => item.department_id === departmentId);
      const revisedContent = revisionText[departmentId] ?? department?.draft_content ?? "";
      const departmentNeedsReview = Boolean(
        selectedTicket.departments.find((item) => item.department_id === departmentId)?.needs_human_review,
      );
      await submitRfpApproval(
        selectedTicket.ticket_id,
        departmentId,
        decision,
        feedback,
        decision === "approve" && (departmentNeedsReview || ["reject", "request_changes"].includes(
          selectedTicket.departments.find((item) => item.department_id === departmentId)?.approval_status ?? "",
        )) ? revisedContent : undefined,
      );
      setSuccess(`${departmentId} decision recorded.`);
      setApprovalMessages((current) => ({ ...current, [departmentId]: `${departmentId} decision recorded.` }));
      setRefreshSequence((current) => current + 1);
    } catch (cause) {
      const message = safeError(cause);
      setError(message);
      setApprovalMessages((current) => ({ ...current, [departmentId]: message }));
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="app-shell">
      <Sidebar />
      <main className="main-content rfp-page">
        <header className="topbar">
          <div className="breadcrumb"><Link href="/">HealthCore Digital</Link><span aria-hidden="true">/</span><strong>RFP intake</strong></div>
          <div className="topbar-actions"><span className="status-dot"><i />Ticket processing</span></div>
        </header>

        <section className="welcome-section rfp-welcome">
          <div>
            <p className="eyebrow">Revenue Cycle · Proposal workflow</p>
            <h1>RFP intake.</h1>
            <p className="welcome-copy">Review the intake status and department handoff for each institutional request.</p>
          </div>
        </section>

        <section className="panel rfp-upload-panel" aria-labelledby="rfp-upload-title">
          <div className="panel-heading">
            <div><p className="eyebrow">New ticket</p><h2 id="rfp-upload-title">Upload an RFP</h2></div>
          </div>
          <form className="rfp-upload-form" onSubmit={submitUpload}>
            <input
              ref={fileInput}
              className="rfp-file-input"
              id="rfp-file"
              type="file"
              accept="application/pdf,.pdf"
              aria-label="Choose an RFP PDF"
              onChange={(event) => setSelectedFile(event.currentTarget.files?.[0] ?? null)}
            />
            <label className="rfp-file-picker" htmlFor="rfp-file">
              <span className="rfp-file-icon" aria-hidden="true">⇧</span>
              <span><strong>{selectedFile ? "PDF selected" : "Choose PDF"}</strong><small>PDF documents only</small></span>
            </label>
            <button className="button supplier-submit" type="submit" disabled={saving || !selectedFile}>
              {saving ? "Submitting…" : "Start intake"}<span aria-hidden="true">→</span>
            </button>
          </form>
          <p className="rfp-privacy-note" role="note">Documents are converted before analysis. Detected patient information stops processing and flags Compliance; source text is not shown here.</p>
          {error && <p className="rfp-message rfp-error" role="alert">{error}</p>}
          {success && <p className="rfp-message rfp-success" role="status">{success}</p>}
        </section>

        <section className="rfp-workspace" aria-label="RFP tickets and handoff">
          <div className="panel rfp-ticket-panel">
            <div className="panel-heading">
              <div><p className="eyebrow">Intake queue</p><h2>Tickets</h2></div>
              <div><Link className="rfp-refresh" href="/rfp-intake/reviews">Review flags</Link>{" "}<button className="rfp-refresh" type="button" onClick={refreshNow} aria-label="Refresh tickets">Refresh</button></div>
            </div>
            {loading ? <p className="rfp-empty" role="status">Loading tickets…</p> : tickets.length === 0 ? (
              <p className="rfp-empty">No RFP tickets yet.</p>
            ) : (
              <ul className="rfp-ticket-list">
                {tickets.map((ticket) => (
                  <li key={ticket.ticket_id}>
                    <button
                      type="button"
                      className={`rfp-ticket-item${ticket.ticket_id === selectedTicketId ? " is-selected" : ""}`}
                      aria-pressed={ticket.ticket_id === selectedTicketId}
                      onClick={() => setSelectedTicketId(ticket.ticket_id)}
                    >
                      <span className={`rfp-status ${ticket.status}`}>{statusLabel(ticket)}</span>
                      <strong>{ticket.metadata?.client_name ?? "Institutional request"}</strong>
                      <small>{formatDate(ticket.created_at)}</small>
                    </button>
                  </li>
                ))}
              </ul>
            )}
          </div>

          <div className="rfp-ticket-detail" aria-live="polite">
            {!selectedTicket ? (
              <section className="panel rfp-empty-detail"><p className="eyebrow">Selected ticket</p><h2>Awaiting an RFP.</h2><p>Ticket details will appear here after upload.</p></section>
            ) : (
              <>
                <section className="panel rfp-detail-heading">
                  <div className="rfp-detail-title">
                    <div><p className="eyebrow">Ticket {selectedTicket.ticket_id.slice(0, 8)}</p><h2>{selectedTicket.metadata?.client_name ?? (selectedTicket.phi_detected ? "Compliance review required" : "Institutional request")}</h2></div>
                    <span className={`rfp-status ${selectedTicket.status}`}>{statusLabel(selectedTicket)}</span>
                  </div>
                  <p className="rfp-updated">Updated {formatDate(selectedTicket.updated_at)}</p>
                  {reasonMessage(selectedTicket) && <p className={selectedTicket.phi_detected ? "rfp-message rfp-error" : "rfp-message rfp-neutral"} role={selectedTicket.phi_detected ? "alert" : "status"}>{reasonMessage(selectedTicket)}</p>}
                  {selectedTicket.reason_code === "processing_failed" && <button className="rfp-refresh" type="button" disabled={saving} onClick={() => void retryTicket(selectedTicket.ticket_id)}>Retry intake</button>}
                  {selectedTicket.status === "intake_complete" && <button className="rfp-refresh" type="button" disabled={saving} onClick={() => void generateResponse(selectedTicket.ticket_id)}>Generate proposal draft</button>}
                  {selectedTicket.status === "needs_human_review" && <p className="rfp-message rfp-neutral" role="status">One or more sections need owner review. The drafts and evaluation feedback are retained for the next milestone.</p>}
                </section>

                {selectedTicket.metadata && (
                  <section className="panel rfp-metadata-panel" aria-labelledby="rfp-metadata-title">
                    <div className="panel-heading"><div><p className="eyebrow">Source-grounded</p><h2 id="rfp-metadata-title">Request details</h2></div></div>
                    <dl className="rfp-metadata-grid">
                      <div><dt>Country</dt><dd>{selectedTicket.metadata.client_country ?? "Not specified"}</dd></div>
                      <div><dt>Program</dt><dd>{selectedTicket.metadata.program_type ?? "Not specified"}</dd></div>
                      <div><dt>Population</dt><dd>{selectedTicket.metadata.covered_population?.toLocaleString() ?? "Not specified"}</dd></div>
                      <div><dt>Deadline</dt><dd>{selectedTicket.metadata.deadline_text ?? selectedTicket.metadata.deadline ?? "Not specified"}</dd></div>
                      <div><dt>Budget</dt><dd>{selectedTicket.metadata.budget_range ?? "Not specified"}</dd></div>
                      <div><dt>Currency</dt><dd>{selectedTicket.metadata.currency ?? "Not specified"}</dd></div>
                    </dl>
                    <p className="rfp-readability">{selectedTicket.metadata.readability_metrics.word_count ?? 0} words · about {selectedTicket.metadata.readability_metrics.estimated_token_count ?? 0} tokens · readability estimate</p>
                  </section>
                )}

                {selectedTicket.handoff_summary && (
                  <section className="panel rfp-summary-panel" aria-labelledby="rfp-summary-title">
                    <div className="panel-heading"><div><p className="eyebrow">Sales handoff</p><h2 id="rfp-summary-title">What happens next</h2></div></div>
                    <p>{selectedTicket.handoff_summary}</p>
                    <div className="rfp-departments">
                      {selectedTicket.departments.map((department) => (
                        <article className="rfp-department" key={department.department_id}>
                          <div className="rfp-department-heading"><h3>{department.department_id === "revenue" ? "Revenue Cycle" : department.department_id === "clinical" ? "Clinical Operations" : "Compliance and Data Governance"}</h3><span>{department.owner_name}</span></div>
                          {department.key_aspects.length > 0 && <ul>{department.key_aspects.map((aspect, index) => <li key={`${department.department_id}-aspect-${index}`}>{aspect}</li>)}</ul>}
                          {department.open_questions.length > 0 && <div className="rfp-open-questions"><strong>Open questions</strong><ul>{department.open_questions.map((question, index) => <li key={`${department.department_id}-question-${index}`}>{question}</li>)}</ul></div>}
                          {department.draft_content && <section aria-label={`${department.department_id} proposal draft`}><h4>Proposal draft{department.needs_human_review ? " · Human review required" : ""}</h4><p>{department.draft_content}</p></section>}
                          {department.evaluation_results && <section aria-label={`${department.department_id} evaluation`}><strong>{department.evaluation_results.overall_pass ? "Evaluation passed" : "Evaluation needs changes"}</strong><p>{department.evaluation_results.feedback_for_generator}</p><small>Readability {department.evaluation_results.readability.pass ? "passed" : "failed"} · Relevance {department.evaluation_results.relevance.pass ? "passed" : "failed"} · Compliance {department.evaluation_results.compliance.pass ? "passed" : "failed"}</small></section>}
                          {["waiting_for_approval", "needs_human_review"].includes(selectedTicket.status) && <section aria-label={`${department.department_id} approval`}>
                            <strong>Approval: {department.approval_status.replaceAll("_", " ")}</strong>
                            <small>Assigned approver: {department.owner_name} · Authorized delegate: Carniel Brown · checkpoint {department.checkpoint_status ?? "unavailable"} · revision {department.evaluation_results?.iteration ?? 0}</small>
                            {department.approval_feedback && <p>Feedback: {department.approval_feedback}</p>}
                            {approvalMessages[department.department_id] && <p className="rfp-message rfp-neutral" role="status">{approvalMessages[department.department_id]}</p>}
                            {department.owner_name === DEPARTMENT_APPROVERS[department.department_id] &&
                              (currentUserName === department.owner_name || APPROVAL_DELEGATES.has(currentUserName)) &&
                              department.approval_status !== "approve" ? <>
                              <label>Feedback or decision reason<textarea value={approvalFeedback[department.department_id] ?? ""} onChange={(event) => setApprovalFeedback((current) => ({ ...current, [department.department_id]: event.target.value }))} maxLength={2000} /></label>
                              {(department.needs_human_review || ["reject", "request_changes"].includes(department.approval_status)) && <label>Revised department draft<textarea value={revisionText[department.department_id] ?? department.draft_content ?? ""} onChange={(event) => setRevisionText((current) => ({ ...current, [department.department_id]: event.target.value }))} maxLength={50000} /></label>}
                              <div className="rfp-approval-actions">
                                <button className="rfp-refresh" type="button" disabled={saving} onClick={() => void decideApproval(department.department_id, "approve")}>{department.needs_human_review || ["reject", "request_changes"].includes(department.approval_status) ? "Submit revision & approve" : "Approve"}</button>
                                <button className="rfp-refresh" type="button" disabled={saving} onClick={() => void decideApproval(department.department_id, "request_changes")}>Request changes</button>
                                <button className="rfp-refresh" type="button" disabled={saving} onClick={() => void decideApproval(department.department_id, "reject")}>Reject</button>
                              </div>
                            </> : department.approval_status !== "approve" && <p className="rfp-approval-owner-note" role="note">Decision options are available to the assigned department owner, {department.owner_name}. Carniel Brown is also an authorized delegate.</p>}
                          </section>}
                        </article>
                      ))}
                    </div>
                  </section>
                )}
                {selectedTicket.status === "done" && <section className="panel rfp-summary-panel" aria-label="Approved final proposal">
                  <div className="panel-heading"><div><p className="eyebrow">All approvals complete</p><h2>Final proposal · {finalDocument?.currency ?? selectedTicket.metadata?.currency ?? ""}</h2></div></div>
                  {finalDocument?.ticket_id === selectedTicket.ticket_id ? finalDocument.sections.map((section) => <article key={section.department_id}><h3>{section.department_id}</h3><p>{section.content}</p></article>) : <p role="status">Loading the approved artifact…</p>}
                </section>}
              </>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}

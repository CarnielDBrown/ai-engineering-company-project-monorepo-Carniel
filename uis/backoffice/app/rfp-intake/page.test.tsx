import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RfpIntakePage from "./page";

vi.mock("next/link", () => ({ default: ({ children, href, ...props }: React.ComponentProps<"a">) => <a href={href} {...props}>{children}</a> }));
vi.mock("@/components/sidebar", () => ({ Sidebar: () => <nav aria-label="Main navigation">RFP intake</nav> }));
vi.mock("@/lib/auth", async () => {
  const actual = await vi.importActual<typeof import("@/lib/auth")>("@/lib/auth");
  return { ...actual, authFetch: vi.fn() };
});

import { authFetch } from "@/lib/auth";

const mockedAuthFetch = vi.mocked(authFetch);

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const phiTicket = {
  ticket_id: "8b7b9d1c-4496-4d4a-aa65-cc0be421328a",
  status: "discarded" as const,
  reason_code: "phi_detected" as const,
  phi_detected: true,
  compliance_review_required: true,
  created_at: "2026-12-07T10:00:00Z",
  updated_at: "2026-12-07T10:01:00Z",
  handoff_summary: null,
  metadata: null,
  departments: [],
};

beforeEach(() => mockedAuthFetch.mockReset());

describe("RFP intake page", () => {
  it("uploads a PDF, polls the ticket, and does not display its local filename", async () => {
    const user = userEvent.setup();
    mockedAuthFetch
      .mockResolvedValueOnce(jsonResponse({ email: "reviewer@example.test", profile: { name: null } }))
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse({ ticket_id: phiTicket.ticket_id, status: "analyzing" }, 202))
      .mockResolvedValueOnce(jsonResponse([{ ...phiTicket, status: "analyzing", reason_code: null, phi_detected: false, compliance_review_required: false }]))
      .mockResolvedValueOnce(jsonResponse([]));
    render(<RfpIntakePage />);
    await screen.findByText("No RFP tickets yet.");

    const file = new File(["%PDF-1.4 synthetic"], "private-name.pdf", { type: "application/pdf" });
    await user.upload(screen.getByLabelText("Choose an RFP PDF"), file);
    expect(screen.getByText("PDF selected")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /Start intake/ }));

    await screen.findByText("RFP received. Intake is analyzing the document.");
    await waitFor(() => expect(mockedAuthFetch).toHaveBeenCalledTimes(4));
    expect(mockedAuthFetch.mock.calls[2][0]).toBe("/rfp-intake/tickets");
    expect(mockedAuthFetch.mock.calls[2][1]?.method).toBe("POST");
    expect((mockedAuthFetch.mock.calls[2][1]?.body as FormData).get("file")).toBe(file);
    expect(screen.queryByText("private-name.pdf")).toBeNull();
  });

  it("shows only a safe Compliance-review flag for a PHI-blocked ticket", async () => {
    mockedAuthFetch
      .mockResolvedValueOnce(jsonResponse({ email: "reviewer@example.test", profile: { name: null } }))
      .mockResolvedValueOnce(jsonResponse([phiTicket]));
    render(<RfpIntakePage />);

    expect(await screen.findByRole("alert")).toHaveProperty(
      "textContent",
      "Potential patient information detected. Processing stopped and Compliance review was flagged; source text is not displayed.",
    );
    expect(screen.getByText("Compliance review required")).toBeTruthy();
    expect(screen.queryByText(/diagnosis|patient name/i)).toBeNull();
  });

  it("shows the safe review flag after uploading a blocked document", async () => {
    const user = userEvent.setup();
    mockedAuthFetch
      .mockResolvedValueOnce(jsonResponse({ email: "reviewer@example.test", profile: { name: null } }))
      .mockResolvedValueOnce(jsonResponse([]))
      .mockResolvedValueOnce(jsonResponse({ ticket_id: phiTicket.ticket_id, status: "analyzing" }, 202))
      .mockResolvedValueOnce(jsonResponse([phiTicket]));
    render(<RfpIntakePage />);
    await screen.findByText("No RFP tickets yet.");

    await user.upload(
      screen.getByLabelText("Choose an RFP PDF"),
      new File(["%PDF-1.4 synthetic"], "synthetic.pdf", { type: "application/pdf" }),
    );
    await user.click(screen.getByRole("button", { name: /Start intake/ }));

    expect(await screen.findByText("Compliance review required")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("Processing stopped");
    expect(screen.queryByRole("button", { name: "Retry intake" })).toBeNull();
    expect(screen.queryByText(/diagnosis|patient name/i)).toBeNull();
  });

  it("distinguishes processing failures from rejected requests", async () => {
    mockedAuthFetch.mockResolvedValueOnce(jsonResponse([{
      email: "reviewer@example.test", profile: { name: null },
    }])).mockResolvedValueOnce(jsonResponse([{
      ...phiTicket, reason_code: "processing_failed", phi_detected: false,
      compliance_review_required: false,
    }]));
    render(<RfpIntakePage />);

    expect(await screen.findAllByText("Processing failed")).toHaveLength(2);
    expect(screen.getByText("Processing could not be completed. This is not a classification of the request.")).toBeTruthy();
    expect(screen.queryByText("Discarded")).toBeNull();
  });

  it("retries a processing failure and refreshes the ticket", async () => {
    const user = userEvent.setup();
    const failed = { ...phiTicket, reason_code: "processing_failed", phi_detected: false, compliance_review_required: false };
    mockedAuthFetch
      .mockResolvedValueOnce(jsonResponse({ email: "reviewer@example.test", profile: { name: null } }))
      .mockResolvedValueOnce(jsonResponse([failed]))
      .mockResolvedValueOnce(jsonResponse({ ticket_id: phiTicket.ticket_id, status: "analyzing" }, 202))
      .mockResolvedValueOnce(jsonResponse([{ ...failed, status: "analyzing", reason_code: null }]));
    render(<RfpIntakePage />);

    await user.click(await screen.findByRole("button", { name: "Retry intake" }));
    expect(await screen.findByText("RFP intake restarted.")).toBeTruthy();
    await waitFor(() => expect(mockedAuthFetch).toHaveBeenCalledTimes(4));
    expect(mockedAuthFetch.mock.calls[2][0]).toBe(`/rfp-intake/tickets/${phiTicket.ticket_id}/retry`);
    expect(mockedAuthFetch.mock.calls[2][1]?.method).toBe("POST");
    expect(screen.queryByRole("button", { name: "Retry intake" })).toBeNull();
  });

  it("offers the named department owner a revision-and-approval action for human review", async () => {
    const user = userEvent.setup();
    const reviewTicket = {
      ...phiTicket,
      status: "needs_human_review" as const,
      reason_code: null,
      phi_detected: false,
      compliance_review_required: false,
      handoff_summary: "Department drafts are ready for owner review.",
      metadata: {
        client_name: "Meridian Manufacturing", client_country: "US" as const,
        program_type: "Occupational health", covered_population: 800,
        deadline: null, deadline_text: null, budget_range: null, currency: "USD" as const,
        departments_needed: ["revenue", "clinical", "compliance"], readability_metrics: {},
      },
      departments: ["revenue", "clinical", "compliance"].map((departmentId) => ({
        department_id: departmentId as "revenue" | "clinical" | "compliance",
        owner_name: departmentId === "clinical" ? "Dr. Marcus Reid" : "Other Owner",
        key_aspects: [], open_questions: [], draft_content: "Safe draft for review.",
        evaluation_results: null, needs_human_review: true, approval_status: "pending" as const,
        approver: null, approved_at: null, approval_feedback: null, thread_id: `thread-${departmentId}`,
        checkpoint_status: "interrupted",
      })),
    };
    mockedAuthFetch
      .mockResolvedValueOnce(jsonResponse({ email: "clinical@example.test", profile: { name: "Dr. Marcus Reid" } }))
      .mockResolvedValueOnce(jsonResponse([reviewTicket]))
      .mockResolvedValueOnce(jsonResponse({ ticket_id: reviewTicket.ticket_id, status: "waiting_for_approval" }))
      .mockResolvedValueOnce(jsonResponse([{ ...reviewTicket, status: "waiting_for_approval" }]));
    render(<RfpIntakePage />);

    expect(await screen.findAllByText("Needs human review")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Submit revision & approve" })).toBeTruthy();
    const revision = screen.getByLabelText("Revised department draft");
    await user.clear(revision);
    await user.type(revision, "Reviewed safe clinical replacement.");
    await user.click(screen.getByRole("button", { name: "Submit revision & approve" }));

    await waitFor(() => expect(mockedAuthFetch).toHaveBeenCalledTimes(4));
    expect(mockedAuthFetch.mock.calls[2][0]).toBe(
      `/rfp-intake/tickets/${reviewTicket.ticket_id}/departments/clinical/approval`,
    );
    expect(JSON.parse(String(mockedAuthFetch.mock.calls[2][1]?.body))).toEqual({
      decision: "approve", feedback: null, revised_content: "Reviewed safe clinical replacement.",
    });
  });

  it("explains that human-review decisions belong to the named department owner", async () => {
    const reviewTicket = {
      ...phiTicket,
      status: "needs_human_review" as const,
      reason_code: null,
      phi_detected: false,
      compliance_review_required: false,
      handoff_summary: "Department drafts are ready for owner review.",
      departments: [{
        department_id: "clinical" as const, owner_name: "Dr. Marcus Reid",
        key_aspects: [], open_questions: [], draft_content: "Safe draft for review.",
        evaluation_results: null, needs_human_review: true, approval_status: "pending" as const,
        approver: null, approved_at: null, approval_feedback: null, thread_id: "clinical-thread",
        checkpoint_status: "interrupted",
      }],
    };
    mockedAuthFetch
      .mockResolvedValueOnce(jsonResponse({ email: "reviewer@example.test", profile: { name: "Ticket Submitter" } }))
      .mockResolvedValueOnce(jsonResponse([reviewTicket]));
    render(<RfpIntakePage />);

    expect(await screen.findByText(/Decision options are available to the assigned department owner, Dr\. Marcus Reid\./)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Submit revision & approve" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Request changes" })).toBeNull();
  });

  it("offers approval actions to Carniel Brown as an authorized delegate", async () => {
    const reviewTicket = {
      ...phiTicket,
      status: "waiting_for_approval" as const,
      reason_code: null,
      phi_detected: false,
      compliance_review_required: false,
      handoff_summary: "Department drafts are ready for approval.",
      departments: [{
        department_id: "clinical" as const, owner_name: "Dr. Marcus Reid",
        key_aspects: [], open_questions: [], draft_content: "Safe draft for review.",
        evaluation_results: null, needs_human_review: false, approval_status: "pending" as const,
        approver: null, approved_at: null, approval_feedback: null, thread_id: "clinical-thread",
        checkpoint_status: "interrupted",
      }],
    };
    mockedAuthFetch
      .mockResolvedValueOnce(jsonResponse({ email: "carniel@example.test", profile: { name: "Carniel Brown" } }))
      .mockResolvedValueOnce(jsonResponse([reviewTicket]));
    render(<RfpIntakePage />);

    expect(await screen.findByRole("button", { name: "Approve" })).toBeTruthy();
    expect(screen.getByText(/Assigned approver: Dr\. Marcus Reid · Authorized delegate: Carniel Brown/)).toBeTruthy();
  });

  it("shows inline feedback when a delegate submits an approval decision", async () => {
    const user = userEvent.setup();
    const reviewTicket = {
      ...phiTicket,
      status: "waiting_for_approval" as const,
      reason_code: null,
      phi_detected: false,
      compliance_review_required: false,
      handoff_summary: "Department drafts are ready for approval.",
      departments: [{
        department_id: "clinical" as const, owner_name: "Dr. Marcus Reid",
        key_aspects: [], open_questions: [], draft_content: "Safe draft for review.",
        evaluation_results: null, needs_human_review: false, approval_status: "pending" as const,
        approver: null, approved_at: null, approval_feedback: null, thread_id: "clinical-thread",
        checkpoint_status: "interrupted",
      }],
    };
    mockedAuthFetch
      .mockResolvedValueOnce(jsonResponse({ email: "carniel@example.test", profile: { name: "Carniel Brown" } }))
      .mockResolvedValueOnce(jsonResponse([reviewTicket]))
      .mockResolvedValueOnce(jsonResponse({ ticket_id: reviewTicket.ticket_id, department_id: "clinical", approval_status: "approve", status: "waiting_for_approval" }))
      .mockResolvedValueOnce(jsonResponse([reviewTicket]));
    render(<RfpIntakePage />);

    await user.click(await screen.findByRole("button", { name: "Approve" }));

    expect(await screen.findAllByText("clinical decision recorded.")).toHaveLength(2);
    await waitFor(() => expect(mockedAuthFetch).toHaveBeenCalledWith(
      `/rfp-intake/tickets/${reviewTicket.ticket_id}/departments/clinical/approval`,
      expect.objectContaining({ method: "POST" }),
    ));
  });
});

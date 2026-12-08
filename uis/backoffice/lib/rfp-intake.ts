import { authFetch, readApiResponse } from "@/lib/auth";

export type RfpTicketStatus =
  | "analyzing"
  | "discarded"
  | "intake_complete"
  | "drafting"
  | "under_evaluation"
  | "needs_human_review"
  | "waiting_for_approval"
  | "done";

export type RfpMetadata = {
  client_name: string | null;
  client_country: "US" | "UK" | null;
  program_type: string | null;
  covered_population: number | null;
  deadline: string | null;
  deadline_text: string | null;
  budget_range: string | null;
  currency: "USD" | "GBP" | null;
  departments_needed: string[];
  readability_metrics: Record<string, number | null>;
};

export type RfpDepartment = {
  department_id: "revenue" | "clinical" | "compliance";
  owner_name: string;
  key_aspects: string[];
  open_questions: string[];
  draft_content: string | null;
  evaluation_results: {
    department_id: string;
    readability: { pass: boolean; score: number | null; details: string };
    relevance: { pass: boolean; missing_aspects: string[]; details?: string };
    compliance: { pass: boolean; rule_ids: string[]; violations: string[]; contains_phi?: boolean };
    overall_pass: boolean;
    feedback_for_generator: string;
    iteration?: number;
  } | null;
  needs_human_review: boolean;
  approval_status: "pending" | "approve" | "reject" | "request_changes";
  approver: string | null;
  approved_at: string | null;
  approval_feedback: string | null;
  thread_id: string | null;
  checkpoint_status: string | null;
};

export type RfpTicket = {
  ticket_id: string;
  status: RfpTicketStatus;
  reason_code: "not_rfp" | "phi_detected" | "processing_failed" | null;
  phi_detected: boolean;
  compliance_review_required: boolean;
  created_at: string;
  updated_at: string;
  handoff_summary: string | null;
  metadata: RfpMetadata | null;
  departments: RfpDepartment[];
};

export type RfpTicketAccepted = {
  ticket_id: string;
  status: "analyzing";
};

export type RfpResponseAccepted = {
  ticket_id: string;
  status: "drafting";
};

export type RfpReviewFlag = {
  ticket_id: string;
  created_at: string;
  updated_at: string;
};

export type RfpFinalDocument = {
  ticket_id: string;
  sections: { department_id: string; content: string }[];
  currency: "USD" | "GBP";
  generated_at: string;
};

const ERROR_MESSAGE = "Unable to complete RFP intake. Check your connection and try again.";

export async function getRfpTickets(): Promise<RfpTicket[]> {
  const response = await authFetch("/rfp-intake/tickets");
  return readApiResponse<RfpTicket[]>(response, ERROR_MESSAGE);
}

export async function uploadRfpPdf(file: File): Promise<RfpTicketAccepted> {
  const form = new FormData();
  form.append("file", file);
  const response = await authFetch("/rfp-intake/tickets", {
    method: "POST",
    body: form,
  });
  return readApiResponse<RfpTicketAccepted>(response, ERROR_MESSAGE);
}

export async function retryRfpTicket(ticketId: string): Promise<RfpTicketAccepted> {
  const response = await authFetch(`/rfp-intake/tickets/${encodeURIComponent(ticketId)}/retry`, {
    method: "POST",
  });
  return readApiResponse<RfpTicketAccepted>(response, ERROR_MESSAGE);
}

export async function generateRfpResponse(ticketId: string): Promise<RfpResponseAccepted> {
  const response = await authFetch(`/rfp-intake/tickets/${encodeURIComponent(ticketId)}/generate-response`, {
    method: "POST",
  });
  return readApiResponse<RfpResponseAccepted>(response, ERROR_MESSAGE);
}

export async function submitRfpApproval(
  ticketId: string,
  departmentId: RfpDepartment["department_id"],
  decision: "approve" | "reject" | "request_changes",
  feedback?: string,
  revisedContent?: string,
): Promise<{ ticket_id: string; department_id: string; approval_status: string; status: string }> {
  const response = await authFetch(
    `/rfp-intake/tickets/${encodeURIComponent(ticketId)}/departments/${departmentId}/approval`,
    {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ decision, feedback: feedback || null, revised_content: revisedContent || null }),
    },
  );
  return readApiResponse(response, ERROR_MESSAGE);
}

export async function getRfpFinalDocument(ticketId: string): Promise<RfpFinalDocument> {
  const response = await authFetch(`/rfp-intake/tickets/${encodeURIComponent(ticketId)}/final-document`);
  return readApiResponse<RfpFinalDocument>(response, ERROR_MESSAGE);
}

export async function getRfpReviewFlags(offset = 0, limit = 51): Promise<RfpReviewFlag[]> {
  const response = await authFetch(`/rfp-intake/review-flags?limit=${limit}&offset=${offset}`);
  return readApiResponse<RfpReviewFlag[]>(response, ERROR_MESSAGE);
}

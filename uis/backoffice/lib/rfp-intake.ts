import { ApiRequestError, authFetch, readApiResponse } from "@/lib/auth";

export type RfpTicketStatus = "analyzing" | "discarded" | "intake_complete";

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

export type RfpReviewFlag = {
  ticket_id: string;
  created_at: string;
  updated_at: string;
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

export async function getRfpReviewFlags(offset = 0, limit = 51): Promise<RfpReviewFlag[]> {
  const response = await authFetch(`/rfp-intake/review-flags?limit=${limit}&offset=${offset}`);
  if (response.status === 403) throw new ApiRequestError("Only administrators may view review flags.");
  return readApiResponse<RfpReviewFlag[]>(response, ERROR_MESSAGE);
}

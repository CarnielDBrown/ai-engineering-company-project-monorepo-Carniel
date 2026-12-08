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
    await waitFor(() => expect(mockedAuthFetch).toHaveBeenCalledTimes(3));
    expect(mockedAuthFetch.mock.calls[1][0]).toBe("/rfp-intake/tickets");
    expect(mockedAuthFetch.mock.calls[1][1]?.method).toBe("POST");
    expect((mockedAuthFetch.mock.calls[1][1]?.body as FormData).get("file")).toBe(file);
    expect(screen.queryByText("private-name.pdf")).toBeNull();
  });

  it("shows only a safe Compliance-review flag for a PHI-blocked ticket", async () => {
    mockedAuthFetch.mockResolvedValueOnce(jsonResponse([phiTicket]));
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
      .mockResolvedValueOnce(jsonResponse([failed]))
      .mockResolvedValueOnce(jsonResponse({ ticket_id: phiTicket.ticket_id, status: "analyzing" }, 202))
      .mockResolvedValueOnce(jsonResponse([{ ...failed, status: "analyzing", reason_code: null }]));
    render(<RfpIntakePage />);

    await user.click(await screen.findByRole("button", { name: "Retry intake" }));
    expect(await screen.findByText("RFP intake restarted.")).toBeTruthy();
    await waitFor(() => expect(mockedAuthFetch).toHaveBeenCalledTimes(3));
    expect(mockedAuthFetch.mock.calls[1][0]).toBe(`/rfp-intake/tickets/${phiTicket.ticket_id}/retry`);
    expect(mockedAuthFetch.mock.calls[1][1]?.method).toBe("POST");
    expect(screen.queryByRole("button", { name: "Retry intake" })).toBeNull();
  });
});

import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import RfpReviewsPage from "./page";

vi.mock("next/link", () => ({ default: ({ children, href, ...props }: React.ComponentProps<"a">) => <a href={href} {...props}>{children}</a> }));
vi.mock("@/components/sidebar", () => ({ Sidebar: () => <nav aria-label="Main navigation">Navigation</nav> }));
vi.mock("@/lib/auth", async () => {
  const actual = await vi.importActual<typeof import("@/lib/auth")>("@/lib/auth");
  return { ...actual, authFetch: vi.fn() };
});

import { authFetch } from "@/lib/auth";
const mockedAuthFetch = vi.mocked(authFetch);

beforeEach(() => mockedAuthFetch.mockReset());

describe("RFP review flags", () => {
  it("shows only minimal flagged-ticket information", async () => {
    mockedAuthFetch.mockResolvedValueOnce(new Response(JSON.stringify([{
      ticket_id: "8b7b9d1c-4496-4d4a-aa65-cc0be421328a",
      created_at: "2026-12-07T10:00:00Z",
      updated_at: "2026-12-07T10:01:00Z",
    }]), { status: 200 }));
    render(<RfpReviewsPage />);

    expect(await screen.findByText("8b7b9d1c-4496-4d4a-aa65-cc0be421328a")).toBeTruthy();
    expect(mockedAuthFetch).toHaveBeenCalledWith("/rfp-intake/review-flags?limit=51&offset=0");
    expect(screen.getByRole("link", { name: "8b7b9d1c-4496-4d4a-aa65-cc0be421328a" }).getAttribute("href"))
      .toBe("/rfp-intake?ticket=8b7b9d1c-4496-4d4a-aa65-cc0be421328a");
    expect(screen.queryByText(/patient name|diagnosis/i)).toBeNull();
  });

  it("shows an empty owner-scoped queue for a non-administrator", async () => {
    mockedAuthFetch.mockResolvedValueOnce(new Response(JSON.stringify([]), { status: 200 }));
    render(<RfpReviewsPage />);

    expect(await screen.findByText("No review flags.")).toBeTruthy();
  });

  it("loads older flagged tickets on the next page", async () => {
    const user = userEvent.setup();
    const flag = { created_at: "2026-12-07T10:00:00Z", updated_at: "2026-12-07T10:01:00Z" };
    const firstPage = Array.from({ length: 51 }, (_, index) => ({ ...flag, ticket_id: `ticket-${index}` }));
    mockedAuthFetch
      .mockResolvedValueOnce(new Response(JSON.stringify(firstPage), { status: 200 }))
      .mockResolvedValueOnce(new Response(JSON.stringify([{ ...flag, ticket_id: "ticket-50" }]), { status: 200 }));
    render(<RfpReviewsPage />);

    await screen.findByText("ticket-0");
    await user.click(screen.getByRole("button", { name: "Next" }));
    expect(await screen.findByText("ticket-50")).toBeTruthy();
    expect(mockedAuthFetch).toHaveBeenLastCalledWith("/rfp-intake/review-flags?limit=51&offset=50");
    expect(screen.getByRole("button", { name: "Next" })).toHaveProperty("disabled", true);
  });
});
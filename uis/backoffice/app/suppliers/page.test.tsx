import { render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SuppliersPage from "./page";

vi.mock("next/link", () => ({ default: ({ children, href, ...props }: React.ComponentProps<"a">) => <a href={href} {...props}>{children}</a> }));
vi.mock("@/components/sidebar", () => ({ Sidebar: () => <nav aria-label="Main navigation">Suppliers</nav> }));
vi.mock("@/lib/auth", async () => {
  const actual = await vi.importActual<typeof import("@/lib/auth")>("@/lib/auth");
  return { ...actual, authFetch: vi.fn() };
});

import { authFetch } from "@/lib/auth";

const mockedAuthFetch = vi.mocked(authFetch);
const supplier = {
  id: 15,
  name: "Example Clinical Supply",
  country: "USA" as const,
  categories: ["medical_supplies"],
  monthly_rate: 125,
  currency: "USD" as const,
  updated_at: "2026-01-02T12:00:00Z",
  status: "active" as const,
  compliance_agreement: null,
};

function jsonResponse(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status, headers: { "Content-Type": "application/json" } });
}

beforeEach(() => {
  mockedAuthFetch.mockReset();
  vi.restoreAllMocks();
});

describe("supplier directory", () => {
  it("removes deleted supplier from active view and retains it in the audit view", async () => {
    mockedAuthFetch
      .mockResolvedValueOnce(jsonResponse([supplier]))
      .mockResolvedValueOnce(jsonResponse({ ...supplier, status: "suspended" }));
    const confirm = vi.spyOn(window, "confirm").mockReturnValue(true);
    const user = userEvent.setup();
    render(<SuppliersPage />);

    const deleteButton = await screen.findByRole("button", { name: "Delete" });
    await user.click(deleteButton);

    expect(confirm).toHaveBeenCalledWith(
      "Remove Example Clinical Supply from active suppliers? It will be suspended and retained for audit purposes.",
    );
    await waitFor(() => expect(mockedAuthFetch).toHaveBeenCalledTimes(2));
    expect(mockedAuthFetch.mock.calls[1][0]).toBe("/suppliers/15");
    expect(mockedAuthFetch.mock.calls[1][1]?.method).toBe("DELETE");
    expect(screen.queryByText("Example Clinical Supply")).toBeNull();
    expect(screen.getByText("No suppliers found for the selected filters.")).toBeTruthy();

    await user.selectOptions(screen.getByLabelText("Supplier status"), "suspended");
    const auditRow = screen.getByText("Example Clinical Supply").closest("tr")!;
    expect(within(auditRow).getByText("suspended")).toBeTruthy();
  });

  it("does not send the delete request if confirmation is cancelled", async () => {
    mockedAuthFetch.mockResolvedValueOnce(jsonResponse([supplier]));
    vi.spyOn(window, "confirm").mockReturnValue(false);
    const user = userEvent.setup();
    render(<SuppliersPage />);

    await user.click(await screen.findByRole("button", { name: "Delete" }));

    expect(mockedAuthFetch).toHaveBeenCalledTimes(1);
  });
});

import { describe, expect, it } from "vitest";
import nextConfig from "./next.config";

describe("backoffice API rewrites", () => {
  it("routes RFP intake to the backend without an extra API prefix", async () => {
    const rewrites = await nextConfig.rewrites!();
    expect(Array.isArray(rewrites)).toBe(true);
    if (!Array.isArray(rewrites)) throw new Error("Expected a list of rewrites");

    const rfpIndex = rewrites.findIndex((rewrite) => rewrite.source === "/api/rfp-intake/:path*");
    const fallbackIndex = rewrites.findIndex((rewrite) => rewrite.source === "/api/:path*");
    expect(rfpIndex).toBeGreaterThanOrEqual(0);
    expect(rfpIndex).toBeLessThan(fallbackIndex);
    expect(rewrites[rfpIndex].destination).toMatch(/\/rfp-intake\/:path\*$/);
    expect(rewrites[rfpIndex].destination).not.toMatch(/\/api\/rfp-intake\/:path\*$/);
  });
});
import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import { can } from "../lib/permissions";
import { RevenueBars } from "../pages/dashboard";

describe("role-based UI permissions mirror the backend", () => {
  it("separates underwriting and claims duties", () => {
    expect(can(["UNDERWRITER"], "applications:decide")).toBe(true);
    expect(can(["UNDERWRITER"], "claims:decide")).toBe(false);
    expect(can(["CLAIMS_OFFICER"], "claims:settle")).toBe(true);
    expect(can(["CLAIMS_OFFICER"], "payments:refund")).toBe(false);
  });
  it("reserves user management for super admins", () => {
    expect(can(["ADMIN"], "users:manage")).toBe(false);
    expect(can(["SUPER_ADMIN"], "users:manage")).toBe(true);
    expect(can(["CUSTOMER"], "audit:read")).toBe(false);
  });
});

describe("revenue chart", () => {
  it("renders one bar per month with rupee totals", () => {
    render(<RevenueBars months={[{ month: "2026-11", amount: "1000.00" }, { month: "2026-12", amount: "2500.00" }]} />);
    expect(screen.getByText("2026-12")).toBeInTheDocument();
    expect(screen.getByText("₹2,500")).toBeInTheDocument();
  });
});

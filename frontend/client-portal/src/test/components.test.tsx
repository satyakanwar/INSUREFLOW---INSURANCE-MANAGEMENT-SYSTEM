import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { describe, expect, it, vi } from "vitest";

import { DataTable } from "../components/ui/table";
import { StatusBadge } from "../components/ui/ui";
import { AuthProvider } from "../lib/auth";
import { LoginPage, RegisterPage } from "../pages/auth";
import { Breakdown } from "../pages/plans";
import type { Estimate } from "../lib/types";

vi.mock("../lib/api", async (orig) => {
  const mod = await orig<typeof import("../lib/api")>();
  return { ...mod, refreshSession: vi.fn().mockResolvedValue(null) };
});

function wrap(ui: React.ReactNode) {
  return render(<QueryClientProvider client={new QueryClient()}><MemoryRouter><AuthProvider>{ui}</AuthProvider></MemoryRouter></QueryClientProvider>);
}

describe("UI components", () => {
  it("renders human status labels", () => {
    render(<StatusBadge status="SETTLEMENT_PENDING" />);
    expect(screen.getByText("Settlement pending")).toBeInTheDocument();
  });

  it("shows an empty message in tables", () => {
    render(<DataTable<{ id: string }> rows={[]} columns={[{ header: "Id", cell: (r) => r.id }]} empty="Nothing here" />);
    expect(screen.getByText("Nothing here")).toBeInTheDocument();
  });

  it("renders a quotation breakdown with total", () => {
    const q = { breakdown: [{ label: "Base premium", amount: "4700.00" }, { label: "Online purchase discount 5%", amount: "-235.00" }],
      totalPremium: "4465.00", ratingVersion: 2 } as Estimate;
    render(<Breakdown quote={q} />);
    expect(screen.getByText("Base premium")).toBeInTheDocument();
    expect(screen.getByText("₹4,465.00")).toBeInTheDocument();
    expect(screen.getByText(/Rating table v2/)).toBeInTheDocument();
  });
});

describe("auth forms validate before calling the API", () => {
  it("login requires email and password", async () => {
    wrap(<LoginPage />);
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("Enter a valid email")).toBeInTheDocument();
    expect(screen.getByText("Enter your password")).toBeInTheDocument();
  });

  it("registration enforces the password policy and matching confirmation", async () => {
    wrap(<RegisterPage />);
    await userEvent.type(screen.getByLabelText(/Full name/), "Priya Sharma");
    await userEvent.type(screen.getByLabelText(/^Email/, { selector: "input[type=email]" }), "priya@example.com");
    await userEvent.type(screen.getByLabelText(/^Password/, { selector: "input" }), "short");
    await userEvent.type(screen.getByLabelText(/Confirm password/), "different");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("At least 10 characters")).toBeInTheDocument();
    expect(screen.getByText("Please accept the terms")).toBeInTheDocument();
    // once each field is valid, the cross-field rule runs
    await userEvent.clear(screen.getByLabelText(/^Password/, { selector: "input" }));
    await userEvent.type(screen.getByLabelText(/^Password/, { selector: "input" }), "Secure12345");
    await userEvent.click(screen.getByRole("checkbox"));
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByText("Passwords do not match")).toBeInTheDocument();
  });
});

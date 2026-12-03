import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router";
import { afterEach, describe, expect, it, vi } from "vitest";

import { AssistantWidget } from "../components/assistant/AssistantWidget";
import { api } from "../lib/api";

function renderWidget() {
  return render(<MemoryRouter><AssistantWidget /></MemoryRouter>);
}

afterEach(() => vi.restoreAllMocks());

describe("AssistantWidget", () => {
  it("opens from the floating button and shows suggestions", async () => {
    renderWidget();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await userEvent.click(screen.getByRole("button", { name: "Open assistant" }));
    expect(screen.getByRole("dialog", { name: "InsureFlow assistant" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "How do I file a claim?" })).toBeInTheDocument();
  });

  it("sends the question with prior turns and renders the answer with sources", async () => {
    const post = vi.spyOn(api, "post")
      .mockResolvedValueOnce({ data: { answer: "Open Claims and click New claim.", sources: [{ title: "Claims - How to file a claim", url: "/claims" }], provider: "anthropic", disclaimer: "" } })
      .mockResolvedValueOnce({ data: { answer: "At least one document.", sources: [], provider: "anthropic", disclaimer: "" } });
    renderWidget();
    await userEvent.click(screen.getByRole("button", { name: "Open assistant" }));
    await userEvent.type(screen.getByLabelText("Your question"), "How do I claim?{Enter}");

    expect(await screen.findByText("Open Claims and click New claim.")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Claims - How to file a claim" })).toHaveAttribute("href", "/claims");
    expect(post).toHaveBeenCalledWith("/assistant/ask", { question: "How do I claim?", history: [] });

    await userEvent.type(screen.getByLabelText("Your question"), "Which documents?{Enter}");
    expect(await screen.findByText("At least one document.")).toBeInTheDocument();
    expect(post).toHaveBeenLastCalledWith("/assistant/ask", {
      question: "Which documents?",
      history: [{ role: "user", content: "How do I claim?" }, { role: "assistant", content: "Open Claims and click New claim." }],
    });
  });

  it("shows an error message when the assistant is unavailable", async () => {
    vi.spyOn(api, "post").mockRejectedValueOnce(new Error("boom"));
    renderWidget();
    await userEvent.click(screen.getByRole("button", { name: "Open assistant" }));
    await userEvent.click(screen.getByRole("button", { name: "How long is a quote valid?" }));
    expect(await screen.findByText("boom")).toBeInTheDocument();
  });
});

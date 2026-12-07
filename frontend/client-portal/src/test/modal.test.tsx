import { render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { describe, expect, it, vi } from "vitest";

import { Modal } from "../components/ui/overlay";

// Pages pass onClose as a new inline arrow on every render; typing must not move focus out of the field.
function FormInModal() {
  const [open, setOpen] = useState(true);
  const [name, setName] = useState("");
  return (
    <Modal open={open} title="Create" onClose={() => setOpen(false)}>
      <input aria-label="Full name" value={name} onChange={(e) => setName(e.target.value)} />
    </Modal>
  );
}

describe("Modal", () => {
  it("keeps focus in the field while typing (no re-focus on every render)", async () => {
    const user = userEvent.setup();
    render(<FormInModal />);
    const input = screen.getByLabelText("Full name");
    await user.click(input);
    await user.keyboard("Priya");
    expect(input).toHaveValue("Priya");
    expect(input).toHaveFocus();
  });

  it("focuses the dialog once when opened and closes on Escape with the latest onClose", async () => {
    const user = userEvent.setup();
    const first = vi.fn();
    const latest = vi.fn();
    const { rerender } = render(<Modal open title="T" onClose={first}><p>x</p></Modal>);
    expect(screen.getByRole("dialog")).toHaveFocus();
    rerender(<Modal open title="T" onClose={latest}><p>x</p></Modal>);
    await user.keyboard("{Escape}");
    expect(latest).toHaveBeenCalledTimes(1);
    expect(first).not.toHaveBeenCalled();
  });
});

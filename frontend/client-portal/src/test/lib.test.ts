import { AxiosError, AxiosHeaders } from "axios";
import { describe, expect, it } from "vitest";

import { errorMessage, toApiError } from "../lib/api";
import { ageFrom, inr, label, lakhs } from "../lib/format";

describe("format helpers", () => {
  it("formats rupees in the Indian system", () => {
    expect(inr("1234567.5")).toBe("₹12,34,567.50");
    expect(inr(null)).toBe("-");
    expect(lakhs(500000)).toBe("5 L");
    expect(lakhs(20000000)).toBe("2 Cr");
  });
  it("labels enum values", () => expect(label("UNDER_REVIEW")).toBe("Under review"));
  it("computes age on a date", () => expect(ageFrom("1990-06-15", new Date("2026-06-14T00:00:00"))).toBe(35));
});

describe("API error mapping", () => {
  const axiosErr = (status: number, data: unknown) =>
    new AxiosError("fail", "ERR", undefined, undefined, { status, data, statusText: "", headers: {}, config: { headers: new AxiosHeaders() } });

  it("reads the standard error envelope", () => {
    const e = toApiError(axiosErr(409, { error: { code: "ALREADY_PAID", message: "This has already been paid", correlationId: "c1" } }));
    expect(e).toMatchObject({ status: 409, code: "ALREADY_PAID", correlationId: "c1" });
  });
  it("includes validation details", () => {
    const msg = errorMessage(axiosErr(422, { error: { code: "NOT_ELIGIBLE", message: "Not eligible", details: ["Proposer age must be 18-65"] } }));
    expect(msg).toBe("Not eligible: Proposer age must be 18-65");
  });
  it("explains network failures", () => {
    expect(toApiError(new AxiosError("Network Error")).code).toBe("NETWORK");
  });
});

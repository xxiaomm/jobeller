import { describe, expect, it, vi } from "vitest";

import {
  ApiError,
  apiFetch,
  filtersFromSearchParams,
  filtersToSearchParams,
  isAuthenticationError,
  pageFromSearchParams,
  type JobFilters,
} from "./api";

describe("API errors", () => {
  it("shows backend validation messages as readable text", async () => {
    const fetchMock = vi.spyOn(globalThis, "fetch").mockResolvedValue(new Response(
      JSON.stringify({ detail: [{ loc: ["body", "password"], msg: "Invalid password requirements" }] }),
      { status: 422, headers: { "Content-Type": "application/json" } },
    ));
    try {
      await expect(apiFetch("/api/auth/verify-email")).rejects.toThrow("Invalid password requirements");
    } finally {
      fetchMock.mockRestore();
    }
  });

  it("only treats explicit authentication responses as invalid sessions", () => {
    expect(isAuthenticationError(new ApiError("Unauthorized", 401))).toBe(true);
    expect(isAuthenticationError(new ApiError("Forbidden", 403))).toBe(true);
    expect(isAuthenticationError(new ApiError("Server error", 500))).toBe(false);
    expect(isAuthenticationError(new TypeError("Network unavailable"))).toBe(false);
  });
});

describe("job list URL state", () => {
  it("round-trips all supported filters through the query string", () => {
    const filters: JobFilters = {
      title: "Backend Engineer",
      company: "Acme",
      companies: ["Airbnb", "Stripe & Co"],
      location: "Remote",
      region: "us",
      workplaceType: "remote",
      level: "Senior",
      education: "Bachelor's",
      minYears: "5",
      minSalary: "180000",
      visaType: "H1B",
      postedAfter: "2026-09-01",
    };

    const query = filtersToSearchParams(filters);

    expect(query.get("title")).toBe("Backend Engineer");
    expect(query.getAll("companies")).toEqual(["Airbnb", "Stripe & Co"]);
    expect(query.get("region")).toBe("us");
    expect(query.get("workplace_type")).toBe("remote");
    expect(filtersFromSearchParams(query)).toEqual(filters);
  });

  it("restores filters and page as browser history changes the URL", () => {
    const historyEntries = [
      new URLSearchParams("title=engineer&company=Acme&page=3"),
      new URLSearchParams("location=Remote"),
      new URLSearchParams("title=engineer&company=Acme&page=3"),
    ];

    expect(historyEntries.map(filtersFromSearchParams)).toEqual([
      { title: "engineer", company: "Acme", location: undefined, level: undefined, education: undefined, minYears: undefined, minSalary: undefined, visaType: undefined, postedAfter: undefined },
      { title: undefined, company: undefined, location: "Remote", level: undefined, education: undefined, minYears: undefined, minSalary: undefined, visaType: undefined, postedAfter: undefined },
      { title: "engineer", company: "Acme", location: undefined, level: undefined, education: undefined, minYears: undefined, minSalary: undefined, visaType: undefined, postedAfter: undefined },
    ]);
    expect(historyEntries.map(pageFromSearchParams)).toEqual([3, 1, 3]);
  });

  it("uses the first page for missing or invalid page values", () => {
    expect(pageFromSearchParams(new URLSearchParams())).toBe(1);
    expect(pageFromSearchParams(new URLSearchParams("page=0"))).toBe(1);
    expect(pageFromSearchParams(new URLSearchParams("page=invalid"))).toBe(1);
  });
});

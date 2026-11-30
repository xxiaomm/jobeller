"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { SaveSearch } from "@/components/save-search";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { ApiError, fetchCompanies, filtersToSearchParams, type CompanySummary, type JobFilters } from "@/lib/api";

export default function CompaniesPage() {
  const [attempt, setAttempt] = useState(0);
  const [result, setResult] = useState<{ companies: CompanySummary[] } | { error: string } | null>(null);

  useEffect(() => {
    let cancelled = false;
    fetchCompanies().then(
      (companies) => { if (!cancelled) setResult({ companies }); },
      (error) => {
        if (!cancelled) {
          setResult({ error: error instanceof ApiError ? error.message : "Could not load companies." });
        }
      },
    );
    return () => { cancelled = true; };
  }, [attempt]);

  return (
    <main className="mx-auto flex w-full max-w-7xl flex-1 flex-col gap-5 p-6">
      <h1 className="text-xl font-semibold text-neutral-900">Companies</h1>
      {!result && <p role="status" className="text-sm text-neutral-600">Loading companies…</p>}
      {result && "error" in result && (
        <div className="flex flex-wrap items-center gap-3">
          <p role="alert" className="text-sm text-red-700">{result.error}</p>
          <Button type="button" variant="outline" className="w-auto" onClick={() => {
            setResult(null);
            setAttempt((value) => value + 1);
          }}>Retry</Button>
        </div>
      )}
      {result && "companies" in result && (
        result.companies.length === 0
          ? <p className="text-sm text-neutral-600">No companies available.</p>
          : <ul className="grid grid-cols-1 items-start gap-4 sm:grid-cols-2 lg:grid-cols-3">
            {result.companies.map((company) => <li key={company.name}><CompanyCard company={company} /></li>)}
          </ul>
      )}
    </main>
  );
}

function CompanyCard({ company }: { company: CompanySummary }) {
  const filters: JobFilters = { companies: [company.name] };
  return (
    <Card className="flex flex-col gap-3">
      <h2 className="text-base font-semibold text-neutral-900">{company.name}</h2>
      <p className="text-sm text-neutral-700">
        {company.open_jobs.toLocaleString()} open {company.open_jobs === 1 ? "job" : "jobs"}
      </p>
      <p className="text-sm text-neutral-600">
        {company.last_synced_at
          ? <>Last synced <time dateTime={company.last_synced_at}>{new Date(company.last_synced_at).toLocaleString()}</time></>
          : "Awaiting first sync"}
      </p>
      <Link href={`/?${filtersToSearchParams(filters)}`} className="self-start text-sm font-medium underline">View jobs</Link>
      <SaveSearch filters={filters} action="Subscribe" />
    </Card>
  );
}

"use client";

import { useId, useState } from "react";

import { CompanyFilter } from "@/components/company-filter";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { WorkLocationFilters } from "@/components/work-location-filters";
import type { JobFilters } from "@/lib/api";

const VISA_OPTIONS = [
  { value: "", label: "Any" },
  { value: "H1B", label: "H1B" },
  { value: "OPT", label: "OPT" },
  { value: "Green Card", label: "Green Card" },
  { value: "Citizen", label: "Citizen" },
  { value: "TN", label: "TN" },
  { value: "O1", label: "O1" },
];

const EMPTY_FILTERS: JobFilters = {};

function Field({ label, htmlFor, children }: { label: string; htmlFor?: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-[9rem] flex-1 flex-col gap-1">
      <Label htmlFor={htmlFor}>{label}</Label>
      {children}
    </div>
  );
}

export function JobFilters({
  initialFilters,
  onApply,
}: {
  initialFilters: JobFilters;
  onApply: (filters: JobFilters) => void;
}) {
  const [draft, setDraft] = useState<JobFilters>(initialFilters);
  const titleId = useId();

  const set = (key: Exclude<keyof JobFilters, "companies" | "region" | "workplaceType">) => (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) => {
    setDraft((prev) => ({ ...prev, [key]: e.target.value }));
  };

  const apply = () => onApply({ ...draft, title: draft.title?.trim() || undefined });

  const handleReset = () => {
    setDraft(EMPTY_FILTERS);
    onApply(EMPTY_FILTERS);
  };

  return (
    <Card className="flex flex-wrap items-end gap-3">
      <Field label="Job title" htmlFor={titleId}>
        <Input id={titleId} type="search" maxLength={255} value={draft.title ?? ""} onChange={set("title")}
          placeholder="e.g. AI Engineer" onKeyDown={(event) => {
            if (event.key === "Enter" && !event.nativeEvent.isComposing) apply();
          }} />
      </Field>
      <CompanyFilter selected={draft.companies ?? []} onChange={(companies) => setDraft((previous) => ({
        ...previous, companies, company: undefined,
      }))} />
      {draft.company && (
        <Button type="button" variant="outline" className="w-auto" aria-label={`Remove company filter: ${draft.company}`}
          onClick={() => setDraft((previous) => ({ ...previous, company: undefined }))}>
          Company: {draft.company} ×
        </Button>
      )}
      <Field label="Location">
        <Input value={draft.location ?? ""} onChange={set("location")} placeholder="e.g. Remote" />
      </Field>
      <WorkLocationFilters region={draft.region} workplaceType={draft.workplaceType}
        onChange={(filters) => setDraft((previous) => ({ ...previous, ...filters }))} />
      <Field label="Level">
        <Input value={draft.level ?? ""} onChange={set("level")} placeholder="e.g. Senior" />
      </Field>
      <Field label="Education">
        <Input value={draft.education ?? ""} onChange={set("education")} placeholder="e.g. Bachelor's" />
      </Field>
      <Field label="Min. years exp.">
        <Input type="number" min={0} value={draft.minYears ?? ""} onChange={set("minYears")} />
      </Field>
      <Field label="Min. salary (USD)">
        <Input type="number" min={0} step={1000} value={draft.minSalary ?? ""} onChange={set("minSalary")} />
      </Field>
      <Field label="Visa type">
        <Select value={draft.visaType ?? ""} onChange={set("visaType")}>
          {VISA_OPTIONS.map((option) => (
            <option key={option.value} value={option.value}>
              {option.label}
            </option>
          ))}
        </Select>
      </Field>
      <Field label="Posted after">
        <Input type="date" value={draft.postedAfter ?? ""} onChange={set("postedAfter")} />
      </Field>

      <div className="flex shrink-0 gap-2">
        <Button type="button" className="w-auto whitespace-nowrap" onClick={apply}>
          Apply filters
        </Button>
        <Button type="button" variant="outline" className="w-auto whitespace-nowrap" onClick={handleReset}>
          Reset
        </Button>
      </div>
    </Card>
  );
}

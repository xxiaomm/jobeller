import { useId } from "react";

import { Label } from "@/components/ui/label";
import { Select } from "@/components/ui/select";
import { REGION_OPTIONS, WORKPLACE_OPTIONS, type JobFilters } from "@/lib/api";

export function WorkLocationFilters({ region, workplaceType, onChange }: {
  region: JobFilters["region"];
  workplaceType: JobFilters["workplaceType"];
  onChange: (filters: Pick<JobFilters, "region" | "workplaceType">) => void;
}) {
  const id = useId();
  return (
    <>
      <div className="flex min-w-[9rem] flex-1 flex-col gap-1">
        <Label htmlFor={`${id}-region`}>Country or region</Label>
        <Select id={`${id}-region`} value={region ?? ""} onChange={(event) => onChange({
          region: REGION_OPTIONS.find((option) => option.value === event.target.value)?.value,
          workplaceType,
        })}>
          <option value="">Any</option>
          {REGION_OPTIONS.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
        </Select>
      </div>
      <div className="flex min-w-[9rem] flex-1 flex-col gap-1">
        <Label htmlFor={`${id}-workplace`}>Work arrangement</Label>
        <Select id={`${id}-workplace`} value={workplaceType ?? ""} onChange={(event) => onChange({
          region,
          workplaceType: WORKPLACE_OPTIONS.find((option) => option.value === event.target.value)?.value,
        })}>
          <option value="">Any</option>
          {WORKPLACE_OPTIONS.map(({ value, label }) => <option key={value} value={value}>{label}</option>)}
        </Select>
      </div>
    </>
  );
}

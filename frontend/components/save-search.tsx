"use client";

import Link from "next/link";
import { useId, useState, type FormEvent } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, createSavedSearch, REGION_OPTIONS, WORKPLACE_OPTIONS, type JobFilters, type SavedSearchFilters } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

export function SaveSearch({ filters, action = "Save search" }: { filters: JobFilters; action?: string }) {
  const { user, token, isLoading } = useAuth();
  const { title, company, companies, location, region, workplaceType, ...otherFilters } = filters;

  if (isLoading) return null;
  if (Object.values(otherFilters).some(Boolean)) {
    return <p className="text-sm text-neutral-600">Level, education, experience, salary, visa, and date filters cannot be saved yet.</p>;
  }
  if (!companies?.length && ![title, company, location, region, workplaceType].some((value) => value?.trim())) return null;
  if (!user || !token) {
    return <Link href="/login" className="self-start text-sm font-medium underline">
      {action === "Subscribe" ? "Log in to subscribe" : "Log in to save this search"}
    </Link>;
  }

  return <SaveSearchForm key={user.id} filters={{ title, company, companies, location, region, workplace_type: workplaceType }} token={token} action={action} />;
}

function SaveSearchForm({ filters, token, action }: { filters: SavedSearchFilters; token: string; action: string }) {
  const id = useId();
  const [name, setName] = useState(() => [
    filters.title, filters.company, filters.companies?.join(", "), filters.location,
    REGION_OPTIONS.find(({ value }) => value === filters.region)?.label,
    WORKPLACE_OPTIONS.find(({ value }) => value === filters.workplace_type)?.label,
  ].filter(Boolean).join(" · ").slice(0, 100));
  const [isOpen, setIsOpen] = useState(false);
  const [isSaving, setIsSaving] = useState(false);
  const [isSaved, setIsSaved] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setIsSaving(true);
    setError(null);
    try {
      await createSavedSearch({ name, filters }, token);
      setIsSaved(true);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save this search. Try again.");
    } finally {
      setIsSaving(false);
    }
  }

  if (isSaved) {
    return (
      <p role="status" className="text-sm text-neutral-700">
        Search saved. <Link href="/saved-searches" className="font-medium underline">Manage saved searches</Link>
      </p>
    );
  }
  if (!isOpen) {
    return <Button type="button" variant="outline" className="w-auto self-start" onClick={() => setIsOpen(true)}>{action}</Button>;
  }

  return (
    <form onSubmit={save} className="flex max-w-xl flex-col gap-2">
      <Label htmlFor={id}>Search name</Label>
      <div className="flex flex-wrap gap-2">
        <Input id={id} required maxLength={100} value={name} className="min-w-40 flex-1" autoFocus
          onChange={(event) => setName(event.target.value)} />
        <Button type="submit" className="w-auto" disabled={isSaving || !name.trim()}>
          {isSaving ? "Saving…" : "Save"}
        </Button>
        <Button type="button" variant="outline" className="w-auto" disabled={isSaving} onClick={() => setIsOpen(false)}>
          Cancel
        </Button>
      </div>
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    </form>
  );
}

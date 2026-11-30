"use client";

import Link from "next/link";
import { useEffect, useEffectEvent, useId, useState, type FormEvent } from "react";

import { CompanyFilter } from "@/components/company-filter";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { WorkLocationFilters } from "@/components/work-location-filters";
import {
  ApiError,
  deleteSavedSearch,
  fetchSavedSearches,
  filtersToSearchParams,
  REGION_OPTIONS,
  WORKPLACE_OPTIONS,
  updateSavedSearch,
  type SavedSearch,
  type SavedSearchFilters,
} from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

const FILTER_FIELDS = [
  { key: "title", label: "Job title" },
  { key: "company", label: "Company" },
  { key: "location", label: "Location" },
] as const;

export default function SavedSearchesPage() {
  const { user, token, isLoading } = useAuth();

  return (
    <main className="mx-auto flex w-full max-w-3xl flex-1 flex-col gap-5 p-6">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <h1 className="text-lg font-semibold text-neutral-900">Saved searches</h1>
        <Link href="/" className="text-sm font-medium underline">Browse jobs</Link>
      </div>
      {isLoading && <p role="status" className="text-sm text-neutral-600">Loading…</p>}
      {!isLoading && (!user || !token) && (
        <p className="text-sm text-neutral-600"><Link href="/login" className="font-medium underline">Log in</Link> to manage your saved searches.</p>
      )}
      {!isLoading && user && token && (
        <>
          <p className="text-sm text-neutral-600">Active searches email you when a new job matches.</p>
          <SavedSearchList key={user.id} token={token} />
        </>
      )}
    </main>
  );
}

function SavedSearchList({ token }: { token: string }) {
  const [attempt, setAttempt] = useState(0);
  const [searches, setSearches] = useState<SavedSearch[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const load = useEffectEvent(() => fetchSavedSearches(token));

  useEffect(() => {
    let cancelled = false;
    load().then(
      (result) => { if (!cancelled) setSearches(result); },
      (err) => {
        if (!cancelled) {
          setError(err instanceof ApiError ? err.message : "Could not load your saved searches.");
        }
      },
    );
    return () => { cancelled = true; };
  }, [attempt]);

  if (error) {
    return (
      <div className="flex items-center gap-3">
        <p role="alert" className="text-sm text-red-700">{error}</p>
        <Button type="button" variant="outline" className="w-auto" onClick={() => {
          setError(null);
          setAttempt((value) => value + 1);
        }}>Retry</Button>
      </div>
    );
  }
  if (!searches) return <p role="status" className="text-sm text-neutral-600">Loading saved searches…</p>;
  if (searches.length === 0) {
    return <p className="text-sm text-neutral-600">Apply a title, company, or location filter on the job board to save your first search.</p>;
  }

  return (
    <ul className="flex flex-col gap-4">
      {searches.map((search) => (
        <li key={search.id}>
          <SavedSearchCard
            search={search}
            token={token}
            onUpdate={(updated) => setSearches((items) => items?.map((item) => item.id === updated.id ? updated : item) ?? null)}
            onDelete={() => setSearches((items) => items?.filter((item) => item.id !== search.id) ?? null)}
          />
        </li>
      ))}
    </ul>
  );
}

function SavedSearchCard({ search, token, onUpdate, onDelete }: {
  search: SavedSearch;
  token: string;
  onUpdate: (search: SavedSearch) => void;
  onDelete: () => void;
}) {
  const [mode, setMode] = useState<"view" | "edit" | "delete">("view");
  const [isPending, setIsPending] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const matches = `/?${filtersToSearchParams({ ...search.filters, workplaceType: search.filters.workplace_type })}`;
  const region = REGION_OPTIONS.find(({ value }) => value === search.filters.region)?.label;
  const workplace = WORKPLACE_OPTIONS.find(({ value }) => value === search.filters.workplace_type)?.label;

  function show(nextMode: typeof mode) {
    setError(null);
    setMode(nextMode);
  }

  async function run(action: () => Promise<void>) {
    setIsPending(true);
    setError(null);
    try {
      await action();
      setMode("view");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not update this search. Try again.");
    } finally {
      setIsPending(false);
    }
  }

  return (
    <Card className="flex flex-col gap-4">
      <div className="flex items-start justify-between gap-4">
        <h2 className="break-words text-base font-semibold [overflow-wrap:anywhere]">{search.name}</h2>
        <span role="status" className="shrink-0 text-sm text-neutral-600">{search.is_enabled ? "Active" : "Paused"}</span>
      </div>
      {mode === "view" && (
        <>
          <dl className="flex flex-wrap gap-x-6 gap-y-2 text-sm">
            {FILTER_FIELDS.map(({ key, label }) => search.filters[key] && (
              <div key={key} className="min-w-0 [overflow-wrap:anywhere]">
                <dt className="text-neutral-600">{label}</dt>
                <dd>{search.filters[key]}</dd>
              </div>
            ))}
            {!!search.filters.companies?.length && (
              <div className="min-w-0 [overflow-wrap:anywhere]">
                <dt className="text-neutral-600">Companies</dt><dd>{search.filters.companies.join(", ")}</dd>
              </div>
            )}
            {region && <div><dt className="text-neutral-600">Country or region</dt><dd>{region}</dd></div>}
            {workplace && <div><dt className="text-neutral-600">Work arrangement</dt><dd>{workplace}</dd></div>}
          </dl>
          <div className="flex flex-wrap items-center gap-2">
            <Link href={matches} className="mr-2 text-sm font-medium underline">View matches</Link>
            <Button type="button" variant="outline" className="w-auto" disabled={isPending} onClick={() => show("edit")}>Edit</Button>
            <Button type="button" variant="outline" className="w-auto" disabled={isPending} onClick={() => run(async () => {
              onUpdate(await updateSavedSearch(search.id, { is_enabled: !search.is_enabled }, token));
            })}>{search.is_enabled ? "Pause" : "Resume"}</Button>
            <Button type="button" variant="outline" className="w-auto" disabled={isPending} onClick={() => show("delete")}>Delete</Button>
          </div>
        </>
      )}
      {mode === "edit" && (
        <EditSearchForm search={search} isPending={isPending} onCancel={() => show("view")}
          onSave={(name, filters) => run(async () => {
            onUpdate(await updateSavedSearch(search.id, { name, filters }, token));
          })} />
      )}
      {mode === "delete" && (
        <div className="flex flex-wrap items-center gap-2">
          <p className="mr-2 text-sm">Delete this saved search?</p>
          <Button type="button" className="w-auto" disabled={isPending} onClick={() => run(async () => {
            await deleteSavedSearch(search.id, token);
            onDelete();
          })}>{isPending ? "Deleting…" : "Delete search"}</Button>
          <Button type="button" variant="outline" className="w-auto" disabled={isPending} onClick={() => show("view")}>Cancel</Button>
        </div>
      )}
      {error && <p role="alert" className="text-sm text-red-700">{error}</p>}
    </Card>
  );
}

function EditSearchForm({ search, isPending, onCancel, onSave }: {
  search: SavedSearch;
  isPending: boolean;
  onCancel: () => void;
  onSave: (name: string, filters: SavedSearchFilters) => void;
}) {
  const id = useId();
  const [name, setName] = useState(search.name);
  const [filters, setFilters] = useState(search.filters);

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    onSave(name, filters);
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="flex flex-col gap-1">
          <Label htmlFor={`${id}-name`}>Search name</Label>
          <Input id={`${id}-name`} value={name} required autoFocus maxLength={100} onChange={(event) => setName(event.target.value)} />
        </div>
        {FILTER_FIELDS.filter(({ key }) => key !== "company" || filters.company !== undefined).map(({ key, label }) => (
          <div key={key} className="flex flex-col gap-1">
            <Label htmlFor={`${id}-${key}`}>{label}</Label>
            <Input id={`${id}-${key}`} value={filters[key] ?? ""} maxLength={255}
              onChange={(event) => setFilters({ ...filters, [key]: event.target.value })} />
          </div>
        ))}
        <CompanyFilter selected={filters.companies ?? []} onChange={(companies) => setFilters((previous) => ({
          ...previous, companies, company: undefined,
        }))} />
        <WorkLocationFilters region={filters.region} workplaceType={filters.workplace_type}
          onChange={({ region, workplaceType }) => setFilters((previous) => ({
            ...previous, region, workplace_type: workplaceType,
          }))} />
      </div>
      <div className="flex flex-wrap gap-2">
        <Button type="submit" className="w-auto" disabled={isPending || !name.trim() || (!filters.companies?.length && ![filters.title, filters.company, filters.location, filters.region, filters.workplace_type].some((value) => value?.trim()))}>
          {isPending ? "Saving…" : "Save changes"}
        </Button>
        <Button type="button" variant="outline" className="w-auto" disabled={isPending} onClick={onCancel}>Cancel</Button>
      </div>
    </form>
  );
}

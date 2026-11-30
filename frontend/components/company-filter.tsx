"use client";

import { useEffect, useId, useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { fetchCompanyOptions, type CompanyOption } from "@/lib/api";

const MAX_SELECTION = 20;

export function CompanyFilter({ selected, onChange }: {
  selected: string[];
  onChange: (companies: string[]) => void;
}) {
  const id = useId();
  const container = useRef<HTMLDivElement>(null);
  const trigger = useRef<HTMLButtonElement>(null);
  const [open, setOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    function closeOutside(event: PointerEvent) {
      if (event.target instanceof Node && !container.current?.contains(event.target)) setOpen(false);
    }
    document.addEventListener("pointerdown", closeOutside);
    return () => document.removeEventListener("pointerdown", closeOutside);
  }, [open]);

  function toggle(name: string) {
    const sameCompany = (value: string) => value.toLowerCase() === name.toLowerCase();
    if (selected.some(sameCompany)) onChange(selected.filter((value) => !sameCompany(value)));
    else if (selected.length < MAX_SELECTION) onChange([...selected, name]);
  }

  return (
    <div ref={container} className="relative flex min-w-[12rem] flex-1 flex-col gap-1" onKeyDown={(event) => {
      if (open && event.key === "Escape") {
        event.preventDefault();
        setOpen(false);
        trigger.current?.focus();
      }
    }}>
      <span id={`${id}-label`} className="text-sm font-medium">Companies</span>
      <button ref={trigger} type="button" aria-expanded={open} aria-controls={open ? id : undefined}
        aria-labelledby={`${id}-label ${id}-selection`}
        className="flex w-full items-center justify-between rounded-md border border-neutral-300 bg-white px-3 py-2 text-left text-sm hover:bg-neutral-50"
        onClick={() => setOpen(!open)}>
        <span id={`${id}-selection`}>{selected.length ? `${selected.length} selected` : "Any company"}</span>
        <span aria-hidden="true">▾</span>
      </button>
      {open && <CompanyOptions id={id} selected={selected} toggle={toggle} />}
      {selected.length > 0 && (
        <div className="flex flex-wrap gap-1">
          {selected.map((name) => (
            <Button key={name} type="button" variant="outline" className="h-auto w-auto whitespace-normal px-2 py-1 text-xs"
              aria-label={`Remove ${name}`} onClick={() => toggle(name)}>
              {name} ×
            </Button>
          ))}
          <button type="button" className="px-1 text-xs underline" onClick={() => onChange([])}>Clear all</button>
        </div>
      )}
    </div>
  );
}

function CompanyOptions({ id, selected, toggle }: {
  id: string;
  selected: string[];
  toggle: (name: string) => void;
}) {
  const [input, setInput] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [response, setResponse] = useState<{ query: string; attempt: number; options: CompanyOption[] | null }>();
  const query = input.trim();

  useEffect(() => {
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      fetchCompanyOptions(query, controller.signal).then(
        (options) => { if (!controller.signal.aborted) setResponse({ query, attempt, options }); },
        () => { if (!controller.signal.aborted) setResponse({ query, attempt, options: null }); },
      );
    }, query ? 200 : 0);
    return () => { window.clearTimeout(timer); controller.abort(); };
  }, [query, attempt]);

  const current = response?.query === query && response.attempt === attempt ? response : undefined;
  return (
    <div id={id} className="absolute inset-x-0 top-[3.85rem] z-20 flex w-full min-w-[14rem] flex-col gap-2 rounded-md border border-neutral-200 bg-white p-2 shadow-lg">
      <Input type="search" autoFocus aria-label="Search companies" placeholder="Search companies…" maxLength={255}
        value={input} onChange={(event) => setInput(event.target.value)} onKeyDown={(event) => {
          if (event.key === "Enter" && !event.nativeEvent.isComposing) event.preventDefault();
        }} />
      {!current && <p role="status" className="px-2 text-sm text-neutral-600">Loading companies…</p>}
      {current?.options === null && <button type="button" className="px-2 text-left text-sm underline"
        onClick={() => setAttempt((value) => value + 1)}>Could not load companies. Retry</button>}
      {current?.options?.length === 0 && <p role="status" className="px-2 text-sm text-neutral-600">No companies found.</p>}
      {selected.length >= MAX_SELECTION && <p className="px-2 text-xs text-neutral-600">Up to 20 companies per search.</p>}
      <div className="max-h-56 overflow-y-auto">
        {current?.options?.map(({ name, open_jobs }) => {
          const checked = selected.some((value) => value.toLowerCase() === name.toLowerCase());
          return (
            <label key={name} className="flex items-center gap-2 rounded px-2 py-1.5 text-sm hover:bg-neutral-50">
              <input type="checkbox" checked={checked} disabled={!checked && selected.length >= MAX_SELECTION}
                onChange={() => toggle(name)} />
              <span className="flex-1 break-words">{name}</span>
              <span className="text-xs text-neutral-500" aria-label={`${open_jobs} open jobs`}>{open_jobs}</span>
            </label>
          );
        })}
      </div>
    </div>
  );
}

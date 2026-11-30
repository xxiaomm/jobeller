const API_URL = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8001";

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export function isAuthenticationError(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || error.status === 403);
}

export type Job = {
  id: number;
  company: string;
  title: string;
  level: string | null;
  location: string | null;
  min_years_experience: number | null;
  max_years_experience: number | null;
  education: string | null;
  employment_type: string | null;
  salary_min: number | null;
  salary_max: number | null;
  visa_type: string | null;
  url: string;
  description: string | null;
  posted_at: string | null;
  is_active: boolean;
  source_suspended: boolean;
};

export const REGION_OPTIONS = [
  { value: "us", label: "United States" },
  { value: "ca", label: "Canada" },
  { value: "europe", label: "Europe" },
  { value: "cn", label: "China" },
] as const;

export const WORKPLACE_OPTIONS = [
  { value: "remote", label: "Remote" },
  { value: "hybrid", label: "Hybrid" },
  { value: "on-site", label: "On-site" },
] as const;

export type JobFilters = {
  title?: string;
  company?: string;
  companies?: string[];
  location?: string;
  region?: (typeof REGION_OPTIONS)[number]["value"];
  workplaceType?: (typeof WORKPLACE_OPTIONS)[number]["value"];
  level?: string;
  education?: string;
  minYears?: string;
  minSalary?: string;
  visaType?: string;
  postedAfter?: string;
};

export type JobList = {
  total: number;
  page: number;
  page_size: number;
  items: Job[];
};

export async function apiFetch(
  path: string,
  options: RequestInit & { token?: string | null } = {},
): Promise<Response> {
  const { token, headers, ...rest } = options;

  const response = await fetch(`${API_URL}${path}`, {
    ...rest,
    credentials: "include",
    headers: {
      ...headers,
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
  });

  if (!response.ok) {
    const body = await response.json().catch(() => null);
    const detail = body?.detail;
    const message = typeof detail === "string"
      ? detail
      : Array.isArray(detail)
        ? detail.map((error: { msg?: string }) => error.msg).filter(Boolean).join("; ")
        : "";
    throw new ApiError(
      message || `Request failed with status ${response.status}`,
      response.status,
    );
  }

  return response;
}

export function googleLoginUrl(): string {
  return `${API_URL}/api/auth/google/login`;
}

export async function startGoogleLink(token: string): Promise<string> {
  const response = await apiFetch("/api/auth/google/link", { method: "POST", token });
  const data = await response.json();
  return data.authorization_url;
}

const FILTER_PARAM_NAMES: Record<Exclude<keyof JobFilters, "companies">, string> = {
  title: "title",
  company: "company",
  location: "location",
  region: "region",
  workplaceType: "workplace_type",
  level: "level",
  education: "education",
  minYears: "min_years",
  minSalary: "min_salary",
  visaType: "visa_type",
  postedAfter: "posted_after",
};

export function filtersToSearchParams(filters: JobFilters): URLSearchParams {
  const query = new URLSearchParams();
  for (const key of Object.keys(FILTER_PARAM_NAMES) as (keyof typeof FILTER_PARAM_NAMES)[]) {
    const value = filters[key];
    if (value) query.set(FILTER_PARAM_NAMES[key], value);
  }
  for (const company of filters.companies ?? []) query.append("companies", company);
  return query;
}

export function filtersFromSearchParams(searchParams: URLSearchParams): JobFilters {
  const companies = searchParams.getAll("companies").map((name) => name.trim()).filter(Boolean);
  return {
    title: searchParams.get("title") ?? undefined,
    company: searchParams.get("company") ?? undefined,
    companies: companies.length ? companies : undefined,
    location: searchParams.get("location") ?? undefined,
    region: REGION_OPTIONS.find((option) => option.value === searchParams.get("region"))?.value,
    workplaceType: WORKPLACE_OPTIONS.find((option) => option.value === searchParams.get("workplace_type"))?.value,
    level: searchParams.get("level") ?? undefined,
    education: searchParams.get("education") ?? undefined,
    minYears: searchParams.get("min_years") ?? undefined,
    minSalary: searchParams.get("min_salary") ?? undefined,
    visaType: searchParams.get("visa_type") ?? undefined,
    postedAfter: searchParams.get("posted_after") ?? undefined,
  };
}

export function pageFromSearchParams(searchParams: URLSearchParams): number {
  const page = Number(searchParams.get("page"));
  return Number.isInteger(page) && page > 0 ? page : 1;
}

export async function fetchJobs(params: {
  page: number;
  pageSize: number;
  filters?: JobFilters;
}): Promise<JobList> {
  const query = filtersToSearchParams(params.filters ?? {});
  query.set("page", String(params.page));
  query.set("page_size", String(params.pageSize));
  const response = await apiFetch(`/api/jobs?${query}`);
  return response.json();
}

export async function fetchJob(id: string | number): Promise<Job> {
  const response = await apiFetch(`/api/jobs/${id}`);
  return response.json();
}

export type CompanySummary = {
  name: string;
  open_jobs: number;
  last_synced_at: string | null;
};

export async function fetchCompanies(): Promise<CompanySummary[]> {
  const response = await apiFetch("/api/companies");
  return response.json();
}

export type CompanyOption = { name: string; open_jobs: number };

export async function fetchCompanyOptions(query: string, signal?: AbortSignal): Promise<CompanyOption[]> {
  const params = new URLSearchParams({ q: query });
  const response = await apiFetch(`/api/companies/options?${params}`, { signal });
  return response.json();
}

export type FavoriteStatus = {
  job_id: number;
  favorited: boolean;
};

export async function fetchFavoriteJobs(token: string): Promise<Job[]> {
  const response = await apiFetch("/api/favorites", { token });
  return response.json();
}

export async function addFavorite(jobId: number, token: string): Promise<FavoriteStatus> {
  const response = await apiFetch(`/api/favorites/${jobId}`, { method: "POST", token });
  return response.json();
}

export async function removeFavorite(jobId: number, token: string): Promise<void> {
  await apiFetch(`/api/favorites/${jobId}`, { method: "DELETE", token });
}

export type SavedSearchFilters = Pick<JobFilters, "title" | "company" | "companies" | "location" | "region"> & {
  workplace_type?: JobFilters["workplaceType"];
};

export type SavedSearch = {
  id: number;
  name: string;
  filters: SavedSearchFilters;
  is_enabled: boolean;
};

type SavedSearchInput = Pick<SavedSearch, "name" | "filters">;

export async function fetchSavedSearches(token: string): Promise<SavedSearch[]> {
  const response = await apiFetch("/api/saved-searches", { token });
  return response.json();
}

export async function createSavedSearch(input: SavedSearchInput, token: string): Promise<SavedSearch> {
  const response = await apiFetch("/api/saved-searches", {
    method: "POST",
    token,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return response.json();
}

export async function updateSavedSearch(
  id: number,
  input: Partial<Pick<SavedSearch, "name" | "filters" | "is_enabled">>,
  token: string,
): Promise<SavedSearch> {
  const response = await apiFetch(`/api/saved-searches/${id}`, {
    method: "PATCH",
    token,
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(input),
  });
  return response.json();
}

export async function deleteSavedSearch(id: number, token: string): Promise<void> {
  await apiFetch(`/api/saved-searches/${id}`, { method: "DELETE", token });
}

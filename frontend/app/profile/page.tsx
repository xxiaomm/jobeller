"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";

import { Card } from "@/components/ui/card";
import { ApiError, startGoogleLink } from "@/lib/api";
import { useAuth } from "@/lib/auth-context";

export default function ProfilePage() {
  const router = useRouter();
  const { user, token, isLoading, logout } = useAuth();
  const [linkError, setLinkError] = useState<string | null>(null);
  const [isLinking, setIsLinking] = useState(false);

  useEffect(() => {
    if (isLoading) return;
    if (!user) router.push("/login");
  }, [isLoading, user, router]);

  if (isLoading || !user) {
    return (
      <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col gap-6 p-6">
        <p className="text-sm text-neutral-500">Loading…</p>
      </main>
    );
  }

  const memberSince = new Date(user.created_at).toLocaleDateString(undefined, {
    year: "numeric",
    month: "long",
    day: "numeric",
  });

  async function handleLinkGoogle() {
    if (!token) return;
    setLinkError(null);
    setIsLinking(true);
    try {
      window.location.href = await startGoogleLink(token);
    } catch (err) {
      setLinkError(err instanceof ApiError ? err.message : "Something went wrong");
      setIsLinking(false);
    }
  }

  const signInMethod = user.google_linked
    ? user.password_enabled
      ? "Email & password + Google"
      : "Google"
    : "Email & password";

  return (
    <main className="mx-auto flex w-full max-w-2xl flex-1 flex-col gap-6 p-6">
      <h1 className="text-lg font-semibold text-neutral-900">Profile</h1>

      <Card className="flex flex-col gap-4">
        <Field label="Name" value={user.full_name ?? "—"} />
        <Field label="Email" value={user.email} />
        <Field label="Sign-in method" value={signInMethod} />
        <Field label="Email status" value={user.email_verified ? "Verified" : "Not verified"} />
        <Field label="Member since" value={memberSince} />

        {!user.google_linked && (
          <button
            type="button"
            disabled={isLinking}
            onClick={handleLinkGoogle}
            className="self-start rounded-md border border-neutral-300 px-4 py-2 text-sm font-medium text-neutral-900 hover:bg-neutral-50 disabled:opacity-50"
          >
            {isLinking ? "Connecting…" : "Link Google account"}
          </button>
        )}
        {linkError && <p className="text-sm text-red-600">{linkError}</p>}

        <button
          type="button"
          onClick={logout}
          className="mt-2 self-start rounded-md border border-neutral-300 px-4 py-2 text-sm font-medium text-neutral-900 hover:bg-neutral-50"
        >
          Log out
        </button>
      </Card>
    </main>
  );
}

function Field({ label, value }: { label: string; value: string }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-xs text-neutral-400">{label}</span>
      <span className="text-sm text-neutral-900">{value}</span>
    </div>
  );
}

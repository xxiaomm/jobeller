"use client";

import Link from "next/link";
import { useRouter } from "next/navigation";
import { type FormEvent, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, apiFetch } from "@/lib/api";
import { isValidNewPassword, PASSWORD_REQUIREMENTS } from "@/lib/password";

export default function VerifyEmailPage() {
  const router = useRouter();
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  async function handleSubmit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const token = new URLSearchParams(window.location.hash.slice(1)).get("token");
    if (!token || !isValidNewPassword(password)) {
      setError(token ? PASSWORD_REQUIREMENTS : "Open the verification link from your email.");
      return;
    }

    setError(null);
    setSubmitting(true);
    try {
      await apiFetch("/api/auth/verify-email", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token, password }),
      });
      router.replace("/login?verified=1");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not verify your email. Try again.");
      setSubmitting(false);
    }
  }

  return (
    <main className="flex flex-1 items-center justify-center p-6">
      <Card className="max-w-sm">
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <h1 className="text-lg font-semibold">Verify email and set password</h1>
          <div className="flex flex-col gap-1.5">
            <Label htmlFor="new-password">New password</Label>
            <Input
              id="new-password"
              type="password"
              required
              autoComplete="new-password"
              aria-describedby="password-requirements"
              value={password}
              onChange={(event) => setPassword(event.target.value)}
            />
            <p id="password-requirements" className="text-xs text-neutral-500">
              {PASSWORD_REQUIREMENTS}
            </p>
          </div>
          {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
          <Button type="submit" disabled={submitting}>
            {submitting ? "Verifying…" : "Verify and set password"}
          </Button>
          <Link href="/login" className="text-sm underline">Log in or request a new link</Link>
        </form>
      </Card>
    </main>
  );
}

"use client";

import Link from "next/link";
import { FormEvent, useState } from "react";

import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { ApiError, apiFetch } from "@/lib/api";
import { isValidNewPassword, PASSWORD_REQUIREMENTS } from "@/lib/password";

export default function SignupPage() {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [fullName, setFullName] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [success, setSuccess] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);
  const [passwordTouched, setPasswordTouched] = useState(false);
  const passwordInvalid = passwordTouched && !isValidNewPassword(password);

  async function handleSubmit(event: FormEvent) {
    event.preventDefault();
    setError(null);
    setPasswordTouched(true);
    if (!isValidNewPassword(password)) {
      return;
    }
    setIsSubmitting(true);

    try {
      const response = await apiFetch("/api/auth/signup", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email,
          password,
          full_name: fullName || null,
        }),
      });
      const data = await response.json();
      setSuccess(data.message);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Something went wrong");
    } finally {
      setIsSubmitting(false);
    }
  }

  return (
    <main className="flex flex-1 items-center justify-center p-6">
      <Card className="max-w-sm">
        <form onSubmit={handleSubmit} className="flex flex-col gap-4">
          <h1 className="text-lg font-semibold text-neutral-900">Sign up</h1>

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="fullName">Full name</Label>
            <Input
              id="fullName"
              value={fullName}
              onChange={(e) => setFullName(e.target.value)}
            />
          </div>

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="email">Email</Label>
            <Input
              id="email"
              type="email"
              required
              value={email}
              onChange={(e) => setEmail(e.target.value)}
            />
          </div>

          <div className="flex flex-col gap-1.5">
            <Label htmlFor="password">Password</Label>
            <Input
              id="password"
              type="password"
              required
              autoComplete="new-password"
              aria-describedby="password-requirements"
              aria-invalid={passwordInvalid}
              onBlur={() => setPasswordTouched(true)}
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
            <p
              id="password-requirements"
              className={`text-xs ${passwordInvalid ? "text-red-600" : "text-neutral-500"}`}
              aria-live="polite"
            >
              {PASSWORD_REQUIREMENTS}
            </p>
          </div>

          {error && <p role="alert" className="text-sm text-red-600">{error}</p>}
          {success && <p className="text-sm text-green-700">{success}</p>}

          <Button type="submit" disabled={isSubmitting || success !== null}>
            {isSubmitting ? "Signing up…" : "Sign up"}
          </Button>

          <p className="text-center text-sm text-neutral-500">
            Already have an account?{" "}
            <Link href="/login" className="font-medium text-neutral-900">
              Log in
            </Link>
          </p>
        </form>
      </Card>
    </main>
  );
}

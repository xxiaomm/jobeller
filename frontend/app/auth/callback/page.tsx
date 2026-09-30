"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { useAuth } from "@/lib/auth-context";

export default function AuthCallbackPage() {
  const router = useRouter();
  const { user, isLoading, refreshSession } = useAuth();

  useEffect(() => {
    void refreshSession();
  }, [refreshSession]);

  useEffect(() => {
    if (user) router.replace("/");
    else if (!isLoading) router.replace("/login");
  }, [isLoading, router, user]);

  return (
    <main className="flex flex-1 items-center justify-center p-6">
      <p className="text-sm text-neutral-500">Signing you in…</p>
    </main>
  );
}

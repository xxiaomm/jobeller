"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { useAuth } from "@/lib/auth-context";

export default function AuthCallbackPage() {
  const router = useRouter();
  const { refreshSession } = useAuth();

  useEffect(() => {
    void refreshSession().then((authenticated) => {
      router.replace(authenticated ? "/" : "/login");
    });
  }, [refreshSession, router]);

  return (
    <main className="flex flex-1 items-center justify-center p-6">
      <p className="text-sm text-neutral-500">Signing you in…</p>
    </main>
  );
}

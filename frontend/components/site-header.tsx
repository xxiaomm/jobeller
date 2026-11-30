"use client";

import Link from "next/link";

import { useAuth } from "@/lib/auth-context";

export function SiteHeader() {
  const { user, isLoading, logout } = useAuth();

  return (
    <header className="flex flex-wrap items-center justify-between gap-x-6 gap-y-2 border-b border-neutral-200 px-6 py-4">
      <Link href="/" className="text-sm font-semibold text-neutral-900">
        Jobell
      </Link>

      <nav aria-label="Main navigation" className="flex flex-wrap items-center gap-x-4 gap-y-2 text-sm">
        <Link href="/companies" className="text-neutral-500 hover:text-neutral-900">Companies</Link>
        {!isLoading && (user ? (
            <>
              <Link href="/favorites" className="text-neutral-500 hover:text-neutral-900">
                Favorites
              </Link>
              <Link href="/saved-searches" className="text-neutral-500 hover:text-neutral-900">
                Saved searches
              </Link>
              <Link href="/profile" className="text-neutral-500 hover:text-neutral-900">
                {user.full_name ?? user.email}
              </Link>
              <button
                type="button"
                onClick={logout}
                className="font-medium text-neutral-900 hover:underline"
              >
                Log out
              </button>
            </>
          ) : (
            <>
              <Link href="/login" className="text-neutral-500 hover:text-neutral-900">
                Log in
              </Link>
              <Link href="/signup" className="font-medium text-neutral-900 hover:underline">
                Sign up
              </Link>
            </>
        ))}
      </nav>
    </header>
  );
}

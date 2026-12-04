"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useSyncExternalStore } from "react";
import { clearTokens, getRole } from "../lib/api";

const NAV_SECTIONS = [
  {
    label: "Main",
    links: [
      { href: "/dashboard", label: "Dashboard" },
      { href: "/", label: "Projects" },
      { href: "/projects/new", label: "New Project" },
      { href: "/approvals", label: "Approvals", ownerOnly: true },
    ],
  },
  {
    label: "System",
    links: [
      { href: "/agents", label: "Agents" },
      { href: "/errors", label: "Errors" },
      { href: "/settings", label: "Settings" },
    ],
  },
];

function subscribeToAuth(callback: () => void) {
  window.addEventListener("storage", callback);
  return () => window.removeEventListener("storage", callback);
}

export function Nav() {
  const pathname = usePathname();
  const router = useRouter();
  const loggedIn = useSyncExternalStore(
    subscribeToAuth,
    () => Boolean(localStorage.getItem("access_token")),
    () => false,
  );
  const role = useSyncExternalStore(subscribeToAuth, getRole, () => null);
  // pathname is read so navigation re-renders auth-aware links after login.
  void pathname;

  function logout() {
    clearTokens();
    window.dispatchEvent(new StorageEvent("storage", { key: "access_token" }));
    router.push("/login");
  }

  return (
    <nav className="sticky top-0 z-50 bg-slate-900/95 backdrop-blur border-b border-slate-700/50">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center h-14">
          {/* Logo */}
          <Link href="/" className="flex items-center gap-2 mr-8">
            <span className="text-lg font-bold text-slate-100">Davance</span>
            <span className="text-lg font-bold text-blue-500">Resolve</span>
          </Link>

          {/* Nav links */}
          {loggedIn && (
            <div className="hidden md:flex items-center gap-1">
              {NAV_SECTIONS.map((section) =>
                section.links
                  .filter((l) => !l.ownerOnly || role === "owner")
                  .map((l) => {
                    const active = pathname === l.href || (l.href !== "/" && pathname.startsWith(l.href));
                    return (
                      <Link
                        key={l.href}
                        href={l.href}
                        className={`px-3 py-1.5 rounded-lg text-sm transition-colors ${
                          active
                            ? "bg-blue-600/20 text-blue-300"
                            : "text-slate-400 hover:text-slate-200 hover:bg-slate-800"
                        }`}
                      >
                        {l.label}
                      </Link>
                    );
                  })
              )}
            </div>
          )}

          {/* Right side */}
          <div className="ml-auto flex items-center gap-3">
            {loggedIn && role && (
              <span className="text-xs text-slate-500 hidden sm:inline">
                {role === "owner" ? "👑 Owner" : role === "editor" ? "✏️ Editor" : "👁️ Viewer"}
              </span>
            )}
            {loggedIn ? (
              <button
                onClick={logout}
                className="text-sm text-slate-400 hover:text-slate-200 transition-colors"
              >
                Logout
              </button>
            ) : (
              <Link href="/login" className="text-sm text-blue-400 hover:text-blue-300 transition-colors">
                Login
              </Link>
            )}
          </div>
        </div>

        {/* Mobile nav */}
        {loggedIn && (
          <div className="md:hidden flex items-center gap-1 pb-2 overflow-x-auto">
            {NAV_SECTIONS.flatMap((s) => s.links)
              .filter((l) => !l.ownerOnly || role === "owner")
              .map((l) => (
                <Link
                  key={l.href}
                  href={l.href}
                  className={`px-2 py-1 rounded text-xs whitespace-nowrap ${
                    pathname === l.href ? "bg-blue-600/20 text-blue-300" : "text-slate-400"
                  }`}
                >
                  {l.label}
                </Link>
              ))}
          </div>
        )}
      </div>
    </nav>
  );
}

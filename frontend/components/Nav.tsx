"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";
import { logout, refreshSession } from "../lib/api";
import { useSession } from "../lib/workflow";

const LINKS = [
  { href: "/dashboard", label: "Dashboard" },
  { href: "/", label: "Projects" },
  { href: "/approvals", label: "Approvals", ownerOnly: true },
  { href: "/tasks", label: "Tasks" },
  { href: "/library", label: "Library" },
  { href: "/agents", label: "Agents" },
  { href: "/costs", label: "Costs" },
  { href: "/errors", label: "Errors" },
  { href: "/settings", label: "Settings" },
];

const ROLE_LABEL: Record<string, string> = { owner: "Owner", editor: "Editor", viewer: "Viewer" };

export function Nav() {
  const pathname = usePathname();
  const router = useRouter();
  const session = useSession();
  const signedIn = session.status === "signed-in";

  useEffect(() => {
    if (session.status === "unknown") void refreshSession();
    if (session.status === "signed-out" && pathname !== "/login") router.replace("/login");
  }, [session.status, pathname, router]);

  async function signOut() {
    await logout();
    router.push("/login");
  }

  const links = LINKS.filter((l) => !l.ownerOnly || session.role === "owner");
  const isActive = (href: string) => pathname === href || (href !== "/" && pathname.startsWith(href));

  return (
    <nav className="sticky top-0 z-50 bg-slate-900/95 backdrop-blur border-b border-slate-700/50">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center h-14">
          <Link href="/" className="flex items-center gap-2 mr-8">
            <span className="text-lg font-bold text-slate-100">Davance</span>
            <span className="text-lg font-bold text-blue-500">Resolve</span>
          </Link>
          {signedIn && (
            <div className="hidden md:flex items-center gap-1">
              {links.map((l) => (
                <Link
                  key={l.href}
                  href={l.href}
                  aria-current={isActive(l.href) ? "page" : undefined}
                  className={`px-3 py-1.5 rounded-lg text-sm transition-colors ${
                    isActive(l.href) ? "bg-blue-600/20 text-blue-300" : "text-slate-400 hover:text-slate-200 hover:bg-slate-800"
                  }`}
                >
                  {l.label}
                </Link>
              ))}
            </div>
          )}
          <div className="ml-auto flex items-center gap-3">
            {signedIn && session.role && (
              <span className="text-xs text-slate-400 hidden sm:inline">{ROLE_LABEL[session.role] || session.role}</span>
            )}
            {signedIn ? (
              <button onClick={signOut} className="text-sm text-slate-400 hover:text-slate-200 transition-colors">
                Sign out
              </button>
            ) : (
              pathname !== "/login" && (
                <Link href="/login" className="text-sm text-blue-400 hover:text-blue-300 transition-colors">
                  Sign in
                </Link>
              )
            )}
          </div>
        </div>
        {signedIn && (
          <div className="md:hidden flex items-center gap-1 pb-2 overflow-x-auto">
            {links.map((l) => (
              <Link
                key={l.href}
                href={l.href}
                aria-current={isActive(l.href) ? "page" : undefined}
                className={`px-2 py-1 rounded text-xs whitespace-nowrap ${isActive(l.href) ? "bg-blue-600/20 text-blue-300" : "text-slate-400"}`}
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

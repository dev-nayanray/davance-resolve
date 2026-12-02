"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { clearTokens, getRole, getToken } from "../lib/api";

const NAV_LINKS = [
  { href: "/", label: "Projects" },
  { href: "/approvals", label: "Approvals", ownerOnly: true },
  { href: "/errors", label: "Errors" },
  { href: "/agents", label: "Agents" },
];

export function Nav() {
  const [loggedIn, setLoggedIn] = useState(false);
  const [role, setRole] = useState<string | null>(null);

  useEffect(() => {
    setLoggedIn(!!getToken());
    setRole(getRole());
  }, []);

  function logout() {
    clearTokens();
    setLoggedIn(false);
    setRole(null);
    window.location.href = "/login";
  }

  return (
    <nav
      style={{
        borderBottom: "1px solid var(--border)",
        padding: "0.75rem 1.5rem",
        display: "flex",
        alignItems: "center",
        gap: "1.5rem",
      }}
    >
      <Link
        href="/"
        style={{ fontWeight: 700, fontSize: "1rem", color: "var(--foreground)" }}
      >
        Davance <span style={{ color: "var(--accent)" }}>Resolve</span>
      </Link>
      {loggedIn &&
        NAV_LINKS.filter((l) => !l.ownerOnly || role === "owner").map((l) => (
          <Link key={l.href} href={l.href} style={{ fontSize: "0.875rem", color: "var(--muted)" }}>
            {l.label}
          </Link>
        ))}
      <div style={{ marginLeft: "auto", display: "flex", gap: "0.75rem", alignItems: "center" }}>
        {loggedIn && role && (
          <span style={{ fontSize: "0.75rem", color: "var(--muted)" }}>role: {role}</span>
        )}
        {loggedIn ? (
          <button className="btn" onClick={logout} style={{ padding: "0.25rem 0.75rem", fontSize: "0.8rem" }}>
            Logout
          </button>
        ) : (
          <Link href="/login" className="btn btn-primary" style={{ padding: "0.25rem 0.75rem", fontSize: "0.8rem" }}>
            Login
          </Link>
        )}
      </div>
    </nav>
  );
}

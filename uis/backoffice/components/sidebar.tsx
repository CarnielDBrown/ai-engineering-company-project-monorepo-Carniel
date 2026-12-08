"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect, useState } from "react";
import type { MouseEvent } from "react";
import { priorities, workspaceNav } from "@/lib/workspace-data";
import { clearToken } from "@/lib/auth";

export function Sidebar() {
  const router = useRouter();
  const pathname = usePathname();
  const isHomePage = pathname === "/";
  const [activeSection, setActiveSection] = useState("overview");

  useEffect(() => {
    if (!isHomePage) return;
    const updateActiveSection = () => setActiveSection(window.location.hash.slice(1) || "overview");
    updateActiveSection();
    window.addEventListener("hashchange", updateActiveSection);
    return () => window.removeEventListener("hashchange", updateActiveSection);
  }, [isHomePage]);

  const isRouteActive = (href: string) => {
    const targetPath = href.split("#")[0];
    return targetPath !== "" && targetPath !== "/"
      && (pathname === targetPath || pathname.startsWith(`${targetPath}/`));
  };

  const openPublicWebsite = (event: MouseEvent<HTMLAnchorElement>) => {
    event.preventDefault();
    if (process.env.NEXT_PUBLIC_WEBSITE_URL) {
      window.location.assign(process.env.NEXT_PUBLIC_WEBSITE_URL);
      return;
    }

    const publicWebsite = new URL(window.location.origin);
    if (publicWebsite.hostname.includes("-3002.")) {
      publicWebsite.hostname = publicWebsite.hostname.replace("-3002.", "-3001.");
    } else if (publicWebsite.hostname === "localhost" || publicWebsite.hostname === "127.0.0.1") {
      publicWebsite.port = "3001";
    }
    window.location.assign(publicWebsite.origin);
  };

  return (
    <aside className="sidebar">
      <Link className="brand" href="/" aria-label="HealthCore Digital home">
        <span className="brand-mark" aria-hidden="true">
          +
        </span>
        <span>
          <strong>HealthCore</strong>
          <small>Digital workspace</small>
        </span>
      </Link>
      <div className="sidebar-section">
        <p className="sidebar-label">Revenue Cycle</p>
        <nav className="side-nav" aria-label="Revenue Cycle navigation">
          <Link href="/rfp-intake" className={`incident-nav-link${isRouteActive("/rfp-intake") ? " active" : ""}`} aria-current={isRouteActive("/rfp-intake") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">▧</span>
            RFP intake
          </Link>
        </nav>
      </div>
      <div className="sidebar-section">
        <p className="sidebar-label">Patient experience</p>
        <nav className="side-nav" aria-label="Patient experience navigation">
          <Link href="/incidents" className={`incident-nav-link${isRouteActive("/incidents") ? " active" : ""}`} aria-current={isRouteActive("/incidents") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">
              ▤
            </span>
            Incident analysis
          </Link>
          <Link href="/incident-manager" className={`incident-nav-link${isRouteActive("/incident-manager") ? " active" : ""}`} aria-current={isRouteActive("/incident-manager") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">
              ▣
            </span>
            Incident manager
          </Link>
          <Link href="/operations" className={`incident-nav-link${isRouteActive("/operations") ? " active" : ""}`} aria-current={isRouteActive("/operations") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">
              ▥
            </span>
            Operations metrics
          </Link>
          <Link href="/suppliers" className={`incident-nav-link${isRouteActive("/suppliers") ? " active" : ""}`} aria-current={isRouteActive("/suppliers") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">
              ▦
            </span>
            Supplier directory
          </Link>
          <Link href="/supplier-contracts" className={`incident-nav-link${isRouteActive("/supplier-contracts") ? " active" : ""}`} aria-current={isRouteActive("/supplier-contracts") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">▣</span>
            Supplier contracts
          </Link>
          <Link href="/inventory" className={`incident-nav-link${isRouteActive("/inventory") ? " active" : ""}`} aria-current={isRouteActive("/inventory") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">
              ▤
            </span>
            Medical inventory
          </Link>
          <Link href="/telemetry" className={`incident-nav-link${isRouteActive("/telemetry") ? " active" : ""}`} aria-current={isRouteActive("/telemetry") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">
              ▥
            </span>
            Telemetry report
          </Link>
          <Link href="/reporting" className={`incident-nav-link${isRouteActive("/reporting") ? " active" : ""}`} aria-current={isRouteActive("/reporting") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">
              ▥
            </span>
            Supply reporting
          </Link>
          <Link href="/knowledge" className={`incident-nav-link${isRouteActive("/knowledge") ? " active" : ""}`} aria-current={isRouteActive("/knowledge") ? "page" : undefined}>
            <span className="nav-icon" aria-hidden="true">
              ⌕
            </span>
            Policy assistant
          </Link>
        </nav>
      </div>
      {workspaceNav.map((section) => (
        <div className="sidebar-section" key={section.label}>
          <p className="sidebar-label">{section.label}</p>
          {section.label === "Workspace" && (
            <nav className="side-nav" aria-label="Public website navigation">
              <a className="incident-nav-link" href={process.env.NEXT_PUBLIC_WEBSITE_URL || "http://localhost:3001"} onClick={openPublicWebsite}>
                <span className="nav-icon" aria-hidden="true">⌂</span>
                Home
              </a>
            </nav>
          )}
          <nav className="side-nav" aria-label={section.ariaLabel}>
            {section.links.map((link) => (
              <Link
                key={link.id}
                href={`/#${link.id}`}
                className={isHomePage && activeSection === link.id ? "active" : undefined}
                aria-current={isHomePage && activeSection === link.id ? "location" : undefined}
                onClick={() => setActiveSection(link.id)}
              >
                <span className="nav-icon" aria-hidden="true">
                  {link.icon}
                </span>
                {link.label}
                {link.showPriorityCount && <b>{priorities.length}</b>}
              </Link>
            ))}
          </nav>
        </div>
      ))}
      <div className="sidebar-bottom">
        <div className="sidebar-account">
          <Link href="/account/profile">Profile</Link>
          <Link href="/account/change-password">Password</Link>
          <button
            type="button"
            onClick={() => {
              clearToken();
              router.push("/login");
            }}
          >
            Sign out
          </button>
        </div>
        <div className="compliance-note">
          <span aria-hidden="true">✓</span>
          <div>
            <strong>Privacy first</strong>
            <small>HIPAA · UK GDPR</small>
          </div>
        </div>
        <p className="sidebar-foot">
          HealthCore Digital
          <br />
          <span>Internal operations</span>
        </p>
      </div>
    </aside>
  );
}

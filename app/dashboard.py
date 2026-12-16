import html
import json
from typing import Dict, List, Optional
from urllib.parse import parse_qs, urlsplit
from fastapi import APIRouter, Depends, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from sqlalchemy.orm import Session

from app.auth import require_dashboard_auth
from app.database import get_db
from app.db_service import (
    get_recent_reviews, get_recent_jobs, get_review, get_findings_for_review, count_findings_by_review,
    get_pr_files_for_review, get_conflict_resolutions, get_active_resolve_job, get_pr_installation_id,
    parse_conflict_analysis,
)
from app.github_integration import get_installation_id_for_repo
from app.job_queue import enqueue_review
from app.review_service import DASHBOARD_RESOLVE_MODES
from app.schemas import SEVERITY_ORDER, SEVERITY_ICON  # noqa: F401

router = APIRouter(dependencies=[Depends(require_dashboard_auth)])

# Minimal crisp inline SVG icons (14px-18px, stroke 1.75) for mature SaaS polish
_ICO_BRAND = (
    "<svg viewBox='0 0 24 24' width='16' height='16' fill='none' stroke='currentColor' "
    "stroke-width='2.1' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='6' cy='6' r='2.5'/><circle cx='18' cy='18' r='2.5'/>"
    "<path d='M6 8.5v9.5M18 15.5V10a4 4 0 0 0-4-4h-2.5'/><path d='m13.5 3.5-2.5 2.5 2.5 2.5'/></svg>"
)
_ICO_SEARCH = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='11' cy='11' r='7'/><path d='m20 20-3.5-3.5'/></svg>"
)
_ICO_REVIEWS = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'/>"
    "<path d='M14 2v6h6M9 13h6M9 17h4'/></svg>"
)
_ICO_SHIELD = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z'/>"
    "<path d='M12 8v4M12 16h.01'/></svg>"
)
_ICO_CONFLICT = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='18' cy='18' r='3'/><circle cx='6' cy='6' r='3'/>"
    "<path d='M6 21V9a9 9 0 0 0 9 9'/><path d='M13 6h5v5'/></svg>"
)
_ICO_CLOCK = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='9'/><path d='M12 7v5l3 2'/></svg>"
)
_ICO_EXT = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M7 17 17 7M8 7h9v9'/></svg>"
)
_ICO_BACK = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M19 12H5M12 19l-7-7 7-7'/></svg>"
)
_ICO_CHEVRON = (
    "<svg class='chev' viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='m9 18 6-6-6-6'/></svg>"
)
_ICO_ALERT = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'/>"
    "<path d='M12 9v4M12 17h.01'/></svg>"
)
_ICO_CHECK = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='2.1' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='9'/><path d='m9 12 2 2 4-4'/></svg>"
)
_ICO_INFO = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='9'/><path d='M12 16v-4M12 8h.01'/></svg>"
)
_ICO_SPARK = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z'/></svg>"
)
_ICO_LOCK = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='4' y='11' width='16' height='10' rx='2'/><path d='M8 11V7a4 4 0 0 1 8 0v4'/></svg>"
)
_ICO_FILE = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'/><path d='M14 2v6h6'/></svg>"
)
_ICO_SUN = (
    "<svg class='ico-sun' viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='4'/>"
    "<path d='M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41'/></svg>"
)
_ICO_MOON = (
    "<svg class='ico-moon' viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z'/></svg>"
)
_ICO_COPY = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='9' y='9' width='13' height='13' rx='2'/><path d='M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1'/></svg>"
)
_ICO_REFRESH = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M21 12a9 9 0 1 1-2.64-6.36L21 8'/><path d='M21 3v5h-5'/></svg>"
)

CSS = """
:root {
  color-scheme: light;
  --site: #f8f9fc;
  --bg: #ffffff;
  --card: #ffffff;
  --surface-subtle: #f6f8fc;
  --surface-hover: #f5f8ff;
  --fg: #0c0d12;
  --muted: #646b7a;
  --muted-soft: #858d9e;
  --primary: #1062d4;
  --primary-hover: #0a4eb0;
  --primary-bright: #1677f2;
  --primary-fg: #ffffff;
  --blue-wash: #eef4ff;
  --blue-wash-2: #dce8fe;
  --border: #e3eaf6;
  --border-strong: #cfd9ec;
  --ring: rgba(16, 98, 212, 0.22);
  --ink-btn: #0c0d12;
  --ink-btn-hover: #1d212c;
  --ink-btn-fg: #ffffff;
  --code-bg: #f4f7fc;
  --code-border: #e3eaf6;
  --code-fg: #1e293b;
  --success: #16794b;
  --success-bg: #ecfdf5;
  --success-border: #bbf7d0;
  --destructive: #c42b1c;
  --destructive-bg: #fef2f2;
  --destructive-border: #fecaca;
  --high: #b53a08;
  --high-bg: #fff7ed;
  --high-border: #fed7aa;
  --warning: #a14908;
  --warning-bg: #fffbeb;
  --warning-border: #fde68a;
  --conflict: #be123c;
  --conflict-bg: #fff1f2;
  --conflict-border: #fecdd3;
  --info: #475569;
  --info-bg: #f1f5f9;
  --info-border: #e2e8f0;
  --nav-bg: rgba(255, 255, 255, 0.84);
  --nav-border: rgba(12, 13, 18, 0.08);
  --surface-shadow: 0 0 0 1px rgba(15, 23, 42, 0.04), 0 1px 2px rgba(15, 23, 42, 0.04);
  --surface-shadow-hover: 0 0 0 1px rgba(22, 119, 242, 0.22), 0 8px 24px -6px rgba(22, 119, 242, 0.14);
  --nav-shadow: 0 8px 28px -10px rgba(15, 23, 42, 0.10);
  --btn-primary-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.34), inset 0 -1px 0 rgba(11, 94, 214, 0.25), 0 1px 2px rgba(16, 24, 40, 0.10), 0 6px 18px -6px rgba(22, 119, 242, 0.44);
  --brand-grad: linear-gradient(135deg, #0b5ed6, #1677f2 58%, #2a93ff);
  --font-sans: -apple-system, BlinkMacSystemFont, "SF Pro Display", "SF Pro Text", "Inter", "Segoe UI", "Helvetica Neue", Helvetica, Arial, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

[data-theme="dark"] {
  color-scheme: dark;
  --site: #0b0e14;
  --bg: #10151f;
  --card: #141a26;
  --surface-subtle: #111724;
  --surface-hover: #192132;
  --fg: #f1f5f9;
  --muted: #94a3b8;
  --muted-soft: #64748b;
  --primary: #3b82f6;
  --primary-hover: #2563eb;
  --primary-bright: #60a5fa;
  --primary-fg: #ffffff;
  --blue-wash: rgba(59, 130, 246, 0.14);
  --blue-wash-2: rgba(59, 130, 246, 0.24);
  --border: #232d40;
  --border-strong: #2e3b54;
  --ring: rgba(59, 130, 246, 0.32);
  --ink-btn: #f1f5f9;
  --ink-btn-hover: #ffffff;
  --ink-btn-fg: #0b0e14;
  --code-bg: #0d121c;
  --code-border: #232d40;
  --code-fg: #e2e8f0;
  --success: #34d399;
  --success-bg: rgba(16, 185, 129, 0.14);
  --success-border: rgba(52, 211, 153, 0.28);
  --destructive: #f87171;
  --destructive-bg: rgba(239, 68, 68, 0.14);
  --destructive-border: rgba(248, 113, 113, 0.28);
  --high: #fb923c;
  --high-bg: rgba(249, 115, 22, 0.14);
  --high-border: rgba(251, 146, 60, 0.28);
  --warning: #fbbf24;
  --warning-bg: rgba(245, 158, 11, 0.14);
  --warning-border: rgba(251, 191, 36, 0.28);
  --conflict: #fb7185;
  --conflict-bg: rgba(244, 63, 94, 0.14);
  --conflict-border: rgba(251, 113, 133, 0.30);
  --info: #94a3b8;
  --info-bg: #1b2333;
  --info-border: #2a364c;
  --nav-bg: rgba(16, 21, 31, 0.84);
  --nav-border: rgba(255, 255, 255, 0.08);
  --surface-shadow: 0 1px 2px rgba(0, 0, 0, 0.32), 0 0 0 1px rgba(255, 255, 255, 0.03);
  --surface-shadow-hover: 0 0 0 1px rgba(59, 130, 246, 0.34), 0 10px 26px -10px rgba(0, 0, 0, 0.55);
  --nav-shadow: 0 10px 30px -10px rgba(0, 0, 0, 0.50);
  --btn-primary-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.20), 0 6px 18px -6px rgba(59, 130, 246, 0.45);
}

*, *::before, *::after { box-sizing: border-box; }
html { -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale; scroll-behavior: smooth; }
body {
  margin: 0;
  font-family: var(--font-sans);
  letter-spacing: -0.008em;
  background:
    radial-gradient(960px 380px at 50% -110px, rgba(22, 119, 242, 0.07), transparent 72%),
    var(--site);
  color: var(--fg);
  line-height: 1.5;
  min-height: 100vh;
}
[data-theme="dark"] body {
  background:
    radial-gradient(960px 380px at 50% -110px, rgba(59, 130, 246, 0.11), transparent 72%),
    var(--site);
}

a { color: var(--primary); text-decoration: none; transition: color 0.15s ease; }
a:hover { color: var(--primary-hover); }

/* Floating Clipout-style glassmorphic pill navbar */
.topbar-shell {
  position: sticky;
  top: 0;
  z-index: 40;
  padding: 14px 20px 8px;
  pointer-events: none;
}
.topbar {
  pointer-events: auto;
  max-width: 1180px;
  margin: 0 auto;
  height: 54px;
  padding: 0 10px 0 16px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
  background: var(--nav-bg);
  backdrop-filter: blur(18px);
  -webkit-backdrop-filter: blur(18px);
  border: 1px solid var(--nav-border);
  border-radius: 9999px;
  box-shadow: var(--nav-shadow);
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 10px;
  color: var(--fg);
  font-weight: 700;
  font-size: 15px;
  letter-spacing: -0.025em;
}
.brand:hover { color: var(--fg); }
.brand-mark {
  width: 28px;
  height: 28px;
  border-radius: 9px;
  background: var(--brand-grad);
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.3), 0 3px 10px -2px rgba(16, 98, 212, 0.45);
}
.nav-links {
  display: flex;
  align-items: center;
  gap: 4px;
}
.nav-link {
  color: var(--muted);
  font-size: 13.5px;
  font-weight: 500;
  padding: 6px 12px;
  border-radius: 9999px;
  transition: color 0.15s ease, background 0.15s ease;
}
.nav-link:hover { color: var(--fg); background: var(--blue-wash); }
.nav-link.active { color: var(--primary); background: var(--blue-wash); font-weight: 600; }
.nav-right {
  display: flex;
  align-items: center;
  gap: 8px;
}
.icon-btn {
  width: 34px;
  height: 34px;
  border-radius: 9999px;
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;
}
.icon-btn:hover { color: var(--fg); border-color: var(--border-strong); background: var(--blue-wash); }
.ico-sun { display: none; }
[data-theme="dark"] .ico-sun { display: block; }
[data-theme="dark"] .ico-moon { display: none; }

/* Main container */
.wrap {
  max-width: 1180px;
  margin: 0 auto;
  padding: 24px 20px 64px;
}

/* Page header */
.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 22px;
}
.eyebrow {
  display: inline-flex;
  align-items: center;
  gap: 7px;
  padding: 4px 11px;
  border-radius: 9999px;
  background: var(--bg);
  border: 1px solid rgba(16, 98, 212, 0.20);
  color: var(--primary);
  font-size: 11.5px;
  font-weight: 600;
  letter-spacing: 0.02em;
  margin-bottom: 10px;
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
}
.eyebrow-dot {
  width: 6px;
  height: 6px;
  border-radius: 9999px;
  background: var(--primary-bright);
  box-shadow: 0 0 0 3px var(--blue-wash-2);
}
h1 {
  font-size: clamp(24px, 3vw, 32px);
  font-weight: 650;
  letter-spacing: -0.032em;
  line-height: 1.12;
  margin: 0;
  color: var(--fg);
}
.sub {
  color: var(--muted);
  font-size: 14.5px;
  margin-top: 6px;
  line-height: 1.5;
}
.head-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* KPI summary strip */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 22px;
}
@media (max-width: 960px) { .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 540px) { .kpi-grid { grid-template-columns: 1fr; } }

.kpi {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 16px 18px;
  box-shadow: var(--surface-shadow);
  transition: box-shadow 0.2s ease, border-color 0.2s ease, transform 0.2s ease;
  display: flex;
  flex-direction: column;
  gap: 8px;
  color: inherit;
}
a.kpi:hover {
  border-color: rgba(16, 98, 212, 0.34);
  box-shadow: var(--surface-shadow-hover);
  transform: translateY(-1px);
  color: inherit;
}
.kpi-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
}
.kpi-label {
  font-size: 12px;
  font-weight: 600;
  color: var(--muted);
  letter-spacing: 0.01em;
}
.kpi-ico {
  width: 30px;
  height: 30px;
  border-radius: 9px;
  background: var(--blue-wash);
  color: var(--primary);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.kpi-ico.warn { background: var(--conflict-bg); color: var(--conflict); }
.kpi-ico.ok { background: var(--success-bg); color: var(--success); }
.kpi-val {
  font-size: 26px;
  font-weight: 650;
  letter-spacing: -0.03em;
  line-height: 1.1;
  font-variant-numeric: tabular-nums;
  color: var(--fg);
}
.kpi-sub {
  font-size: 12.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

/* Filter toolbar */
.filter-card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 16px;
  padding: 12px 14px;
  margin-bottom: 18px;
  box-shadow: var(--surface-shadow);
}
.filters {
  display: flex;
  gap: 10px;
  flex-wrap: wrap;
  align-items: center;
  margin: 0;
}
.search-wrap {
  position: relative;
  flex: 1 1 240px;
  min-width: 200px;
}
.search-wrap svg {
  position: absolute;
  left: 12px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--muted-soft);
  pointer-events: none;
}
.search-kbd {
  position: absolute;
  right: 10px;
  top: 50%;
  transform: translateY(-50%);
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 600;
  color: var(--muted-soft);
  background: var(--bg);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 1px 6px;
  line-height: 1.4;
  pointer-events: none;
}
.filters input[type="text"],
.filters select {
  height: 38px;
  background: var(--surface-subtle);
  color: var(--fg);
  border: 1px solid var(--border);
  border-radius: 10px;
  padding: 0 12px;
  font-size: 13.5px;
  font-family: inherit;
  transition: border-color 0.15s ease, box-shadow 0.15s ease, background 0.15s ease;
}
.filters input[type="text"] {
  width: 100%;
  padding-left: 36px;
  padding-right: 34px;
}
.filters select {
  padding-right: 28px;
  cursor: pointer;
}
.filters input[type="text"]:hover,
.filters select:hover {
  border-color: var(--border-strong);
  background: var(--bg);
}
.filters input[type="text"]:focus,
.filters select:focus {
  outline: none;
  background: var(--bg);
  border-color: var(--primary);
  box-shadow: 0 0 0 3px var(--ring);
}
.filters input::placeholder { color: var(--muted-soft); }

/* Buttons (Clipout pill language) */
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 36px;
  padding: 0 14px;
  border-radius: 9999px;
  font-size: 13px;
  font-weight: 600;
  font-family: inherit;
  cursor: pointer;
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--fg);
  box-shadow: 0 1px 2px rgba(15, 23, 42, 0.04);
  transition: background 0.15s ease, border-color 0.15s ease, box-shadow 0.15s ease, color 0.15s ease, transform 0.12s ease;
  text-decoration: none;
  white-space: nowrap;
}
.btn:hover {
  background: var(--blue-wash);
  border-color: rgba(16, 98, 212, 0.36);
  color: var(--fg);
  text-decoration: none;
}
.btn-ink {
  background: var(--ink-btn);
  border-color: transparent;
  color: var(--ink-btn-fg);
  height: 38px;
  padding: 0 16px;
}
.btn-ink:hover {
  background: var(--ink-btn-hover);
  border-color: transparent;
  color: var(--ink-btn-fg);
}
.btn-primary {
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.16), rgba(255, 255, 255, 0.03) 55%, transparent), var(--primary);
  border-color: transparent;
  color: var(--primary-fg);
  box-shadow: var(--btn-primary-shadow);
}
.btn-primary:hover {
  background: linear-gradient(180deg, rgba(255, 255, 255, 0.14), rgba(255, 255, 255, 0.02) 55%, transparent), var(--primary-hover);
  border-color: transparent;
  color: var(--primary-fg);
  transform: translateY(-0.5px);
}
.btn-ghost {
  background: transparent;
  border-color: transparent;
  box-shadow: none;
  color: var(--muted);
}
.btn-ghost:hover {
  background: var(--blue-wash);
  border-color: transparent;
  color: var(--fg);
}
.btn-sm { height: 30px; padding: 0 11px; font-size: 12px; }

/* Cards & section headers */
.card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 16px;
  overflow: hidden;
  box-shadow: var(--surface-shadow);
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px 18px;
  border-bottom: 1px solid var(--border);
  background: var(--card);
}
.card-title-row {
  display: flex;
  align-items: center;
  gap: 9px;
  flex-wrap: wrap;
}
.card-title {
  margin: 0;
  font-size: 15px;
  font-weight: 650;
  letter-spacing: -0.018em;
  color: var(--fg);
}
.count-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 9px;
  border-radius: 9999px;
  font-size: 11.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  background: var(--blue-wash);
  color: var(--primary);
  border: 1px solid var(--blue-wash-2);
}
.sec-wrap {
  margin-top: 26px;
}
.sec {
  margin: 28px 0 12px;
  font-size: 17px;
  font-weight: 650;
  letter-spacing: -0.02em;
  color: var(--fg);
  display: flex;
  align-items: center;
  gap: 10px;
}

/* Tables */
.table-scroll { width: 100%; overflow-x: auto; }
table { width: 100%; border-collapse: collapse; }
th, td {
  padding: 13px 16px;
  text-align: left;
  border-bottom: 1px solid var(--border);
  vertical-align: top;
  font-size: 13.5px;
}
thead th {
  background: var(--surface-subtle);
  color: var(--muted);
  font-weight: 600;
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.06em;
  white-space: nowrap;
  padding-top: 11px;
  padding-bottom: 11px;
}
tbody tr:last-child td { border-bottom: none; }
tbody tr { transition: background 0.12s ease; }
tbody tr:hover { background: var(--surface-hover); }
.num, .ts { font-variant-numeric: tabular-nums; white-space: nowrap; }
.ts { color: var(--muted); font-size: 12.5px; }
.rev-link {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-weight: 600;
  font-family: var(--font-mono);
  font-size: 12.5px;
  color: var(--primary);
  padding: 3px 9px;
  border-radius: 8px;
  background: var(--blue-wash);
  border: 1px solid transparent;
  transition: border-color 0.15s ease, background 0.15s ease;
}
.rev-link:hover {
  background: var(--blue-wash-2);
  border-color: rgba(16, 98, 212, 0.25);
  color: var(--primary-hover);
}
.repo-name {
  font-weight: 600;
  color: var(--fg);
  word-break: break-word;
}
.pr-cell {
  white-space: nowrap;
  font-weight: 500;
  color: var(--fg);
}
.pr-link {
  color: var(--fg);
  font-weight: 600;
}
.pr-link:hover {
  color: var(--primary);
}
.card-meta {
  font-size: 12.5px;
  color: var(--muted);
}
.filter-chips {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 9px;
  border-radius: 9999px;
  font-size: 11.5px;
  font-weight: 500;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  color: var(--muted);
}
.event-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 6px;
  font-size: 12px;
  font-weight: 500;
  background: var(--surface-subtle);
  color: var(--muted);
  border: 1px solid var(--border);
  white-space: nowrap;
}
.telem {
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}

/* Semantic pills with refined dot indicators */
.pill-group { display: flex; flex-wrap: wrap; gap: 5px; align-items: center; }
.pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2.5px 9px;
  border-radius: 9999px;
  font-size: 11.5px;
  font-weight: 600;
  line-height: 1.45;
  white-space: nowrap;
  border: 1px solid var(--border);
  background: var(--info-bg);
  color: var(--info);
}
.pill .dot {
  width: 6px;
  height: 6px;
  border-radius: 9999px;
  background: currentColor;
  flex-shrink: 0;
}
.pill.critical { background: var(--destructive-bg); color: var(--destructive); border-color: var(--destructive-border); }
.pill.high { background: var(--high-bg); color: var(--high); border-color: var(--high-border); }
.pill.medium { background: var(--warning-bg); color: var(--warning); border-color: var(--warning-border); }
.pill.low { background: var(--blue-wash); color: var(--primary); border-color: var(--blue-wash-2); }
.pill.info { background: var(--info-bg); color: var(--info); border-color: var(--info-border); }
.pill.ok { background: var(--success-bg); color: var(--success); border-color: var(--success-border); }
.pill.bad { background: var(--destructive-bg); color: var(--destructive); border-color: var(--destructive-border); }
.pill.conflict { background: var(--conflict-bg); color: var(--conflict); border-color: var(--conflict-border); margin-left: 4px; }

.mut { color: var(--muted); }
code {
  font-family: var(--font-mono);
  background: var(--code-bg);
  border: 1px solid var(--code-border);
  color: var(--code-fg);
  padding: 1.5px 6px;
  border-radius: 6px;
  font-size: 12px;
}

/* Empty states */
.empty-state {
  text-align: center;
  padding: 40px 20px;
  color: var(--muted);
}
.empty-title {
  font-size: 14px;
  font-weight: 600;
  color: var(--fg);
  margin-bottom: 4px;
}
.empty-desc {
  font-size: 13px;
  color: var(--muted);
}

/* Review detail hero card */
.breadcrumb {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 13px;
  font-weight: 600;
  color: var(--muted);
  padding: 5px 12px 5px 9px;
  border-radius: 9999px;
  background: var(--card);
  border: 1px solid var(--border);
  box-shadow: var(--surface-shadow);
  margin-bottom: 16px;
  transition: color 0.15s ease, border-color 0.15s ease, background 0.15s ease;
}
.breadcrumb:hover {
  color: var(--fg);
  border-color: rgba(16, 98, 212, 0.34);
  background: var(--blue-wash);
}
.hero-card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: 18px;
  overflow: hidden;
  box-shadow: var(--surface-shadow);
  margin-bottom: 22px;
}
.hero-accent {
  height: 3px;
  background: var(--brand-grad);
}
.hero-body {
  padding: 20px 22px 18px;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
}
.hero-title-row {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.hero-pr-title {
  margin-top: 8px;
  font-size: 15.5px;
  font-weight: 500;
  color: var(--fg);
  line-height: 1.45;
}
.meta-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 10px 18px;
  padding: 12px 22px;
  background: var(--surface-subtle);
  border-top: 1px solid var(--border);
  font-size: 12.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}

/* Notification banners */
.banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 13px 16px;
  border-radius: 14px;
  margin-bottom: 16px;
  font-size: 13.5px;
  line-height: 1.5;
  border: 1px solid var(--border);
  box-shadow: var(--surface-shadow);
}
.banner svg { flex-shrink: 0; margin-top: 2px; }
.banner.ok { background: var(--success-bg); color: var(--success); border-color: var(--success-border); }
.banner.bad { background: var(--destructive-bg); color: var(--destructive); border-color: var(--destructive-border); }
.banner.info { background: var(--blue-wash); color: var(--primary); border-color: var(--blue-wash-2); }

/* Findings filter bar & structured issue cells */
.sev-tabs {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.sev-tab {
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--muted);
  border-radius: 9999px;
  padding: 4px 10px;
  font-size: 12px;
  font-weight: 600;
  font-family: inherit;
  cursor: pointer;
  transition: all 0.14s ease;
}
.sev-tab:hover { border-color: var(--border-strong); color: var(--fg); }
.sev-tab.active {
  background: var(--primary);
  border-color: var(--primary);
  color: #ffffff;
}
.loc-cell { min-width: 170px; max-width: 260px; word-break: break-word; }
.inline-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  margin-top: 6px;
  padding: 2px 8px;
  border-radius: 9999px;
  font-size: 11px;
  font-weight: 600;
  background: var(--blue-wash);
  color: var(--primary);
  border: 1px solid var(--blue-wash-2);
}
.cat-cell { min-width: 140px; }
.cat-name { font-weight: 600; color: var(--fg); font-size: 13px; text-transform: capitalize; }
.agent-name { font-size: 12px; color: var(--muted); margin-top: 2px; }
.conf-wrap { margin-top: 7px; }
.conf-txt { font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; }
.conf-bar {
  height: 4px;
  width: 84px;
  border-radius: 9999px;
  background: var(--border);
  overflow: hidden;
  margin-top: 4px;
}
.conf-fill {
  height: 100%;
  border-radius: 9999px;
  background: var(--primary);
}
.issue-msg {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--fg);
  line-height: 1.5;
}
.callout {
  margin-top: 8px;
  padding: 8px 11px;
  border-radius: 10px;
  font-size: 12.5px;
  line-height: 1.48;
  display: flex;
  align-items: flex-start;
  gap: 8px;
}
.callout svg { flex-shrink: 0; margin-top: 2px; }
.callout-tip {
  background: var(--blue-wash);
  border: 1px solid var(--blue-wash-2);
  color: var(--fg);
}
.callout-tip svg { color: var(--primary); }
.callout-warn {
  background: var(--warning-bg);
  border: 1px solid var(--warning-border);
  color: var(--warning);
  font-weight: 500;
}
.meta-notes {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 8px;
}
.meta-note-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--muted);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: 7px;
  padding: 2px 8px;
}

/* Code snippets & diffs */
.snip {
  margin: 9px 0 0;
  padding: 10px 12px;
  background: var(--code-bg);
  border: 1px solid var(--code-border);
  color: var(--code-fg);
  border-radius: 10px;
  overflow-x: auto;
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.55;
  tab-size: 4;
}
.snip-hl {
  display: block;
  margin: 0 -12px;
  padding: 0 12px 0 9.5px;
  background: var(--blue-wash);
  border-left: 2.5px solid var(--primary);
  color: var(--fg);
  font-weight: 500;
}
.snip.resolved {
  border-color: var(--success-border);
  border-left: 3px solid var(--success);
  background: #f2fcf7;
}
[data-theme="dark"] .snip.resolved {
  background: rgba(16, 185, 129, 0.08);
}

/* Merge conflicts section */
.conflict-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 14px 18px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
}
.conflict-bar:last-child { border-bottom: none; }
.conflict-status { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.actions form { margin: 0; }

.file-details { border-bottom: 1px solid var(--border); }
.file-details:last-child { border-bottom: none; }
.file-details summary {
  list-style: none;
  cursor: pointer;
  padding: 13px 18px;
  font-size: 13px;
  font-weight: 600;
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  transition: background 0.14s ease;
}
.file-details summary::-webkit-details-marker { display: none; }
.file-details summary:hover { background: var(--surface-hover); }
.file-details .chev { color: var(--muted); transition: transform 0.16s ease; }
.file-details[open] > summary .chev { transform: rotate(90deg); color: var(--primary); }
.file-body { padding: 0 18px 16px; }

.hunk {
  margin: 12px 0 0;
  padding: 14px;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: 12px;
}
.hunk-hdr {
  font-size: 12px;
  color: var(--muted);
  margin-bottom: 10px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  font-variant-numeric: tabular-nums;
}
.hunk-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
@media (max-width: 780px) { .hunk-grid { grid-template-columns: 1fr; } }
.hunk-lbl {
  font-size: 11px;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--muted);
  margin-bottom: 5px;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.res-box {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--border-strong);
}
.note {
  margin: 6px 0;
  font-size: 13px;
  color: var(--muted);
  line-height: 1.5;
}

/* Summary prose card */
.summary {
  white-space: pre-wrap;
  padding: 20px 24px;
  line-height: 1.68;
  font-size: 14px;
  color: var(--fg);
  max-width: 86ch;
  overflow-wrap: anywhere;
}

/* Footer */
.foot {
  margin-top: 40px;
  padding-top: 18px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--muted);
}

@media (max-width: 680px) {
  .topbar { border-radius: 18px; padding: 0 10px 0 12px; }
  .nav-links { display: none; }
  .wrap { padding: 18px 14px 48px; }
  .hero-body { padding: 16px; }
  .meta-strip { padding: 11px 16px; }
  th, td { padding: 11px 12px; }
}
"""

_HEAD_SCRIPT = """
(function(){
  try {
    var t = localStorage.getItem('pragent-theme');
    if (t === 'dark' || t === 'light') {
      document.documentElement.setAttribute('data-theme', t);
    }
  } catch (e) {}
})();
"""

_BODY_SCRIPT = """
(function(){
  var btn = document.getElementById('theme-toggle');
  if (btn) {
    btn.addEventListener('click', function(){
      var cur = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
      var next = cur === 'dark' ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', next);
      try { localStorage.setItem('pragent-theme', next); } catch (e) {}
    });
  }
  var tabs = document.querySelectorAll('.sev-tab');
  if (tabs.length) {
    tabs.forEach(function(tab){
      tab.addEventListener('click', function(){
        var sev = tab.getAttribute('data-sev');
        tabs.forEach(function(x){ x.classList.toggle('active', x === tab); });
        document.querySelectorAll('tr[data-severity]').forEach(function(row){
          row.style.display = (!sev || sev === 'all' || row.getAttribute('data-severity') === sev) ? '' : 'none';
        });
      });
    });
  }
  var copyBtn = document.getElementById('copy-summary-btn');
  if (copyBtn) {
    copyBtn.addEventListener('click', function(){
      var el = document.getElementById('summary-text');
      if (!el || !navigator.clipboard) return;
      navigator.clipboard.writeText(el.textContent || '').then(function(){
        var lbl = copyBtn.querySelector('.copy-lbl');
        if (!lbl) return;
        lbl.textContent = 'Copied';
        setTimeout(function(){ lbl.textContent = 'Copy'; }, 1600);
      }).catch(function(){});
    });
  }
  var searchInput = document.getElementById('repo-filter');
  if (searchInput) {
    document.addEventListener('keydown', function(e){
      if (e.key === '/' && !e.ctrlKey && !e.metaKey && !e.altKey) {
        var tag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
        if (tag !== 'input' && tag !== 'textarea' && tag !== 'select') {
          e.preventDefault();
          searchInput.focus();
          searchInput.select();
        }
      }
    });
  }
})();
"""


def _safe_https_url(url: Optional[str]) -> Optional[str]:
    """Allows only `https://` URLs with a host (blocks `javascript:`, `data:`, `http:`, protocol-relative)."""
    if not url or not isinstance(url, str):
        return None
    cleaned = url.strip()
    if any(ch in cleaned for ch in ("\r", "\n", "\x00")):
        return None
    parsed = urlsplit(cleaned)
    if parsed.scheme.lower() != "https" or not parsed.netloc:
        return None
    return cleaned


def _sev_class(severity: Optional[str]) -> str:
    return severity if severity in SEVERITY_ORDER else "info"


def _page(title: str, body: str, active_nav: str = "reviews", nav_extra: str = "") -> HTMLResponse:
    reviews_cls = "nav-link active" if active_nav == "reviews" else "nav-link"
    queue_href = "#queue" if active_nav == "reviews" else "/dashboard#queue"
    topbar = (
        "<header class='topbar-shell'>"
        "<nav class='topbar' aria-label='Primary'>"
        "<a class='brand' href='/dashboard'>"
        f"<span class='brand-mark'>{_ICO_BRAND}</span>"
        "<span>PR Agent</span>"
        "</a>"
        "<div class='nav-links'>"
        f"<a class='{reviews_cls}' href='/dashboard'>Reviews</a>"
        f"<a class='nav-link' href='{queue_href}'>Job Queue</a>"
        "</div>"
        "<div class='nav-right'>"
        f"{nav_extra}"
        f"<button id='theme-toggle' class='icon-btn' type='button' title='Toggle light / dark theme' aria-label='Toggle theme'>{_ICO_MOON}{_ICO_SUN}</button>"
        "</div>"
        "</nav>"
        "</header>"
    )
    footer = (
        "<footer class='foot'>"
        "<span>PR Agent · Automated Multi-Agent Code Review Console</span>"
        "<span>PostgreSQL-backed review &amp; conflict history</span>"
        "</footer>"
    )
    return HTMLResponse(
        f"<!doctype html><html lang='en' data-theme='light'><head><meta charset='utf-8'>"
        f"<meta name='viewport' content='width=device-width,initial-scale=1'>"
        f"<meta name='theme-color' content='#1062d4'>"
        f"<meta name='description' content='PR Agent review history dashboard'>"
        f"<title>{html.escape(title)} · PR Agent</title>"
        "<link rel='preconnect' href='https://fonts.googleapis.com'>"
        "<link rel='preconnect' href='https://fonts.gstatic.com' crossorigin>"
        "<link href='https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&family=JetBrains+Mono:wght@400;500&display=swap' rel='stylesheet'>"
        f"<script>{_HEAD_SCRIPT}</script>"
        f"<style>{CSS}</style></head>"
        f"<body>{topbar}<main class='wrap'>{body}{footer}</main>"
        f"<script>{_BODY_SCRIPT}</script></body></html>"
    )


def _sev_pills(counts: dict) -> str:
    if not counts:
        return "<span class='pill ok'><span class='dot'></span>no findings</span>"
    inner = "".join(
        f"<span class='pill {s}'><span class='dot'></span>{counts[s]} {s}</span>"
        for s in SEVERITY_ORDER if s in counts
    )
    return f"<div class='pill-group'>{inner}</div>"


def _has_conflict(r) -> bool:
    if getattr(r, "has_merge_conflict", None) is True:
        return True
    return bool(parse_conflict_analysis(getattr(r, "conflict_analysis", None)))


def _conflict_pill(r) -> str:
    files = parse_conflict_analysis(getattr(r, "conflict_analysis", None))
    if not _has_conflict(r):
        return ""
    if files:
        n = len(files)
        label = f"{n} conflict file" + ("" if n == 1 else "s")
    else:
        label = "conflict"
    return f" <span class='pill conflict'><span class='dot'></span>{label}</span>"


def _telemetry_cell(r) -> str:
    elapsed = getattr(r, "elapsed_seconds", None)
    in_tok = getattr(r, "input_tokens", None)
    out_tok = getattr(r, "output_tokens", None)
    calls = getattr(r, "llm_calls", None)
    parts = []
    if elapsed is not None:
        parts.append(f"{elapsed:.1f}s")
    if in_tok is not None or out_tok is not None:
        parts.append(f"{(in_tok or 0) + (out_tok or 0):,} tok")
    elif calls is not None:
        parts.append(f"{calls} calls")
    return " · ".join(parts) if parts else "—"


def _build_kpi_strip(reviews: list, counts: Dict[int, dict], jobs: list, conflicts_only: bool) -> str:
    total_reviews = len(reviews)
    posted_reviews = sum(1 for r in reviews if (r.status or "") == "posted")
    failed_reviews = total_reviews - posted_reviews
    if total_reviews:
        rate_note = f"{posted_reviews} posted" + (f" · {failed_reviews} failed" if failed_reviews else " · 100% delivered")
    else:
        rate_note = "Awaiting pull requests"

    total_findings = sum(sum(c.values()) for c in counts.values())
    crit_count = sum(c.get("critical", 0) for c in counts.values())
    high_count = sum(c.get("high", 0) for c in counts.values())
    if total_findings == 0:
        findings_note = "All reviewed PRs clean"
    elif crit_count or high_count:
        findings_note = f"{crit_count} critical · {high_count} high"
    else:
        findings_note = "0 critical or high"

    conflict_prs = sum(1 for r in reviews if _has_conflict(r))
    conflict_href = "/dashboard" if conflicts_only else "/dashboard?conflicts=1"
    conflict_note = "Filtered to conflicts · click to clear" if conflicts_only else (
        "Click to filter conflicted PRs" if conflict_prs else "No active merge conflicts"
    )
    conflict_ico_cls = "kpi-ico warn" if conflict_prs else "kpi-ico ok"

    latencies = [getattr(r, "elapsed_seconds", None) for r in reviews if getattr(r, "elapsed_seconds", None) is not None]
    total_tokens = sum(
        (getattr(r, "input_tokens", 0) or 0) + (getattr(r, "output_tokens", 0) or 0)
        for r in reviews
    )
    active_jobs = sum(1 for j in jobs if (getattr(j, "status", "") or "") in ("queued", "running"))
    if latencies:
        perf_val = f"{(sum(latencies) / len(latencies)):.1f}s"
        perf_sub = f"{total_tokens:,} tokens · {active_jobs} active job" + ("" if active_jobs == 1 else "s")
    else:
        perf_val = "—"
        perf_sub = f"{active_jobs} active queue job" + ("" if active_jobs == 1 else "s")

    return (
        "<section class='kpi-grid' aria-label='Summary metrics'>"
        "<div class='kpi'>"
        f"<div class='kpi-top'><span class='kpi-label'>Reviews</span><span class='kpi-ico'>{_ICO_REVIEWS}</span></div>"
        f"<div class='kpi-val'>{total_reviews}</div>"
        f"<div class='kpi-sub'>{html.escape(rate_note)}</div>"
        "</div>"
        "<div class='kpi'>"
        f"<div class='kpi-top'><span class='kpi-label'>Total Findings</span><span class='kpi-ico{' warn' if crit_count else ''}'>{_ICO_SHIELD}</span></div>"
        f"<div class='kpi-val'>{total_findings}</div>"
        f"<div class='kpi-sub'>{html.escape(findings_note)}</div>"
        "</div>"
        f"<a class='kpi' href='{conflict_href}'>"
        f"<div class='kpi-top'><span class='kpi-label'>Merge Conflicts</span><span class='{conflict_ico_cls}'>{_ICO_CONFLICT}</span></div>"
        f"<div class='kpi-val'>{conflict_prs}</div>"
        f"<div class='kpi-sub'>{html.escape(conflict_note)}</div>"
        "</a>"
        "<div class='kpi'>"
        f"<div class='kpi-top'><span class='kpi-label'>Avg Latency</span><span class='kpi-ico'>{_ICO_CLOCK}</span></div>"
        f"<div class='kpi-val'>{html.escape(perf_val)}</div>"
        f"<div class='kpi-sub'>{html.escape(perf_sub)}</div>"
        "</div>"
        "</section>"
    )


@router.get("/dashboard", response_class=HTMLResponse)
def dashboard(
    limit: int = Query(50, ge=1, le=500),
    repo: Optional[str] = None,
    status: Optional[str] = None,
    conflicts: Optional[str] = None,
    db: Session = Depends(get_db),
):
    if not db:
        raise HTTPException(status_code=503, detail="Database unavailable")
    conflicts_only = (conflicts or "").strip().lower() in ("1", "true", "yes", "only")
    try:
        reviews = get_recent_reviews(db, limit=limit, repo=repo, status=status, conflicts_only=conflicts_only)
    except TypeError:
        try:
            reviews = get_recent_reviews(db, limit=limit, repo=repo, status=status)
        except TypeError:
            reviews = get_recent_reviews(db, limit=limit)
    if repo:
        reviews = [r for r in reviews if repo.lower() in (r.repo_name or "").lower()]
    if status:
        reviews = [r for r in reviews if (r.status or "") == status]
    if conflicts_only:
        reviews = [r for r in reviews if _has_conflict(r)]
    counts = count_findings_by_review(db, [r.id for r in reviews])

    rows = "".join(
        f"<tr>"
        f"<td class='num'><a class='rev-link' href='/dashboard/review/{r.id}'>#{r.id}</a></td>"
        f"<td><span class='repo-name'>{html.escape(r.repo_name or '')}</span></td>"
        f"<td class='pr-cell'><a class='pr-link' href='/dashboard/review/{r.id}'>PR #{r.pr_number}</a>{_conflict_pill(r)}</td>"
        f"<td><span class='event-chip'>{html.escape(r.action or '')}</span></td>"
        f"<td>{_sev_pills(counts.get(r.id, {}))}</td>"
        f"<td class='telem'>{_telemetry_cell(r)}</td>"
        f"<td><span class='pill {'ok' if r.status == 'posted' else 'bad'}'><span class='dot'></span>{html.escape(r.status or '')}</span></td>"
        f"<td class='ts'>{r.created_at.strftime('%Y-%m-%d %H:%M') if r.created_at else ''}</td>"
        f"</tr>"
        for r in reviews
    ) or (
        "<tr><td colspan='8'><div class='empty-state'>"
        "<div class='empty-title'>No reviews yet.</div>"
        "<div class='empty-desc'>Triggered pull request reviews will appear here automatically.</div>"
        "</div></td></tr>"
    )

    try:
        try:
            jobs = get_recent_jobs(db, limit=10, repo=repo)
        except TypeError:
            jobs = get_recent_jobs(db, limit=10)
        if repo:
            jobs = [j for j in jobs if repo.lower() in (j.repo_name or "").lower()]
    except Exception:
        jobs = []

    job_rows = "".join(
        f"<tr>"
        f"<td class='num'><code>#{j.id}</code></td>"
        f"<td><span class='repo-name'>{html.escape(j.repo_name or '')}</span></td>"
        f"<td class='pr-cell'>PR #{j.pr_number or ''}</td>"
        f"<td><span class='event-chip'>{html.escape(j.action or '')}</span></td>"
        f"<td><span class='pill {'ok' if j.status == 'done' else ('bad' if j.status == 'failed' else ('low' if j.status == 'running' else 'info'))}'>"
        f"<span class='dot'></span>{html.escape(j.status or '')}</span></td>"
        f"<td class='num'>{j.attempts or 0}</td>"
        f"<td class='mut' title='{html.escape(j.last_error or '', quote=True)}'>{html.escape((j.last_error or '')[:80]) or '—'}</td>"
        f"</tr>"
        for j in jobs
    ) or (
        "<tr><td colspan='7'><div class='empty-state'>"
        "<div class='empty-title'>No queued jobs recorded.</div>"
        "<div class='empty-desc'>Background review and conflict resolution jobs will show up here.</div>"
        "</div></td></tr>"
    )

    has_filters = bool(repo or status or conflicts_only or limit != 50)
    reset_btn = "<a class='btn btn-ghost' href='/dashboard'>Reset</a>" if has_filters else ""
    limit_opts = "".join(
        f"<option value='{n}'{' selected' if limit == n else ''}>{n} rows</option>"
        for n in (25, 50, 100, 200)
    )
    filter_chips: List[str] = []
    if repo:
        filter_chips.append(f"<span class='filter-chip'>repo: {html.escape(repo)}</span>")
    if status:
        filter_chips.append(f"<span class='filter-chip'>status: {html.escape(status)}</span>")
    if conflicts_only:
        filter_chips.append("<span class='filter-chip'>conflicts only</span>")
    if limit != 50:
        filter_chips.append(f"<span class='filter-chip'>limit: {limit}</span>")
    active_chips_html = f"<div class='filter-chips'>{''.join(filter_chips)}</div>" if filter_chips else ""

    filter_bar = (
        "<div class='filter-card'>"
        "<form class='filters' method='get' action='/dashboard'>"
        f"<div class='search-wrap'>{_ICO_SEARCH}"
        f"<input id='repo-filter' type='text' name='repo' placeholder='Filter by repo (e.g. org/repo)' value='{html.escape(repo or '')}'>"
        "<kbd class='search-kbd' aria-hidden='true'>/</kbd>"
        "</div>"
        "<select name='status' aria-label='Filter by status'><option value=''>All statuses</option>"
        f"<option value='posted'{' selected' if status == 'posted' else ''}>posted</option>"
        f"<option value='failed_to_post'{' selected' if status == 'failed_to_post' else ''}>failed_to_post</option>"
        "</select>"
        "<select name='conflicts' aria-label='Filter by conflicts'><option value=''>All PRs</option>"
        f"<option value='1'{' selected' if conflicts_only else ''}>With conflicts only</option>"
        "</select>"
        f"<select name='limit' aria-label='Row limit'>{limit_opts}</select>"
        "<button class='btn btn-ink' type='submit'>Filter</button>"
        f"{reset_btn}"
        "</form>"
        "</div>"
    )

    kpi_strip = _build_kpi_strip(reviews, counts, jobs, conflicts_only)
    nav_refresh = f"<a class='btn btn-sm' href='/dashboard'>{_ICO_REFRESH}Refresh</a>"
    showing_label = f"Showing {len(reviews)} review" + ("" if len(reviews) == 1 else "s")

    body = (
        "<div class='page-head'>"
        "<div>"
        "<div class='eyebrow'><span class='eyebrow-dot'></span>Multi-Agent Review Console</div>"
        "<h1>PR Review History</h1>"
        "<div class='sub'>Multi-agent reviews, static analysis findings, and conflict resolution stored in PostgreSQL.</div>"
        "</div>"
        "<div class='head-meta'>"
        f"<span class='count-chip'>{showing_label}</span>"
        "</div>"
        "</div>"
        f"{kpi_strip}"
        f"{filter_bar}"
        "<section class='card' aria-label='Pull request reviews'>"
        "<div class='card-head'>"
        "<div class='card-title-row'>"
        "<h2 class='card-title'>Recent Reviews</h2>"
        f"<span class='count-chip'>{len(reviews)}</span>"
        "</div>"
        f"{active_chips_html}"
        "</div>"
        "<div class='table-scroll'><table><thead><tr>"
        "<th>Review</th><th>Repository</th><th>PR</th><th>Event</th>"
        "<th>Findings</th><th>Telemetry</th><th>Status</th><th>Date</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
        "</section>"
        "<section id='queue' class='sec-wrap' aria-label='Job Queue Status'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'>"
        "<h2 class='card-title'>Job Queue Status</h2>"
        f"<span class='count-chip'>{len(jobs)}</span>"
        "</div>"
        "<span class='card-meta'>Latest background worker runs</span>"
        "</div>"
        "<div class='table-scroll'><table><thead><tr>"
        "<th>Job</th><th>Repository</th><th>PR</th><th>Action</th>"
        "<th>Status</th><th>Attempts</th><th>Last Error</th>"
        f"</tr></thead><tbody>{job_rows}</tbody></table></div>"
        "</div>"
        "</section>"
    )
    return _page("PR Review History", body, active_nav="reviews", nav_extra=nav_refresh)


def _snippet_html(pf, line: Optional[int], window: int = 2) -> str:
    if not pf or not line or not getattr(pf, "content", None):
        return ""
    src_lines = pf.content.splitlines()
    if line < 1 or line > len(src_lines):
        return ""
    start = max(1, line - window)
    end = min(len(src_lines), line + window)
    rendered_lines = []
    for idx in range(start, end + 1):
        prefix = "&gt;" if idx == line else " "
        text = f"{prefix} {idx:4d} | {html.escape(src_lines[idx - 1])}"
        rendered_lines.append(f"<span class='snip-hl'>{text}</span>" if idx == line else text)
    block = "\n".join(rendered_lines)
    return f"<pre class='snip'>{block}</pre>"


def _notice_banner(notice: Optional[str], error: Optional[str], job_id: Optional[int]) -> str:
    jid = f" (Job #{job_id})" if job_id else ""
    if error == "merged":
        return f"<div class='banner bad'>{_ICO_ALERT}<div>Cannot resolve conflicts on a merged pull request.</div></div>"
    if error == "no_installation":
        return (
            f"<div class='banner bad'>{_ICO_ALERT}<div>GitHub App installation ID was not found for this repository. "
            "Verify the app is installed and configured before resolving from the dashboard.</div></div>"
        )
    if notice == "queued_dry_run":
        return (
            f"<div class='banner info'>{_ICO_INFO}<div>Conflict analysis (dry-run) queued{jid}. "
            "Refresh this page in a few seconds to see the hunks and AI suggestions.</div></div>"
        )
    if notice == "queued_helper":
        return (
            f"<div class='banner ok'>{_ICO_CHECK}<div>Helper PR conflict resolution queued{jid}. "
            "Refresh this page in a few seconds for the resolution PR link.</div></div>"
        )
    if notice == "already_running":
        return (
            f"<div class='banner info'>{_ICO_INFO}<div>A conflict resolution job{jid} is already queued or running for this PR.</div></div>"
        )
    return ""


def _resolution_status_class(status: Optional[str]) -> str:
    if status in ("pr_created", "committed", "no_conflicts"):
        return "ok"
    if status == "dry_run":
        return "low"
    return "bad"


def _render_conflict_files(conflict_files: List[dict]) -> str:
    if not conflict_files:
        return ""
    open_attr = " open" if len(conflict_files) <= 3 else ""
    blocks = []
    for cf in conflict_files:
        fn = html.escape(str(cf.get("filename") or ""))
        ctype = html.escape(str(cf.get("conflict_type") or "content"))
        hunks = cf.get("hunks") or []
        res_by_idx = {r.get("hunk_index"): r for r in (cf.get("resolutions") or []) if isinstance(r, dict)}
        if cf.get("has_redacted_secret"):
            badge = f"<span class='pill bad'>{_ICO_LOCK}secret redacted</span>"
        elif cf.get("syntax_error") or cf.get("resolution_error"):
            badge = "<span class='pill bad'><span class='dot'></span>manual required</span>"
        elif res_by_idx:
            badge = (
                "<span class='pill medium'><span class='dot'></span>needs review</span>"
                if cf.get("needs_human_review")
                else "<span class='pill ok'><span class='dot'></span>AI suggestion ready</span>"
            )
        else:
            badge = "<span class='pill info'><span class='dot'></span>detected only</span>"

        inner: List[str] = []
        if cf.get("file_summary"):
            inner.append(f"<div class='note'>{html.escape(str(cf['file_summary']))}</div>")
        if cf.get("has_redacted_secret"):
            inner.append(
                f"<div class='callout callout-warn'>{_ICO_LOCK}"
                "<span>Contains redacted secret(s); automatic commit is disabled for safety.</span></div>"
            )
        if cf.get("syntax_error"):
            inner.append(
                f"<div class='callout callout-warn'>{_ICO_ALERT}"
                f"<span>Syntax check failed: <code>{html.escape(str(cf['syntax_error']))}</code></span></div>"
            )
        if cf.get("resolution_error"):
            inner.append(
                f"<div class='callout callout-warn'>{_ICO_ALERT}"
                f"<span>{html.escape(str(cf['resolution_error']))}</span></div>"
            )
        if cf.get("truncated"):
            inner.append(
                f"<div class='callout callout-tip'>{_ICO_INFO}"
                "<span>Hunk code truncated to fit storage limits; run dry-run for full output.</span></div>"
            )

        for idx, h in enumerate(hunks):
            if not isinstance(h, dict):
                continue
            h_idx = h.get("hunk_index", idx)
            ours_s, ours_e = h.get("ours_start_line", 1), h.get("ours_end_line", 1)
            theirs_s, theirs_e = h.get("theirs_start_line", 1), h.get("theirs_end_line", 1)
            ours_lbl = html.escape(str(h.get("ours_label") or "PR branch"))
            theirs_lbl = html.escape(str(h.get("theirs_label") or "Base branch"))
            h_ctype = html.escape(str(h.get("conflict_type") or ctype))
            hdr = (
                f"<div class='hunk-hdr'><strong>Hunk #{h_idx + 1}</strong> · <code>{h_ctype}</code> · "
                f"PR L{ours_s}-{ours_e} vs base L{theirs_s}-{theirs_e}</div>"
            )
            grid = ""
            if "ours_code" in h or "theirs_code" in h:
                ours_code = html.escape(str(h.get("ours_code") or "")[:4000])
                theirs_code = html.escape(str(h.get("theirs_code") or "")[:4000])
                grid = (
                    "<div class='hunk-grid'>"
                    f"<div><div class='hunk-lbl'>PR ({ours_lbl})</div><pre class='snip'>{ours_code or '(empty)'}</pre></div>"
                    f"<div><div class='hunk-lbl'>Base ({theirs_lbl})</div><pre class='snip'>{theirs_code or '(empty)'}</pre></div>"
                    "</div>"
                )
            res_html = ""
            res = res_by_idx.get(h_idx)
            if res:
                strat = html.escape(str(res.get("strategy") or "merge"))
                conf = float(res.get("confidence") or 0.0)
                flag = " · <span class='pill medium'>needs human review</span>" if res.get("needs_human_review") else ""
                expl = html.escape(str(res.get("explanation") or ""))
                code = html.escape(str(res.get("resolved_code") or "")[:4000])
                expl_html = f"<div class='note'>{expl}</div>" if expl else ""
                res_html = (
                    "<div class='res-box'>"
                    f"<div class='hunk-lbl'>{_ICO_SPARK}AI Suggested Resolution · <code>{strat}</code> · "
                    f"confidence {conf:.2f}{flag}</div>"
                    f"{expl_html}"
                    f"<pre class='snip resolved'>{code}</pre>"
                    "</div>"
                )
            inner.append(f"<div class='hunk'>{hdr}{grid}{res_html}</div>")

        blocks.append(
            f"<details class='file-details'{open_attr}><summary>{_ICO_CHEVRON}<code>{fn}</code> "
            f"<span class='pill low'>{ctype}</span> "
            f"<span class='mut' style='font-weight:500'>{len(hunks)} hunk(s)</span> {badge}</summary>"
            f"<div class='file-body'>{''.join(inner)}</div></details>"
        )
    return "".join(blocks)


def _conflicts_section(review, resolutions: list, active_job) -> str:
    is_merged = (review.action or "") == "merged"
    review_conflicts = parse_conflict_analysis(getattr(review, "conflict_analysis", None))
    displayed_conflicts = review_conflicts
    analysis_source = ""
    if resolutions:
        latest = resolutions[0]
        latest_files = parse_conflict_analysis(getattr(latest, "conflict_analysis", None))
        if latest_files:
            displayed_conflicts = latest_files
            analysis_source = f" (from resolution run #{latest.id})"

    has_conflict = bool(getattr(review, "has_merge_conflict", False)) or bool(displayed_conflicts)
    if is_merged and not has_conflict and not resolutions:
        return ""

    latest_pr_link = ""
    for res in resolutions:
        url = _safe_https_url(getattr(res, "resolution_pr_url", None))
        if url:
            latest_pr_link = (
                f"<a class='btn' href='{html.escape(url, quote=True)}' rel='noopener noreferrer' "
                f"target='_blank'>Open Helper PR {_ICO_EXT}</a>"
            )
            break

    if displayed_conflicts:
        total_hunks = sum(len(cf.get("hunks") or []) for cf in displayed_conflicts)
        status_html = (
            f"<span class='pill conflict'><span class='dot'></span>{len(displayed_conflicts)} conflicted file(s)</span>"
            f"<span class='mut' style='font-size:13px'>{total_hunks} hunk(s){html.escape(analysis_source)}</span>"
        )
    elif resolutions and getattr(resolutions[0], "status", None) == "no_conflicts":
        status_html = (
            "<span class='pill ok'><span class='dot'></span>No conflicts</span>"
            "<span class='mut' style='font-size:13px'>on latest check</span>"
        )
    elif has_conflict:
        status_html = (
            "<span class='pill conflict'><span class='dot'></span>Merge conflict detected</span>"
            "<span class='mut' style='font-size:13px'>Run dry-run analysis to inspect hunks and AI suggestions.</span>"
        )
    elif getattr(review, "has_merge_conflict", None) is False:
        status_html = "<span class='pill ok'><span class='dot'></span>Clean at review time</span>"
    else:
        status_html = "<span class='mut' style='font-size:13px'>Conflict status not recorded for this review.</span>"

    actions_html = ""
    if not is_merged:
        if active_job is not None:
            actions_html = (
                "<div class='actions'>"
                f"<span class='pill low'><span class='dot'></span>Resolve job #{active_job.id} ({html.escape(active_job.status)})</span>"
                f"<a class='btn btn-sm' href='/dashboard/review/{review.id}'>{_ICO_REFRESH}Refresh</a>"
                f"{latest_pr_link}</div>"
            )
        else:
            actions_html = (
                "<div class='actions'>"
                f"<form method='post' action='/dashboard/review/{review.id}/resolve'>"
                "<input type='hidden' name='mode' value='dry_run'>"
                "<button class='btn' type='submit'>Analyze conflicts (dry-run)</button></form>"
                f"<form method='post' action='/dashboard/review/{review.id}/resolve'>"
                "<input type='hidden' name='mode' value='helper'>"
                "<button class='btn btn-primary' type='submit'>Resolve via Helper PR</button></form>"
                f"{latest_pr_link}</div>"
            )

    files_html = _render_conflict_files(displayed_conflicts)

    history_html = ""
    if resolutions:
        hist_rows = []
        for r in resolutions:
            st = getattr(r, "status", "") or ""
            url = _safe_https_url(getattr(r, "resolution_pr_url", None))
            details: List[str] = []
            if url:
                details.append(
                    f"<a href='{html.escape(url, quote=True)}' rel='noopener noreferrer' target='_blank'>Helper PR ↗</a>"
                )
            if getattr(r, "branch", None):
                sha = (getattr(r, "commit_sha", None) or "")[:7]
                branch_txt = f"<code>{html.escape(r.branch)}</code>" + (f" (<code>{html.escape(sha)}</code>)" if sha else "")
                details.append(branch_txt)
            if getattr(r, "message", None):
                details.append(html.escape(str(r.message)[:240]))
            ts = r.created_at.strftime("%Y-%m-%d %H:%M") if getattr(r, "created_at", None) else ""
            hist_rows.append(
                f"<tr><td class='num'><code>#{r.id}</code></td>"
                f"<td><span class='event-chip'>{html.escape(str(getattr(r, 'source', '') or ''))}</span></td>"
                f"<td><code>{html.escape(str(getattr(r, 'mode', '') or ''))}</code></td>"
                f"<td><span class='pill {_resolution_status_class(st)}'><span class='dot'></span>{html.escape(st)}</span></td>"
                f"<td>{' · '.join(details) if details else '—'}</td>"
                f"<td class='ts'>{ts}</td></tr>"
            )
        history_html = (
            "<div class='sec-wrap'>"
            "<div class='card'>"
            "<div class='card-head'>"
            "<div class='card-title-row'>"
            "<h3 class='card-title'>Conflict Resolution History</h3>"
            f"<span class='count-chip'>{len(resolutions)}</span>"
            "</div>"
            "</div>"
            "<div class='table-scroll'><table><thead><tr><th>Run</th><th>Source</th><th>Mode</th>"
            "<th>Status</th><th>Details</th><th>Date</th></tr></thead>"
            f"<tbody>{''.join(hist_rows)}</tbody></table></div></div></div>"
        )

    return (
        "<section class='sec-wrap' aria-label='Merge Conflicts'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'><h2 class='card-title'>Merge Conflicts</h2></div>"
        "</div>"
        f"<div class='conflict-bar'><div class='conflict-status'>{status_html}</div>{actions_html}</div>"
        f"{files_html}</div>"
        f"{history_html}"
        "</section>"
    )


@router.get("/dashboard/review/{review_id}", response_class=HTMLResponse)
def dashboard_review(
    review_id: int,
    notice: Optional[str] = None,
    error: Optional[str] = None,
    job_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    if not db:
        raise HTTPException(status_code=503, detail="Database unavailable")
    review = get_review(db, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")
    try:
        raw_files = get_pr_files_for_review(db, review.repo_name, review.pr_number, getattr(review, "commit_sha", None))
        pr_files = [pf for pf in (raw_files or []) if isinstance(getattr(pf, "filename", None), str)]
    except Exception:
        pr_files = []
    files_by_name = {pf.filename: pf for pf in pr_files}

    try:
        raw_res = get_conflict_resolutions(db, review.repo_name, review.pr_number, limit=10)
        resolutions = [r for r in (raw_res or []) if isinstance(getattr(r, "status", None), str)]
    except Exception:
        resolutions = []
    try:
        raw_job = get_active_resolve_job(db, review.repo_name, review.pr_number)
        active_job = (
            raw_job
            if isinstance(getattr(raw_job, "id", None), int) and isinstance(getattr(raw_job, "status", None), str)
            else None
        )
    except Exception:
        active_job = None

    findings = sorted(
        get_findings_for_review(db, review_id),
        key=lambda f: (
            SEVERITY_ORDER.get(f.severity, 9),
            -(getattr(f, "confidence", None) if getattr(f, "confidence", None) is not None else 0.0),
            f.file,
            f.line or 0,
        ),
    )

    sev_tally: Dict[str, int] = {}
    for f in findings:
        sc = _sev_class(f.severity)
        sev_tally[sc] = sev_tally.get(sc, 0) + 1

    sev_tabs_html = ""
    if findings:
        tab_buttons = [f"<button type='button' class='sev-tab active' data-sev='all'>All ({len(findings)})</button>"]
        for s in SEVERITY_ORDER:
            if s in sev_tally:
                tab_buttons.append(
                    f"<button type='button' class='sev-tab' data-sev='{s}'>{s.capitalize()} ({sev_tally[s]})</button>"
                )
        sev_tabs_html = f"<div class='sev-tabs' role='tablist' aria-label='Filter findings by severity'>{''.join(tab_buttons)}</div>"

    finding_rows = []
    for f in findings:
        sev_cls = _sev_class(f.severity)
        conf_val = getattr(f, "confidence", None)
        conf_html = ""
        if conf_val is not None:
            pct = max(0, min(100, int(round(float(conf_val) * 100))))
            conf_html = (
                "<div class='conf-wrap'>"
                f"<div class='conf-txt'>confidence: {conf_val:.2f}</div>"
                f"<div class='conf-bar'><div class='conf-fill' style='width:{pct}%'></div></div>"
                "</div>"
            )
        inline_html = (
            "<div><span class='inline-tag' title='Posted as an inline GitHub PR comment'>💬 Inline</span></div>"
            if f.posted_inline else ""
        )
        human_html = (
            f"<div class='callout callout-warn'>{_ICO_ALERT}<span>Needs human review</span></div>"
            if getattr(f, "needs_human_review", False) else ""
        )
        sugg_html = (
            f"<div class='callout callout-tip'>{_ICO_SPARK}<span>{html.escape(f.suggestion)}</span></div>"
            if f.suggestion else ""
        )
        meta_notes = []
        if f.tool_ref:
            meta_notes.append(f"<span class='meta-note-pill'>tool: {html.escape(f.tool_ref)}</span>")
        if f.resolution_note:
            meta_notes.append(f"<span class='meta-note-pill'>note: {html.escape(f.resolution_note)}</span>")
        notes_html = f"<div class='meta-notes'>{''.join(meta_notes)}</div>" if meta_notes else ""

        agent_html = f"<div class='agent-name'>{html.escape(f.agent)}</div>" if f.agent else ""
        finding_rows.append(
            f"<tr data-severity='{sev_cls}'>"
            f"<td><span class='pill {sev_cls}'><span class='dot'></span>{html.escape(f.severity or '')}</span></td>"
            f"<td class='loc-cell'><code>{html.escape(f.file or '')}{':' + str(f.line) if f.line else ''}</code>{inline_html}</td>"
            f"<td class='cat-cell'><div class='cat-name'>{html.escape(f.category or 'general')}</div>"
            f"{agent_html}"
            f"{conf_html}</td>"
            f"<td><div class='issue-msg'>{html.escape(f.message or '')}</div>"
            f"{human_html}{sugg_html}{notes_html}"
            f"{_snippet_html(files_by_name.get(f.file), f.line)}</td>"
            "</tr>"
        )

    rows = "".join(finding_rows) or (
        "<tr><td colspan='4'><div class='empty-state'>"
        "<div class='empty-title'>No findings stored for this review.</div>"
        "<div class='empty-desc'>No actionable issues were reported on this pull request.</div>"
        "</div></td></tr>"
    )

    safe_url = _safe_https_url(review.pull_request.pr_url) if review.pull_request else None
    link = (
        f"<a class='btn' href='{html.escape(safe_url, quote=True)}' rel='noopener noreferrer' "
        f"target='_blank'>open on GitHub {_ICO_EXT}</a>"
        if safe_url else ""
    )

    meta_items = []
    if review.commit_sha:
        meta_items.append(f"<span class='meta-item'>commit <code>{html.escape((review.commit_sha or '')[:8])}</code></span>")
    if review.created_at:
        meta_items.append(f"<span class='meta-item'>{review.created_at.strftime('%Y-%m-%d %H:%M')}</span>")
    author = getattr(review.pull_request, "author", None) if review.pull_request else None
    if author:
        meta_items.append(f"<span class='meta-item'>author <code>{html.escape(str(author))}</code></span>")
    if getattr(review, "elapsed_seconds", None) is not None:
        meta_items.append(f"<span class='meta-item'>latency <code>{review.elapsed_seconds:.1f}s</code></span>")
    if getattr(review, "llm_calls", None) is not None:
        meta_items.append(f"<span class='meta-item'>LLM calls <code>{review.llm_calls}</code></span>")
    if getattr(review, "input_tokens", None) is not None or getattr(review, "output_tokens", None) is not None:
        in_t = getattr(review, "input_tokens", 0) or 0
        out_t = getattr(review, "output_tokens", 0) or 0
        meta_items.append(f"<span class='meta-item'>tokens <code>{in_t:,} in / {out_t:,} out</code></span>")

    pr_title = html.escape(review.pull_request.title or "") if review.pull_request else ""
    pr_title_html = f"<div class='hero-pr-title'>{pr_title}</div>" if pr_title else ""

    files_section = ""
    if pr_files:
        file_items = "".join(
            f"<details class='file-details'><summary>{_ICO_CHEVRON}{_ICO_FILE}"
            f"<code>{html.escape(pf.filename)}</code> "
            f"<span class='pill {'info' if pf.status == 'context' else 'low'}'>"
            f"{html.escape(pf.status or 'modified')}</span></summary>"
            f"<div class='file-body'><pre class='snip'>{html.escape((pf.patch or pf.content or '')[:4000])}</pre></div></details>"
            for pf in pr_files
        )
        files_section = (
            "<section class='sec-wrap' aria-label='Stored PR and Context Files'>"
            "<div class='card'>"
            "<div class='card-head'>"
            "<div class='card-title-row'>"
            "<h2 class='card-title'>Stored PR &amp; Context Files</h2>"
            f"<span class='count-chip'>{len(pr_files)}</span>"
            "</div>"
            "</div>"
            f"{file_items}</div></section>"
        )

    banner_html = _notice_banner(notice, error, job_id)
    conflicts_html = _conflicts_section(review, resolutions, active_job)
    status_pill = (
        f"<span class='pill {'ok' if review.status == 'posted' else 'bad'}'>"
        f"<span class='dot'></span>{html.escape(review.status or '')}</span>"
    )
    action_pill = f"<span class='event-chip'>{html.escape(review.action or '')}</span>" if review.action else ""

    body = (
        f"<a class='breadcrumb' href='/dashboard'>{_ICO_BACK}All reviews</a>"
        f"{banner_html}"
        "<section class='hero-card' aria-label='Review overview'>"
        "<div class='hero-accent'></div>"
        "<div class='hero-body'>"
        "<div>"
        "<div class='hero-title-row'>"
        f"<h1>{html.escape(review.repo_name or '')} · PR #{review.pr_number}{_conflict_pill(review)}</h1>"
        f"{status_pill}{action_pill}"
        "</div>"
        f"{pr_title_html}"
        "</div>"
        f"{link}"
        "</div>"
        f"<div class='meta-strip'>{''.join(meta_items)}</div>"
        "</section>"
        f"{conflicts_html}"
        "<section class='sec-wrap' aria-label='Findings'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'>"
        "<h2 class='card-title'>Findings (ordered by severity)</h2>"
        f"<span class='count-chip'>{len(findings)}</span>"
        "</div>"
        f"{sev_tabs_html}"
        "</div>"
        "<div class='table-scroll'><table><thead><tr>"
        "<th>Severity</th><th>Location</th><th>Category</th><th>Issue</th>"
        f"</tr></thead><tbody>{rows}</tbody></table></div>"
        "</div>"
        "</section>"
        f"{files_section}"
        "<section class='sec-wrap' aria-label='Summary comment'>"
        "<div class='card'>"
        "<div class='card-head'>"
        "<div class='card-title-row'><h2 class='card-title'>Summary comment</h2></div>"
        f"<button id='copy-summary-btn' class='btn btn-sm' type='button'>{_ICO_COPY}<span class='copy-lbl'>Copy</span></button>"
        "</div>"
        f"<div id='summary-text' class='summary'>{html.escape(review.summary_report or '')}</div>"
        "</div>"
        "</section>"
    )
    return _page(f"Review #{review.id}", body, active_nav="detail")


@router.post("/dashboard/review/{review_id}/resolve")
async def dashboard_resolve_conflicts(
    review_id: int,
    request: Request,
    db: Session = Depends(get_db),
):
    """Queues a conflict analysis (dry-run) or helper-PR resolution job from the dashboard."""
    if not db:
        raise HTTPException(status_code=503, detail="Database unavailable")

    origin = request.headers.get("Origin")
    if origin and urlsplit(origin).netloc.lower() != request.url.netloc.lower():
        raise HTTPException(status_code=403, detail="Cross-origin request rejected")

    mode = request.query_params.get("mode")
    if not mode:
        raw_body = (await request.body()).decode("utf-8", errors="ignore").strip()
        ctype = (request.headers.get("content-type") or "").lower()
        if "application/json" in ctype and raw_body:
            try:
                data = json.loads(raw_body)
                if isinstance(data, dict):
                    mode = data.get("mode")
            except ValueError:
                pass
        elif raw_body:
            parsed = parse_qs(raw_body, keep_blank_values=False)
            vals = parsed.get("mode")
            if vals:
                mode = vals[0]
    mode = (str(mode) if mode is not None else "helper").strip().lower()
    if mode not in DASHBOARD_RESOLVE_MODES:
        raise HTTPException(
            status_code=400,
            detail="Only 'dry_run' and 'helper' modes are allowed from the dashboard.",
        )

    review = get_review(db, review_id)
    if not review:
        raise HTTPException(status_code=404, detail="Review not found")

    if (review.action or "") == "merged":
        return RedirectResponse(url=f"/dashboard/review/{review_id}?error=merged", status_code=303)

    try:
        active = get_active_resolve_job(db, review.repo_name, review.pr_number)
        if not (isinstance(getattr(active, "id", None), int) and isinstance(getattr(active, "status", None), str)):
            active = None
    except Exception:
        active = None
    if active is not None:
        return RedirectResponse(
            url=f"/dashboard/review/{review_id}?notice=already_running&job_id={active.id}",
            status_code=303,
        )

    pr_obj = getattr(review, "pull_request", None)
    inst_id = getattr(pr_obj, "installation_id", None) if pr_obj is not None else None
    if not (isinstance(inst_id, int) and not isinstance(inst_id, bool) and inst_id > 0):
        inst_id = get_pr_installation_id(db, review.repo_name, review.pr_number)
    if not (isinstance(inst_id, int) and not isinstance(inst_id, bool) and inst_id > 0):
        inst_id = get_installation_id_for_repo(review.repo_name)
    if not (isinstance(inst_id, int) and not isinstance(inst_id, bool) and inst_id > 0):
        return RedirectResponse(url=f"/dashboard/review/{review_id}?error=no_installation", status_code=303)

    job_payload = {
        "action": "resolve_conflicts",
        "repository": {"full_name": review.repo_name},
        "installation": {"id": int(inst_id)},
        "pull_request": {
            "number": review.pr_number,
            "title": getattr(pr_obj, "title", None) if pr_obj is not None else None,
            "html_url": getattr(pr_obj, "pr_url", None) if pr_obj is not None else None,
        },
        "command": {
            "name": "resolve",
            "mode": mode,
            "source": "dashboard",
            "raw": f"dashboard:{mode}",
            "user": "dashboard",
        },
    }
    job = enqueue_review(db, job_payload, action="resolve_conflicts")
    return RedirectResponse(
        url=f"/dashboard/review/{review_id}?notice=queued_{mode}&job_id={job.id}",
        status_code=303,
    )

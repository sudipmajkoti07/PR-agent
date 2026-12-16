"""Enterprise UI primitives, CSS design system, client scripts, and XSS-safe formatters for the PR Agent dashboard."""
import html
import re
from typing import List, Optional, Tuple
from urllib.parse import urlsplit

# Crisp 14-16px Lucide-style inline SVG icons (stroke 1.8)
ICO_BRAND = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='2.1' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='6' cy='6' r='2.5'/><circle cx='18' cy='18' r='2.5'/>"
    "<path d='M6 8.5v9.5M18 15.5V10a4 4 0 0 0-4-4h-2.5'/><path d='m13.5 3.5-2.5 2.5 2.5 2.5'/></svg>"
)
ICO_SEARCH = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='11' cy='11' r='7'/><path d='m20 20-3.5-3.5'/></svg>"
)
ICO_REVIEWS = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.85' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'/>"
    "<path d='M14 2v6h6M9 13h6M9 17h4'/></svg>"
)
ICO_SHIELD = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.85' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z'/>"
    "<path d='M12 8v4M12 16h.01'/></svg>"
)
ICO_CONFLICT = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.85' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='18' cy='18' r='3'/><circle cx='6' cy='6' r='3'/>"
    "<path d='M6 21V9a9 9 0 0 0 9 9'/><path d='M13 6h5v5'/></svg>"
)
ICO_CLOCK = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.85' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='9'/><path d='M12 7v5l3 2'/></svg>"
)
ICO_EXT = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M7 17 17 7M8 7h9v9'/></svg>"
)
ICO_BACK = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M19 12H5M12 19l-7-7 7-7'/></svg>"
)
ICO_CHEVRON = (
    "<svg class='chev' viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='m9 18 6-6-6-6'/></svg>"
)
ICO_ALERT = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'/>"
    "<path d='M12 9v4M12 17h.01'/></svg>"
)
ICO_CHECK = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2.1' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='9'/><path d='m9 12 2 2 4-4'/></svg>"
)
ICO_INFO = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='9'/><path d='M12 16v-4M12 8h.01'/></svg>"
)
ICO_SPARK = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z'/></svg>"
)
ICO_LOCK = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='4' y='11' width='16' height='10' rx='2'/><path d='M8 11V7a4 4 0 0 1 8 0v4'/></svg>"
)
ICO_FILE = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.85' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'/><path d='M14 2v6h6'/></svg>"
)
ICO_SUN = (
    "<svg class='ico-sun' viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='4'/>"
    "<path d='M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41'/></svg>"
)
ICO_MOON = (
    "<svg class='ico-moon' viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z'/></svg>"
)
ICO_COPY = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='9' y='9' width='13' height='13' rx='2'/><path d='M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1'/></svg>"
)
ICO_REFRESH = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M21 12a9 9 0 1 1-2.64-6.36L21 8'/><path d='M21 3v5h-5'/></svg>"
)
ICO_GIT_COMMIT = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='3'/><path d='M3 12h6m6 0h6'/></svg>"
)
ICO_USER = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='8' r='4'/><path d='M4 20c0-3.3 3.6-6 8-6s8 2.7 8 6'/></svg>"
)
ICO_TERMINAL = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<polyline points='4 17 10 11 4 5'/><line x1='12' y1='19' x2='20' y2='19'/></svg>"
)
ICO_KEYBOARD = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='2' y='4' width='20' height='16' rx='2'/>"
    "<path d='M6 8h.01M10 8h.01M14 8h.01M18 8h.01M6 12h.01M10 12h.01M14 12h.01M18 12h.01M8 16h8'/></svg>"
)
ICO_QUEUE = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='3' y='4' width='18' height='4' rx='1'/><rect x='3' y='10' width='18' height='4' rx='1'/>"
    "<rect x='3' y='16' width='18' height='4' rx='1'/></svg>"
)

# Enterprise design system CSS
CSS = """
:root {
  color-scheme: light;
  --site: #f8f9fc;
  --bg: #ffffff;
  --card: #ffffff;
  --surface-subtle: #f4f6fa;
  --surface-hover: #f5f8ff;
  --surface-raised: #ffffff;
  --fg: #0c0d12;
  --fg-secondary: #374151;
  --muted: #5c6577;
  --muted-soft: #858e9f;
  --primary: #1062d4;
  --primary-hover: #0b4db0;
  --primary-fg: #ffffff;
  --blue-wash: #eef4ff;
  --blue-wash-2: #d6e4ff;
  --border: #e2e8f0;
  --border-subtle: #edf1f7;
  --border-strong: #cbd5e1;
  --ring: rgba(16, 98, 212, 0.22);
  --ink-btn: #0c0d12;
  --ink-btn-hover: #1f2430;
  --ink-btn-fg: #ffffff;
  --code-bg: #f6f8fb;
  --code-border: #e2e8f0;
  --code-fg: #1e293b;
  --code-gutter: #94a3b8;
  --success: #0f7644;
  --success-bg: #ecfdf5;
  --success-border: #a7f3d0;
  --destructive: #c42b1c;
  --destructive-bg: #fef2f2;
  --destructive-border: #fecaca;
  --high: #c2410c;
  --high-bg: #fff7ed;
  --high-border: #fed7aa;
  --warning: #a16207;
  --warning-bg: #fefce8;
  --warning-border: #fde68a;
  --conflict: #be123c;
  --conflict-bg: #fff1f2;
  --conflict-border: #fecdd3;
  --info: #475569;
  --info-bg: #f1f5f9;
  --info-border: #cbd5e1;
  --diff-add-bg: #ecfdf5;
  --diff-add-fg: #065f46;
  --diff-add-bar: #10b981;
  --diff-del-bg: #fef2f2;
  --diff-del-fg: #991b1b;
  --diff-del-bar: #ef4444;
  --diff-hunk-bg: #eef4ff;
  --diff-hunk-fg: #1d4ed8;
  --nav-bg: rgba(255, 255, 255, 0.92);
  --shadow-xs: 0 1px 2px rgba(12, 13, 18, 0.04);
  --shadow-sm: 0 1px 3px rgba(12, 13, 18, 0.06), 0 1px 2px rgba(12, 13, 18, 0.03);
  --shadow-md: 0 10px 28px -8px rgba(12, 13, 18, 0.14), 0 2px 6px rgba(12, 13, 18, 0.05);
  --radius-sm: 6px;
  --radius-md: 8px;
  --radius-lg: 10px;
  --font-sans: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

[data-theme="dark"] {
  color-scheme: dark;
  --site: #090c11;
  --bg: #0f141d;
  --card: #121824;
  --surface-subtle: #0e131d;
  --surface-hover: #172031;
  --surface-raised: #161d2b;
  --fg: #edf2f7;
  --fg-secondary: #cbd5e1;
  --muted: #94a3b8;
  --muted-soft: #64748b;
  --primary: #3b82f6;
  --primary-hover: #2563eb;
  --primary-fg: #ffffff;
  --blue-wash: rgba(59, 130, 246, 0.13);
  --blue-wash-2: rgba(59, 130, 246, 0.28);
  --border: #20293b;
  --border-subtle: #1a2232;
  --border-strong: #2e3b52;
  --ring: rgba(59, 130, 246, 0.34);
  --ink-btn: #edf2f7;
  --ink-btn-hover: #ffffff;
  --ink-btn-fg: #090c11;
  --code-bg: #0b0f17;
  --code-border: #1e2738;
  --code-fg: #e2e8f0;
  --code-gutter: #475569;
  --success: #34d399;
  --success-bg: rgba(16, 185, 129, 0.12);
  --success-border: rgba(52, 211, 153, 0.28);
  --destructive: #f87171;
  --destructive-bg: rgba(239, 68, 68, 0.12);
  --destructive-border: rgba(248, 113, 113, 0.28);
  --high: #fb923c;
  --high-bg: rgba(249, 115, 22, 0.12);
  --high-border: rgba(251, 146, 60, 0.28);
  --warning: #fbbf24;
  --warning-bg: rgba(245, 158, 11, 0.12);
  --warning-border: rgba(251, 191, 36, 0.28);
  --conflict: #fb7185;
  --conflict-bg: rgba(244, 63, 94, 0.13);
  --conflict-border: rgba(251, 113, 133, 0.30);
  --info: #94a3b8;
  --info-bg: #182030;
  --info-border: #28354a;
  --diff-add-bg: rgba(16, 185, 129, 0.12);
  --diff-add-fg: #6ee7b7;
  --diff-add-bar: #10b981;
  --diff-del-bg: rgba(239, 68, 68, 0.12);
  --diff-del-fg: #fca5a5;
  --diff-del-bar: #ef4444;
  --diff-hunk-bg: rgba(59, 130, 246, 0.13);
  --diff-hunk-fg: #93c5fd;
  --nav-bg: rgba(15, 20, 29, 0.90);
  --shadow-xs: 0 1px 2px rgba(0, 0, 0, 0.30);
  --shadow-sm: 0 1px 3px rgba(0, 0, 0, 0.38);
  --shadow-md: 0 14px 32px -10px rgba(0, 0, 0, 0.65);
}

*, *::before, *::after { box-sizing: border-box; }
html { -webkit-font-smoothing: antialiased; -moz-osx-font-smoothing: grayscale; scroll-behavior: smooth; }
body {
  margin: 0;
  font-family: var(--font-sans);
  font-size: 13.5px;
  line-height: 1.5;
  color: var(--fg);
  background: var(--site);
  min-height: 100vh;
}
a { color: var(--primary); text-decoration: none; transition: color 0.14s ease; }
a:hover { color: var(--primary-hover); }
button, input, select { font-family: inherit; }

/* Grounded Enterprise Top Navigation Shell */
.topbar-shell {
  position: sticky;
  top: 0;
  z-index: 50;
  background: var(--nav-bg);
  backdrop-filter: blur(12px);
  -webkit-backdrop-filter: blur(12px);
  border-bottom: 1px solid var(--border);
}
.topbar {
  max-width: 1320px;
  margin: 0 auto;
  height: 54px;
  padding: 0 24px;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 16px;
}
.nav-left {
  display: flex;
  align-items: center;
  gap: 20px;
  min-width: 0;
}
.brand-group {
  display: flex;
  align-items: center;
  gap: 10px;
  min-width: 0;
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 9px;
  color: var(--fg);
  font-weight: 650;
  font-size: 14px;
  letter-spacing: -0.02em;
  white-space: nowrap;
}
.brand:hover { color: var(--fg); }
.brand-mark {
  width: 26px;
  height: 26px;
  border-radius: 7px;
  background: var(--primary);
  color: #ffffff;
  display: inline-flex;
  align-items: center;
  justify-content: center;
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.22);
  flex-shrink: 0;
}
.brand-divider {
  color: var(--border-strong);
  font-size: 16px;
  font-weight: 300;
  user-select: none;
}
.brand-env {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 260px;
}
.nav-links {
  display: flex;
  align-items: center;
  gap: 2px;
  height: 54px;
}
.nav-link {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 54px;
  padding: 0 12px;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  transition: color 0.14s ease;
}
.nav-link:hover { color: var(--fg); }
.nav-link.active { color: var(--fg); font-weight: 600; }
.nav-link.active::after {
  content: "";
  position: absolute;
  left: 10px;
  right: 10px;
  bottom: 0;
  height: 2px;
  background: var(--primary);
  border-radius: 2px 2px 0 0;
}
.nav-badge {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  min-width: 18px;
  height: 18px;
  padding: 0 5px;
  border-radius: 999px;
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  background: var(--surface-subtle);
  color: var(--muted);
  border: 1px solid var(--border);
}
.nav-badge.warn {
  background: var(--destructive-bg);
  color: var(--destructive);
  border-color: var(--destructive-border);
}
.nav-badge.live {
  background: var(--blue-wash);
  color: var(--primary);
  border-color: var(--blue-wash-2);
}
.nav-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.health-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border-radius: 6px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
}
.health-dot {
  width: 7px;
  height: 7px;
  border-radius: 999px;
  background: var(--success);
  flex-shrink: 0;
}
.health-pill.degraded .health-dot { background: var(--destructive); }
.health-pill.busy .health-dot { background: var(--primary); }
.icon-btn {
  width: 32px;
  height: 32px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: color 0.14s ease, border-color 0.14s ease, background 0.14s ease;
}
.icon-btn:hover { color: var(--fg); border-color: var(--border-strong); background: var(--surface-subtle); }
.ico-sun { display: none; }
[data-theme="dark"] .ico-sun { display: block; }
[data-theme="dark"] .ico-moon { display: none; }

/* Main Workspace Container */
.wrap {
  max-width: 1320px;
  margin: 0 auto;
  padding: 24px 24px 64px;
}

/* Page Header */
.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 20px;
}
.page-title-col { min-width: 0; }
h1 {
  margin: 0;
  font-size: 22px;
  font-weight: 650;
  letter-spacing: -0.025em;
  line-height: 1.2;
  color: var(--fg);
}
.sub {
  margin-top: 4px;
  font-size: 13.5px;
  color: var(--muted);
  line-height: 1.45;
}
.head-meta {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}

/* Buttons (Enterprise precision geometry) */
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 34px;
  padding: 0 12px;
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  font-weight: 550;
  cursor: pointer;
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--fg);
  box-shadow: var(--shadow-xs);
  transition: background 0.14s ease, border-color 0.14s ease, color 0.14s ease, box-shadow 0.14s ease;
  text-decoration: none;
  white-space: nowrap;
}
.btn:hover {
  background: var(--surface-subtle);
  border-color: var(--border-strong);
  color: var(--fg);
}
.btn:focus-visible, .icon-btn:focus-visible, .seg-btn:focus-visible, .sev-tab:focus-visible {
  outline: none;
  box-shadow: 0 0 0 3px var(--ring);
}
.btn:disabled {
  opacity: 0.6;
  cursor: not-allowed;
}
.btn-ink {
  background: var(--ink-btn);
  border-color: var(--ink-btn);
  color: var(--ink-btn-fg);
}
.btn-ink:hover {
  background: var(--ink-btn-hover);
  border-color: var(--ink-btn-hover);
  color: var(--ink-btn-fg);
}
.btn-primary {
  background: var(--primary);
  border-color: var(--primary);
  color: var(--primary-fg);
  box-shadow: inset 0 1px 0 rgba(255, 255, 255, 0.16), 0 1px 2px rgba(16, 98, 212, 0.25);
}
.btn-primary:hover {
  background: var(--primary-hover);
  border-color: var(--primary-hover);
  color: var(--primary-fg);
}
.btn-ghost {
  background: transparent;
  border-color: transparent;
  box-shadow: none;
  color: var(--muted);
}
.btn-ghost:hover {
  background: var(--surface-subtle);
  border-color: transparent;
  color: var(--fg);
}
.btn-sm { height: 28px; padding: 0 10px; font-size: 12px; }
.btn-xs { height: 24px; padding: 0 8px; font-size: 11.5px; }

/* Executive KPI Grid */
.kpi-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  gap: 14px;
  margin-bottom: 18px;
}
@media (max-width: 980px) { .kpi-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 560px) { .kpi-grid { grid-template-columns: 1fr; } }

.kpi {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  padding: 15px 17px;
  box-shadow: var(--shadow-xs);
  display: flex;
  flex-direction: column;
  gap: 8px;
  color: inherit;
  min-width: 0;
  transition: border-color 0.15s ease, box-shadow 0.15s ease;
}
a.kpi:hover {
  border-color: var(--primary);
  box-shadow: 0 0 0 1px var(--primary), var(--shadow-sm);
  color: inherit;
}
.kpi.kpi-active {
  border-color: var(--primary);
  box-shadow: 0 0 0 1px var(--primary);
  background: var(--blue-wash);
}
.kpi-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.kpi-label {
  font-size: 12px;
  font-weight: 550;
  color: var(--muted);
  letter-spacing: 0.005em;
}
.kpi-ico {
  width: 28px;
  height: 28px;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border-subtle);
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.kpi-ico.accent { background: var(--blue-wash); border-color: var(--blue-wash-2); color: var(--primary); }
.kpi-ico.warn { background: var(--conflict-bg); border-color: var(--conflict-border); color: var(--conflict); }
.kpi-ico.ok { background: var(--success-bg); border-color: var(--success-border); color: var(--success); }
.kpi-val-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 8px;
}
.kpi-val {
  font-size: 25px;
  font-weight: 650;
  letter-spacing: -0.03em;
  line-height: 1.1;
  font-variant-numeric: tabular-nums;
  color: var(--fg);
}
.kpi-delta {
  font-size: 11.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  padding: 1.5px 7px;
  border-radius: 5px;
  border: 1px solid var(--border);
  background: var(--surface-subtle);
  color: var(--muted);
  white-space: nowrap;
}
.kpi-delta.ok { background: var(--success-bg); border-color: var(--success-border); color: var(--success); }
.kpi-delta.bad { background: var(--destructive-bg); border-color: var(--destructive-border); color: var(--destructive); }
.kpi-bar {
  display: flex;
  height: 5px;
  border-radius: 999px;
  background: var(--surface-subtle);
  overflow: hidden;
  gap: 1.5px;
}
.kpi-bar-seg { height: 100%; border-radius: 2px; min-width: 3px; }
.seg-critical { background: var(--destructive); }
.seg-high { background: var(--high); }
.seg-medium { background: #d97706; }
.seg-low { background: var(--primary); }
.seg-info { background: var(--muted-soft); }
.seg-ok { background: var(--success); }
.kpi-sub {
  font-size: 12px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  line-height: 1.4;
}

/* Quick Views + Precision Filter Bar */
.toolbar-card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  margin-bottom: 16px;
  box-shadow: var(--shadow-xs);
  overflow: hidden;
}
.quick-views {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 8px 14px;
  border-bottom: 1px solid var(--border-subtle);
  background: var(--surface-subtle);
}
.view-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.view-tab {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 10px;
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
  border: 1px solid transparent;
  transition: background 0.14s ease, color 0.14s ease, border-color 0.14s ease;
}
.view-tab:hover { color: var(--fg); background: var(--bg); }
.view-tab.active {
  background: var(--bg);
  color: var(--fg);
  font-weight: 600;
  border-color: var(--border);
  box-shadow: var(--shadow-xs);
}
.filter-form-wrap { padding: 10px 14px; }
.filters {
  display: flex;
  gap: 8px;
  flex-wrap: wrap;
  align-items: center;
  margin: 0;
}
.search-wrap {
  position: relative;
  flex: 1 1 260px;
  min-width: 200px;
}
.search-wrap svg {
  position: absolute;
  left: 11px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--muted-soft);
  pointer-events: none;
}
.search-kbd {
  position: absolute;
  right: 9px;
  top: 50%;
  transform: translateY(-50%);
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 600;
  color: var(--muted-soft);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 1px 5px;
  line-height: 1.35;
  pointer-events: none;
}
.filters input[type="text"],
.filters select,
.ctrl-input {
  height: 34px;
  background: var(--bg);
  color: var(--fg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 13px;
  line-height: 1.2;
  transition: border-color 0.14s ease, box-shadow 0.14s ease, background 0.14s ease;
}
.filters input[type="text"] {
  width: 100%;
  padding: 0 32px 0 33px;
}
/* Custom-styled select guarantees vertically centered text across Chromium/Firefox/Safari */
.filters select {
  -webkit-appearance: none;
  -moz-appearance: none;
  appearance: none;
  padding: 0 30px 0 11px;
  cursor: pointer;
  background-image: url("data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' width='12' height='12' viewBox='0 0 24 24' fill='none' stroke='%2364748b' stroke-width='2.2' stroke-linecap='round' stroke-linejoin='round'%3E%3Cpath d='m6 9 6 6 6-6'/%3E%3C/svg%3E");
  background-repeat: no-repeat;
  background-position: right 9px center;
  background-size: 12px 12px;
}
.filters input[type="text"]:hover,
.filters select:hover,
.ctrl-input:hover {
  border-color: var(--border-strong);
}
.filters input[type="text"]:focus,
.filters select:focus,
.ctrl-input:focus {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px var(--ring);
}
.filters input::placeholder, .ctrl-input::placeholder { color: var(--muted-soft); }

/* Panels & Section Structure */
.card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--shadow-xs);
}
.card-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  background: var(--card);
}
.card-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.card-title {
  margin: 0;
  font-size: 14px;
  font-weight: 650;
  letter-spacing: -0.014em;
  color: var(--fg);
}
.card-meta {
  font-size: 12px;
  color: var(--muted);
}
.count-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 8px;
  border-radius: 999px;
  font-size: 11.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  background: var(--surface-subtle);
  color: var(--fg-secondary);
  border: 1px solid var(--border);
}
.count-chip.accent {
  background: var(--blue-wash);
  color: var(--primary);
  border-color: var(--blue-wash-2);
}
.sec-wrap { margin-top: 20px; scroll-margin-top: 70px; }

/* Enterprise Data Tables (Zero Mid-Word Wrapping, Controlled Proportions) */
.table-scroll { width: 100%; overflow-x: auto; }
table.data-table {
  width: 100%;
  border-collapse: collapse;
  table-layout: auto;
}
.data-table th, .data-table td {
  padding: 11px 14px;
  text-align: left;
  border-bottom: 1px solid var(--border-subtle);
  vertical-align: middle;
  font-size: 13px;
}
.data-table thead th {
  background: var(--surface-subtle);
  color: var(--muted);
  font-weight: 600;
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.055em;
  white-space: nowrap;
  padding: 9px 14px;
  border-bottom: 1px solid var(--border);
}
.data-table tbody tr:last-child td { border-bottom: none; }
.data-table tbody tr { transition: background 0.1s ease; }
.data-table tbody tr:hover { background: var(--surface-hover); }
.data-table tbody tr.clickable-row { cursor: pointer; }
.data-table tbody tr.clickable-row:hover .row-arrow { color: var(--primary); transform: translateX(2px); }
.row-arrow {
  color: var(--muted-soft);
  display: inline-flex;
  transition: transform 0.14s ease, color 0.14s ease;
}
.num, .ts { font-variant-numeric: tabular-nums; white-space: nowrap; }
.ts { color: var(--muted); font-size: 12px; }

.rev-link {
  display: inline-flex;
  align-items: center;
  font-weight: 600;
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--primary);
  padding: 2px 7px;
  border-radius: 5px;
  background: var(--blue-wash);
  border: 1px solid var(--blue-wash-2);
  white-space: nowrap;
}
.rev-link:hover { background: var(--blue-wash-2); color: var(--primary-hover); }

/* Primary PR Cell: PR # + Title + Repo/Author/SHA cleanly stacked without mid-word breaks */
.pr-primary-cell { min-width: 240px; max-width: 440px; }
.pr-top-line {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: nowrap;
  min-width: 0;
  line-height: 1.35;
}
.pr-link {
  color: var(--fg);
  font-weight: 650;
  white-space: nowrap;
  flex-shrink: 0;
}
.pr-link:hover { color: var(--primary); }
.pr-title-snippet {
  color: var(--fg-secondary);
  font-weight: 500;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  flex: 1 1 0;
  min-width: 0;
}
.pr-sub-line {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: nowrap;
  min-width: 0;
  margin-top: 3px;
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
}
.repo-name {
  font-weight: 550;
  color: var(--fg-secondary);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 240px;
  display: inline-block;
  vertical-align: bottom;
}
.sub-sep { color: var(--border-strong); }
.sha-mini {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--muted);
}

.event-chip {
  display: inline-flex;
  align-items: center;
  padding: 2px 7px;
  border-radius: 5px;
  font-size: 11.5px;
  font-weight: 550;
  background: var(--surface-subtle);
  color: var(--fg-secondary);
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

.filter-chips { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 5px;
  font-size: 11.5px;
  font-weight: 550;
  background: var(--blue-wash);
  border: 1px solid var(--blue-wash-2);
  color: var(--primary);
}

/* Semantic Status & Severity Pills */
.pill-group { display: flex; flex-wrap: wrap; gap: 4px; align-items: center; }
.pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 2px 8px;
  border-radius: 999px;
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
  border-radius: 999px;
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
.pill.conflict { background: var(--conflict-bg); color: var(--conflict); border-color: var(--conflict-border); }

.mut { color: var(--muted); }
code {
  font-family: var(--font-mono);
  background: var(--code-bg);
  border: 1px solid var(--code-border);
  color: var(--code-fg);
  padding: 1px 5px;
  border-radius: 5px;
  font-size: 11.5px;
}
.inline-code {
  font-family: var(--font-mono);
  background: var(--code-bg);
  border: 1px solid var(--code-border);
  color: var(--code-fg);
  padding: 0.5px 5px;
  border-radius: 4px;
  font-size: 0.91em;
}

/* Expandable Job Error Diagnostics */
.job-err-cell { max-width: 360px; min-width: 0; }
.err-details { max-width: 100%; }
.err-details summary {
  list-style: none;
  cursor: pointer;
  display: flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  color: var(--destructive);
  font-family: var(--font-mono);
  font-size: 11.5px;
}
.err-details summary::-webkit-details-marker { display: none; }
.err-preview {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 240px;
}
@media (max-width: 1020px) { .err-preview { max-width: 145px; } }
.err-toggle-lbl {
  font-family: var(--font-sans);
  font-size: 11px;
  font-weight: 600;
  color: var(--primary);
  white-space: nowrap;
}
.err-full-box {
  margin-top: 8px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--destructive-bg);
  border: 1px solid var(--destructive-border);
  color: var(--destructive);
  font-family: var(--font-mono);
  font-size: 11.5px;
  line-height: 1.5;
  white-space: pre-wrap;
  word-break: break-word;
  max-height: 220px;
  overflow-y: auto;
}
.err-actions {
  margin-top: 6px;
  display: flex;
  justify-content: flex-end;
}

/* Segmented controls (Rendered/Raw, Queue tabs, etc.) */
.seg-group {
  display: inline-flex;
  align-items: center;
  padding: 2px;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  gap: 2px;
}
.seg-btn {
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted);
  border-radius: 4px;
  padding: 3px 9px;
  font-size: 12px;
  font-weight: 550;
  cursor: pointer;
  transition: background 0.12s ease, color 0.12s ease, border-color 0.12s ease;
  white-space: nowrap;
}
.seg-btn:hover { color: var(--fg); }
.seg-btn.active {
  background: var(--bg);
  color: var(--fg);
  border-color: var(--border);
  box-shadow: var(--shadow-xs);
}

/* Empty states */
.empty-state {
  text-align: center;
  padding: 40px 20px;
  color: var(--muted);
}
.empty-title { font-size: 13.5px; font-weight: 600; color: var(--fg); margin-bottom: 4px; }
.empty-desc { font-size: 12.5px; color: var(--muted); }

/* ================= Review Detail Page ================= */
.detail-top-bar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  margin-bottom: 14px;
}
.breadcrumb-trail {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--muted);
}
.breadcrumb {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 550;
  color: var(--fg-secondary);
  padding: 4px 10px 4px 8px;
  border-radius: var(--radius-sm);
  background: var(--card);
  border: 1px solid var(--border);
  box-shadow: var(--shadow-xs);
  transition: border-color 0.14s ease, background 0.14s ease, color 0.14s ease;
}
.breadcrumb:hover { color: var(--fg); border-color: var(--border-strong); background: var(--surface-subtle); }

/* Hero Executive Card (Pinned right action, zero wrapping defects) */
.hero-card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--shadow-xs);
  margin-bottom: 16px;
}
.hero-body {
  padding: 18px 20px 16px;
  display: flex;
  align-items: flex-start;
  justify-content: space-between;
  gap: 16px;
}
.hero-main { flex: 1 1 0; min-width: 0; }
.hero-actions {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.hero-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.hero-title-row h1 {
  font-size: 20px;
  line-height: 1.25;
  overflow-wrap: anywhere;
}
.hero-pr-title {
  margin-top: 6px;
  font-size: 14.5px;
  font-weight: 500;
  color: var(--fg-secondary);
  line-height: 1.45;
}
.meta-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 16px;
  padding: 10px 20px;
  background: var(--surface-subtle);
  border-top: 1px solid var(--border-subtle);
  font-size: 12px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}
.meta-item {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.hero-summary-grid {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  border-top: 1px solid var(--border);
  background: var(--card);
}
@media (max-width: 900px) { .hero-summary-grid { grid-template-columns: repeat(2, minmax(0, 1fr)); } }
@media (max-width: 520px) { .hero-summary-grid { grid-template-columns: 1fr; } }
.hero-stat {
  padding: 12px 18px;
  border-right: 1px solid var(--border-subtle);
  min-width: 0;
  display: flex;
  flex-direction: column;
  gap: 4px;
}
.hero-stat:last-child { border-right: none; }
.hero-stat-lbl {
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--muted);
}
.hero-stat-val {
  font-size: 15px;
  font-weight: 650;
  color: var(--fg);
  font-variant-numeric: tabular-nums;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.hero-stat-sub { font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; }

/* Sticky Section Jump Sub-Navigation */
.jump-nav {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
  margin-bottom: 16px;
  padding: 6px 8px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  box-shadow: var(--shadow-xs);
}
.jump-link {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 5px 10px;
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  font-weight: 550;
  color: var(--muted);
  transition: background 0.12s ease, color 0.12s ease;
}
.jump-link:hover { background: var(--surface-subtle); color: var(--fg); }

/* Notification Banners */
.banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 11px 14px;
  border-radius: var(--radius-md);
  margin-bottom: 14px;
  font-size: 13px;
  line-height: 1.5;
  border: 1px solid var(--border);
}
.banner svg { flex-shrink: 0; margin-top: 2px; }
.banner.ok { background: var(--success-bg); color: var(--success); border-color: var(--success-border); }
.banner.bad { background: var(--destructive-bg); color: var(--destructive); border-color: var(--destructive-border); }
.banner.info { background: var(--blue-wash); color: var(--primary); border-color: var(--blue-wash-2); }

/* ================= Enterprise Findings Inspector (Zero Clipping!) ================= */
.findings-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 10px 16px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
}
.sev-tabs {
  display: flex;
  align-items: center;
  gap: 5px;
  flex-wrap: wrap;
}
.sev-tab {
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--muted);
  border-radius: var(--radius-sm);
  padding: 4px 9px;
  font-size: 12px;
  font-weight: 550;
  cursor: pointer;
  transition: all 0.12s ease;
}
.sev-tab:hover { border-color: var(--border-strong); color: var(--fg); }
.sev-tab.active {
  background: var(--primary);
  border-color: var(--primary);
  color: #ffffff;
}
.findings-controls {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.finding-search-wrap {
  position: relative;
  width: 220px;
}
.finding-search-wrap svg {
  position: absolute;
  left: 9px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--muted-soft);
  pointer-events: none;
}
.finding-search-wrap input {
  width: 100%;
  height: 30px;
  padding: 0 10px 0 28px;
  font-size: 12.5px;
}
.findings-list {
  display: flex;
  flex-direction: column;
}
.finding-item {
  position: relative;
  padding: 16px 18px 16px 20px;
  border-bottom: 1px solid var(--border);
  border-left: 3px solid var(--border);
  background: var(--card);
  min-width: 0;
  transition: background 0.12s ease;
}
.finding-item:last-child { border-bottom: none; }
.finding-item:hover { background: var(--surface-hover); }
.finding-item.sev-critical { border-left-color: var(--destructive); }
.finding-item.sev-high { border-left-color: var(--high); }
.finding-item.sev-medium { border-left-color: #d97706; }
.finding-item.sev-low { border-left-color: var(--primary); }
.finding-item.sev-info { border-left-color: var(--muted-soft); }

.finding-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 10px;
}
.finding-head-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
.finding-head-right {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
  flex-shrink: 0;
}
.finding-loc {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  max-width: 100%;
  min-width: 0;
}
.finding-loc code {
  font-size: 12px;
  font-weight: 550;
  padding: 2px 7px;
  overflow-wrap: anywhere;
  word-break: normal;
}
.cat-badge {
  display: inline-flex;
  align-items: center;
  padding: 2px 8px;
  border-radius: 5px;
  font-size: 11.5px;
  font-weight: 600;
  text-transform: capitalize;
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  color: var(--fg-secondary);
}
.inline-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 8px;
  border-radius: 5px;
  font-size: 11px;
  font-weight: 600;
  background: var(--blue-wash);
  color: var(--primary);
  border: 1px solid var(--blue-wash-2);
  white-space: nowrap;
}
.agent-chips {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.agent-chip {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--muted);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 1px 6px;
}
.conf-inline {
  display: inline-flex;
  align-items: center;
  gap: 7px;
}
.conf-txt {
  font-size: 11.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.conf-bar {
  display: block;
  height: 5px;
  width: 64px;
  border-radius: 999px;
  background: var(--border);
  overflow: hidden;
  flex-shrink: 0;
}
.conf-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--primary);
}
.finding-body {
  min-width: 0;
  max-width: 100%;
}
.issue-msg {
  font-size: 13.5px;
  font-weight: 500;
  color: var(--fg);
  line-height: 1.58;
  max-width: 92ch;
  overflow-wrap: break-word;
}
.callout {
  margin-top: 9px;
  padding: 8px 12px;
  border-radius: var(--radius-md);
  font-size: 12.5px;
  line-height: 1.5;
  display: flex;
  align-items: flex-start;
  gap: 8px;
  max-width: 100%;
  overflow-wrap: break-word;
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
  font-weight: 550;
}
.callout-label {
  font-weight: 650;
  margin-right: 4px;
}
.meta-notes {
  display: flex;
  flex-wrap: wrap;
  gap: 6px;
  margin-top: 9px;
}
.meta-note-pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 11.5px;
  color: var(--muted);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: 5px;
  padding: 2.5px 8px;
  max-width: 100%;
  overflow-wrap: anywhere;
  line-height: 1.4;
}

/* Code Snippets, Numbered Code & Unified Diff Viewer */
.snip {
  margin: 10px 0 0;
  padding: 10px 12px;
  background: var(--code-bg);
  border: 1px solid var(--code-border);
  color: var(--code-fg);
  border-radius: var(--radius-md);
  overflow-x: auto;
  max-width: 100%;
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.55;
  tab-size: 4;
}
.snip-line {
  display: block;
  min-width: max-content;
}
.snip-hl {
  display: block;
  margin: 0 -12px;
  padding: 0 12px 0 9.5px;
  background: var(--blue-wash);
  border-left: 2.5px solid var(--primary);
  color: var(--fg);
  font-weight: 550;
}
.snip.resolved {
  border-color: var(--success-border);
  border-left: 3px solid var(--success);
  background: var(--success-bg);
}
.code-lines {
  display: table;
  width: 100%;
  border-collapse: collapse;
}
.code-row { display: table-row; }
.code-ln {
  display: table-cell;
  width: 1%;
  min-width: 34px;
  padding-right: 12px;
  text-align: right;
  color: var(--code-gutter);
  user-select: none;
  white-space: nowrap;
  font-variant-numeric: tabular-nums;
}
.code-txt {
  display: table-cell;
  white-space: pre;
}

/* Unified diff highlighting */
.diff-view {
  margin: 0;
  padding: 8px 0;
  background: var(--code-bg);
  border: 1px solid var(--code-border);
  border-radius: var(--radius-md);
  overflow-x: auto;
  max-width: 100%;
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.55;
}
.diff-line {
  display: block;
  padding: 0 12px;
  white-space: pre;
  min-width: max-content;
}
.diff-add {
  background: var(--diff-add-bg);
  color: var(--diff-add-fg);
  border-left: 2.5px solid var(--diff-add-bar);
  padding-left: 9.5px;
}
.diff-del {
  background: var(--diff-del-bg);
  color: var(--diff-del-fg);
  border-left: 2.5px solid var(--diff-del-bar);
  padding-left: 9.5px;
}
.diff-hunk {
  background: var(--diff-hunk-bg);
  color: var(--diff-hunk-fg);
  font-weight: 550;
  padding-top: 2px;
  padding-bottom: 2px;
}
.diff-ctx { color: var(--code-fg); }
.diff-stats {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-family: var(--font-mono);
  font-size: 11.5px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
}
.stat-add { color: var(--success); }
.stat-del { color: var(--destructive); }

/* ================= Merge Conflicts Workspace ================= */
.conflict-bar {
  display: flex;
  justify-content: space-between;
  align-items: center;
  gap: 12px;
  flex-wrap: wrap;
  padding: 12px 16px;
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
  padding: 11px 16px;
  font-size: 13px;
  font-weight: 600;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  transition: background 0.12s ease;
}
.file-details summary::-webkit-details-marker { display: none; }
.file-details summary:hover { background: var(--surface-hover); }
.file-sum-left {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  min-width: 0;
}
.file-sum-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-shrink: 0;
}
.file-details .chev { color: var(--muted); transition: transform 0.15s ease; flex-shrink: 0; }
.file-details[open] > summary .chev { transform: rotate(90deg); color: var(--primary); }
.file-body { padding: 0 16px 16px; }

.hunk {
  margin: 12px 0 0;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.hunk-hdr {
  padding: 9px 14px;
  background: var(--surface-subtle);
  border-bottom: 1px solid var(--border);
  font-size: 12px;
  color: var(--muted);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  flex-wrap: wrap;
  font-variant-numeric: tabular-nums;
}
.hunk-hdr-left {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
}
.hunk-body { padding: 12px 14px 14px; }
.hunk-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: 12px;
}
@media (max-width: 820px) { .hunk-grid { grid-template-columns: 1fr; } }
.hunk-pane { min-width: 0; display: flex; flex-direction: column; }
.hunk-pane-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  padding: 6px 10px;
  background: var(--surface-subtle);
  border: 1px solid var(--code-border);
  border-bottom: none;
  border-radius: var(--radius-md) var(--radius-md) 0 0;
  font-size: 11.5px;
  color: var(--fg-secondary);
}
.hunk-pane-head.ours { border-top: 2px solid var(--primary); }
.hunk-pane-head.theirs { border-top: 2px solid var(--muted-soft); }
.hunk-pane-tag {
  font-size: 10.5px;
  font-weight: 650;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--muted);
}
.hunk-branch-code {
  font-family: var(--font-mono);
  font-size: 11.5px;
  font-weight: 550;
  color: var(--fg);
  background: var(--bg);
  border: 1px solid var(--border);
  padding: 0.5px 6px;
  border-radius: 4px;
  text-transform: none;
}
.hunk-pane .snip {
  margin-top: 0;
  border-radius: 0 0 var(--radius-md) var(--radius-md);
  max-height: 360px;
}
.res-box {
  margin-top: 12px;
  padding-top: 12px;
  border-top: 1px dashed var(--border-strong);
}
.res-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  margin-bottom: 6px;
}
.res-meta {
  display: flex;
  align-items: center;
  gap: 7px;
  flex-wrap: wrap;
  font-size: 12px;
  font-weight: 600;
  color: var(--fg);
}
.res-meta svg { color: var(--success); }
.note {
  margin: 6px 0;
  font-size: 13px;
  color: var(--muted);
  line-height: 1.5;
}

/* ================= Rendered Markdown Summary ================= */
.summary-rendered {
  padding: 18px 22px 20px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--fg);
  max-width: 96ch;
  overflow-wrap: break-word;
}
.summary-raw {
  margin: 0;
  padding: 18px 22px;
  background: var(--code-bg);
  color: var(--code-fg);
  font-family: var(--font-mono);
  font-size: 12px;
  line-height: 1.6;
  white-space: pre-wrap;
  word-break: break-word;
  overflow-x: auto;
}
.md-h2 {
  margin: 16px 0 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 16px;
  font-weight: 650;
  letter-spacing: -0.018em;
  color: var(--fg);
}
.md-h2:first-child, .md-h3:first-child, .md-h4:first-child, .md-p:first-child { margin-top: 0; }
.md-h3 {
  margin: 16px 0 6px;
  font-size: 14.5px;
  font-weight: 650;
  color: var(--fg);
}
.md-h4 {
  margin: 12px 0 5px;
  font-size: 13.5px;
  font-weight: 650;
  color: var(--fg-secondary);
}
.md-p { margin: 8px 0; }
.md-hr { border: none; border-top: 1px solid var(--border); margin: 14px 0; }
.md-quote {
  margin: 10px 0;
  padding: 9px 13px;
  border-left: 3px solid var(--primary);
  background: var(--surface-subtle);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  color: var(--fg-secondary);
  font-size: 13px;
}
.md-quote.md-quote-warn {
  border-left-color: #d97706;
  background: var(--warning-bg);
  color: var(--warning);
}
.md-list {
  margin: 8px 0;
  padding-left: 20px;
}
.md-list li { margin: 4px 0; }
.md-table-wrap {
  margin: 10px 0;
  overflow-x: auto;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
}
.md-table {
  width: 100%;
  border-collapse: collapse;
  font-size: 12.5px;
}
.md-table th, .md-table td {
  padding: 8px 12px;
  border-bottom: 1px solid var(--border-subtle);
  text-align: left;
  vertical-align: top;
}
.md-table thead th {
  background: var(--surface-subtle);
  font-weight: 600;
  color: var(--muted);
  font-size: 11.5px;
  border-bottom: 1px solid var(--border);
}
.md-table tbody tr:last-child td { border-bottom: none; }
.md-details {
  margin: 10px 0;
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  background: var(--surface-subtle);
  overflow: hidden;
}
.md-details > summary {
  list-style: none;
  cursor: pointer;
  padding: 9px 12px;
  font-size: 12.5px;
  font-weight: 600;
  color: var(--fg);
  display: flex;
  align-items: center;
  gap: 7px;
}
.md-details > summary::-webkit-details-marker { display: none; }
.md-details > summary:hover { background: var(--surface-hover); }
.md-details[open] > summary .chev { transform: rotate(90deg); color: var(--primary); }
.md-details-body {
  padding: 10px 14px 12px;
  background: var(--card);
  border-top: 1px solid var(--border);
}
.md-code-wrap { margin: 10px 0; }
.md-code-lang {
  display: inline-block;
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 600;
  text-transform: uppercase;
  color: var(--muted);
  background: var(--surface-subtle);
  border: 1px solid var(--code-border);
  border-bottom: none;
  padding: 2px 8px;
  border-radius: 5px 5px 0 0;
}
.md-code-wrap .snip { margin-top: 0; border-top-left-radius: 0; }

/* Agent Diagnostics Panel */
.diag-tabs {
  display: flex;
  gap: 4px;
  flex-wrap: wrap;
  padding: 10px 16px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
}
.diag-panel { padding: 14px 18px; }
.diag-panel[hidden] { display: none; }

/* Keyboard Shortcut Modal */
.modal-backdrop {
  position: fixed;
  inset: 0;
  z-index: 100;
  background: rgba(9, 12, 17, 0.55);
  backdrop-filter: blur(3px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}
.modal-backdrop[hidden] { display: none; }
.modal-card {
  width: 100%;
  max-width: 400px;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  box-shadow: var(--shadow-md);
  overflow: hidden;
}
.modal-head {
  display: flex;
  align-items: center;
  justify-content: space-between;
  padding: 12px 16px;
  border-bottom: 1px solid var(--border);
  font-weight: 650;
  font-size: 13.5px;
}
.shortcut-list {
  padding: 10px 16px 14px;
  display: flex;
  flex-direction: column;
  gap: 8px;
}
.shortcut-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  font-size: 12.5px;
  color: var(--fg-secondary);
}
.kbd {
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 600;
  padding: 2px 6px;
  border-radius: 4px;
  background: var(--surface-subtle);
  border: 1px solid var(--border-strong);
  color: var(--fg);
}

/* Footer */
.foot {
  margin-top: 36px;
  padding-top: 16px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--muted);
}

/* Responsive Refinements */
@media (max-width: 1020px) {
  .hide-md { display: none; }
  .brand-env, .brand-divider { display: none; }
  .pr-primary-cell { max-width: 260px; min-width: 180px; }
  .data-table th, .data-table td { padding: 10px 10px; }
}
@media (max-width: 720px) {
  .topbar { padding: 0 14px; }
  .nav-links { display: none; }
  .health-pill { display: none; }
  .wrap { padding: 16px 14px 48px; }
  .hero-body { flex-direction: column; }
  .hero-actions { width: 100%; justify-content: flex-start; }
  .data-table th, .data-table td { padding: 10px 10px; }
  .finding-search-wrap { width: 100%; }
}
"""

HEAD_SCRIPT = """
(function(){
  try {
    var t = localStorage.getItem('pragent-theme');
    if (t === 'dark' || t === 'light') {
      document.documentElement.setAttribute('data-theme', t);
    }
  } catch (e) {}
})();
"""

BODY_SCRIPT = """
(function(){
  function toggleTheme(){
    var cur = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    var next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    try { localStorage.setItem('pragent-theme', next); } catch (e) {}
  }
  var themeBtn = document.getElementById('theme-toggle');
  if (themeBtn) themeBtn.addEventListener('click', toggleTheme);

  // Generic copy helper (data-copy-target or data-copy-text)
  function copyText(text, btn){
    if (!navigator.clipboard) return;
    navigator.clipboard.writeText(text || '').then(function(){
      var lbl = btn.querySelector('.copy-lbl');
      var orig = lbl ? lbl.textContent : btn.textContent;
      if (lbl) lbl.textContent = 'Copied';
      else btn.textContent = 'Copied';
      setTimeout(function(){
        if (lbl) lbl.textContent = orig;
        else btn.textContent = orig;
      }, 1500);
    }).catch(function(){});
  }
  document.querySelectorAll('[data-copy-text]').forEach(function(btn){
    btn.addEventListener('click', function(e){
      e.stopPropagation();
      copyText(btn.getAttribute('data-copy-text'), btn);
    });
  });
  document.querySelectorAll('[data-copy-target]').forEach(function(btn){
    btn.addEventListener('click', function(e){
      e.stopPropagation();
      var el = document.getElementById(btn.getAttribute('data-copy-target'));
      if (!el) return;
      var codeRows = el.querySelectorAll('.code-txt');
      var txt = codeRows.length
        ? Array.prototype.map.call(codeRows, function(n){ return n.textContent || ''; }).join('\n')
        : (el.textContent || '');
      copyText(txt, btn);
    });
  });
  var copySummaryBtn = document.getElementById('copy-summary-btn');
  if (copySummaryBtn) {
    copySummaryBtn.addEventListener('click', function(){
      var el = document.getElementById('summary-text');
      if (el) copyText(el.textContent || '', copySummaryBtn);
    });
  }

  // Summary Rendered / Raw toggle
  var sumRendered = document.getElementById('summary-rendered');
  var sumRaw = document.getElementById('summary-text');
  document.querySelectorAll('[data-summary-view]').forEach(function(btn){
    btn.addEventListener('click', function(){
      var mode = btn.getAttribute('data-summary-view');
      document.querySelectorAll('[data-summary-view]').forEach(function(b){
        b.classList.toggle('active', b === btn);
      });
      if (sumRendered && sumRaw) {
        sumRendered.hidden = (mode === 'raw');
        sumRaw.hidden = (mode !== 'raw');
      }
    });
  });

  // Findings combined filter (severity tab + live text search + human-review toggle)
  var activeSev = 'all';
  var humanOnly = false;
  var findingSearch = document.getElementById('finding-search');
  var findingItems = document.querySelectorAll('.finding-item[data-severity]');
  var findingCountEl = document.getElementById('findings-visible-count');
  var findingEmptyEl = document.getElementById('findings-filter-empty');

  function applyFindingFilters(){
    if (!findingItems.length) return;
    var q = (findingSearch && findingSearch.value || '').trim().toLowerCase();
    var shown = 0;
    findingItems.forEach(function(item){
      var sevOk = (!activeSev || activeSev === 'all' || item.getAttribute('data-severity') === activeSev);
      var humOk = (!humanOnly || item.getAttribute('data-human') === '1');
      var hay = (item.getAttribute('data-search') || '').toLowerCase();
      var qOk = (!q || hay.indexOf(q) !== -1);
      var vis = sevOk && humOk && qOk;
      item.style.display = vis ? '' : 'none';
      if (vis) shown++;
    });
    if (findingCountEl) {
      findingCountEl.textContent = (shown === findingItems.length)
        ? String(findingItems.length)
        : (shown + ' / ' + findingItems.length);
    }
    if (findingEmptyEl) {
      findingEmptyEl.hidden = (shown > 0);
    }
  }
  document.querySelectorAll('.sev-tab').forEach(function(tab){
    tab.addEventListener('click', function(){
      activeSev = tab.getAttribute('data-sev') || 'all';
      document.querySelectorAll('.sev-tab').forEach(function(x){ x.classList.toggle('active', x === tab); });
      applyFindingFilters();
    });
  });
  var humanBtn = document.getElementById('human-review-toggle');
  if (humanBtn) {
    humanBtn.addEventListener('click', function(){
      humanOnly = !humanOnly;
      humanBtn.classList.toggle('active', humanOnly);
      applyFindingFilters();
    });
  }
  if (findingSearch) {
    findingSearch.addEventListener('input', applyFindingFilters);
  }

  // Job Queue client-side status tabs
  var jobRows = document.querySelectorAll('tr[data-job-status]');
  document.querySelectorAll('[data-job-filter]').forEach(function(btn){
    btn.addEventListener('click', function(){
      var target = btn.getAttribute('data-job-filter');
      document.querySelectorAll('[data-job-filter]').forEach(function(b){ b.classList.toggle('active', b === btn); });
      jobRows.forEach(function(row){
        var st = row.getAttribute('data-job-status') || '';
        var show = (target === 'all')
          || (target === 'active' && (st === 'queued' || st === 'running'))
          || (st === target);
        row.style.display = show ? '' : 'none';
      });
    });
  });

  // Agent diagnostics tab switcher
  document.querySelectorAll('[data-diag-tab]').forEach(function(btn){
    btn.addEventListener('click', function(){
      var key = btn.getAttribute('data-diag-tab');
      document.querySelectorAll('[data-diag-tab]').forEach(function(b){ b.classList.toggle('active', b === btn); });
      document.querySelectorAll('[data-diag-panel]').forEach(function(p){
        p.hidden = (p.getAttribute('data-diag-panel') !== key);
      });
    });
  });

  // Clickable table rows (skip interactive children and text selection)
  document.querySelectorAll('tr[data-href]').forEach(function(row){
    row.addEventListener('click', function(e){
      if (e.target.closest('a, button, details, summary, input, select')) return;
      var sel = window.getSelection && window.getSelection().toString();
      if (sel) return;
      var href = row.getAttribute('data-href');
      if (href) window.location.href = href;
    });
  });

  // Prevent double-submit on conflict resolution POST forms
  document.querySelectorAll('form[data-resolve-form]').forEach(function(form){
    form.addEventListener('submit', function(){
      var btn = form.querySelector('button[type="submit"]');
      if (btn) {
        btn.disabled = true;
        btn.textContent = 'Queuing...';
      }
    });
  });

  // Keyboard shortcuts modal + global hotkeys
  var modal = document.getElementById('shortcuts-modal');
  var openModalBtn = document.getElementById('shortcuts-btn');
  var closeModalBtn = document.getElementById('shortcuts-close');
  function setModal(open){ if (modal) modal.hidden = !open; }
  if (openModalBtn) openModalBtn.addEventListener('click', function(){ setModal(true); });
  if (closeModalBtn) closeModalBtn.addEventListener('click', function(){ setModal(false); });
  if (modal) {
    modal.addEventListener('click', function(e){ if (e.target === modal) setModal(false); });
  }

  document.addEventListener('keydown', function(e){
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    var tag = (document.activeElement && document.activeElement.tagName || '').toLowerCase();
    var inField = (tag === 'input' || tag === 'textarea' || tag === 'select');
    if (e.key === 'Escape') {
      if (modal && !modal.hidden) { setModal(false); return; }
      if (inField) { document.activeElement.blur(); return; }
    }
    if (inField) return;
    if (e.key === '/') {
      var target = document.getElementById('repo-filter') || document.getElementById('finding-search');
      if (target) { e.preventDefault(); target.focus(); target.select(); }
    } else if (e.key === '?') {
      e.preventDefault();
      setModal(modal ? modal.hidden : false);
    } else if (e.key === 't') {
      toggleTheme();
    }
  });
})();
"""


def safe_https_url(url: Optional[str]) -> Optional[str]:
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


_INLINE_CODE_RE = re.compile(r"`([^`\n]+)`")
_BOLD_RE = re.compile(r"\*\*([^\s*](?:[^*\n]*[^\s*])?)\*\*")
_ITALIC_RE = re.compile(r"(?<!\*)\*([^\s*](?:[^*\n]*[^\s*])?)\*(?!\*)")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https://[^)\s]+)\)")
_HTML_CODE_TAG_RE = re.compile(r"&lt;code&gt;(.*?)&lt;/code&gt;")
_DETAILS_OPEN_RE = re.compile(r"^<details>\s*<summary>(.*?)</summary>\s*$", re.IGNORECASE)


def format_inline_markdown(text: str) -> str:
    """Safely formats inline code, bold, italic, and https links after HTML-escaping all raw input."""
    if not text:
        return ""
    escaped = html.escape(text)
    tokens: List[str] = []

    def _stash(snippet: str) -> str:
        idx = len(tokens)
        tokens.append(snippet)
        return f"\x00TOK{idx}\x00"

    # Protect inline backtick code spans first so asterisks inside code are not italicized
    escaped = _INLINE_CODE_RE.sub(lambda m: _stash(f"<code class='inline-code'>{m.group(1)}</code>"), escaped)
    # Also support safe escaped <code>...</code> inside PR-Agent summaries
    escaped = _HTML_CODE_TAG_RE.sub(lambda m: _stash(f"<code class='inline-code'>{m.group(1)}</code>"), escaped)

    def _link_repl(m: re.Match) -> str:
        label = m.group(1)
        raw_url = html.unescape(m.group(2))
        ok_url = safe_https_url(raw_url)
        if not ok_url:
            return m.group(0)
        return _stash(
            f"<a href='{html.escape(ok_url, quote=True)}' target='_blank' rel='noopener noreferrer'>{label}</a>"
        )

    escaped = _MD_LINK_RE.sub(_link_repl, escaped)
    escaped = _BOLD_RE.sub(r"<strong>\1</strong>", escaped)
    escaped = _ITALIC_RE.sub(r"<em>\1</em>", escaped)

    for idx, snippet in enumerate(tokens):
        escaped = escaped.replace(f"\x00TOK{idx}\x00", snippet)
    return escaped


def _is_table_sep(line: str) -> bool:
    s = line.strip()
    if "|" not in s:
        return False
    cells = [c.strip() for c in s.strip("|").split("|")]
    return bool(cells) and all(re.match(r"^:?-{3,}:?$", c) for c in cells)


def _split_table_row(line: str) -> List[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def render_markdown(raw: Optional[str]) -> str:
    """XSS-safe pure-Python GitHub-Flavored Markdown renderer for PR Agent summary comments."""
    if not raw or not raw.strip():
        return "<div class='empty-desc'>No summary comment stored.</div>"

    lines = raw.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: List[str] = []
    i = 0
    n = len(lines)
    open_details = 0

    while i < n:
        line = lines[i]
        stripped = line.strip()

        if not stripped:
            i += 1
            continue

        # Safe PR-Agent <details><summary>...</summary> open
        m_det = _DETAILS_OPEN_RE.match(stripped)
        if m_det:
            summary_inner = format_inline_markdown(m_det.group(1))
            out.append(
                f"<details class='md-details'><summary>{ICO_CHEVRON}<span>{summary_inner}</span></summary>"
                "<div class='md-details-body'>"
            )
            open_details += 1
            i += 1
            continue

        # Safe </details> close
        if stripped.lower() == "</details>" and open_details > 0:
            out.append("</div></details>")
            open_details -= 1
            i += 1
            continue

        # Fenced code block ```lang
        if stripped.startswith("```"):
            lang = re.sub(r"[^a-zA-Z0-9_+-]", "", stripped[3:].strip())[:24]
            code_lines: List[str] = []
            i += 1
            while i < n and not lines[i].strip().startswith("```"):
                code_lines.append(lines[i])
                i += 1
            if i < n:
                i += 1
            code_body = "\n".join(code_lines)
            lang_hdr = f"<div class='md-code-lang'>{html.escape(lang)}</div>" if lang else ""
            if lang.lower() == "diff":
                out.append(f"<div class='md-code-wrap'>{lang_hdr}{render_diff_html(code_body, max_chars=12000)}</div>")
            else:
                out.append(
                    f"<div class='md-code-wrap'>{lang_hdr}<pre class='snip'>{html.escape(code_body)}</pre></div>"
                )
            continue

        # Headings #, ##, ###, ####
        m_hdr = re.match(r"^(#{1,4})\s+(.+)$", stripped)
        if m_hdr:
            lvl = len(m_hdr.group(1))
            tag = "h2" if lvl <= 2 else ("h3" if lvl == 3 else "h4")
            cls = f"md-{tag}"
            out.append(f"<{tag} class='{cls}'>{format_inline_markdown(m_hdr.group(2))}</{tag}>")
            i += 1
            continue

        # Horizontal rule
        if re.match(r"^([-*_])\1{2,}$", stripped):
            out.append("<hr class='md-hr'>")
            i += 1
            continue

        # Blockquote
        if stripped.startswith(">"):
            q_lines: List[str] = []
            while i < n and lines[i].strip().startswith(">"):
                q_lines.append(re.sub(r"^>\s?", "", lines[i].strip()))
                i += 1
            joined = " ".join(q_lines)
            q_cls = "md-quote md-quote-warn" if ("⚠" in joined or "warning" in joined.lower() or "conflict" in joined.lower()) else "md-quote"
            out.append(f"<blockquote class='{q_cls}'>{format_inline_markdown(joined)}</blockquote>")
            continue

        # GFM Table
        if "|" in stripped and i + 1 < n and _is_table_sep(lines[i + 1]):
            headers = _split_table_row(stripped)
            i += 2
            body_rows: List[List[str]] = []
            while i < n and "|" in lines[i].strip() and lines[i].strip():
                body_rows.append(_split_table_row(lines[i]))
                i += 1
            th_html = "".join(f"<th>{format_inline_markdown(h)}</th>" for h in headers)
            tr_html = "".join(
                "<tr>" + "".join(f"<td>{format_inline_markdown(c)}</td>" for c in row) + "</tr>"
                for row in body_rows
            )
            out.append(
                f"<div class='md-table-wrap'><table class='md-table'><thead><tr>{th_html}</tr></thead>"
                f"<tbody>{tr_html}</tbody></table></div>"
            )
            continue

        # Unordered list
        if re.match(r"^[-*]\s+", stripped):
            items: List[str] = []
            while i < n and re.match(r"^[-*]\s+", lines[i].strip()):
                items.append(re.sub(r"^[-*]\s+", "", lines[i].strip()))
                i += 1
            li_html = "".join(f"<li>{format_inline_markdown(it)}</li>" for it in items)
            out.append(f"<ul class='md-list'>{li_html}</ul>")
            continue

        # Ordered list
        if re.match(r"^\d+\.\s+", stripped):
            items = []
            while i < n and re.match(r"^\d+\.\s+", lines[i].strip()):
                items.append(re.sub(r"^\d+\.\s+", "", lines[i].strip()))
                i += 1
            li_html = "".join(f"<li>{format_inline_markdown(it)}</li>" for it in items)
            out.append(f"<ol class='md-list'>{li_html}</ol>")
            continue

        # Paragraph (collect consecutive plain lines)
        p_lines: List[str] = []
        while i < n:
            cur = lines[i].strip()
            if (
                not cur
                or cur.startswith(("```", "#", ">"))
                or re.match(r"^[-*]\s+", cur)
                or re.match(r"^\d+\.\s+", cur)
                or _DETAILS_OPEN_RE.match(cur)
                or cur.lower() == "</details>"
                or ("|" in cur and i + 1 < n and _is_table_sep(lines[i + 1]))
            ):
                break
            p_lines.append(cur)
            i += 1
        if p_lines:
            out.append(f"<p class='md-p'>{'<br>'.join(format_inline_markdown(pl) for pl in p_lines)}</p>")
        else:
            out.append(f"<p class='md-p'>{format_inline_markdown(stripped)}</p>")
            i += 1

    while open_details > 0:
        out.append("</div></details>")
        open_details -= 1

    return "".join(out)


def diff_line_stats(patch: Optional[str]) -> Tuple[int, int]:
    """Counts added and deleted lines in a unified diff patch."""
    if not patch:
        return 0, 0
    adds = 0
    dels = 0
    for line in patch.splitlines():
        if line.startswith("+") and not line.startswith("+++"):
            adds += 1
        elif line.startswith("-") and not line.startswith("---"):
            dels += 1
    return adds, dels


def render_diff_html(text: Optional[str], max_chars: int = 8000, is_patch: bool = True) -> str:
    """Renders a unified diff with line-level syntax highlighting, or numbered source code for context files."""
    raw = (text or "")[:max_chars]
    if not raw:
        return "<pre class='snip'>(empty)</pre>"
    lines = raw.splitlines()
    looks_like_diff = is_patch and any(
        ln.startswith("@@ ") or ln.startswith("+") or ln.startswith("-") for ln in lines[:12]
    )
    if not looks_like_diff:
        return render_numbered_code(raw, start_line=1)

    rendered: List[str] = []
    for ln in lines:
        esc = html.escape(ln)
        if ln.startswith("@@"):
            rendered.append(f"<span class='diff-line diff-hunk'>{esc}</span>")
        elif ln.startswith("+") and not ln.startswith("+++"):
            rendered.append(f"<span class='diff-line diff-add'>{esc}</span>")
        elif ln.startswith("-") and not ln.startswith("---"):
            rendered.append(f"<span class='diff-line diff-del'>{esc}</span>")
        else:
            rendered.append(f"<span class='diff-line diff-ctx'>{esc}</span>")
    return f"<pre class='diff-view'>{''.join(rendered)}</pre>"


def render_numbered_code(
    code: Optional[str],
    start_line: int = 1,
    extra_cls: str = "",
    max_chars: int = 4000,
    code_id: Optional[str] = None,
) -> str:
    """Renders code with non-selectable line numbers in a clean gutter."""
    raw = (code or "")[:max_chars]
    if not raw:
        return f"<pre class='snip {extra_cls}'>(empty)</pre>"
    lines = raw.splitlines()
    rows = []
    for offset, ln in enumerate(lines):
        lineno = start_line + offset
        rows.append(
            f"<span class='code-row'><span class='code-ln'>{lineno}</span>"
            f"<span class='code-txt'>{html.escape(ln)}</span></span>"
        )
    cls = f"snip {extra_cls}".strip()
    id_attr = f" id='{html.escape(code_id)}'" if code_id else ""
    return f"<pre class='{cls}'{id_attr}><span class='code-lines'>{''.join(rows)}</span></pre>"

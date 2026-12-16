"""Enterprise UI primitives, CSS design system, client scripts, and XSS-safe formatters for the PR Agent dashboard."""
import html
import re
from typing import List, Optional, Tuple
from urllib.parse import urlsplit

# Crisp 14-16px Lucide-style inline SVG icons
ICO_BRAND = (
    "<svg viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='6' cy='6' r='2.5'/><circle cx='18' cy='18' r='2.5'/>"
    "<path d='M6 8.5v9.5M18 15.5V10a4 4 0 0 0-4-4h-2.5'/><path d='m13.5 3.5-2.5 2.5 2.5 2.5'/></svg>"
)
ICO_SEARCH = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='11' cy='11' r='7'/><path d='m20 20-3.5-3.5'/></svg>"
)
ICO_REVIEWS = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'/>"
    "<path d='M14 2v6h6M9 13h6M9 17h4'/></svg>"
)
ICO_SHIELD = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 22s8-4 8-10V5l-8-3-8 3v7c0 6 8 10 8 10z'/>"
    "<path d='M12 8v4M12 16h.01'/></svg>"
)
ICO_CONFLICT = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='18' cy='18' r='3'/><circle cx='6' cy='6' r='3'/>"
    "<path d='M6 21V9a9 9 0 0 0 9 9'/><path d='M13 6h5v5'/></svg>"
)
ICO_CLOCK = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='9'/><path d='M12 7v5l3 2'/></svg>"
)
ICO_EXT = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M7 17 17 7M8 7h9v9'/></svg>"
)
ICO_BACK = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M19 12H5M12 19l-7-7 7-7'/></svg>"
)
ICO_CHEVRON = (
    "<svg class='chev' viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='m9 18 6-6-6-6'/></svg>"
)
ICO_CHEVRON_DOWN = (
    "<svg viewBox='0 0 24 24' width='12' height='12' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='m6 9 6 6 6-6'/></svg>"
)
ICO_ALERT = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M10.3 3.9 1.8 18a2 2 0 0 0 1.7 3h17a2 2 0 0 0 1.7-3L13.7 3.9a2 2 0 0 0-3.4 0z'/>"
    "<path d='M12 9v4M12 17h.01'/></svg>"
)
ICO_CHECK = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='2' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='9'/><path d='m9 12 2 2 4-4'/></svg>"
)
ICO_INFO = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='9'/><path d='M12 16v-4M12 8h.01'/></svg>"
)
ICO_SPARK = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M12 3l1.9 5.1L19 10l-5.1 1.9L12 17l-1.9-5.1L5 10l5.1-1.9L12 3z'/></svg>"
)
ICO_COMMENT = (
    "<svg viewBox='0 0 24 24' width='12' height='12' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z'/></svg>"
)
ICO_LOCK = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='4' y='11' width='16' height='10' rx='2'/><path d='M8 11V7a4 4 0 0 1 8 0v4'/></svg>"
)
ICO_FILE = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z'/><path d='M14 2v6h6'/></svg>"
)
ICO_SUN = (
    "<svg class='ico-sun' viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.85' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='4'/>"
    "<path d='M12 2v2M12 20v2M4.93 4.93l1.41 1.41M17.66 17.66l1.41 1.41M2 12h2M20 12h2M6.34 17.66l-1.41 1.41M19.07 4.93l-1.41 1.41'/></svg>"
)
ICO_MOON = (
    "<svg class='ico-moon' viewBox='0 0 24 24' width='15' height='15' fill='none' stroke='currentColor' "
    "stroke-width='1.85' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M21 12.8A9 9 0 1 1 11.2 3a7 7 0 0 0 9.8 9.8z'/></svg>"
)
ICO_COPY = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='9' y='9' width='13' height='13' rx='2'/><path d='M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1'/></svg>"
)
ICO_REFRESH = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<path d='M21 12a9 9 0 1 1-2.64-6.36L21 8'/><path d='M21 3v5h-5'/></svg>"
)
ICO_GIT_COMMIT = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='12' r='3'/><path d='M3 12h6m6 0h6'/></svg>"
)
ICO_USER = (
    "<svg viewBox='0 0 24 24' width='13' height='13' fill='none' stroke='currentColor' "
    "stroke-width='1.9' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<circle cx='12' cy='8' r='4'/><path d='M4 20c0-3.3 3.6-6 8-6s8 2.7 8 6'/></svg>"
)
ICO_TERMINAL = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.85' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<polyline points='4 17 10 11 4 5'/><line x1='12' y1='19' x2='20' y2='19'/></svg>"
)
ICO_KEYBOARD = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.85' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='2' y='4' width='20' height='16' rx='2'/>"
    "<path d='M6 8h.01M10 8h.01M14 8h.01M18 8h.01M6 12h.01M10 12h.01M14 12h.01M18 12h.01M8 16h8'/></svg>"
)
ICO_QUEUE = (
    "<svg viewBox='0 0 24 24' width='14' height='14' fill='none' stroke='currentColor' "
    "stroke-width='1.8' stroke-linecap='round' stroke-linejoin='round' aria-hidden='true'>"
    "<rect x='3' y='4' width='18' height='4' rx='1'/><rect x='3' y='10' width='18' height='4' rx='1'/>"
    "<rect x='3' y='16' width='18' height='4' rx='1'/></svg>"
)

# Enterprise Design System CSS (Neutral Light & Obsidian Dark, Hairline Precision)
CSS = r"""
:root {
  color-scheme: light;
  --site: #f8f9fc;
  --bg: #ffffff;
  --card: #ffffff;
  --surface-subtle: #f4f5f7;
  --surface-hover: #f7f8fa;
  --surface-raised: #ffffff;
  --fg: #0c0d12;
  --fg-secondary: #374151;
  --muted: #667085;
  --muted-soft: #98a2b3;
  --primary: #1062d4;
  --primary-hover: #0d4fb0;
  --primary-fg: #ffffff;
  --blue-wash: #eef4ff;
  --blue-wash-2: #d1e0ff;
  --border: #e4e7ec;
  --border-subtle: #eef0f4;
  --border-strong: #d0d5dd;
  --ring: rgba(16, 98, 212, 0.20);
  --ink-btn: #181a20;
  --ink-btn-hover: #272b35;
  --ink-btn-fg: #ffffff;
  --code-bg: #f6f7f9;
  --code-border: #e4e7ec;
  --code-fg: #1f2430;
  --code-gutter: #98a2b3;
  --success: #0e7a48;
  --success-bg: #f0faf5;
  --success-border: #bbf0d5;
  --destructive: #c42b1c;
  --destructive-bg: #fef3f2;
  --destructive-border: #fecdca;
  --high: #c2410c;
  --high-bg: #fff6ed;
  --high-border: #fed7aa;
  --warning: #9a5b08;
  --warning-bg: #fffbeb;
  --warning-border: #fde68a;
  --conflict: #be123c;
  --conflict-bg: #fff1f3;
  --conflict-border: #fecdd3;
  --info: #475467;
  --info-bg: #f4f5f7;
  --info-border: #d0d5dd;
  --diff-add-bg: #ecfdf3;
  --diff-add-fg: #065f46;
  --diff-add-bar: #12b76a;
  --diff-del-bg: #fef3f2;
  --diff-del-fg: #912018;
  --diff-del-bar: #f04438;
  --diff-hunk-bg: #f0f5ff;
  --diff-hunk-fg: #1d4ed8;
  --nav-bg: rgba(255, 255, 255, 0.90);
  --shadow-xs: 0 1px 2px rgba(12, 13, 18, 0.03);
  --shadow-sm: 0 1px 3px rgba(12, 13, 18, 0.05), 0 1px 2px rgba(12, 13, 18, 0.02);
  --shadow-md: 0 12px 28px -8px rgba(12, 13, 18, 0.14), 0 2px 6px rgba(12, 13, 18, 0.04);
  --radius-sm: 5px;
  --radius-md: 7px;
  --radius-lg: 8px;
  --font-sans: "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, "Helvetica Neue", Arial, sans-serif;
  --font-mono: "JetBrains Mono", ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

[data-theme="dark"] {
  color-scheme: dark;
  --site: #09090b;
  --bg: #111114;
  --card: #111114;
  --surface-subtle: #16161a;
  --surface-hover: #1a1a1f;
  --surface-raised: #1e1e24;
  --fg: #f4f4f5;
  --fg-secondary: #c7c7d1;
  --muted: #8a8a96;
  --muted-soft: #5c5c68;
  --primary: #4f8ff7;
  --primary-hover: #3b7ef0;
  --primary-fg: #ffffff;
  --blue-wash: rgba(79, 143, 247, 0.10);
  --blue-wash-2: rgba(79, 143, 247, 0.24);
  --border: #232329;
  --border-subtle: #1b1b20;
  --border-strong: #32323c;
  --ring: rgba(79, 143, 247, 0.30);
  --ink-btn: #23232b;
  --ink-btn-hover: #2d2d37;
  --ink-btn-fg: #f4f4f5;
  --code-bg: #0c0c0f;
  --code-border: #222228;
  --code-fg: #e4e4e7;
  --code-gutter: #52525b;
  --success: #34d399;
  --success-bg: rgba(16, 185, 129, 0.10);
  --success-border: rgba(52, 211, 153, 0.24);
  --destructive: #f87171;
  --destructive-bg: rgba(239, 68, 68, 0.10);
  --destructive-border: rgba(248, 113, 113, 0.24);
  --high: #fb923c;
  --high-bg: rgba(249, 115, 22, 0.10);
  --high-border: rgba(251, 146, 60, 0.24);
  --warning: #fbbf24;
  --warning-bg: rgba(245, 158, 11, 0.10);
  --warning-border: rgba(251, 191, 36, 0.24);
  --conflict: #fb7185;
  --conflict-bg: rgba(244, 63, 94, 0.10);
  --conflict-border: rgba(251, 113, 133, 0.24);
  --info: #a1a1aa;
  --info-bg: #18181d;
  --info-border: #2a2a33;
  --diff-add-bg: rgba(16, 185, 129, 0.10);
  --diff-add-fg: #6ee7b7;
  --diff-add-bar: #10b981;
  --diff-del-bg: rgba(239, 68, 68, 0.10);
  --diff-del-fg: #fca5a5;
  --diff-del-bar: #ef4444;
  --diff-hunk-bg: rgba(79, 143, 247, 0.10);
  --diff-hunk-fg: #93c5fd;
  --nav-bg: rgba(9, 9, 11, 0.88);
  --shadow-xs: 0 1px 2px rgba(0, 0, 0, 0.28);
  --shadow-sm: 0 1px 3px rgba(0, 0, 0, 0.36);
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
a { color: var(--primary); text-decoration: none; transition: color 0.12s ease; }
a:hover { color: var(--primary-hover); }
button, input, select { font-family: inherit; }

/* Disable programming ligatures everywhere code is inspected so ===, !==, <=, => render verbatim */
code, pre, .inline-code, .snip, .diff-view, .code-txt, .summary-raw, .sha-mini, .telem, .rev-link {
  font-variant-ligatures: none;
  font-feature-settings: "liga" 0, "calt" 0;
}

/* Custom restrained scrollbars */
* { scrollbar-width: thin; scrollbar-color: var(--border-strong) transparent; }

/* ================= Enterprise Top Navigation Bar ================= */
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
  max-width: 1360px;
  margin: 0 auto;
  height: 52px;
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
  gap: 9px;
  min-width: 0;
}
.brand {
  display: inline-flex;
  align-items: center;
  gap: 8px;
  color: var(--fg);
  font-weight: 600;
  font-size: 13.5px;
  letter-spacing: -0.02em;
  white-space: nowrap;
}
.brand:hover { color: var(--fg); }
.brand-mark {
  width: 24px;
  height: 24px;
  border-radius: 6px;
  background: var(--fg);
  color: var(--bg);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex-shrink: 0;
}
.brand-divider {
  color: var(--border-strong);
  font-size: 15px;
  font-weight: 400;
  user-select: none;
}
.brand-env {
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 280px;
}
.nav-links {
  display: flex;
  align-items: center;
  gap: 2px;
  height: 52px;
}
.nav-link {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 52px;
  padding: 0 11px;
  color: var(--muted);
  font-size: 13px;
  font-weight: 500;
  white-space: nowrap;
  transition: color 0.12s ease;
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
  background: var(--fg);
  border-radius: 2px 2px 0 0;
}
.nav-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--destructive);
  flex-shrink: 0;
}
.nav-dot.live { background: var(--primary); }
.nav-right {
  display: flex;
  align-items: center;
  gap: 6px;
  flex-shrink: 0;
}
.health-pill {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 28px;
  padding: 0 9px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: transparent;
  color: var(--muted);
  font-size: 12px;
  font-weight: 500;
  white-space: nowrap;
  transition: border-color 0.12s ease, color 0.12s ease, background 0.12s ease;
}
a.health-pill:hover { color: var(--fg); border-color: var(--border-strong); background: var(--surface-subtle); }
.health-dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: var(--success);
  flex-shrink: 0;
}
.health-pill.degraded { color: var(--destructive); border-color: var(--destructive-border); background: var(--destructive-bg); }
.health-pill.degraded .health-dot { background: var(--destructive); }
.health-pill.busy { color: var(--primary); border-color: var(--blue-wash-2); background: var(--blue-wash); }
.health-pill.busy .health-dot { background: var(--primary); }

.icon-btn {
  width: 30px;
  height: 30px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  background: transparent;
  color: var(--muted);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: color 0.12s ease, border-color 0.12s ease, background 0.12s ease;
}
.icon-btn:hover { color: var(--fg); border-color: var(--border-strong); background: var(--surface-subtle); }
.ico-sun { display: none; }
[data-theme="dark"] .ico-sun { display: block; }
[data-theme="dark"] .ico-moon { display: none; }

/* ================= Main Workspace Container ================= */
.wrap {
  max-width: 1360px;
  margin: 0 auto;
  padding: 24px 24px 56px;
}

/* Page Header */
.page-head {
  display: flex;
  align-items: flex-end;
  justify-content: space-between;
  gap: 16px;
  flex-wrap: wrap;
  margin-bottom: 18px;
}
.page-title-col { min-width: 0; }
h1 {
  margin: 0;
  font-size: 20px;
  font-weight: 600;
  letter-spacing: -0.025em;
  line-height: 1.25;
  color: var(--fg);
}
.sub {
  margin-top: 3px;
  font-size: 13px;
  color: var(--muted);
  line-height: 1.45;
}
.head-meta {
  display: flex;
  align-items: center;
  gap: 10px;
  flex-wrap: wrap;
}
.head-count {
  font-size: 12.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
}

/* ================= Buttons ================= */
.btn {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  gap: 6px;
  height: 32px;
  padding: 0 11px;
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  font-weight: 500;
  cursor: pointer;
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--fg);
  box-shadow: var(--shadow-xs);
  transition: background 0.12s ease, border-color 0.12s ease, color 0.12s ease;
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
.btn:disabled { opacity: 0.55; cursor: not-allowed; }
.btn-ink {
  background: var(--ink-btn);
  border-color: var(--border-strong);
  color: var(--ink-btn-fg);
}
.btn-ink:hover {
  background: var(--ink-btn-hover);
  border-color: var(--border-strong);
  color: var(--ink-btn-fg);
}
.btn-primary {
  background: var(--primary);
  border-color: var(--primary);
  color: var(--primary-fg);
  box-shadow: 0 1px 2px rgba(16, 98, 212, 0.22);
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
.btn-sm { height: 28px; padding: 0 9px; font-size: 12px; }
.btn-xs { height: 24px; padding: 0 7px; font-size: 11.5px; }
.btn-icon-xs {
  width: 24px;
  height: 24px;
  padding: 0;
  border-radius: 4px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--muted-soft);
  display: inline-flex;
  align-items: center;
  justify-content: center;
  cursor: pointer;
  transition: color 0.12s ease, background 0.12s ease, border-color 0.12s ease;
}
.btn-icon-xs:hover {
  color: var(--fg);
  background: var(--surface-subtle);
  border-color: var(--border);
}

/* ================= Unified Executive KPI Strip ================= */
.kpi-strip {
  display: grid;
  grid-template-columns: repeat(4, minmax(0, 1fr));
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--shadow-xs);
  margin-bottom: 18px;
}
@media (max-width: 960px) {
  .kpi-strip { grid-template-columns: repeat(2, minmax(0, 1fr)); }
}
@media (max-width: 560px) {
  .kpi-strip { grid-template-columns: 1fr; }
}
.kpi {
  padding: 15px 18px;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 8px;
  color: inherit;
  min-width: 0;
  border-right: 1px solid var(--border);
  transition: background 0.12s ease;
}
.kpi:last-child { border-right: none; }
@media (max-width: 960px) {
  .kpi:nth-child(2n) { border-right: none; }
  .kpi:nth-child(1), .kpi:nth-child(2) { border-bottom: 1px solid var(--border); }
}
@media (max-width: 560px) {
  .kpi { border-right: none; border-bottom: 1px solid var(--border); }
  .kpi:last-child { border-bottom: none; }
}
a.kpi:hover { background: var(--surface-hover); color: inherit; }
.kpi.kpi-active { background: var(--blue-wash); box-shadow: inset 0 2px 0 var(--primary); }

.kpi-top {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
}
.kpi-label {
  font-size: 11px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.055em;
  color: var(--muted);
}
.kpi-link-hint {
  font-size: 11px;
  font-weight: 500;
  color: var(--primary);
  white-space: nowrap;
}
.kpi-val-row {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: 10px;
}
.kpi-val {
  font-size: 24px;
  font-weight: 600;
  letter-spacing: -0.03em;
  line-height: 1.1;
  font-variant-numeric: tabular-nums;
  color: var(--fg);
}
.kpi-delta {
  font-size: 12px;
  font-weight: 500;
  font-variant-numeric: tabular-nums;
  color: var(--muted);
  white-space: nowrap;
}
.kpi-delta.ok { color: var(--success); }
.kpi-delta.bad { color: var(--destructive); }
.kpi-delta.warn { color: var(--conflict); }
.kpi-delta.accent { color: var(--primary); }

.kpi-foot {
  display: flex;
  flex-direction: column;
  gap: 6px;
  margin-top: auto;
}
.kpi-bar {
  display: flex;
  height: 3px;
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
.seg-conflict { background: var(--conflict); }
.seg-neutral { background: var(--border-strong); }
.kpi-sub {
  font-size: 12px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  line-height: 1.35;
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
}

/* ================= Unified Panels & Integrated Toolbar ================= */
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
  padding: 11px 16px;
  border-bottom: 1px solid var(--border);
  background: var(--card);
}
.card-head.tabs-head {
  padding: 0 16px;
  min-height: 44px;
}
.card-title-row {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
}
.card-title {
  margin: 0;
  font-size: 13.5px;
  font-weight: 600;
  letter-spacing: -0.012em;
  color: var(--fg);
}
.card-meta {
  font-size: 12px;
  color: var(--muted);
}
.count-chip {
  display: inline-flex;
  align-items: center;
  padding: 0 6px;
  height: 19px;
  border-radius: 4px;
  font-size: 11px;
  font-weight: 600;
  font-variant-numeric: tabular-nums;
  background: var(--surface-subtle);
  color: var(--muted);
  border: 1px solid var(--border);
}
.sec-wrap { margin-top: 20px; scroll-margin-top: 68px; }

/* View Tabs (Underline Enterprise Style inside Panel Header) */
.view-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  height: 44px;
  overflow-x: auto;
  overflow-y: hidden;
}
.view-tab {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  height: 44px;
  padding: 0 10px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
  white-space: nowrap;
  transition: color 0.12s ease;
}
.view-tab:hover { color: var(--fg); }
.view-tab.active {
  color: var(--fg);
  font-weight: 600;
}
.view-tab.active::after {
  content: "";
  position: absolute;
  left: 6px;
  right: 6px;
  bottom: 0;
  height: 2px;
  background: var(--primary);
  border-radius: 2px 2px 0 0;
}
.tabs-head-right {
  display: flex;
  align-items: center;
  gap: 8px;
  flex-wrap: wrap;
  padding: 6px 0;
}

/* Integrated Filter Bar */
.filter-bar {
  padding: 9px 16px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
}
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
  left: 10px;
  top: 50%;
  transform: translateY(-50%);
  color: var(--muted-soft);
  pointer-events: none;
}
.search-kbd {
  position: absolute;
  right: 8px;
  top: 50%;
  transform: translateY(-50%);
  font-family: var(--font-mono);
  font-size: 10.5px;
  font-weight: 600;
  color: var(--muted-soft);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-radius: 4px;
  padding: 0 5px;
  line-height: 1.5;
  pointer-events: none;
}
.filters input[type="text"],
.ctrl-input {
  height: 32px;
  background: var(--bg);
  color: var(--fg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  line-height: 1.2;
  transition: border-color 0.12s ease, box-shadow 0.12s ease;
}
.filters input[type="text"] {
  width: 100%;
  padding: 0 30px 0 31px;
}
.filters input[type="text"]:hover,
.ctrl-input:hover {
  border-color: var(--border-strong);
}
.filters input[type="text"]:focus,
.ctrl-input:focus {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px var(--ring);
}
.filters input::placeholder, .ctrl-input::placeholder { color: var(--muted-soft); }

/* Bulletproof cross-browser select wrapper (zero double-arrow defects) */
.select-wrap {
  position: relative;
  display: inline-flex;
  align-items: center;
}
.select-wrap select {
  -webkit-appearance: none;
  -moz-appearance: none;
  appearance: none;
  height: 32px;
  padding: 6px 28px 6px 10px;
  background: var(--bg);
  background-image: none;
  color: var(--fg);
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  font-size: 12.5px;
  font-weight: 500;
  line-height: 18px;
  vertical-align: middle;
  cursor: pointer;
  transition: border-color 0.12s ease, box-shadow 0.12s ease;
}
.select-wrap select::-ms-expand { display: none; }
.select-wrap select::picker-icon { display: none; }
.select-wrap select:hover { border-color: var(--border-strong); }
.select-wrap select:focus {
  outline: none;
  border-color: var(--primary);
  box-shadow: 0 0 0 3px var(--ring);
}
.select-chev {
  position: absolute;
  right: 9px;
  top: 50%;
  transform: translateY(-50%);
  pointer-events: none;
  color: var(--muted);
  display: inline-flex;
  align-items: center;
}

.filter-chips { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.filter-chip {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  padding: 2px 7px;
  border-radius: 4px;
  font-size: 11.5px;
  font-weight: 500;
  background: var(--blue-wash);
  border: 1px solid var(--blue-wash-2);
  color: var(--primary);
}

/* ================= Enterprise Data Tables ================= */
.table-scroll { width: 100%; overflow-x: auto; }
table.data-table {
  width: 100%;
  border-collapse: collapse;
  table-layout: auto;
}
.data-table th, .data-table td {
  padding: 10px 11px;
  text-align: left;
  border-bottom: 1px solid var(--border-subtle);
  vertical-align: middle;
  font-size: 13px;
}
.data-table th:first-child, .data-table td:first-child { padding-left: 16px; }
.data-table th:last-child, .data-table td:last-child { padding-right: 14px; }
.data-table th.col-num, .data-table td.col-num { text-align: right; }
.data-table thead th {
  background: var(--card);
  color: var(--muted);
  font-weight: 600;
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.055em;
  white-space: nowrap;
  padding: 9px 11px;
  border-bottom: 1px solid var(--border);
}
.data-table thead th:first-child { padding-left: 16px; }
.data-table thead th:last-child { padding-right: 14px; }
.data-table tbody tr:last-child td { border-bottom: none; }
.data-table tbody tr { transition: background 0.1s ease; }
.data-table tbody tr:hover { background: var(--surface-hover); }
.data-table tbody tr.clickable-row { cursor: pointer; }
.data-table tbody tr.clickable-row:hover .row-arrow { color: var(--fg); transform: translateX(2px); }
.row-arrow {
  color: var(--muted-soft);
  display: inline-flex;
  transition: transform 0.12s ease, color 0.12s ease;
}
.num, .ts { font-variant-numeric: tabular-nums; white-space: nowrap; }
.ts { color: var(--muted); font-size: 12px; }

.rev-link {
  font-weight: 500;
  font-family: var(--font-mono);
  font-size: 12px;
  color: var(--muted);
  white-space: nowrap;
}
.clickable-row:hover .rev-link, .rev-link:hover { color: var(--primary); }

/* Primary PR Cell: Full breathing room for PR title on row 1, clean metadata + conflict indicator on row 2 */
.pr-primary-cell { min-width: 240px; width: 42%; max-width: 480px; }
.pr-top-line {
  display: flex;
  align-items: baseline;
  gap: 8px;
  min-width: 0;
  max-width: 470px;
  line-height: 1.38;
}
.pr-link {
  color: var(--fg);
  font-weight: 600;
  font-size: 13px;
  white-space: nowrap;
  flex-shrink: 0;
  font-variant-numeric: tabular-nums;
}
.pr-link:hover { color: var(--primary); }
.pr-title-snippet {
  color: var(--fg-secondary);
  font-weight: 400;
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
  flex-wrap: wrap;
  min-width: 0;
  max-width: 470px;
  margin-top: 3px;
  font-size: 12px;
  color: var(--muted);
}
.repo-name {
  font-weight: 500;
  color: var(--muted);
  white-space: nowrap;
  overflow: hidden;
  text-overflow: ellipsis;
  max-width: 240px;
  display: inline-block;
  vertical-align: bottom;
}
.sub-sep { color: var(--muted-soft); }
.sha-mini {
  font-family: var(--font-mono);
  font-size: 11px;
  color: var(--muted-soft);
}

.event-chip {
  display: inline-flex;
  align-items: center;
  padding: 1px 7px;
  border-radius: 4px;
  font-size: 11.5px;
  font-weight: 500;
  background: transparent;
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

/* ================= Disciplined Semantic Indicators (No Pill Soup) ================= */
.pill-group {
  display: flex;
  flex-wrap: nowrap;
  gap: 5px;
  align-items: center;
  white-space: nowrap;
}
@media (max-width: 1160px) { .pill-group { flex-wrap: wrap; } }

/* Understated status indicator (dot + text, zero capsule background for routine healthy states) */
.status-inline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
  font-size: 12px;
  font-weight: 500;
  color: var(--fg-secondary);
  white-space: nowrap;
}
.status-inline.muted { color: var(--muted); }
.status-inline .dot {
  width: 6px;
  height: 6px;
  border-radius: 999px;
  background: currentColor;
  flex-shrink: 0;
}
.status-inline.ok .dot { background: var(--success); }
.status-inline.bad { color: var(--destructive); }
.status-inline.bad .dot { background: var(--destructive); }
.status-inline.low { color: var(--primary); }
.status-inline.low .dot { background: var(--primary); }
.status-inline.info .dot { background: var(--muted-soft); }

/* Crisp rectangular semantic tag (5px radius, muted flat tint, strictly for severities & alerts) */
.pill {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  padding: 1.5px 7px;
  border-radius: 4px;
  font-size: 11.5px;
  font-weight: 500;
  line-height: 1.45;
  white-space: nowrap;
  border: 1px solid var(--border);
  background: var(--info-bg);
  color: var(--info);
  font-variant-numeric: tabular-nums;
}
.pill .dot {
  width: 5px;
  height: 5px;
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
  padding: 1px 4px;
  border-radius: 4px;
  font-size: 11.5px;
}
.inline-code {
  font-family: var(--font-mono);
  background: var(--code-bg);
  border: 1px solid var(--code-border);
  color: var(--code-fg);
  padding: 0 4px;
  border-radius: 4px;
  font-size: 0.9em;
}

/* ================= Expandable Job Error Diagnostics ================= */
.job-err-cell { max-width: 380px; min-width: 180px; }
.err-details { max-width: 100%; }
.err-details summary {
  list-style: none;
  cursor: pointer;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  max-width: 100%;
  color: var(--destructive);
  font-family: var(--font-mono);
  font-size: 11.5px;
}
.err-details summary::-webkit-details-marker { display: none; }
.err-details summary:hover .err-toggle-lbl { text-decoration: underline; }
.err-preview {
  flex: 0 1 auto;
  min-width: 0;
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
  max-width: 260px;
}
@media (max-width: 1080px) { .err-preview { max-width: 165px; } }
.err-toggle-lbl {
  font-family: var(--font-sans);
  font-size: 11.5px;
  font-weight: 500;
  color: var(--muted);
  white-space: nowrap;
}
.err-details[open] .err-toggle-lbl { color: var(--fg); }
.err-full-box {
  margin-top: 8px;
  padding: 10px 12px;
  border-radius: var(--radius-sm);
  background: var(--code-bg);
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

/* Segmented Controls */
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
  font-weight: 500;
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

/* Empty States */
.empty-state {
  text-align: center;
  padding: 36px 20px;
  color: var(--muted);
}
.empty-title { font-size: 13.5px; font-weight: 600; color: var(--fg); margin-bottom: 3px; }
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
  gap: 7px;
  flex-wrap: wrap;
  font-size: 12.5px;
  color: var(--muted);
}
.breadcrumb {
  display: inline-flex;
  align-items: center;
  gap: 5px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
  transition: color 0.12s ease;
}
.breadcrumb:hover { color: var(--fg); }
.bc-sep { color: var(--border-strong); user-select: none; }

/* Hero Review Overview Card */
.hero-card {
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-lg);
  overflow: hidden;
  box-shadow: var(--shadow-xs);
  margin-bottom: 16px;
}
.hero-body {
  padding: 18px 20px 15px;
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
  font-size: 19px;
  font-weight: 600;
  line-height: 1.3;
  overflow-wrap: anywhere;
}
.hero-pr-title {
  margin-top: 5px;
  font-size: 14px;
  font-weight: 400;
  color: var(--fg-secondary);
  line-height: 1.45;
}
.meta-strip {
  display: flex;
  flex-wrap: wrap;
  align-items: center;
  gap: 8px 18px;
  padding: 9px 20px;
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
  padding: 13px 18px;
  border-right: 1px solid var(--border-subtle);
  min-width: 0;
  display: flex;
  flex-direction: column;
  justify-content: space-between;
  gap: 5px;
}
.hero-stat:last-child { border-right: none; }
@media (max-width: 900px) {
  .hero-stat:nth-child(2n) { border-right: none; }
  .hero-stat:nth-child(1), .hero-stat:nth-child(2) { border-bottom: 1px solid var(--border-subtle); }
}
@media (max-width: 520px) {
  .hero-stat { border-right: none; border-bottom: 1px solid var(--border-subtle); }
  .hero-stat:last-child { border-bottom: none; }
}
.hero-stat-lbl {
  font-size: 10.5px;
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.055em;
  color: var(--muted);
}
.hero-stat-val {
  font-size: 15px;
  font-weight: 600;
  color: var(--fg);
  font-variant-numeric: tabular-nums;
  display: flex;
  align-items: center;
  gap: 6px;
  flex-wrap: wrap;
}
.hero-stat-sub { font-size: 11.5px; color: var(--muted); font-variant-numeric: tabular-nums; }

/* Clean Underline Section Sub-Navigation */
.jump-nav {
  display: flex;
  align-items: center;
  gap: 2px;
  overflow-x: auto;
  overflow-y: hidden;
  margin-bottom: 16px;
  border-bottom: 1px solid var(--border);
}
.jump-link {
  position: relative;
  display: inline-flex;
  align-items: center;
  gap: 6px;
  padding: 8px 12px;
  font-size: 12.5px;
  font-weight: 500;
  color: var(--muted);
  white-space: nowrap;
  transition: color 0.12s ease;
}
.jump-link::after {
  content: "";
  position: absolute;
  left: 8px;
  right: 8px;
  bottom: 0;
  height: 2px;
  background: transparent;
  transition: background 0.12s ease;
}
.jump-link:hover { color: var(--fg); }
.jump-link:hover::after { background: var(--border-strong); }

/* Notification Banners */
.banner {
  display: flex;
  align-items: flex-start;
  gap: 10px;
  padding: 10px 14px;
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

/* ================= Enterprise Findings Inspector ================= */
.findings-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  padding: 9px 16px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
}
.sev-tabs {
  display: flex;
  align-items: center;
  gap: 4px;
  flex-wrap: wrap;
}
.sev-tab {
  border: 1px solid var(--border);
  background: var(--bg);
  color: var(--muted);
  border-radius: var(--radius-sm);
  padding: 4px 9px;
  font-size: 12px;
  font-weight: 500;
  cursor: pointer;
  transition: border-color 0.12s ease, color 0.12s ease, background 0.12s ease;
}
.sev-tab:hover { border-color: var(--border-strong); color: var(--fg); }
.sev-tab.active {
  background: var(--ink-btn);
  border-color: var(--ink-btn);
  color: var(--ink-btn-fg);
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
  height: 29px;
  padding: 0 10px 0 28px;
  font-size: 12px;
}
.findings-list {
  display: flex;
  flex-direction: column;
}
.finding-item {
  position: relative;
  padding: 16px 20px;
  border-bottom: 1px solid var(--border);
  border-left: 3px solid var(--border);
  background: var(--card);
  min-width: 0;
  transition: background 0.1s ease;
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
  margin-bottom: 9px;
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
  gap: 4px;
  max-width: 100%;
  min-width: 0;
}
.finding-loc code {
  font-size: 12px;
  font-weight: 500;
  padding: 1.5px 6px;
  overflow-wrap: anywhere;
  word-break: normal;
}
.cat-badge {
  font-size: 11.5px;
  font-weight: 500;
  text-transform: capitalize;
  color: var(--muted);
}
.inline-tag {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-size: 11.5px;
  font-weight: 500;
  color: var(--primary);
  white-space: nowrap;
}
.conf-inline {
  display: inline-flex;
  align-items: center;
  gap: 6px;
}
.conf-txt {
  font-size: 11.5px;
  color: var(--muted);
  font-variant-numeric: tabular-nums;
  white-space: nowrap;
}
.conf-bar {
  display: block;
  height: 4px;
  width: 48px;
  border-radius: 999px;
  background: var(--border);
  overflow: hidden;
  flex-shrink: 0;
}
.conf-fill {
  display: block;
  height: 100%;
  border-radius: 999px;
  background: var(--muted-soft);
}
.finding-body {
  min-width: 0;
  max-width: 100%;
}
.issue-msg {
  font-size: 13.5px;
  font-weight: 400;
  color: var(--fg);
  line-height: 1.6;
  max-width: 90ch;
  overflow-wrap: break-word;
}
.remediation-box {
  margin-top: 10px;
  padding: 9px 12px;
  border-radius: var(--radius-sm);
  border: 1px solid var(--border);
  border-left: 2.5px solid var(--primary);
  background: var(--surface-subtle);
  font-size: 12.5px;
  line-height: 1.55;
  color: var(--fg-secondary);
  max-width: 90ch;
  overflow-wrap: break-word;
}
.remediation-label {
  font-weight: 600;
  color: var(--fg);
  margin-right: 5px;
}
.callout {
  margin-top: 9px;
  padding: 8px 12px;
  border-radius: var(--radius-sm);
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
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  border-left: 2.5px solid var(--primary);
  color: var(--fg-secondary);
}
.callout-tip svg { color: var(--primary); }
.callout-warn {
  background: var(--warning-bg);
  border: 1px solid var(--warning-border);
  color: var(--warning);
  font-weight: 500;
}
.finding-meta-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px 14px;
  margin-top: 11px;
  padding-top: 9px;
  border-top: 1px solid var(--border-subtle);
  font-size: 11.5px;
  color: var(--muted);
}
.human-flag-inline {
  display: inline-flex;
  align-items: center;
  gap: 4px;
  font-weight: 500;
  color: var(--warning);
}
.meta-kv {
  display: inline-flex;
  align-items: center;
  gap: 5px;
}
.meta-kv-lbl { color: var(--muted-soft); }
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
  padding: 0 5px;
}
.arb-details {
  display: inline-block;
  max-width: 100%;
}
.arb-details summary {
  list-style: none;
  cursor: pointer;
  color: var(--muted);
  font-size: 11.5px;
  display: inline-flex;
  align-items: center;
  gap: 4px;
}
.arb-details summary::-webkit-details-marker { display: none; }
.arb-details summary:hover { color: var(--fg); }
.arb-note-text {
  margin-top: 6px;
  padding: 7px 10px;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
  color: var(--muted);
  font-size: 11.5px;
  line-height: 1.5;
  max-width: 86ch;
}

/* ================= Code Snippets, Numbered Code & Unified Diff Viewer ================= */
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
  line-height: 1.58;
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
  font-weight: 500;
}
.snip.resolved {
  border-color: var(--success-border);
  border-left: 3px solid var(--success);
  background: var(--code-bg);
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
  line-height: 1.58;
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
  font-weight: 500;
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
  padding: 11px 16px;
  border-bottom: 1px solid var(--border);
  background: var(--surface-subtle);
}
.conflict-bar:last-child { border-bottom: none; }
.conflict-status { display: flex; align-items: center; gap: 10px; flex-wrap: wrap; }
.actions { display: flex; gap: 8px; flex-wrap: wrap; align-items: center; }
.actions form { margin: 0; }

.file-details { border-bottom: 1px solid var(--border); }
.file-details:last-child { border-bottom: none; }
.file-details summary {
  list-style: none;
  cursor: pointer;
  padding: 11px 16px;
  font-size: 13px;
  font-weight: 500;
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
  transition: background 0.1s ease;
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
.file-details .chev { color: var(--muted); transform-origin: center; transition: transform 0.14s ease; flex-shrink: 0; }
.file-details[open] > summary .chev { transform: rotate(90deg); color: var(--fg); }
.file-body { padding: 0 16px 16px; }

.hunk {
  margin: 12px 0 0;
  background: var(--card);
  border: 1px solid var(--border);
  border-radius: var(--radius-md);
  overflow: hidden;
}
.hunk-hdr {
  padding: 8px 14px;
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
  gap: 8px;
  flex-wrap: wrap;
  color: var(--fg);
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
  font-weight: 600;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  color: var(--muted);
}
.hunk-branch-code {
  font-family: var(--font-mono);
  font-size: 11px;
  font-weight: 500;
  color: var(--fg-secondary);
  background: var(--bg);
  border: 1px solid var(--border);
  padding: 0 6px;
  border-radius: 4px;
}
.hunk-pane .snip {
  margin-top: 0;
  flex: 1;
  border-radius: 0 0 var(--radius-md) var(--radius-md);
  max-height: 360px;
}
.res-box {
  margin-top: 12px;
  padding: 12px 14px;
  border-radius: var(--radius-md);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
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
  gap: 8px;
  flex-wrap: wrap;
  font-size: 12px;
  font-weight: 600;
  color: var(--fg);
}
.res-meta svg { color: var(--success); }
.note {
  margin: 6px 0;
  font-size: 12.5px;
  color: var(--muted);
  line-height: 1.5;
}

/* ================= Rendered Markdown Summary ================= */
.summary-rendered {
  padding: 20px 24px 24px;
  font-size: 13.5px;
  line-height: 1.65;
  color: var(--fg);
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
  margin: 18px 0 8px;
  padding-bottom: 6px;
  border-bottom: 1px solid var(--border-subtle);
  font-size: 15.5px;
  font-weight: 600;
  letter-spacing: -0.015em;
  color: var(--fg);
}
.md-h2:first-child, .md-h3:first-child, .md-h4:first-child, .md-p:first-child { margin-top: 0; }
.md-h3 {
  margin: 16px 0 6px;
  font-size: 14px;
  font-weight: 600;
  color: var(--fg);
}
.md-h4 {
  margin: 12px 0 5px;
  font-size: 13px;
  font-weight: 600;
  color: var(--fg-secondary);
}
.md-p { margin: 8px 0; max-width: 84ch; }
.md-hr { border: none; border-top: 1px solid var(--border); margin: 16px 0; }
.md-quote {
  margin: 10px 0;
  padding: 9px 13px;
  border-left: 2.5px solid var(--primary);
  background: var(--surface-subtle);
  border-radius: 0 var(--radius-sm) var(--radius-sm) 0;
  color: var(--fg-secondary);
  font-size: 13px;
  max-width: 92ch;
}
.md-quote.md-quote-warn {
  border-left-color: #d97706;
  background: var(--warning-bg);
  color: var(--warning);
}
.md-list {
  margin: 8px 0;
  padding-left: 20px;
  max-width: 84ch;
}
.md-list li { margin: 4px 0; }
.md-table-wrap {
  margin: 12px 0;
  width: 100%;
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
  padding: 9px 13px;
  border-bottom: 1px solid var(--border-subtle);
  text-align: left;
  vertical-align: top;
}
.md-table thead th {
  background: var(--surface-subtle);
  font-weight: 600;
  color: var(--muted);
  font-size: 11px;
  text-transform: uppercase;
  letter-spacing: 0.05em;
  border-bottom: 1px solid var(--border);
  white-space: nowrap;
}
.md-table tbody tr:last-child td { border-bottom: none; }
.md-table td .inline-code { white-space: nowrap; }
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
  font-weight: 500;
  color: var(--fg);
  display: flex;
  align-items: center;
  gap: 7px;
}
.md-details > summary::-webkit-details-marker { display: none; }
.md-details > summary:hover { background: var(--surface-hover); }
.md-details[open] > summary .chev { transform: rotate(90deg); color: var(--fg); }
.md-details-body {
  padding: 12px 14px;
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
  border-radius: 4px 4px 0 0;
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
  background: rgba(9, 9, 11, 0.60);
  backdrop-filter: blur(3px);
  display: flex;
  align-items: center;
  justify-content: center;
  padding: 20px;
}
.modal-backdrop[hidden] { display: none; }
.modal-card {
  width: 100%;
  max-width: 390px;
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
  padding: 11px 16px;
  border-bottom: 1px solid var(--border);
  font-weight: 600;
  font-size: 13px;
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
  padding-top: 14px;
  border-top: 1px solid var(--border);
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 12px;
  flex-wrap: wrap;
  font-size: 12px;
  color: var(--muted);
}
.foot-links {
  display: inline-flex;
  align-items: center;
  gap: 14px;
}
.foot-links a { color: var(--muted); }
.foot-links a:hover { color: var(--fg); }

/* Responsive Refinements */
@media (max-width: 1020px) {
  .hide-md { display: none; }
  .brand-env, .brand-divider { display: none; }
  .pr-primary-cell { max-width: 280px; min-width: 180px; width: auto; }
  .pr-top-line, .pr-sub-line { max-width: 270px; }
  .data-table th, .data-table td { padding: 10px 9px; }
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

HEAD_SCRIPT = r"""
(function(){
  try {
    var t = localStorage.getItem('pragent-theme');
    if (t === 'dark' || t === 'light') {
      document.documentElement.setAttribute('data-theme', t);
    }
  } catch (e) {}
})();
"""

BODY_SCRIPT = r"""
(function(){
  function setThemeMeta(theme){
    var m = document.querySelector('meta[name="theme-color"]');
    if (m) m.setAttribute('content', theme === 'dark' ? '#09090b' : '#ffffff');
  }
  function toggleTheme(){
    var cur = document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light';
    var next = cur === 'dark' ? 'light' : 'dark';
    document.documentElement.setAttribute('data-theme', next);
    setThemeMeta(next);
    try { localStorage.setItem('pragent-theme', next); } catch (e) {}
  }
  setThemeMeta(document.documentElement.getAttribute('data-theme') === 'dark' ? 'dark' : 'light');
  var themeBtn = document.getElementById('theme-toggle');
  if (themeBtn) themeBtn.addEventListener('click', toggleTheme);

  // Generic copy helper with textarea fallback for non-HTTPS origins
  function showCopied(btn){
    var lbl = btn.querySelector('.copy-lbl');
    if (lbl) {
      var orig = lbl.textContent;
      lbl.textContent = 'Copied';
      setTimeout(function(){ lbl.textContent = orig; }, 1400);
    } else {
      var origTitle = btn.getAttribute('title') || '';
      btn.setAttribute('title', 'Copied');
      btn.style.color = 'var(--success)';
      setTimeout(function(){
        btn.setAttribute('title', origTitle);
        btn.style.color = '';
      }, 1400);
    }
  }
  function copyText(text, btn){
    var val = text || '';
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(val).then(function(){ showCopied(btn); }).catch(function(){});
      return;
    }
    try {
      var ta = document.createElement('textarea');
      ta.value = val;
      ta.style.position = 'fixed';
      ta.style.opacity = '0';
      document.body.appendChild(ta);
      ta.select();
      document.execCommand('copy');
      document.body.removeChild(ta);
      showCopied(btn);
    } catch (e) {}
  }
  document.querySelectorAll('[data-copy-text]').forEach(function(btn){
    btn.addEventListener('click', function(e){
      e.preventDefault();
      e.stopPropagation();
      copyText(btn.getAttribute('data-copy-text'), btn);
    });
  });
  document.querySelectorAll('[data-copy-target]').forEach(function(btn){
    btn.addEventListener('click', function(e){
      e.preventDefault();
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
  document.querySelectorAll('.sev-tab[data-sev]').forEach(function(tab){
    tab.addEventListener('click', function(){
      activeSev = tab.getAttribute('data-sev') || 'all';
      document.querySelectorAll('.sev-tab[data-sev]').forEach(function(x){ x.classList.toggle('active', x === tab); });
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

  // Job Queue client-side status tabs with empty-filter feedback
  var jobRows = document.querySelectorAll('tr[data-job-status]');
  var jobsEmptyRow = document.getElementById('jobs-filter-empty');
  document.querySelectorAll('[data-job-filter]').forEach(function(btn){
    btn.addEventListener('click', function(){
      var target = btn.getAttribute('data-job-filter');
      document.querySelectorAll('[data-job-filter]').forEach(function(b){ b.classList.toggle('active', b === btn); });
      var visible = 0;
      jobRows.forEach(function(row){
        var st = row.getAttribute('data-job-status') || '';
        var show = (target === 'all')
          || (target === 'active' && (st === 'queued' || st === 'running'))
          || (st === target);
        row.style.display = show ? '' : 'none';
        if (show) visible++;
      });
      if (jobsEmptyRow) jobsEmptyRow.hidden = (visible > 0);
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
_ITALIC_UNDERSCORE_RE = re.compile(r"(?<![A-Za-z0-9_])_([^\s_](?:[^_\n]*[^\s_])?)_(?![A-Za-z0-9_])")
_MD_LINK_RE = re.compile(r"\[([^\]]+)\]\((https://[^)\s]+)\)")
_HTML_CODE_TAG_RE = re.compile(r"&lt;code&gt;(.*?)&lt;/code&gt;")
_DETAILS_OPEN_RE = re.compile(r"^<details>\s*<summary>(.*?)</summary>\s*$", re.IGNORECASE)
_MD_SEV_CELL_RE = re.compile(r"^(?:[🔴🟠🟡🔵⚪]\s*)?(critical|high|medium|low|info)$", re.IGNORECASE)
_LEADING_DECOR_EMOJI_RE = re.compile(r"^(?:🤖|⚠️?|✅|🔀|🛡️?|📋|🔍)\s+")


def format_inline_markdown(text: str) -> str:
    """Safely formats inline code, bold, italic (`*...*` and `_..._`), and https links after HTML-escaping."""
    if not text:
        return ""
    escaped = html.escape(text)
    tokens: List[str] = []

    def _stash(snippet: str) -> str:
        idx = len(tokens)
        tokens.append(snippet)
        return f"\x00TOK{idx}\x00"

    # Protect inline backtick code spans first so asterisks/underscores inside identifiers are untouched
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
    escaped = _ITALIC_UNDERSCORE_RE.sub(r"<em>\1</em>", escaped)

    for idx, snippet in enumerate(tokens):
        escaped = escaped.replace(f"\x00TOK{idx}\x00", snippet)
    return escaped


def _format_md_table_cell(cell: str) -> str:
    """Formats a GFM table cell, upgrading raw severity emoji pairs into clean inline severity pills."""
    m = _MD_SEV_CELL_RE.match(cell.strip())
    if m and any(e in cell for e in ("🔴", "🟠", "🟡", "🔵", "⚪")):
        sev = m.group(1).lower()
        return f"<span class='pill {sev}'><span class='dot'></span>{sev}</span>"
    # Replace trailing GitHub inline comment emoji with clean muted badge
    cleaned = re.sub(r"\s*💬\s*$", "", cell)
    formatted = format_inline_markdown(cleaned)
    if cleaned != cell:
        formatted += f" <span class='inline-tag' title='Posted inline'>{ICO_COMMENT}</span>"
    return formatted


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
            hdr_text = _LEADING_DECOR_EMOJI_RE.sub("", m_hdr.group(2))
            out.append(f"<{tag} class='{cls}'>{format_inline_markdown(hdr_text)}</{tag}>")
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
            is_warn = "⚠" in joined or "warning" in joined.lower() or "conflict" in joined.lower()
            cleaned_q = _LEADING_DECOR_EMOJI_RE.sub("", joined)
            q_cls = "md-quote md-quote-warn" if is_warn else "md-quote"
            out.append(f"<blockquote class='{q_cls}'>{format_inline_markdown(cleaned_q)}</blockquote>")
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
                "<tr>" + "".join(f"<td>{_format_md_table_cell(c)}</td>" for c in row) + "</tr>"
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

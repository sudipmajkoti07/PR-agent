"""Library documentation, dependency vulnerability, and API usage auditor (`dep_audit`).

Inspects dependency manifests (`composer.json`, `requirements.txt`, `pyproject.toml`, `Pipfile`,
`package.json`, `go.mod`, `Cargo.toml`) and changed source files (`.php`, `.py`, `.js`, `.ts`, etc.)
to detect:
  1. Known vulnerable library or runtime versions (offline advisory catalog + live OSV.dev API).
  2. Abandoned, deprecated, or yanked packages and documentation metadata (Packagist, PyPI, npm).
  3. Library API misuse and deprecated function calls that violate official library documentation
     (e.g., PHP `CVE-2024-4577` CGI argument injection, unsafe `unserialize`/`extract`, removed
     `mysql_*` functions, Guzzle/Requests `verify=False`, PyYAML `yaml.load` without `SafeLoader`,
     unverified `jwt.decode`, Pydantic v1/Python 3.12 deprecated APIs, etc.).
"""
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
import re
import threading
import time
from typing import Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

HTTP_TIMEOUT = 4.0
MAX_ONLINE_PACKAGES = 25
REGISTRY_WORKERS = 6
REGISTRY_CACHE_TTL = 3600.0
REGISTRY_CACHE_MAX = 512
_REGISTRY_CACHE: Dict[Tuple[str, str], Tuple[dict, float]] = {}
_REGISTRY_LOCK = threading.Lock()

MANIFEST_FILENAMES = (
    "composer.json",
    "requirements.txt",
    "pyproject.toml",
    "Pipfile",
    "package.json",
    "go.mod",
    "Cargo.toml",
)

# --------------------------------------------------------------------------- version helpers
_VER_NUM_RE = re.compile(r"\d+")


def _parse_version(ver: str) -> Optional[Tuple[int, ...]]:
    """Extracts a comparable integer tuple from a version constraint.

    Open-ended lower-bound constraints like `>=2.32.0` or `>1.0` without an upper bound resolve to
    the latest release and return None so they are not misreported as pinned to an old version.
    """
    if not ver:
        return None
    raw = ver.strip()
    parts = [p.strip() for p in re.split(r"[,|]", raw) if p.strip()]
    if not parts:
        return None
    # Prefer an explicit upper bound (`<=` or `<`) when a compound range is given
    chosen = parts[0]
    for p in parts:
        if p.startswith(("<=", "<")):
            chosen = p
            break
    if chosen.startswith((">=", ">")) and not any(p.startswith(("<", "=", "~", "^")) for p in parts):
        return None
    cleaned = chosen.lstrip("=<>~^vV").strip()
    if not cleaned or cleaned in ("*", "latest", "dev-master", "dev-main"):
        return None
    nums = [int(x) for x in _VER_NUM_RE.findall(cleaned)[:4]]
    return tuple(nums) if nums else None


def _is_pinned_version(ver: str) -> bool:
    """True when the version constraint represents a concrete version suitable for OSV point queries."""
    if not ver:
        return False
    s = ver.strip()
    if any(ch in s for ch in ("^", "~", ">", "<", "*", "|", ",")):
        return False
    return bool(_parse_version(s))


def _version_lt(ver_tuple: Tuple[int, ...], target: Tuple[int, ...]) -> bool:
    length = max(len(ver_tuple), len(target))
    a = ver_tuple + (0,) * (length - len(ver_tuple))
    b = target + (0,) * (length - len(target))
    return a < b


def _in_affected_branch(ver_tuple: Tuple[int, ...], min_ver: Optional[Tuple[int, ...]], fixed_ver: Tuple[int, ...]) -> bool:
    if min_ver is not None and _version_lt(ver_tuple, min_ver):
        return False
    return _version_lt(ver_tuple, fixed_ver)


# --------------------------------------------------------------------------- offline advisory catalog
# Each entry: (ecosystem, package_lower, min_branch_ver_or_None, fixed_ver, rule_id, summary)
_KNOWN_VULNERABILITIES: List[Tuple[str, str, Optional[Tuple[int, ...]], Tuple[int, ...], str, str]] = [
    # PHP runtime & Packagist (Composer) libraries
    ("Packagist", "php", (8, 3, 0), (8, 3, 8), "CVE-2024-4577",
     "PHP 8.3 < 8.3.8 is vulnerable to CGI argument injection RCE (CVE-2024-4577); upgrade to >= 8.3.8"),
    ("Packagist", "php", (8, 2, 0), (8, 2, 20), "CVE-2024-4577",
     "PHP 8.2 < 8.2.20 is vulnerable to CGI argument injection RCE (CVE-2024-4577); upgrade to >= 8.2.20"),
    ("Packagist", "php", None, (8, 1, 29), "CVE-2024-4577",
     "PHP < 8.1.29 is EOL or vulnerable to CGI argument injection RCE (CVE-2024-4577); upgrade to >= 8.1.29 / 8.2.20 / 8.3.8"),
    ("Packagist", "guzzlehttp/guzzle", None, (7, 4, 5), "CVE-2022-31090",
     "guzzlehttp/guzzle < 7.4.5 leaks Authorization/Cookie headers on cross-origin redirects (CVE-2022-31090); upgrade to >= 7.4.5"),
    ("Packagist", "guzzlehttp/psr7", None, (2, 4, 5), "CVE-2023-29197",
     "guzzlehttp/psr7 < 2.4.5 allows HTTP header injection via malformed header values (CVE-2023-29197)"),
    ("Packagist", "phpmailer/phpmailer", None, (6, 5, 0), "CVE-2021-3603",
     "phpmailer/phpmailer < 6.5.0 is vulnerable to object injection / arbitrary callable execution (CVE-2021-3603)"),
    ("Packagist", "firebase/php-jwt", None, (6, 0, 0), "CVE-2021-46743",
     "firebase/php-jwt < 6.0.0 is vulnerable to algorithm-confusion key misuse; upgrade to >= 6.0 and pass an explicit Key object"),
    ("Packagist", "symfony/http-kernel", None, (6, 4, 0), "CVE-2023-46734",
     "symfony/http-kernel < 6.4.0 has known XSS/cache poisoning advisories; upgrade to a supported Symfony release"),
    ("Packagist", "laravel/framework", None, (10, 0, 0), "CVE-2022-36179",
     "laravel/framework < 10.x is end-of-life and affected by deserialization/query-binding advisories; upgrade to Laravel >= 10.x"),
    ("Packagist", "twig/twig", None, (3, 14, 0), "CVE-2024-45411",
     "twig/twig < 3.14.0 is vulnerable to sandbox bypass via template names (CVE-2024-45411)"),
    ("Packagist", "monolog/monolog", None, (2, 8, 0), "GHSA-3f62-h428-px69",
     "monolog/monolog < 2.8.0 is outdated; upgrade to >= 2.8.0 or 3.x"),
    ("Packagist", "phpunit/phpunit", None, (9, 5, 28), "CVE-2017-9841",
     "old phpunit/phpunit versions include eval-stdin.php RCE if exposed under web root (CVE-2017-9841)"),

    # Python (PyPI) libraries
    ("PyPI", "pyyaml", None, (5, 4, 0), "CVE-2020-14343",
     "PyYAML < 5.4 allows arbitrary code execution via full_load/load (CVE-2020-14343); upgrade to >= 6.0 and use safe_load"),
    ("PyPI", "requests", None, (2, 32, 0), "CVE-2024-35195",
     "requests < 2.32.0 ignores verify=False changes across session redirects and leaks Proxy-Authorization (CVE-2024-35195 / CVE-2023-32681)"),
    ("PyPI", "urllib3", None, (2, 2, 2), "CVE-2024-37891",
     "urllib3 < 2.2.2 does not strip Proxy-Authorization headers on cross-origin redirects (CVE-2024-37891)"),
    ("PyPI", "cryptography", None, (42, 0, 4), "CVE-2024-26130",
     "cryptography < 42.0.4 is vulnerable to NULL pointer dereference and Bleichenbacher timing attacks (CVE-2024-26130)"),
    ("PyPI", "django", None, (4, 2, 14), "CVE-2024-39614",
     "Django < 4.2.14 is vulnerable to ReDoS / directory traversal / SQLi advisories (CVE-2024-39614)"),
    ("PyPI", "flask", None, (2, 3, 2), "CVE-2023-30861",
     "Flask < 2.3.2 is vulnerable to session cookie disclosure under caching proxies (CVE-2023-30861)"),
    ("PyPI", "werkzeug", None, (3, 0, 3), "CVE-2024-34069",
     "Werkzeug < 3.0.3 debugger is vulnerable to remote execution via crafted requests (CVE-2024-34069)"),
    ("PyPI", "jinja2", None, (3, 1, 4), "CVE-2024-34064",
     "Jinja2 < 3.1.4 xmlattr filter accepts keys containing spaces/slashes, enabling XSS attribute injection (CVE-2024-34064)"),
    ("PyPI", "pillow", None, (10, 3, 0), "CVE-2024-28219",
     "Pillow < 10.3.0 is vulnerable to buffer overflow in _imagingcms (CVE-2024-28219)"),
    ("PyPI", "aiohttp", None, (3, 9, 4), "CVE-2024-23334",
     "aiohttp < 3.9.4 is vulnerable to path traversal when follow_symlinks=True on static routes (CVE-2024-23334)"),
    ("PyPI", "pyjwt", None, (2, 4, 0), "CVE-2022-29217",
     "PyJWT < 2.4.0 is vulnerable to key confusion when algorithms are not explicitly restricted (CVE-2022-29217)"),
    ("PyPI", "paramiko", None, (3, 4, 0), "CVE-2023-48795",
     "paramiko < 3.4.0 is vulnerable to Terrapin SSH prefix truncation attack (CVE-2023-48795)"),
    ("PyPI", "sqlparse", None, (0, 5, 0), "CVE-2024-4340",
     "sqlparse < 0.5.0 is vulnerable to RecursionError DoS on deeply nested SQL statements (CVE-2024-4340)"),

    # JavaScript / TypeScript (npm) libraries
    ("npm", "lodash", None, (4, 17, 21), "CVE-2021-23337",
     "lodash < 4.17.21 is vulnerable to command injection via template() and prototype pollution (CVE-2021-23337)"),
    ("npm", "axios", None, (1, 7, 4), "CVE-2024-39338",
     "axios < 1.7.4 is vulnerable to SSRF and CSRF token leakage (CVE-2024-39338 / CVE-2023-45857)"),
    ("npm", "express", None, (4, 19, 2), "CVE-2024-29041",
     "express < 4.19.2 is vulnerable to open redirect bypass via malformed URLs in res.location/redirect (CVE-2024-29041)"),
    ("npm", "jsonwebtoken", None, (9, 0, 0), "CVE-2022-23529",
     "jsonwebtoken < 9.0.0 allows arbitrary file read / RCE via crafted secretOrPublicKey objects (CVE-2022-23529)"),
    ("npm", "minimist", None, (1, 2, 6), "CVE-2021-44906",
     "minimist < 1.2.6 is vulnerable to prototype pollution (CVE-2021-44906)"),
    ("npm", "ws", None, (8, 17, 1), "CVE-2024-37890",
     "ws < 8.17.1 crashes on requests with excessive HTTP headers (CVE-2024-37890)"),
    ("npm", "tar", None, (6, 2, 1), "CVE-2024-28863",
     "tar < 6.2.1 is vulnerable to DoS via deeply nested subfolders (CVE-2024-28863)"),
]

_KNOWN_ABANDONED: Dict[Tuple[str, str], str] = {
    ("Packagist", "swiftmailer/swiftmailer"): "swiftmailer/swiftmailer is abandoned; official docs recommend migrating to symfony/mailer",
    ("Packagist", "fzaninotto/faker"): "fzaninotto/faker is abandoned; migrate to fakerphp/faker",
    ("Packagist", "tymon/jwt-auth"): "tymon/jwt-auth is unmaintained; consider php-open-source-saver/jwt-auth or laravel/sanctum",
    ("Packagist", "jenssegers/mongodb"): "jenssegers/mongodb was renamed to mongodb/laravel-mongodb",
    ("PyPI", "pycrypto"): "pycrypto is unmaintained and contains known vulnerabilities (CVE-2013-7459); use pycryptodome or cryptography",
    ("PyPI", "sklearn"): "the 'sklearn' PyPI package is deprecated; use 'scikit-learn' per official documentation",
    ("npm", "request"): "request is deprecated and unmaintained; use native fetch, undici, or axios",
    ("npm", "node-uuid"): "node-uuid is deprecated; use the 'uuid' package",
    ("npm", "crypto"): "the npm 'crypto' shim package is deprecated; use Node's built-in 'node:crypto' module",
}


# --------------------------------------------------------------------------- library doc & API misuse rules
# (extensions, severity, rule_id, regex, message)
_DOC_USAGE_RULES: List[Tuple[Tuple[str, ...], str, str, re.Pattern, str]] = [
    # PHP library & runtime documentation rules
    (
        (".php",), "ERROR", "php-cve-2024-4577-cgi-exec",
        re.compile(r"\b(?:shell_exec|exec|system|passthru|proc_open|popen)\s*\([^)]*(?:\$_GET|\$_POST|\$_REQUEST|\$_SERVER|\$[A-Za-z_]\w*)"),
        "Executing shell/PHP commands with dynamic input risks command/argument injection (e.g. PHP CVE-2024-4577); use escapeshellarg() or library APIs",
    ),
    (
        (".php",), "ERROR", "php-unsafe-unserialize",
        re.compile(r"\bunserialize\s*\((?![^)]*allowed_classes)"),
        "PHP docs warn unserialize() without ['allowed_classes' => false] enables PHP Object Injection / RCE; use json_decode() or pass ['allowed_classes' => false]",
    ),
    (
        (".php",), "ERROR", "php-unsafe-extract",
        re.compile(r"\bextract\s*\(\s*\$_(?:GET|POST|REQUEST|COOKIE|SERVER)"),
        "PHP documentation warns against calling extract() on untrusted superglobals ($_GET/$_POST/$_REQUEST) as it overwrites local variables",
    ),
    (
        (".php",), "ERROR", "php-removed-mysql-ext",
        re.compile(r"\bmysql_(?:connect|pconnect|query|real_escape_string|fetch_array|fetch_assoc|select_db)\s*\("),
        "ext/mysql functions (mysql_*) were removed in PHP 7.0; PHP documentation requires PDO or mysqli with prepared statements",
    ),
    (
        (".php",), "ERROR", "php-weak-password-hash",
        re.compile(r"\b(?:md5|sha1)\s*\(\s*[^)]*(?:pass|pwd|secret)", re.IGNORECASE),
        "PHP documentation states md5()/sha1() are unsuitable for passwords; use password_hash() and password_verify()",
    ),
    (
        (".php",), "ERROR", "php-guzzle-ssl-disabled",
        re.compile(r"""['"]verify['"]\s*=>\s*false""", re.IGNORECASE),
        "Guzzle documentation warns that 'verify' => false disables TLS certificate verification and exposes requests to MITM attacks",
    ),
    (
        (".php",), "ERROR", "php-curl-ssl-disabled",
        re.compile(r"CURLOPT_SSL_VERIFY(?:PEER|HOST)\s*,\s*(?:false|0)\b", re.IGNORECASE),
        "cURL documentation warns disabling CURLOPT_SSL_VERIFYPEER / CURLOPT_SSL_VERIFYHOST breaks TLS certificate validation",
    ),
    (
        (".php",), "ERROR", "php-laravel-raw-sql-interpolation",
        re.compile(r"\b(?:DB::raw|whereRaw|orWhereRaw|orderByRaw|havingRaw|selectRaw)\s*\(\s*\"[^\"]*\$"),
        "Laravel documentation warns that interpolating variables inside DB::raw/whereRaw causes SQL injection; pass bindings as the second argument",
    ),
    (
        (".php",), "WARNING", "php-jwt-legacy-decode",
        re.compile(r"\bJWT::decode\s*\([^,]+,[^,]+,\s*\[[^\]]+\]\s*\)"),
        "firebase/php-jwt v6+ documentation deprecated passing an array of algorithms as the 3rd argument to JWT::decode(); pass a Firebase\\JWT\\Key object instead",
    ),

    # Python library documentation rules
    (
        (".py",), "ERROR", "pyyaml-unsafe-load",
        re.compile(r"\byaml\.load\s*\((?![^)]*(?:SafeLoader|CSafeLoader))"),
        "PyYAML documentation warns yaml.load() without SafeLoader allows arbitrary code execution (CVE-2020-14343); use yaml.safe_load()",
    ),
    (
        (".py",), "ERROR", "requests-verify-false",
        re.compile(r"\brequests\.(?:get|post|put|delete|patch|head|request)\s*\([^)]*\bverify\s*=\s*False"),
        "Requests documentation warns verify=False disables SSL/TLS certificate verification, exposing traffic to MITM interception",
    ),
    (
        (".py",), "ERROR", "pyjwt-verify-disabled",
        re.compile(r"\bjwt\.decode\s*\([^)]*(?:verify_signature['\"]?\s*:\s*False|\bverify\s*=\s*False)"),
        "PyJWT documentation warns disabling signature verification allows attackers to forge arbitrary JWT payloads",
    ),
    (
        (".py",), "ERROR", "pickle-unsafe-loads",
        re.compile(r"\b(?:pickle|cPickle|_pickle|dill)\.loads?\s*\("),
        "Python documentation warns the pickle module is not secure and executes arbitrary code during deserialization of untrusted data",
    ),
    (
        (".py",), "WARNING", "xml-etree-untrusted-parse",
        re.compile(r"\b(?:ET|ElementTree|minidom|pulldom)\.(?:fromstring|parse)\s*\("),
        "Python xml documentation warns xml.etree.ElementTree is vulnerable to XML entity expansion (Billion Laughs / XXE); use defusedxml",
    ),
    (
        (".py",), "WARNING", "datetime-utcnow-deprecated",
        re.compile(r"\bdatetime\.(?:utcnow|utcfromtimestamp)\s*\("),
        "Python 3.12+ documentation deprecated datetime.utcnow()/utcfromtimestamp() (returns naive datetime); use datetime.now(timezone.utc)",
    ),

    # JavaScript / TypeScript library documentation rules
    (
        (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"), "ERROR", "jwt-decode-unverified",
        re.compile(r"\bjwt\.decode\s*\("),
        "jsonwebtoken documentation warns jwt.decode() does NOT verify the token signature; use jwt.verify() for authentication/authorization",
    ),
    (
        (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"), "ERROR", "node-crypto-deprecated-cipher",
        re.compile(r"\bcrypto\.create(?:Cipher|Decipher)\s*\("),
        "Node.js documentation deprecated/removed crypto.createCipher() because it derives keys without an IV; use crypto.createCipheriv()",
    ),
    (
        (".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx"), "ERROR", "tls-reject-unauthorized-false",
        re.compile(r"\brejectUnauthorized\s*:\s*false\b|NODE_TLS_REJECT_UNAUTHORIZED\s*=\s*['\"]0['\"]"),
        "Node.js TLS documentation warns rejectUnauthorized: false disables certificate verification and allows MITM attacks",
    ),
]


# --------------------------------------------------------------------------- manifest parsers
def _parse_composer_json(rel_path: str, content: str) -> Tuple[List[dict], List[str]]:
    """Parses PHP `composer.json` dependencies and checks Composer config safety."""
    deps: List[dict] = []
    alerts: List[str] = []
    lines = content.splitlines()

    def _find_line(needle: str) -> int:
        for idx, ln in enumerate(lines, start=1):
            if f'"{needle}"' in ln:
                return idx
        return 1

    try:
        data = json.loads(content)
    except json.JSONDecodeError as e:
        alerts.append(f"{rel_path}:{e.lineno}: [ERROR] invalid-composer-json - Malformed composer.json ({e.msg})")
        return deps, alerts

    if not isinstance(data, dict):
        return deps, alerts

    config = data.get("config") or {}
    if isinstance(config, dict) and config.get("secure-http") is False:
        ln = _find_line("secure-http")
        alerts.append(
            f"{rel_path}:{ln}: [ERROR] composer-secure-http-disabled - "
            "Composer documentation warns setting 'secure-http': false allows downloading packages over plaintext HTTP (MITM supply-chain risk)"
        )
    if data.get("minimum-stability") == "dev" and not data.get("prefer-stable"):
        ln = _find_line("minimum-stability")
        alerts.append(
            f"{rel_path}:{ln}: [WARNING] composer-unstable-packages - "
            "composer.json sets 'minimum-stability': 'dev' without 'prefer-stable': true, pulling unstable development snapshots"
        )

    for section in ("require", "require-dev"):
        sec = data.get(section)
        if not isinstance(sec, dict):
            continue
        for pkg, constraint in sec.items():
            ver_str = str(constraint).strip()
            ln = _find_line(pkg)
            if ver_str in ("*", "dev-master", "dev-main", "@dev"):
                alerts.append(
                    f"{rel_path}:{ln}: [WARNING] unpinned-dependency - "
                    f"Composer dependency '{pkg}' uses unpinned constraint '{ver_str}'; pin to a stable semver range"
                )
            deps.append({
                "ecosystem": "Packagist",
                "name": pkg,
                "version": ver_str,
                "parsed_version": _parse_version(ver_str),
                "file": rel_path,
                "line": ln,
            })
    return deps, alerts


_REQ_LINE_RE = re.compile(r"^\s*([A-Za-z0-9_.\-]+)\s*(?:\[[^\]]*\])?\s*([=<>!~]+\s*[^\s;#]+)?")


def _parse_requirements_txt(rel_path: str, content: str) -> Tuple[List[dict], List[str]]:
    deps: List[dict] = []
    alerts: List[str] = []
    for idx, raw in enumerate(content.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith(("-", "git+", "http:", "https:")):
            continue
        m = _REQ_LINE_RE.match(line)
        if not m:
            continue
        pkg, spec = m.group(1), (m.group(2) or "").strip()
        if not spec:
            alerts.append(
                f"{rel_path}:{idx}: [WARNING] unpinned-dependency - "
                f"Python package '{pkg}' has no version constraint in {rel_path}; pin a version to prevent supply-chain breakage"
            )
        deps.append({
            "ecosystem": "PyPI",
            "name": pkg,
            "version": spec,
            "parsed_version": _parse_version(spec),
            "file": rel_path,
            "line": idx,
        })
    return deps, alerts


_PYPROJECT_DEP_RE = re.compile(r"""['"]([A-Za-z0-9_.\-]+)\s*(?:\[[^\]]*\])?\s*([=<>!~^]+\s*[^'";\s]+)?['"]""")
_KV_VER_RE = re.compile(r"""^\s*([A-Za-z0-9_.\-]+)\s*=\s*['"]([^'"]+)['"]""")


def _parse_pyproject_toml(rel_path: str, content: str) -> Tuple[List[dict], List[str]]:
    deps: List[dict] = []
    alerts: List[str] = []
    in_deps = False
    for idx, raw in enumerate(content.splitlines(), start=1):
        line = raw.split("#", 1)[0].strip()
        if not line:
            continue
        if line.startswith("["):
            in_deps = any(k in line for k in ("dependencies", "poetry.dependencies", "optional-dependencies", "packages"))
            continue
        if line.startswith("dependencies") and "=" in line:
            in_deps = True
        if not in_deps:
            continue
        if "]" in line and not line.startswith("dependencies"):
            in_deps = False
        kv = _KV_VER_RE.match(line)
        if kv and kv.group(1).lower() != "python":
            pkg, spec = kv.group(1), kv.group(2)
            deps.append({
                "ecosystem": "PyPI", "name": pkg, "version": spec,
                "parsed_version": _parse_version(spec), "file": rel_path, "line": idx,
            })
            continue
        for m in _PYPROJECT_DEP_RE.finditer(line):
            pkg, spec = m.group(1), (m.group(2) or "").strip()
            if pkg.lower() in ("dependencies", "python"):
                continue
            deps.append({
                "ecosystem": "PyPI", "name": pkg, "version": spec,
                "parsed_version": _parse_version(spec), "file": rel_path, "line": idx,
            })
    return deps, alerts


def _parse_package_json(rel_path: str, content: str) -> Tuple[List[dict], List[str]]:
    deps: List[dict] = []
    alerts: List[str] = []
    lines = content.splitlines()

    def _find_line(needle: str) -> int:
        for idx, ln in enumerate(lines, start=1):
            if f'"{needle}"' in ln:
                return idx
        return 1

    try:
        data = json.loads(content)
    except json.JSONDecodeError as e:
        alerts.append(f"{rel_path}:{e.lineno}: [ERROR] invalid-package-json - Malformed package.json ({e.msg})")
        return deps, alerts

    if not isinstance(data, dict):
        return deps, alerts

    for section in ("dependencies", "devDependencies"):
        sec = data.get(section)
        if not isinstance(sec, dict):
            continue
        for pkg, ver in sec.items():
            ver_str = str(ver).strip()
            ln = _find_line(pkg)
            if ver_str in ("*", "latest"):
                alerts.append(
                    f"{rel_path}:{ln}: [WARNING] unpinned-dependency - "
                    f"npm package '{pkg}' uses '{ver_str}' instead of a pinned semver range"
                )
            elif ver_str.startswith("http://"):
                alerts.append(
                    f"{rel_path}:{ln}: [ERROR] insecure-dependency-url - "
                    f"npm package '{pkg}' is fetched over plaintext HTTP ({ver_str})"
                )
            deps.append({
                "ecosystem": "npm",
                "name": pkg,
                "version": ver_str,
                "parsed_version": _parse_version(ver_str),
                "file": rel_path,
                "line": ln,
            })
    return deps, alerts


_GO_REQ_ENTRY_RE = re.compile(r'^([^\s"\']+|"[^"]+")\s+(v[^\s]+)')
_GO_PSEUDO_VER_RE = re.compile(r"-\d{14}-[0-9a-f]{12}(?:\+incompatible)?$", re.IGNORECASE)


def _parse_go_mod(rel_path: str, content: str) -> Tuple[List[dict], List[str]]:
    """Parses Go `go.mod` `require` directives (single-line and parenthesized blocks)."""
    deps: List[dict] = []
    alerts: List[str] = []
    in_require = False

    def _add_entry(entry: str, line_no: int) -> None:
        m = _GO_REQ_ENTRY_RE.match(entry.strip())
        if not m:
            return
        mod = m.group(1).strip('"')
        ver_str = m.group(2).strip()
        ver_norm = ver_str.split("+", 1)[0]
        parsed = None if _GO_PSEUDO_VER_RE.search(ver_norm) else _parse_version(ver_norm)
        deps.append({
            "ecosystem": "Go",
            "name": mod,
            "version": ver_str,
            "parsed_version": parsed,
            "file": rel_path,
            "line": line_no,
        })

    for idx, raw in enumerate(content.splitlines(), start=1):
        line = raw.split("//", 1)[0].strip()
        if not line:
            continue
        if in_require:
            if line == ")":
                in_require = False
                continue
            if line.endswith(")"):
                _add_entry(line[:-1], idx)
                in_require = False
            else:
                _add_entry(line, idx)
            continue
        if line == "require (" or (line.startswith("require") and len(line) > 7 and line[7].isspace() or line.startswith("require(")):
            rest = line[len("require"):].strip()
            if rest.startswith("("):
                inner = rest[1:].strip()
                if inner.endswith(")"):
                    inner = inner[:-1].strip()
                    if inner:
                        _add_entry(inner, idx)
                else:
                    in_require = True
                    if inner:
                        _add_entry(inner, idx)
            elif rest:
                _add_entry(rest, idx)
    return deps, alerts


_CARGO_SECTION_RE = re.compile(r"^\[([^\[\]]+)\]$")
_CARGO_KV_RE = re.compile(r"^([A-Za-z0-9_\-]+)\s*=\s*(.+)$")
_CARGO_STR_RE = re.compile(r"""^['"]([^'"]*)['"]$""")
_CARGO_INLINE_VER_RE = re.compile(r"""\bversion\s*=\s*['"]([^'"]*)['"]""")
_CARGO_INLINE_GIT_RE = re.compile(r"""\bgit\s*=\s*['"]([^'"]+)['"]""")
_CARGO_INLINE_PKG_RE = re.compile(r"""\bpackage\s*=\s*['"]([^'"]+)['"]""")
_CARGO_DEP_KINDS = ("dependencies", "dev-dependencies", "build-dependencies")


def _strip_toml_comment(line: str) -> str:
    quote = None
    escaped = False
    for i, ch in enumerate(line):
        if escaped:
            escaped = False
            continue
        if ch == "\\" and quote == '"':
            escaped = True
            continue
        if ch in ('"', "'"):
            quote = None if quote == ch else (ch if quote is None else quote)
        elif ch == "#" and quote is None:
            return line[:i].strip()
    return line.strip()


def _cargo_dep_section(header: str) -> Tuple[bool, Optional[str]]:
    """Returns (is_dep_section, subtable_crate_name_or_None) for a Cargo.toml table header."""
    h = header.strip()
    if h in _CARGO_DEP_KINDS or h == "workspace.dependencies":
        return True, None
    for kind in _CARGO_DEP_KINDS:
        if h.endswith(f".{kind}") and h.startswith("target."):
            return True, None
        prefix = f"{kind}."
        if h.startswith(prefix):
            crate = h[len(prefix):].strip().strip("\"'")
            return (True, crate) if crate and "." not in crate else (False, None)
        marker = f".{kind}."
        if marker in h and (h.startswith("target.") or h.startswith("workspace.")):
            crate = h.rsplit(marker, 1)[1].strip().strip("\"'")
            return (True, crate) if crate and "." not in crate else (False, None)
    return False, None


def _parse_cargo_toml(rel_path: str, content: str) -> Tuple[List[dict], List[str]]:
    """Parses Rust `Cargo.toml` dependency tables (plain, inline tables, and sub-tables)."""
    deps: List[dict] = []
    alerts: List[str] = []
    in_deps = False
    subtable_crate: Optional[str] = None
    subtable_info: Dict[str, object] = {}

    def _record(pkg: str, ver_str: str, line_no: int, git_url: Optional[str] = None) -> None:
        if git_url and git_url.startswith("http://"):
            alerts.append(
                f"{rel_path}:{line_no}: [ERROR] insecure-dependency-url - "
                f"Cargo crate '{pkg}' is fetched over plaintext HTTP ({git_url})"
            )
        if ver_str == "*":
            alerts.append(
                f"{rel_path}:{line_no}: [WARNING] unpinned-dependency - "
                f"Cargo crate '{pkg}' uses wildcard '*' instead of a pinned semver range"
            )
        if ver_str or git_url:
            deps.append({
                "ecosystem": "crates.io",
                "name": pkg,
                "version": ver_str,
                "parsed_version": _parse_version(ver_str),
                "file": rel_path,
                "line": line_no,
            })

    def _flush_subtable() -> None:
        nonlocal subtable_crate, subtable_info
        if subtable_crate:
            pkg = str(subtable_info.get("package") or subtable_crate)
            ver = str(subtable_info.get("version") or "")
            git_url = subtable_info.get("git")
            ln = int(subtable_info.get("line") or 1)
            _record(pkg, ver, ln, str(git_url) if git_url else None)
        subtable_crate = None
        subtable_info = {}

    for idx, raw in enumerate(content.splitlines(), start=1):
        line = _strip_toml_comment(raw)
        if not line:
            continue
        sec = _CARGO_SECTION_RE.match(line)
        if sec:
            _flush_subtable()
            in_deps, subtable_crate = _cargo_dep_section(sec.group(1))
            if subtable_crate:
                subtable_info = {"line": idx}
            continue
        if not in_deps:
            continue
        kv = _CARGO_KV_RE.match(line)
        if not kv:
            continue
        key, val = kv.group(1).strip(), kv.group(2).strip()
        if subtable_crate:
            sm = _CARGO_STR_RE.match(val)
            if sm and key in ("version", "git", "package"):
                subtable_info[key] = sm.group(1).strip()
                if key == "version":
                    subtable_info["line"] = idx
            continue
        sm = _CARGO_STR_RE.match(val)
        if sm:
            _record(key, sm.group(1).strip(), idx)
        elif val.startswith("{"):
            pm = _CARGO_INLINE_PKG_RE.search(val)
            vm = _CARGO_INLINE_VER_RE.search(val)
            gm = _CARGO_INLINE_GIT_RE.search(val)
            pkg = pm.group(1).strip() if pm else key
            ver = vm.group(1).strip() if vm else ""
            git_url = gm.group(1).strip() if gm else None
            _record(pkg, ver, idx, git_url)
    _flush_subtable()
    return deps, alerts


_GO_SINGLE_IMP_RE = re.compile(r'^\s*import\s+(?:[A-Za-z_.\w]*\s+)?"([^"]+)"')
_GO_BLOCK_IMP_RE = re.compile(r'^\s*(?:[A-Za-z_.\w]*\s+)?"([^"]+)"')
_RS_USE_RE = re.compile(r"^\s*(?:pub(?:\([^)]*\))?\s+)?(?:use\s+([A-Za-z_][A-Za-z0-9_]*)\s*::|extern\s+crate\s+([A-Za-z_][A-Za-z0-9_]*))")


# --------------------------------------------------------------------------- import mapping in code files
_PY_IMP_RE = re.compile(r"^\s*(?:from|import)\s+([A-Za-z_][A-Za-z0-9_]*)")
_JS_IMP_RE = re.compile(r"""(?:from\s+|require\(\s*|import\s+)['"](@?[A-Za-z0-9_.\-]+(?:/[A-Za-z0-9_.\-]+)?)['"]""")
_PHP_USE_RE = re.compile(r"^\s*use\s+([A-Za-z_][A-Za-z0-9_]*(?:\\[A-Za-z_][A-Za-z0-9_]*)+)")

_IMPORT_TO_PKG: Dict[str, str] = {
    "yaml": "pyyaml",
    "pil": "pillow",
    "jwt": "pyjwt",
    "bs4": "beautifulsoup4",
    "cv2": "opencv-python",
    "sklearn": "scikit-learn",
    "guzzlehttp": "guzzlehttp/guzzle",
    "phpmailer": "phpmailer/phpmailer",
    "monolog": "monolog/monolog",
    "twig": "twig/twig",
    "symfony": "symfony/http-kernel",
    "illuminate": "laravel/framework",
    "firebase\\jwt": "firebase/php-jwt",
}


def _find_import_locations(directory_path: str) -> Dict[str, List[Tuple[str, int]]]:
    """Maps lowercase package/module identifiers to [(rel_file, line_no)] in source files."""
    usage: Dict[str, List[Tuple[str, int]]] = {}
    for root, _, names in os.walk(directory_path):
        for name in sorted(names):
            if name == "eslint.config.mjs" or name in MANIFEST_FILENAMES:
                continue
            full = os.path.join(root, name)
            rel = os.path.relpath(full, directory_path).replace("\\", "/")
            if rel.startswith(".repo_manifests/"):
                continue
            try:
                with open(full, "r", encoding="utf-8", errors="replace") as fh:
                    lines = fh.readlines()
            except OSError:
                continue

            in_go_import_block = False
            for idx, ln in enumerate(lines, start=1):
                if name.endswith(".py"):
                    m = _PY_IMP_RE.match(ln)
                    if m:
                        mod = m.group(1).lower()
                        usage.setdefault(mod, []).append((rel, idx))
                        if mod in _IMPORT_TO_PKG:
                            usage.setdefault(_IMPORT_TO_PKG[mod], []).append((rel, idx))
                elif name.endswith((".js", ".jsx", ".mjs", ".cjs", ".ts", ".tsx")):
                    for spec in _JS_IMP_RE.findall(ln):
                        if spec.startswith("."):
                            continue
                        pkg = "/".join(spec.split("/")[:2]) if spec.startswith("@") else spec.split("/")[0]
                        usage.setdefault(pkg.lower(), []).append((rel, idx))
                elif name.endswith(".php"):
                    if ln.strip().startswith("<?php"):
                        usage.setdefault("php", []).append((rel, idx))
                    m = _PHP_USE_RE.match(ln)
                    if m:
                        ns = m.group(1).lower()
                        parts = ns.split("\\")
                        usage.setdefault(parts[0], []).append((rel, idx))
                        if len(parts) >= 2:
                            prefix = f"{parts[0]}\\{parts[1]}"
                            usage.setdefault(prefix, []).append((rel, idx))
                            usage.setdefault(f"{parts[0]}/{parts[1]}", []).append((rel, idx))
                            if prefix in _IMPORT_TO_PKG:
                                usage.setdefault(_IMPORT_TO_PKG[prefix], []).append((rel, idx))
                        if parts[0] in _IMPORT_TO_PKG:
                            usage.setdefault(_IMPORT_TO_PKG[parts[0]], []).append((rel, idx))
                elif name.endswith(".go"):
                    stripped = ln.split("//", 1)[0].strip()
                    if in_go_import_block:
                        if stripped == ")":
                            in_go_import_block = False
                            continue
                        gm = _GO_BLOCK_IMP_RE.match(stripped)
                    elif stripped.startswith("import") and "(" in stripped:
                        in_go_import_block = not stripped.endswith(")")
                        gm = _GO_BLOCK_IMP_RE.match(stripped.split("(", 1)[1].rstrip(")"))
                    else:
                        gm = _GO_SINGLE_IMP_RE.match(stripped)
                    if gm:
                        imp = gm.group(1).lower()
                        parts = imp.split("/")
                        for k in range(1, len(parts) + 1):
                            usage.setdefault("/".join(parts[:k]), []).append((rel, idx))
                elif name.endswith(".rs"):
                    rm = _RS_USE_RE.match(ln)
                    if rm:
                        crate = (rm.group(1) or rm.group(2)).lower()
                        if crate not in ("self", "super", "crate", "std", "core", "alloc"):
                            usage.setdefault(crate, []).append((rel, idx))
    return usage


def _locations_for_dep(dep: dict, import_locs: Dict[str, List[Tuple[str, int]]]) -> List[Tuple[str, int]]:
    """Returns the manifest location PLUS any source file import locations for the dependency."""
    locs: List[Tuple[str, int]] = []
    if not dep.get("context_only"):
        locs.append((dep["file"], dep["line"]))
    pkg = dep["name"].lower()
    candidates = {pkg, pkg.replace("-", "_"), pkg.split("/")[-1]}
    for cand in candidates:
        for loc in import_locs.get(cand, []):
            if loc not in locs:
                locs.append(loc)
    return locs


# --------------------------------------------------------------------------- online OSV & registry docs
def _online_enabled() -> bool:
    return os.getenv("DEP_AUDIT_ONLINE", "true").lower() in ("1", "true", "yes")


def _query_osv(deps: List[dict]) -> Dict[int, List[Tuple[str, str]]]:
    """Queries OSV.dev batch API for exact pinned versions. Returns {dep_index: [(vuln_id, summary)]}."""
    queries = []
    idx_map = []
    for i, d in enumerate(deps[:MAX_ONLINE_PACKAGES]):
        if d["name"].lower() == "php" or not d.get("parsed_version") or not _is_pinned_version(d.get("version", "")):
            continue
        ver_clean = ".".join(str(x) for x in d["parsed_version"])
        queries.append({"package": {"name": d["name"], "ecosystem": d["ecosystem"]}, "version": ver_clean})
        idx_map.append(i)
    if not queries:
        return {}
    try:
        resp = httpx.post("https://api.osv.dev/v1/querybatch", json={"queries": queries}, timeout=HTTP_TIMEOUT)
        if resp.status_code != 200:
            return {}
        results = (resp.json() or {}).get("results") or []
        out: Dict[int, List[Tuple[str, str]]] = {}
        for dep_idx, entry in zip(idx_map, results):
            for v in (entry or {}).get("vulns") or []:
                vid = v.get("id") or "OSV-VULN"
                aliases = [a for a in (v.get("aliases") or []) if a.startswith("CVE-")]
                label = aliases[0] if aliases else vid
                summary = (v.get("summary") or v.get("details") or "Known vulnerability reported by OSV.dev").splitlines()[0][:200]
                out.setdefault(dep_idx, []).append((label, summary))
        return out
    except Exception as e:
        logger.debug("OSV lookup skipped: %s", e)
        return {}


def _fetch_registry_doc_info(dep: dict) -> Optional[dict]:
    """Fetches package documentation metadata & deprecation/abandoned status from PyPI, npm, or Packagist."""
    eco, name = dep["ecosystem"], dep["name"]
    if name.lower() == "php" or eco not in ("Packagist", "PyPI", "npm"):
        return None
    cache_key = (eco, name.lower())
    now = time.monotonic()
    with _REGISTRY_LOCK:
        cached = _REGISTRY_CACHE.get(cache_key)
        if cached and cached[1] > now:
            return cached[0]
    info_out: Optional[dict] = None
    try:
        if eco == "Packagist" and "/" in name:
            r = httpx.get(f"https://repo.packagist.org/p2/{name.lower()}.json", timeout=HTTP_TIMEOUT)
            if r.status_code == 200:
                versions = ((r.json() or {}).get("packages") or {}).get(name.lower()) or []
                if versions:
                    latest = versions[0]
                    info_out = {
                        "latest": latest.get("version"),
                        "abandoned": latest.get("abandoned"),
                        "description": (latest.get("description") or "")[:160],
                        "homepage": latest.get("homepage") or f"https://packagist.org/packages/{name.lower()}",
                        "require_php": (latest.get("require") or {}).get("php"),
                    }
        elif eco == "PyPI":
            r = httpx.get(f"https://pypi.org/pypi/{name}/json", timeout=HTTP_TIMEOUT)
            if r.status_code == 200:
                info = (r.json() or {}).get("info") or {}
                classifiers = info.get("classifiers") or []
                inactive = any("7 - Inactive" in c for c in classifiers)
                info_out = {
                    "latest": info.get("version"),
                    "abandoned": "Package marked Development Status :: 7 - Inactive on PyPI" if inactive else None,
                    "description": (info.get("summary") or "")[:160],
                    "homepage": info.get("docs_url") or info.get("project_url") or f"https://pypi.org/project/{name}/",
                    "requires_python": info.get("requires_python"),
                }
        elif eco == "npm":
            r = httpx.get(f"https://registry.npmjs.org/{name}/latest", timeout=HTTP_TIMEOUT)
            if r.status_code == 200:
                info = r.json() or {}
                info_out = {
                    "latest": info.get("version"),
                    "abandoned": info.get("deprecated"),
                    "description": (info.get("description") or "")[:160],
                    "homepage": info.get("homepage") or f"https://www.npmjs.com/package/{name}",
                }
    except Exception as e:
        logger.debug("Registry doc lookup skipped for %s: %s", name, e)
    if info_out is not None:
        with _REGISTRY_LOCK:
            if len(_REGISTRY_CACHE) >= REGISTRY_CACHE_MAX:
                _REGISTRY_CACHE.clear()
            _REGISTRY_CACHE[cache_key] = (info_out, time.monotonic() + REGISTRY_CACHE_TTL)
    return info_out


# --------------------------------------------------------------------------- main runner
def run_dep_audit(directory_path: str) -> str:
    """Scans manifest files and source code for library vulnerabilities and documentation/API misuse."""
    try:
        deps: List[dict] = []
        alerts: List[str] = []
        doc_notes: List[str] = []

        # 1. Walk directory: parse manifests and check source files for library API / doc misuse
        for root, _, names in os.walk(directory_path):
            for name in sorted(names):
                if name == "eslint.config.mjs":
                    continue
                full = os.path.join(root, name)
                rel = os.path.relpath(full, directory_path).replace("\\", "/")
                is_context_manifest = rel.startswith(".repo_manifests/")
                if is_context_manifest:
                    rel = rel[len(".repo_manifests/"):]
                try:
                    with open(full, "r", encoding="utf-8", errors="replace") as fh:
                        content = fh.read()
                except OSError:
                    continue

                base = os.path.basename(rel)
                if base == "composer.json":
                    d, a = _parse_composer_json(rel, content)
                    if is_context_manifest:
                        for item in d:
                            item["context_only"] = True
                    else:
                        alerts.extend(a)
                    deps.extend(d)
                elif base == "requirements.txt":
                    d, a = _parse_requirements_txt(rel, content)
                    if is_context_manifest:
                        for item in d:
                            item["context_only"] = True
                    else:
                        alerts.extend(a)
                    deps.extend(d)
                elif base in ("pyproject.toml", "Pipfile"):
                    d, a = _parse_pyproject_toml(rel, content)
                    if is_context_manifest:
                        for item in d:
                            item["context_only"] = True
                    else:
                        alerts.extend(a)
                    deps.extend(d)
                elif base == "package.json":
                    d, a = _parse_package_json(rel, content)
                    if is_context_manifest:
                        for item in d:
                            item["context_only"] = True
                    else:
                        alerts.extend(a)
                    deps.extend(d)
                elif base == "go.mod":
                    d, a = _parse_go_mod(rel, content)
                    if is_context_manifest:
                        for item in d:
                            item["context_only"] = True
                    else:
                        alerts.extend(a)
                    deps.extend(d)
                elif base == "Cargo.toml":
                    d, a = _parse_cargo_toml(rel, content)
                    if is_context_manifest:
                        for item in d:
                            item["context_only"] = True
                    else:
                        alerts.extend(a)
                    deps.extend(d)

                if not is_context_manifest:
                    for exts, sev, rule_id, pat, msg in _DOC_USAGE_RULES:
                        if rel.lower().endswith(exts):
                            for idx, ln in enumerate(content.splitlines(), start=1):
                                if pat.search(ln):
                                    alerts.append(f"{rel}:{idx}: [{sev}] {rule_id} - {msg}")

        import_locs = _find_import_locations(directory_path)

        # 2. Check extracted dependencies against offline vulnerability & abandoned catalogs
        seen_alerts = set(alerts)
        for dep in deps:
            eco = dep["ecosystem"]
            pkg_low = dep["name"].lower()
            ver_tuple = dep.get("parsed_version")
            locs = _locations_for_dep(dep, import_locs)

            if (eco, pkg_low) in _KNOWN_ABANDONED:
                msg = _KNOWN_ABANDONED[(eco, pkg_low)]
                for fpath, ln in locs:
                    line_str = f"{fpath}:{ln}: [WARNING] abandoned-library - {msg}"
                    if line_str not in seen_alerts:
                        alerts.append(line_str)
                        seen_alerts.add(line_str)

            if ver_tuple:
                for v_eco, v_pkg, min_v, fixed_v, rule_id, summary in _KNOWN_VULNERABILITIES:
                    if v_eco == eco and v_pkg == pkg_low and _in_affected_branch(ver_tuple, min_v, fixed_v):
                        for fpath, ln in locs:
                            line_str = (
                                f"{fpath}:{ln}: [ERROR] {rule_id} - "
                                f"{dep['name']} ({dep['version']}) is vulnerable: {summary}"
                            )
                            if line_str not in seen_alerts:
                                alerts.append(line_str)
                                seen_alerts.add(line_str)

        # 3. Optional live OSV.dev + package registry documentation lookup
        if deps and _online_enabled():
            osv_hits = _query_osv(deps)
            for dep_idx, vulns in osv_hits.items():
                dep = deps[dep_idx]
                locs = _locations_for_dep(dep, import_locs)
                for vuln_id, summary in vulns[:2]:
                    for fpath, ln in locs:
                        line_str = (
                            f"{fpath}:{ln}: [ERROR] {vuln_id} - "
                            f"{dep['name']} ({dep['version']}): {summary}"
                        )
                        if line_str not in seen_alerts:
                            alerts.append(line_str)
                            seen_alerts.add(line_str)

            unique_deps: List[dict] = []
            seen_pkg_keys = set()
            prioritized = sorted(
                deps,
                key=lambda d: (0 if (not d.get("context_only") or _locations_for_dep(d, import_locs)) else 1),
            )
            for d in prioritized:
                key = (d["ecosystem"], d["name"].lower())
                if key in seen_pkg_keys or d["ecosystem"] not in ("Packagist", "PyPI", "npm"):
                    continue
                seen_pkg_keys.add(key)
                unique_deps.append(d)
                if len(unique_deps) >= 10:
                    break

            meta_results: List[Optional[dict]] = []
            if len(unique_deps) <= 1:
                meta_results = [_fetch_registry_doc_info(d) for d in unique_deps]
            else:
                with ThreadPoolExecutor(max_workers=min(REGISTRY_WORKERS, len(unique_deps))) as pool:
                    meta_results = list(pool.map(_fetch_registry_doc_info, unique_deps))

            for dep, meta in zip(unique_deps, meta_results):
                if not meta:
                    continue
                if meta.get("abandoned"):
                    ab = meta["abandoned"]
                    note = f"replace with {ab}" if isinstance(ab, str) and ab not in ("true", "1") else "package is marked abandoned/deprecated"
                    for fpath, ln in _locations_for_dep(dep, import_locs):
                        line_str = (
                            f"{fpath}:{ln}: [WARNING] deprecated-package - "
                            f"{dep['name']} is marked abandoned/deprecated in {dep['ecosystem']} documentation ({note})"
                        )
                        if line_str not in seen_alerts:
                            alerts.append(line_str)
                            seen_alerts.add(line_str)
                doc_summary = f"- {dep['name']} ({dep['ecosystem']}, specified `{dep['version'] or 'unpinned'}`"
                if meta.get("latest"):
                    doc_summary += f", latest `{meta['latest']}`"
                doc_summary += ")"
                if meta.get("require_php"):
                    doc_summary += f" [requires PHP {meta['require_php']}]"
                if meta.get("requires_python"):
                    doc_summary += f" [requires Python {meta['requires_python']}]"
                if meta.get("description"):
                    doc_summary += f": {meta['description']}"
                if meta.get("homepage"):
                    doc_summary += f" (docs: {meta['homepage']})"
                doc_notes.append(doc_summary)

        if not alerts and not doc_notes:
            return "No dependency or library documentation issues found."
        sections = []
        if alerts:
            sections.append("\n".join(alerts))
        if doc_notes:
            sections.append("Library documentation & registry metadata:\n" + "\n".join(doc_notes))
        return "\n\n".join(sections)
    except Exception as e:
        return f"Error running dep_audit: {str(e)}"

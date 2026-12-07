import re

_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?-----END [A-Z ]*PRIVATE KEY-----", re.DOTALL
)
_PATTERNS = [
    re.compile(r"sk-(?:proj-)?[A-Za-z0-9_\-]{20,}"),            # OpenAI
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),                          # AWS access key id
    re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}\b"),                # GitHub tokens
    re.compile(r"\bxox[abprs]-[A-Za-z0-9\-]{10,}\b"),             # Slack
    re.compile(r"\bAIza[0-9A-Za-z_\-]{35}\b"),                    # Google API key
    re.compile(r"\bAQ\.[0-9A-Za-z_\-]{40,}\b"),                  # Google Vertex AI Express Mode API key
    re.compile(r"(?i)\b(postgres(?:ql)?|mysql|mongodb(?:\+srv)?)://[^\s:@/]+:[^\s@/]+@"),
]
_ASSIGNMENT = re.compile(
    r"""(?ix)
    (\b[\w\-]*(?:password|passwd|secrets?(?-i:(?![a-z]))|tokens?(?-i:(?![a-z]))|api[_\-]?key|private[_\-]?key|auth(?-i:(?![a-z])))[\w\-]*\b
    \s*[:=]\s*)
    (["'])([^"'\n]{6,})\2
    """
)

REDACTED = "[REDACTED]"


def redact_secrets(text):
    """Replaces likely secrets with [REDACTED]; preserves line count."""
    if not text:
        return text
    text = _PRIVATE_KEY.sub(lambda m: REDACTED + "\n" * m.group(0).count("\n"), text)
    for pat in _PATTERNS:
        text = pat.sub(
            lambda m: (m.group(1) + "://" + REDACTED + "@") if m.lastindex else REDACTED, text
        )
    text = _ASSIGNMENT.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}{m.group(2)}", text)
    return text


def redacted_secret_lines(text):
    """Returns 1-based line numbers where redact_secrets replaced a literal secret."""
    if not text:
        return []
    redacted = redact_secrets(text)
    if redacted == text:
        return []
    lines = []
    for idx, (orig_ln, red_ln) in enumerate(zip(text.splitlines(), redacted.splitlines()), start=1):
        if orig_ln != red_ln and REDACTED in red_ln:
            lines.append(idx)
    return lines

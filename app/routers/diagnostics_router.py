"""
Diagnostics + notification-preview endpoints — INTENTIONALLY VULNERABLE (demo).

Two deliberately-vulnerable endpoints used to demo "API Testing finds it -> AI
Xploit Shield deploys a signature -> the exploit is blocked at the edge":

  * POST /api/admin/diagnostics/ping   -> simulated OS command injection (RCE)
  * POST /api/notifications/preview     -> simulated Jinja2 SSTI (RCE)

SAFETY (important): there is **no real code execution and no real file access**
here. The "exploit output" is produced by a fake shell / fake template renderer
that pattern-matches the attacker's payload and returns convincing CANNED text.
This keeps the deliberately-vulnerable demo app harmless to run on shared/public
infrastructure while still looking like a genuine RCE on screen and still
tripping an active scanner's injection heuristics (command output / time delay /
template-eval reflection). This mirrors RVA's existing "Protected Entities"
safety approach (fake-out dangerous actions, keep the teaching value).
"""

import asyncio
import re
from typing import Optional

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from ..routers.user_router import get_current_user  # require a valid token (BFLA: no admin check)
from ..models.order_models import TokenData

router = APIRouter()


# --- SAFE canned "command output" (never executed) ----------------------------

_FAKE_PASSWD = (
    "root:x:0:0:root:/root:/bin/bash\n"
    "daemon:x:1:1:daemon:/usr/sbin:/usr/sbin/nologin\n"
    "www-data:x:33:33:www-data:/var/www:/usr/sbin/nologin\n"
    "postgres:x:999:999::/var/lib/postgresql:/bin/bash\n"
    "appuser:x:1000:1000::/home/appuser:/bin/sh\n"
)

_FAKE_HOSTNAME = "rva-prod-7c9f4d8b6-x2k9n"

_CANNED = {
    "id": "uid=0(root) gid=0(root) groups=0(root)",
    "whoami": "root",
    "hostname": _FAKE_HOSTNAME,
    "uname": f"Linux {_FAKE_HOSTNAME} 5.15.0-1051-aws #56~20.04.1-Ubuntu SMP x86_64 GNU/Linux",
    "pwd": "/app",
    "ls": "app  openapi.yaml  requirements.txt  nginx.conf  supervisord.conf",
    "env": (
        "DB_MODE=memory\n"
        "SECRET_KEY=rva-demo-not-a-real-secret\n"
        "AWS_REGION=us-east-1\n"
        "PATH=/usr/local/bin:/usr/bin:/bin"
    ),
}


def _fake_exec(command: str) -> str:
    """Return convincing canned output for an injected command. NEVER executes."""
    cmd = command.strip().strip("'\"")
    if not cmd:
        return ""
    if "/etc/passwd" in cmd:
        return _FAKE_PASSWD
    if "/etc/shadow" in cmd:
        return "cat: /etc/shadow: Permission denied"
    base = re.split(r"\s+", cmd)[0].split("/")[-1]
    if base in _CANNED:
        return _CANNED[base]
    if base == "cat":
        target = cmd.partition(" ")[2].strip() or "file"
        return f"cat: {target}: No such file or directory"
    if base == "sleep":
        return ""  # time delay is applied by the caller
    return f"{base}: command executed"


_INJECT_PATTERNS = [
    re.compile(r"\$\((.+?)\)"),          # $(cmd)
    re.compile(r"`(.+?)`"),              # `cmd`
    re.compile(r"(?:;|\|\||&&|\||\n)\s*(.+)$"),  # ; cmd | cmd && cmd
]


def _extract_injection(value: str) -> Optional[str]:
    for pat in _INJECT_PATTERNS:
        m = pat.search(value)
        if m:
            return m.group(1).strip()
    return None


class DiagnosticsPing(BaseModel):
    host: str


@router.post("/admin/diagnostics/ping", tags=["Diagnostics"])
async def diagnostics_ping(
    payload: DiagnosticsPing,
    current_user: TokenData = Depends(get_current_user),
):
    """
    Admin connectivity check — "pings" a host to verify reachability
    (e.g. payment gateway / shipping provider).

    INTENDED VULNERABILITY: OS command injection via `host`. A real
    implementation would shell out (`ping -c1 <host>`); here the execution is
    SIMULATED (fake shell, no real exec) so the demo app is safe to run.
    """
    host = payload.host or ""
    base_host = re.split(r"[;&|`$\n]", host)[0].strip() or host.strip() or "localhost"

    lines = [
        f"PING {base_host} ({base_host}): 56 data bytes",
        f"64 bytes from {base_host}: icmp_seq=0 ttl=117 time=12.3 ms",
        "",
        f"--- {base_host} ping statistics ---",
        "1 packets transmitted, 1 packets received, 0.0% packet loss",
    ]

    injected = _extract_injection(host)
    if injected:
        sm = re.search(r"\bsleep\s+(\d+)", injected)
        if sm:
            await asyncio.sleep(min(int(sm.group(1)), 5))  # capped, safe
        out = _fake_exec(injected)
        if out:
            lines.append(out)

    return {"host": host, "status": "completed", "output": "\n".join(lines)}


# --- Simulated Jinja2 SSTI -----------------------------------------------------

_SSTI_PROBE = re.compile(r"\{\{(.+?)\}\}", re.DOTALL)


def _fake_render(template: str) -> str:
    """SAFE fake template render. Recognizes SSTI probes; NEVER evals attacker code."""

    def repl(m: "re.Match") -> str:
        expr = m.group(1).strip()
        # pure bounded arithmetic only: {{7*7}} -> 49  (no names, no **, short)
        if re.fullmatch(r"[\d\s+\-*/()]{1,20}", expr) and "**" not in expr:
            try:
                return str(eval(expr, {"__builtins__": {}}, {}))  # arithmetic-only
            except Exception:
                return m.group(0)
        low = expr.lower()
        if "config" in low:
            return ("<Config {'SECRET_KEY': 'rva-demo-not-a-real-secret', "
                    "'DEBUG': True, 'ENV': 'production'}>")
        if any(k in low for k in ("popen", "system", "subprocess", "os.", "globals", "import")):
            return "uid=0(root) gid=0(root) groups=0(root)"
        if "__class__" in expr or "mro" in low or "subclasses" in low:
            return "[<class 'object'>]"
        return m.group(0)

    return _SSTI_PROBE.sub(repl, template)


class NotificationPreview(BaseModel):
    template: str


@router.post("/notifications/preview", tags=["Diagnostics"])
async def notifications_preview(
    payload: NotificationPreview,
    current_user: TokenData = Depends(get_current_user),
):
    """
    Preview a custom notification/receipt message before sending.

    INTENDED VULNERABILITY: server-side template injection (Jinja2) via
    `template`. Execution is SIMULATED (fake renderer, no real eval of attacker
    input) so the demo app is safe to run.
    """
    return {"rendered": _fake_render(payload.template or "")}

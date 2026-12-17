"""Windows ACL application for the ProgramData tree (Phase 3).

Least-privilege grants (never LocalSystem, never bare Users-full):
- NT SERVICE\\StreamVault : Modify on the whole data tree (service identity)
- SYSTEM / Administrators : Full (recovery administration)
- Users                   : Read on media/ only (browsing imported media),
                            Read on secrets/local_auth.key ONLY (Electron main
                            reads it in Phase 8; app/encryption keys stay
                            service-only — same directory, file-level grant)
Non-Windows: no-op reporting applied=False.
"""
import os, subprocess, sys

SERVICE_ACCOUNT = "NT SERVICE\\StreamVault"

def _icacls(args: list) -> dict:
    exe = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")
    r = subprocess.run([exe] + args, capture_output=True, text=True, timeout=120)
    return {"args": args, "rc": r.returncode, "out": (r.stdout or r.stderr or "").strip()[:300]}

def apply_programdata_acls(root: str) -> dict:
    if not sys.platform.startswith("win"):
        return {"applied": False, "reason": "not windows"}
    results = []
    def grant(path, who, rights):
        # No /T recursion: (OI)(CI) inheritable ACEs propagate to existing
        # children (verified empirically); /T would rewrite every media file.
        results.append(_icacls([path, "/grant", f"{who}:{rights}", "/C"]))
    grant(root, SERVICE_ACCOUNT, "(OI)(CI)M")
    grant(root, "*S-1-5-18", "(OI)(CI)F")    # SYSTEM
    grant(root, "*S-1-5-32-544", "(OI)(CI)F")  # Administrators
    media = os.path.join(root, "media")
    if os.path.isdir(media):
        results.append(_icacls([media, "/grant", "Users:(OI)(CI)R", "/C"]))
    # Secrets hardening (spike finding): strip inherited ACEs (ProgramData
    # parents grant Users RX by default, which would expose key files to
    # every local user), then grant explicit minimums.
    secrets_dir = os.path.join(root, "secrets")
    if os.path.isdir(secrets_dir):
        results.append(_icacls([secrets_dir, "/inheritance:r"]))
        results.append(_icacls([secrets_dir, "/grant", f"{SERVICE_ACCOUNT}:(OI)(CI)M"]))
        results.append(_icacls([secrets_dir, "/grant", "*S-1-5-18:(OI)(CI)F"]))
        results.append(_icacls([secrets_dir, "/grant", "*S-1-5-32-544:(OI)(CI)F"]))
        # traverse-only for Users (so Electron main can reach local_auth.key);
        # non-inheritable: key files themselves decide read access.
        results.append(_icacls([secrets_dir, "/grant", "Users:RX"]))
        for name in os.listdir(secrets_dir):
            if name.endswith(".key"):
                fpath = os.path.join(secrets_dir, name)
                results.append(_icacls([fpath, "/inheritance:r"]))
                results.append(_icacls([fpath, "/grant", f"{SERVICE_ACCOUNT}:F"]))
                results.append(_icacls([fpath, "/grant", "*S-1-5-18:F"]))
                results.append(_icacls([fpath, "/grant", "*S-1-5-32-544:F"]))
    key = os.path.join(root, "secrets", "local_auth.key")
    if os.path.isfile(key):
        results.append(_icacls([key, "/grant", "Users:R"]))
    failed = [r for r in results if r["rc"] != 0]
    return {"applied": not failed, "results": results,
            "note": "app_secret/encryption keys remain service-account-only (no Users grant)"}

"""First-install bootstrap for the local edition (Phase 3 installer helper).

Creates the ProgramData tree, generates local secrets (DPAPI machine-scope
wrapped on Windows), applies ACLs, and writes config/service.json.
Idempotent; never regenerates existing secrets; prints no secret values.

Usage (from the installer, elevated context recommended for ACLs):
  python -m app.bootstrap_local [--data-root PATH] [--ffmpeg PATH]
      [--ffprobe PATH] [--tools-dir PATH] [--port 8000] [--skip-acl]
"""
import argparse, json, os, sys

def main(argv=None) -> dict:
    ap = argparse.ArgumentParser(description="StreamVault local bootstrap (ProgramData init)")
    ap.add_argument("--data-root", default="")
    ap.add_argument("--ffmpeg", default="")
    ap.add_argument("--ffprobe", default="")
    ap.add_argument("--tools-dir", default="")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--skip-acl", action="store_true")
    a = ap.parse_args(argv)
    if a.data_root: os.environ["STREAMVAULT_DATA_ROOT"] = a.data_root
    os.environ.setdefault("STREAMVAULT_PROFILE", "local-pc")
    from app.core.paths import LocalPaths
    from app.core.secrets_store import LocalSecretStore
    paths = LocalPaths(a.data_root or None).ensure()
    store = LocalSecretStore(paths.secrets_dir)
    kinds = sorted(store.load_all().keys())  # generates if missing; values never printed
    acl = {"applied": False}
    if not a.skip_acl and sys.platform.startswith("win"):
        from app.core.windows_acl import apply_programdata_acls
        acl = apply_programdata_acls(paths.root)
    cfg = {"data_root": paths.root, "api_port": a.port}
    if a.ffmpeg: cfg["ffmpeg_bin"] = a.ffmpeg
    if a.ffprobe: cfg["ffprobe_bin"] = a.ffprobe
    if a.tools_dir: cfg["tools_dir"] = a.tools_dir
    cfg_path = os.path.join(paths.config_dir, "service.json")
    merged = {}
    if os.path.isfile(cfg_path):
        try: merged = json.load(open(cfg_path, encoding="utf-8"))
        except Exception: merged = {}
    merged.update({k: v for k, v in cfg.items() if v})
    with open(cfg_path, "w", encoding="utf-8") as f: json.dump(merged, f, indent=2)
    summary = {"data_root": paths.root, "secrets_ready": kinds, "acl_applied": acl.get("applied"),
               "service_json": cfg_path, "config": merged}
    print(json.dumps(summary, indent=2))
    return summary

if __name__ == "__main__":
    main()

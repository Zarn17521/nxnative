#!/usr/bin/env python3
import os, re, shutil, subprocess, tempfile
from pathlib import Path
import yaml

ROOT = Path(os.environ.get("CM_BUILD_DIR", Path.cwd())).resolve()
WF = ROOT / ".github/workflows/Skyward_Sword_HD_Myanmar_RomFS_Scan.yml"
doc = yaml.load(WF.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
job = doc.get("jobs", {}).get("scan")
if not job:
    raise SystemExit("Missing scan job in source workflow")

tmp = Path(tempfile.mkdtemp(prefix="skyward-codemagic-"))
outdir = tmp / "outputs"
outdir.mkdir()
artifacts = ROOT / "codemagic-artifacts"
artifacts.mkdir(exist_ok=True)
env = os.environ.copy()
env.update({
    "GAME": "01002DA013484000",
    "BASE_URL": "https://drive.google.com/uc?id=1i6Yk3UVE59uqhZgAFSBZwte6fakC9cgl",
    "KEYS_URL": "https://drive.google.com/uc?id=1GS873X74-d__0JdCdIC3Nt0Lf1t1yeQr",
    "RUNNER_TEMP": str(tmp),
    "GITHUB_WORKSPACE": str(ROOT),
    "GITHUB_REF": "refs/heads/SSHD_MMSub_Translation",
    "GITHUB_EVENT_NAME": "workflow_dispatch",
    "GITHUB_ENV": str(tmp / "github-env"),
    "GITHUB_STEP_SUMMARY": str(tmp / "summary.md"),
    "BUILD_IPA": "true",
    "BUILD_DIAGNOSTIC_IPA": "false",
    "PROBE_ONLY": "false",
    "DIAGNOSTIC_IPA": "false",
})
for secret in ("BASE_URL", "KEYS_URL"):
    if not env.get(secret):
        raise SystemExit("Missing CodeMagic secret for " + secret)

def condition_ok(cond, outputs):
    if not cond:
        return True
    c = cond.strip()
    if "inputs.probe_only != true" in c:
        c = c.replace("inputs.probe_only != true", "true")
    c = c.replace("github.event_name == 'workflow_dispatch'", "true")
    c = c.replace("inputs.build_ipa == true", "true")
    c = c.replace("inputs.build_diagnostic_ipa == true", "false")
    for expr, value in [
        ("steps.build_ipa.outputs.built == 'true'", outputs.get("build_ipa", {}).get("built") == "true"),
        ("steps.build_ipa.outputs.built != 'true'", outputs.get("build_ipa", {}).get("built") != "true"),
        ("steps.build_ipa.outputs.diagnostic == 'true'", outputs.get("build_ipa", {}).get("diagnostic") == "true"),
        ("steps.build_ipa.outputs.diagnostic != 'true'", outputs.get("build_ipa", {}).get("diagnostic") != "true"),
    ]:
        c = c.replace(expr, str(value).lower())
    c = c.replace("always()", "true").replace("${{", "").replace("}}", "")
    c = c.replace("&&", " and ").replace("||", " or ").strip()
    if not re.fullmatch(r"[\s()a-z]+", c) or any(x not in {"true","false","and","or"} for x in c.split()):
        raise SystemExit("Unsupported workflow condition; refusing to guess: " + cond)
    return bool(eval(c.replace("true", "True").replace("false", "False"),
                     {"__builtins__": {}}, {}))

outputs = {}
for n, step in enumerate(job.get("steps", []), 1):
    name = step.get("name", "step-" + str(n))
    if step.get("uses"):
        print("Skipping GitHub-only action: " + name, flush=True)
        continue
    if not condition_ok(step.get("if"), outputs):
        print("Condition skipped: " + name, flush=True)
        continue
    command = step.get("run")
    if not command:
        continue
    print("\n===== " + name + " =====", flush=True)
    output_file = outdir / (str(n) + ".txt")
    env["GITHUB_OUTPUT"] = str(output_file)
    for k, v in (step.get("env") or {}).items():
        if k == "DIAGNOSTIC_IPA":
            env[k] = "false"
        elif isinstance(v, str) and "${{" not in v:
            env[k] = v
    if name == "Download private NSP and keys from Drive":
        download_script = """set -euo pipefail
mkdir -p "$RUNNER_TEMP/input" "$RUNNER_TEMP/keys"
"$CM_BUILD_DIR/.cm-venv/bin/python" -m pip install gdown
"$CM_BUILD_DIR/.cm-venv/bin/gdown" "$BASE_URL" -O "$RUNNER_TEMP/input/base.nsp"
"$CM_BUILD_DIR/.cm-venv/bin/gdown" "$KEYS_URL" -O "$RUNNER_TEMP/keys/prod.keys"
test -s "$RUNNER_TEMP/input/base.nsp"
test -s "$RUNNER_TEMP/keys/prod.keys"
"""
        result = subprocess.run(["/bin/bash", "-e", "-o", "pipefail", "-c", download_script],
                                cwd=ROOT, env=env)
    else:
        result = subprocess.run(["/bin/bash", "-e", "-o", "pipefail", "-c", command],
                                cwd=ROOT, env=env)
    if result.returncode:
        raise SystemExit(result.returncode)
    step_id = step.get("id")
    if step_id:
        parsed = {}
        if output_file.exists():
            for line in output_file.read_text(encoding="utf-8").splitlines():
                if "=" in line:
                    k, v = line.split("=", 1)
                    parsed[k] = v
        outputs[step_id] = parsed
    genv = tmp / "github-env"
    if genv.exists():
        for line in genv.read_text(encoding="utf-8").splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                env[k] = v
        genv.unlink()

ipa = tmp / "private-ipa" / "TheLegendOfZeldaSkywardSwordHd.ipa"
if not ipa.is_file() or not ipa.stat().st_size:
    report = tmp / "skyward-myanmar-ipa-build-report.json"
    if report.exists():
        print(report.read_text(encoding="utf-8"))
    raise SystemExit("IPA was not produced; build is not successful")
zip_path = shutil.make_archive(str(artifacts / ipa.stem), "zip", root_dir=ipa.parent, base_dir=ipa.name)
if not Path(zip_path).is_file() or not Path(zip_path).stat().st_size:
    raise SystemExit("IPA ZIP artifact was not created")
for p in tmp.glob("skyward-*.json"):
    shutil.copy2(p, artifacts / p.name)
checklist = tmp / "Skyward-Sword-HD-Myanmar-Runtime-Test-Checklist.md"
if checklist.exists():
    shutil.copy2(checklist, artifacts / checklist.name)
print("CODEMAGIC_SKYWARD_IPA_BUILD=PASS")

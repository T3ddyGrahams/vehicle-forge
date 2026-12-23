"""Build a local ABI-1 reference host from a supported runner checkout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
TARGET = "x86_64-pc-windows-msvc"
sys.path.insert(0, str(ROOT))
from vehicle_runtime.compatibility import BUILD, COMPONENTS, HOSTS, VODKA_NATIVE_HOST, VODKA_NATIVE_PAIR
from vehicle_runtime.local_pairing import approval, approval_path, RUNNER_PROFILES, reviewed_profiles
from vehicle_runtime.runner_dependencies import requirements
from tools.runner_dependencies import stage_runtime, selected_spec
from tools.runner_architecture import adapter, apply_adapter, inspect_source, verify_bridge, PATCH, OVERLAY_PATCH
from tools.build_preflight import runner_preflight
from tools.managed_git import managed_environment, new_clone_environment, explain_git_error, apply_process_environment
from vehicle_runtime.filesystem import require_build_volume
from vehicle_runtime.platform_support import require_windows_runner


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def pairing(output, exe, components, runner, revision, provenance=None, evaluate=False,
            *, upstream=None, runtime_source=None, approval_stdin=False):
    require_windows_runner()
    host = digest(exe)
    if runner != "larp-city":
        expected_host, expected = VODKA_NATIVE_HOST, VODKA_NATIVE_PAIR
    else:
        expected_host = next(key for key, value in HOSTS.items() if value == ("Series-X reference", 1))
        expected = COMPONENTS
    actual = {name: digest(components / name) if (components / name).is_file() else None
              for name in expected}
    mismatches = [name for name in expected if actual[name] != expected[name]]
    if runner not in ("vodka-072", "larp-city"):
        expected_host = None  # New revisions always require a separate local decision.
    if host != expected_host:
        mismatches.insert(0, exe.name)
    if revision != RUNNER_PROFILES[runner][0]:
        mismatches.insert(0, "upstream revision")
    report = {"schema": 1, "runner": runner, "runnerVersion": RUNNER_PROFILES[runner][2],
              "upstreamRevision": revision, "titleBuild": BUILD, "startupAbi": 1,
              "hostSha256": host, "componentSha256": actual, "mismatches": mismatches,
              "expectedHostSha256": expected_host, "expectedComponentSha256": expected,
              "provenance": provenance}
    if provenance and provenance.get("startupArchiveOverlay") == 1:
        if b"VEHICLE_FORGE_STARTUP_ARCHIVE_OVERLAY_V1 active" not in exe.read_bytes():
            raise ValueError("Built runner lacks the startup archive overlay capability")
        report["startupArchiveOverlay"] = 1
    if revision != RUNNER_PROFILES[runner][0]:
        report.update(runner="unlisted-candidate", runnerVersion="unknown", startupAbi=None)
    (output / "pairing-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    if mismatches and not evaluate:
        raise ValueError(f"Unreviewed pairing: {', '.join(mismatches)}. See pairing-report.json.")
    if mismatches:
        if any(value is None for value in actual.values()) or not reviewed_profiles(actual, expected):
            raise ValueError("Missing component or unverified title profile")
        if not sys.stdin.isatty() and not approval_stdin:
            raise ValueError("Local evaluation approval requires an interactive terminal")
        print(json.dumps(report, indent=2))
        if input("Review the build and hashes above. Type the full host SHA-256 to authorize local native evaluation: ").strip() != host:
            raise ValueError("Local evaluation was not approved")
        expected_host, expected = host, actual
    evaluated = bool(mismatches)
    destination = output / ("evaluation-pair" if evaluated else "verified-pair")
    with tempfile.TemporaryDirectory(dir=output) as temporary:
        folder = Path(temporary) / "pair"
        folder.mkdir()
        sources = {exe.name: exe, **{name: components / name for name in expected}}
        for name, source in sources.items():
            target = folder / name
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
            if digest(target) != (expected_host if name == exe.name else expected[name]):
                raise ValueError(f"File changed during staging: {name}")
        stage_runtime(folder, output / "source", exe, runner, revision, upstream, runtime_source)
        folder.rename(destination)
    if evaluated:
        policy = approval_path(destination / exe.name)
        if policy.resolve() != policy:
            raise ValueError("Local approval directory must not be linked")
        policy.parent.mkdir(parents=True, exist_ok=True)
        with policy.open("x", encoding="utf-8") as file:
            json.dump(dict(report, scope="local-native-evaluation"), file, indent=2)
        print(f"Local evaluation pair: {destination}. Remove {policy} to revoke approval.")


def repair_runtime(output, runner, revision, binary, upstream, runtime_source):
    """Repair only a previously staged, still-approved pair from its own build outputs."""
    require_windows_runner()
    if requirements(runner, revision) is None:
        raise ValueError("No runtime repair profile for the selected runner revision")
    report = json.loads((output / "pairing-report.json").read_text(encoding="utf-8"))
    if report["runner"] != runner or report["upstreamRevision"] != revision:
        raise ValueError("Existing build report does not match the selected runner revision")
    source = output / "source"
    if version("git","-C",str(source),"rev-parse","HEAD",
               env=managed_environment((source,)))!=revision:
        raise ValueError("Existing build source does not match the selected revision")
    destination = output / ("evaluation-pair" if report["mismatches"] else "verified-pair")
    exe = destination / (binary + ".exe")
    built = output / "target" / TARGET / "release" / exe.name
    host = digest(exe)
    if host != report["hostSha256"] or host != digest(built):
        raise ValueError("Existing runner fingerprint differs from its build report")
    local = approval(exe, host)
    if runner == "vodka-072" and host == VODKA_NATIVE_HOST:
        approved = (VODKA_NATIVE_PAIR, COMPONENTS)
    elif runner == "larp-city" and host in HOSTS and HOSTS[host] == ("Series-X reference", 1):
        approved = (COMPONENTS,)
    elif local and local["runner"] == runner and host not in HOSTS:
        approved = (local["componentSha256"],)
    else:
        raise ValueError("Existing pair has no valid ABI-1 approval")
    if not any(all((destination / name).is_file() and digest(destination / name) == checksum
                   for name, checksum in expected.items()) for expected in approved):
        raise ValueError("Existing pair has incompatible components; restore the approved set first")
    tasks = subprocess.check_output(["tasklist.exe", "/fo", "csv", "/nh"])
    if ('"' + exe.name + '"').lower().encode() in tasks.lower():
        raise ValueError("Close the runner before repairing its runtime files")
    stage_runtime(destination, source, built, runner, revision, upstream, runtime_source)
    print(f"Runtime dependencies verified in {destination}; pairing approval unchanged.")


def command(*args, **kwargs):
    subprocess.run(args, check=True, **kwargs)


def version(*args, **kwargs):
    return subprocess.check_output(args, text=True, **kwargs).strip()


def source_state(path, *, source_snapshot=False):
    if source_snapshot and not (path / ".git").exists():
        # A GitHub source ZIP contains no Git metadata. Record the actual native
        # input files instead of inventing a checkout revision or skipping provenance.
        files=("CMakeLists.txt","runtime.cpp","registry.cpp","probe.cpp",
               "vehicle_lifecycle.hpp","vehicle_lifecycle_test.cpp",
               "tools/build_runner.py","tools/build_preflight.py",
               "tools/runner_architecture.py","tools/runner_dependencies.py",
               "tools/setup_sources.py","tools/managed_git.py","vehicle_runtime/filesystem.py",
               "vehicle_runtime/platform_support.py")
        return {"commit": None, "distribution": "source snapshot",
                "nativeInputSha256": {name: digest(path / name) for name in files}}
    changes = subprocess.check_output(["git", "-C", str(path), "diff", "--binary", "HEAD"])
    return {
        "commit": version("git", "-C", str(path), "rev-parse", "HEAD"),
        "trackedDiffSha256": hashlib.sha256(changes).hexdigest(),
        "status": version("git", "-C", str(path), "status", "--short"),
    }


def build_components(output, vise, inputs, profiles):
    require_windows_runner()
    for name in COMPONENTS:
        if name.startswith("profiles/") and digest(profiles / Path(name).name) != COMPONENTS[name]:
            raise ValueError(f"Unverified title profile: {name}")
    vise_source = output / "vise-source"
    command("git", "clone", "--no-local", "--no-checkout", "--", str(vise), str(vise_source))
    apply_process_environment(new_clone_environment(vise_source,str(vise),os.environ,record=True))
    command("git","checkout","--detach","HEAD",cwd=vise_source)
    command(sys.executable, str(vise_source / "tools/Prepare-NativeHeaders.py"), str(inputs),
            cwd=vise_source)
    test_profiles = output / "test-profiles"
    test_profiles.mkdir()
    for name in ("1.0.2.1.json", "natives.1.0.2.1.json"):
        shutil.copyfile(profiles / name, test_profiles / name)
    shutil.copyfile(vise_source / "profiles/schema.json", test_profiles / "schema.json")
    vise_build = output / "vise-build"
    runtime_build = output / "runtime-build"
    command("cmake", "-S", str(vise_source), "-B", str(vise_build), "-A", "x64",
            f"-DVISE_PROFILE_INPUT:PATH={test_profiles}", "-DVISE_BUILD_HOSTS=ON", "-DVISE_BUILD_PLUGINS=ON",
            "-DVISE_BUILD_CORE=ON", "-DVISE_BUILD_ADAPTERS=ON", "-DVISE_BUILD_VFS_PLUGIN=ON",
            "-DVISE_BUILD_MENU_PLUGIN=ON")
    command("cmake", "-S", str(ROOT), "-B", str(runtime_build), "-A", "x64",
            f"-DVISE_INCLUDE_DIR:PATH={vise_source / 'sdk/include'}")
    for build in (vise_build, runtime_build):
        command("cmake", "--build", str(build), "--config", "Release", "--parallel", "4")
        command("ctest", "--test-dir", str(build), "-C", "Release", "--output-on-failure")
    files = {
        "vise_core.dll": vise_build / "core/Release/vise_core.dll",
        "xinput1_4.dll": vise_build / "adapters/xinput1_4/Release/xinput1_4.dll",
        "plugins/vise-menu.asi": vise_build / "plugins/vise-menu/Release/vise-menu.asi",
        "plugins/vise-vfs.asi": vise_build / "plugins/vise-vfs/Release/vise-vfs.asi",
        "plugins/vehicle_runtime.asi": runtime_build / "Release/vehicle_runtime.asi",
        "profiles/1.0.2.1.json": test_profiles / "1.0.2.1.json",
        "profiles/natives.1.0.2.1.json": test_profiles / "natives.1.0.2.1.json",
    }
    components = output / "components"
    for name, source in files.items():
        target = components / name
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, target)
    command(str(vise_build / "hosts/test-host/Release/vise_offline_smoke.exe"),
            "vehicle_runtime", str(components / "plugins/vehicle_runtime.asi"))
    return components


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("runner", choices=["auto", *RUNNER_PROFILES])
    parser.add_argument("--upstream", required=True, type=Path, help="Local runner Git checkout")
    parser.add_argument("--vise", required=True, type=Path, help="Local Vise Forge source checkout")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--reuse-pair", type=Path, help="Reuse exact components of an approved local Vodka build")
    mode.add_argument("--components", type=Path, help="Locally built component set")
    mode.add_argument("--native-inputs", type=Path, help="Authorized upstream VISE Git checkout")
    parser.add_argument("--profiles", type=Path, help="Prepared title profile directory for --native-inputs")
    parser.add_argument("--repair-runtime", action="store_true", help="Restore missing dependencies for an existing approved build without rebuilding")
    parser.add_argument("--runtime-source", type=Path, help="Optional trusted local folder containing the matching D3D12 runtime")
    parser.add_argument("--check-prerequisites", action="store_true", help="Report native build prerequisites without building or launching")
    parser.add_argument("--check-patch", action="store_true", help="Check a newer revision without building it")
    parser.add_argument("--candidate", action="store_true", help="Build an unlisted revision for review only")
    parser.add_argument("--approval-stdin", action="store_true", help="Studio explicitly confirms the displayed build report over stdin")
    parser.add_argument("--local-evaluation", action="store_true", help="Offer explicit local approval after building and testing both components")
    parser.add_argument("--rust-toolchain", help="Explicit rustup toolchain, for example 1.100.0")
    parser.add_argument("--output", required=True, type=Path, help="A new local build directory")
    args = parser.parse_args()
    require_windows_runner()
    if args.approval_stdin and not args.local_evaluation:
        parser.error("--approval-stdin requires --local-evaluation")
    def input_directory(path, flag, action):
        if path is None:
            return None
        if not path.is_dir():
            raise ValueError(f"{flag}: missing input directory. {action}")
        return path.resolve(strict=True)

    upstream = input_directory(args.upstream, "--upstream", "Select the supported upstream runner Git checkout.")
    vise = input_directory(args.vise, "--vise", "Select the Vise Forge source checkout.")
    components = input_directory(args.components, "--components", "Select the complete matching local component set.")
    reused = None
    if args.reuse_pair:
        if not (args.local_evaluation or args.check_prerequisites or args.candidate):
            parser.error("--reuse-pair needs --local-evaluation for a new build")
        components = input_directory(args.reuse_pair, "--reuse-pair", "Choose an approved evaluation-pair.")
        previous = components / ("vodka.exe" if (components / "vodka.exe").exists() else "larp.exe")
        reused = approval(previous, digest(previous))
        if not reused or any(digest(components / n) != h for n,h in reused["componentSha256"].items()):
            raise ValueError("Reused pair must match a local approval and all component fingerprints")
    inputs = input_directory(args.native_inputs, "--native-inputs", "Select the authorized upstream VISE checkout.")
    profiles = input_directory(args.profiles, "--profiles", "Prepare the pinned title profiles with Vise Forge tools/Prepare-Profiles.ps1.")
    if args.check_prerequisites and args.check_patch:
        parser.error("Choose either --check-prerequisites or --check-patch")
    if inputs and profiles is None:
        parser.error("--native-inputs requires --profiles")
    if not (components or inputs or args.check_patch or args.repair_runtime):
        parser.error("Choose --components or --native-inputs for a build")
    if args.local_evaluation and (not (inputs or reused) or args.check_patch or args.candidate):
        parser.error("--local-evaluation requires --native-inputs or --reuse-pair")
    runtime_source = args.runtime_source.resolve(strict=True) if args.runtime_source else None
    if args.repair_runtime and (args.check_patch or args.check_prerequisites or args.candidate or args.local_evaluation or components or inputs):
        parser.error("--repair-runtime is for an existing approved build only")
    output = args.output.resolve()
    if any(path and output.is_relative_to(path) for path in (upstream, vise, components, inputs, profiles, ROOT)):
        raise ValueError("Choose an output directory outside the source and component trees")
    if not shutil.which("git"):
        raise ValueError("Git not found on PATH. Install Git for Windows and reopen PowerShell.")
    require_build_volume(output.parent)
    apply_process_environment(managed_environment((upstream,vise,inputs)))
    try:
        head = subprocess.check_output(["git", "-C", str(upstream), "rev-parse", "HEAD"], text=True,stderr=subprocess.PIPE).strip()
    except subprocess.CalledProcessError as exc:
        raise ValueError(explain_git_error(exc.stderr or "")+"\n"+(exc.stderr or "")) from exc
    if not (vise / "adapters/startup/dispatcher.hpp").is_file() or not (vise / "sdk/include/vise.h").is_file():
        raise ValueError("Select the Vise Forge checkout with the startup dispatcher and SDK headers")
    installed = False
    if args.runner != "larp-city":
        detected, inspected, installed = inspect_source(upstream)
        if inspected != head:
            raise ValueError("Runner checkout changed during inspection")
        if args.runner == "auto":
            if not detected and not (args.check_patch or args.candidate):
                raise ValueError("Unknown source revision. Use --check-patch or --candidate for review only.")
            args.runner = detected or "vodka-072"
        if detected and args.runner != detected and not (args.check_patch or args.candidate):
            raise ValueError(f"Use auto or {detected} for this revision")
        if detected:
            selected_spec(upstream, detected, head)
        print(f"{detected or 'Unlisted candidate'} · {head} · title-owner-v1 · "
              f"{'bridge present' if installed else 'patch available'}")
        if args.check_patch:
            print("Source check only. Native ABI, pairing and gameplay require validation.")
            return
    elif reused:
        raise ValueError("Cannot reuse a Vodka component pairing for LARP City")
    revision, binary, _ = RUNNER_PROFILES[args.runner]
    if head != revision and not (args.check_patch or args.candidate):
        raise ValueError(f"Unsupported runner revision {head}; expected {revision}")


    if reused and reused.get("startupArchiveOverlay")==1 and not (args.check_prerequisites or args.candidate) and reused["upstreamRevision"] == head:
        from vehicle_runtime.runner_dependencies import runtime_errors
        if not runtime_errors(components, requirements(args.runner, head), head):
            print(f"Existing approved pair ready: {previous}. No build needed.")
            return
    if args.repair_runtime:
        repair_runtime(output, args.runner, revision, binary, upstream, runtime_source)
        return

    toolchain = [f"+{args.rust_toolchain}"] if args.rust_toolchain else []
    expected = COMPONENTS if args.runner == "larp-city" else VODKA_NATIVE_PAIR
    if reused:
        expected = reused["componentSha256"]
    if args.check_prerequisites:
        runner_preflight(upstream, vise, components, inputs, profiles, expected, toolchain,
                         candidate=args.candidate)
        return

    print(f"Free space before build: {shutil.disk_usage(output.parent).free:,} bytes. "
          "Allow several GiB for a fresh Cargo target.")
    output.mkdir()
    source = output / "source"
    subprocess.run(["git", "clone", "--no-local", "--no-checkout", "--", str(upstream), str(source)],
                   check=True)
    apply_process_environment(new_clone_environment(source,str(upstream),os.environ,record=True))
    subprocess.run(["git", "checkout", "--detach", head], cwd=source, check=True)
    patch = ROOT / "tools/runner-patches" / f"{args.runner}.patch"
    if args.runner != "larp-city":
        patch = PATCH
    if adapter(args.runner):
        apply_adapter(source, args.runner)
    else:
        if not installed:
            subprocess.run(["git", "apply", "--check", str(patch)], cwd=source, check=True)
        if args.check_patch:
            print(f"Patch applies to {head}. ABI and native compatibility still require validation.")
            return
        if not installed:
            subprocess.run(["git", "apply", str(patch)], cwd=source, check=True)
        if args.runner != "larp-city":
            subprocess.run(["git", "apply", "--check", str(OVERLAY_PATCH)], cwd=source, check=True)
            subprocess.run(["git", "apply", str(OVERLAY_PATCH)], cwd=source, check=True)
    if args.runner != "larp-city":
        verify_bridge(source, args.runner)
    runner_preflight(source, vise, components, inputs, profiles, expected, toolchain,
                     candidate=args.candidate)
    print("@@prepare tools", flush=True)
    provenance = {
        "vehicleForgeSource": source_state(ROOT, source_snapshot=True),
        "viseForgeSource": source_state(vise),
        "patchSha256": digest(patch), "cargoLockSha256": digest(source / "Cargo.lock"),
        "rustc": version("rustc", *toolchain, "-vV"), "cargo": version("cargo", *toolchain, "-V"),
        "target": TARGET, "profile": "release",
    }
    if args.runner != "larp-city":
        if adapter(args.runner):
            provenance["adapterPatchSha256"] = digest(PATCH.with_name(adapter(args.runner) + ".patch"))
        provenance.update(startupArchiveOverlay=1, overlayPatchSha256=digest(OVERLAY_PATCH))
    if reused:
        runtime_source = runtime_source or components
        provenance["reusedFromHost"] = reused["hostSha256"]
    target = output / "target"
    env = dict(os.environ, VISE_STARTUP_SOURCE=str(vise), CARGO_TARGET_DIR=str(target))
    rust_flags = env.get("CARGO_ENCODED_RUSTFLAGS", "").split("\x1f")
    if not any(rust_flags) and env.get("RUSTFLAGS"):
        raise ValueError("Use CARGO_ENCODED_RUSTFLAGS for explicit additional Rust flags")
    rust_flags = [flag for flag in rust_flags if flag]
    for path in (output, Path.home()):
        rust_flags += [f"--remap-path-prefix={path}=/forge-build",
                       f"--remap-path-prefix={path.as_posix()}=/forge-build"]
    env["CARGO_ENCODED_RUSTFLAGS"] = "\x1f".join(rust_flags)
    provenance["rustFlags"] = rust_flags
    if inputs:
        components = build_components(output, vise, inputs, profiles)
        vise_build_source = output / "vise-source"
        env=managed_environment((vise_build_source,),env)
        env["VISE_STARTUP_SOURCE"] = str(vise_build_source)
        provenance["viseForgeBuiltRevision"] = version("git", "-C", str(vise_build_source), "rev-parse", "HEAD")
        provenance["cmake"] = version("cmake", "--version")
        provenance["componentTests"] = "Release CTest (both repositories), Vehicle Forge Runtime ABI smoke"
    print("@@prepare components", flush=True)
    command("cargo", *toolchain, "build", "--release", "--locked", "--target", TARGET, "-p", "larp",
            "--bin", binary, cwd=source, env=env)
    if reused and any(digest(components / n) != h for n,h in expected.items()):
        raise ValueError("Approved components changed during compilation")
    print("@@prepare host", flush=True)
    print("Build bytes:", sum(p.stat().st_size for p in output.rglob("*") if p.is_file()))
    pairing(output, target / TARGET / "release" / f"{binary}.exe", components, args.runner, head,
            provenance, args.local_evaluation, upstream=upstream, runtime_source=runtime_source,
            approval_stdin=args.approval_stdin)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        sys.exit(str(error))

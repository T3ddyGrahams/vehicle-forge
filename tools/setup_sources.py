"""Local acquisition of documented source prerequisites for the setup wizard."""
from pathlib import Path
import os
import shutil
import subprocess
import sys
import tempfile

from vehicle_runtime import platform_support
from vehicle_runtime.local_pairing import RUNNER_PROFILES
from vehicle_runtime.compatibility import COMPONENTS
from vehicle_runtime.runner_dependencies import digest
from .runner_architecture import inspect_source
from .managed_git import managed_environment, new_clone_environment, explain_git_error
from vehicle_runtime.filesystem import require_build_volume


def git(*args,env=None):
    env=build_environment() if env is None else env
    try:
        return subprocess.check_output([shutil.which("git",path=env["PATH"]) or "git","--no-replace-objects",*map(str,args)],
                                       text=True,encoding="utf-8",stderr=subprocess.STDOUT,env=env,
                                       creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).strip()
    except subprocess.CalledProcessError as exc:
        raise ValueError(explain_git_error(exc.output or "")+"\n"+
                         (exc.output or "").strip()[-1000:]) from exc


def checkout(parent,name,url,revision=None):
    target=parent/name
    if target.exists():
        env=managed_environment((target,),build_environment())
        if revision and git("-C",target,"rev-parse","HEAD",env=env)!=revision:
            raise ValueError(f"{name} source folder does not match the selected release. Choose a matching local checkout.")
        git("-C",target,"rev-parse","HEAD",env=env)
        return target
    with tempfile.TemporaryDirectory(prefix=".source-",dir=parent) as temp:
        stage=Path(temp)/"checkout"
        env=build_environment()
        git("clone","--no-checkout","--",url,stage,env=env)
        scoped=new_clone_environment(stage,url,env)
        git("-C",stage,"checkout","--detach",revision or "HEAD",env=scoped)
        if revision and git("-C",stage,"rev-parse","HEAD",env=scoped)!=revision:
            raise ValueError("Downloaded source did not match the supported release")
        stage.rename(target)
        new_clone_environment(target,url,env,record=True)
    return target


def verified_profiles(path):
    if not path:
        return False
    return all((Path(path)/Path(name).name).is_file()
               and digest(Path(path)/Path(name).name)==checksum
               for name,checksum in COMPONENTS.items() if name.startswith("profiles/"))


def prepare_sources(parent,target,runner=None,vise=None,inputs=None,profiles=None,*,needs_inputs=True,progress=lambda message:None):
    platform_support.require_windows_runner()
    parent=Path(parent).absolute()
    require_build_volume(parent)
    parent.mkdir(parents=True,exist_ok=True)
    if target=="larp-city":
        raise ValueError("LARP City still requires the existing reference runner configuration.")
    if not shutil.which("git",path=build_environment()["PATH"]):
        raise ValueError("Install Git for Windows, restart Studio and click Prepare again.")
    progress("Checking or downloading runner source files...")
    if runner is None:
        url=("https://github.com/larp-more-better/larp-more-better.git" if target.startswith("lmb-")
             else "https://github.com/CheatoOfficial/pascalvodka.git" if target.startswith("pascal")
             else "https://github.com/skuza-oss/vodka.git")
        runner=checkout(parent,target,url,RUNNER_PROFILES[target][0])
    runner=Path(runner)
    detected,revision,_=inspect_source(runner)
    if detected!=target or revision!=RUNNER_PROFILES[target][0]:
        raise ValueError("Choose source files for the selected runner version.")
    progress("Checking or downloading Vise Forge source files...")
    if vise is None:
        vise=checkout(parent,"vise-forge","https://github.com/zexrox/vise-forge.git")
    vise=Path(vise)
    if not (vise/"adapters/startup/dispatcher.hpp").is_file():
        raise ValueError("Vise Forge source is incomplete. Choose its public source checkout in Advanced options.")
    if needs_inputs:
        progress("Preparing verified VISE native inputs...")
        import json
        manifest=json.loads((vise/"tools/native-headers.json").read_text(encoding="utf-8"))
        if inputs is None:
            inputs=checkout(parent,"vise-authorized","https://github.com/letilav0/VISE.git",manifest["revision"])
        inputs=Path(inputs)
        if not verified_profiles(profiles):
            # Reuse the official importer with its existing pinned fingerprint checks.
            env=managed_environment((inputs,vise),build_environment())
            env["LOCALAPPDATA"]=str(parent)
            subprocess.run([sys.executable,str(vise/"tools/import_profiles.py"),str(inputs)],
                           check=True,env=env,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
            profiles=parent/"ViseForge"/"profiles"
            if not verified_profiles(profiles):
                raise ValueError("Required verified Vise Forge title profiles are unavailable. Choose authorized local inputs.")
    progress("Checking the required Rust toolchain...")
    ensure_rust_target(runner)
    return runner,vise,inputs,profiles

def build_environment():
    """Find installed Cargo and, on Windows, the additional native build tools."""
    env=dict(os.environ,PYTHONUNBUFFERED="1",PYTHONIOENCODING="utf-8")
    cargo_bin=Path(env.get("CARGO_HOME",str(Path.home()/".cargo")))/"bin"
    if not platform_support.IS_WINDOWS:
        env.setdefault("PATH",os.defpath)
        if cargo_bin.is_dir():
            env["PATH"]=os.pathsep.join((str(cargo_bin),env["PATH"]))
        return env
    folders=[cargo_bin]
    local_programs=Path(env.get("LOCALAPPDATA",str(Path.home()/"AppData/Local")))/"Programs"
    folders.extend((local_programs/"Git/cmd",local_programs/"CMake/bin"))
    program_files=Path(os.environ.get("ProgramFiles",r"C:\Program Files"))
    folders.extend((program_files/"Git/cmd",program_files/"CMake/bin"))
    installer=Path(os.environ.get("ProgramFiles(x86)",r"C:\Program Files (x86)"))/"Microsoft Visual Studio/Installer/vswhere.exe"
    if installer.is_file():
        try:
            root=subprocess.check_output([str(installer),"-latest","-products","*","-requires","Microsoft.VisualStudio.Component.VC.Tools.x86.x64","-property","installationPath"],
                                         text=True,encoding="utf-8",creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).strip()
            if root:
                folders.append(Path(root)/"Common7/IDE/CommonExtensions/Microsoft/CMake/CMake/bin")
        except (OSError,subprocess.CalledProcessError):
            pass
    updated_paths=[]
    if os.name=="nt":
        import winreg
        for hive,key in ((winreg.HKEY_CURRENT_USER,"Environment"),
                         (winreg.HKEY_LOCAL_MACHINE,r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment")):
            try:
                with winreg.OpenKey(hive,key) as entry:
                    updated_paths.append(os.path.expandvars(winreg.QueryValueEx(entry,"Path")[0]))
            except OSError:
                pass
    env["PATH"]=os.pathsep.join([str(path) for path in folders if path.is_dir()]+[env.get("PATH",""),*updated_paths])
    return env

def ensure_rust_target(source):
    """Reuse the pinned toolchain, installing only missing official Rust inputs."""
    platform_support.require_windows_runner()
    import tomllib
    env=build_environment()
    rustup=shutil.which("rustup",path=env["PATH"])
    if not rustup:
        # The existing preflight also supports an independently installed Rust compiler.
        return
    config=Path(source)/"rust-toolchain.toml"
    if not config.is_file():
        return
    toolchain=tomllib.loads(config.read_text(encoding="utf-8"))["toolchain"]
    channel=toolchain["channel"]
    target="x86_64-pc-windows-msvc"
    options=dict(env=env,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    installed=subprocess.check_output([rustup,"toolchain","list"],text=True,**options)
    if not any(line.split()[0]==channel or line.split()[0].startswith(channel+"-")
               for line in installed.splitlines() if line.strip()):
        command=[rustup,"toolchain","install",channel,"--profile","minimal","--target",target]
        for component in toolchain.get("components",[]):
            command.extend(("--component",component))
        subprocess.run(command,check=True,**options)
        return
    targets=subprocess.check_output([rustup,"target","list","--installed","--toolchain",channel],
                                    text=True,**options)
    if target not in targets.split():
        subprocess.run([rustup,"target","add","--toolchain",channel,target],check=True,**options)

def missing_build_tools(*,needs_inputs=True,encoder_only=False):
    """Identify missing installations before downloading or compiling sources.

    The native build preflight still checks versions and actual compiler operation.
    """
    if not encoder_only:
        platform_support.require_windows_runner()
    env=build_environment()
    def available(name):
        return bool(shutil.which(name,path=env["PATH"]))
    missing=[]
    if not available("git"):
        if platform_support.IS_WINDOWS:
            missing.append(("Git for Windows","Install Git using its default options.","https://git-scm.com/download/win"))
        else:
            missing.append(("Git","Install Git and add it to PATH.","https://git-scm.com/downloads"))
    if not (available("rustup") or (available("cargo") and available("rustc"))):
        missing.append(("Rust","Install Rust using rustup. Studio prepares the required toolchain.","https://rustup.rs/"))
    if not platform_support.IS_WINDOWS:
        return missing
    if not encoder_only and needs_inputs and not (available("cmake") and available("ctest")):
        missing.append(("CMake","Install CMake including its CTest tool.","https://cmake.org/download/"))
    kits=Path(os.environ.get("ProgramFiles(x86)",r"C:\Program Files (x86)"))/"Windows Kits/10"
    installer=Path(os.environ.get("ProgramFiles(x86)",r"C:\Program Files (x86)"))/"Microsoft Visual Studio/Installer/vswhere.exe"
    msvc=available("cl")
    if installer.is_file() and not msvc:
        try:
            msvc=bool(subprocess.check_output([str(installer),"-latest","-products","*","-requires",
                "Microsoft.VisualStudio.Component.VC.Tools.x86.x64","-property","installationPath"],
                text=True,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0)).strip())
        except (OSError,subprocess.CalledProcessError):
            pass
    if not msvc or not any(kits.glob("Include/*/um/Windows.h")):
        missing.append(("Visual Studio C++ Build Tools and Windows SDK","In the installer select Desktop development with C++ including the Windows SDK.","https://visualstudio.microsoft.com/downloads/"))
    if not encoder_only and not (available("dxc") or Path(env.get("DXC","!")).is_file() or any(kits.glob("bin/*/x64/dxc.exe"))):
        missing.append(("DirectX Shader Compiler","Install DXC using the Windows SDK or official release. Use the SDK installer for automatic discovery.","https://github.com/microsoft/DirectXShaderCompiler/releases"))
    return missing

def encoder_path():
    return platform_support.find_tool(Path(__file__).resolve().parent,"vehicle-texture-dictionary")


def encoder_ready():
    from vehicle_runtime.helper_status import capabilities
    return capabilities(encoder_path()) is not None


def prepare_encoder(*,workspace=None):
    """Build the existing local resource reader and encoder when absent or outdated."""
    from vehicle_runtime.helper_status import capabilities
    import re
    import tomllib
    root=Path(__file__).resolve().parents[1]
    helper=encoder_path()
    if encoder_ready():
        return helper
    env=build_environment()
    options=dict(cwd=root,env=env,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
    def run(command):
        try:
            result=subprocess.run(command,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,**options)
        except FileNotFoundError as exc:
            raise ValueError(f"Cannot start {Path(command[0]).name}. Check the installed development tools and select Retry.") from exc
        if result.returncode:
            raise ValueError("Native helper preparation failed. Check the build requirements and retry.\n"+
                             result.stdout.decode("utf-8",errors="replace")[-3500:])
    # rustup may exist without a default or may have an older compiler.
    # Select the manifest's minimum toolchain for this child only if needed.
    manifest=root/"compiler/texture_dictionary/Cargo.toml"
    minimum=tomllib.loads(manifest.read_text(encoding="utf-8"))["package"]["rust-version"]
    rustup=shutil.which("rustup",path=env["PATH"])
    if rustup:
        rustc=shutil.which("rustc",path=env["PATH"])
        probe=subprocess.run([rustc,"--version"],capture_output=True,**options) if rustc else None
        match=re.search(rb"rustc (\d+)\.(\d+)\.(\d+)",probe.stdout) if probe and not probe.returncode else None
        required=tuple(map(int,minimum.split(".")))
        if not match or tuple(map(int,match.groups()))[:len(required)]<required:
            channel=minimum+".0" if len(required)==2 else minimum
            run([rustup,"toolchain","install",channel,"--profile","minimal"])
            env["RUSTUP_TOOLCHAIN"]=channel
    python=Path(sys.executable)
    if platform_support.IS_WINDOWS:
        python=python.with_name("python.exe")
    run([str(python),str(root/"tools/build_preflight.py"),"encoder"])
    target=(Path(workspace)/"ToolBuilds"/"cargo" if workspace is not None else root/"build/cargo")
    if workspace is not None and (not target.resolve().is_relative_to(Path(workspace).resolve())
            or any(p.is_symlink() or p.is_junction() for p in (target,target.parent))):
        raise ValueError("Choose an ordinary workspace folder for the local native helper build.")
    cargo=shutil.which("cargo",path=env["PATH"])
    if not cargo:
        raise ValueError("Cargo is unavailable. Install Rust using rustup and select Retry.")
    run([cargo,"build","--locked","--release","--manifest-path",
         str(manifest),"--target-dir",str(target),"--bin","vehicle-texture-dictionary"])
    with tempfile.TemporaryDirectory(prefix=".helper-",dir=helper.parent) as temp:
        stage=Path(temp)/helper.name
        built=target/"release"/helper.name
        shutil.copy2(built,stage)
        if capabilities(stage) is None:
            hint=("Check the installed Microsoft C++ x64 runtime and retry." if platform_support.IS_WINDOWS
                  else "Check the native build steps in docs/LINUX.md.")
            raise ValueError("The newly built helper could not start or did not report its resource-reader capability. "+hint)
        # Publish only a runnable current helper. A failed build never replaces the old tool.
        os.replace(stage,helper)
    return helper

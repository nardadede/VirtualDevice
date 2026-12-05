"""Inventory the frozen Windows Agent and stage the notices for its actual payload."""

import ast
import hashlib
from importlib.metadata import distribution
from pathlib import Path
import os
import shutil
import sys
import tarfile
from tempfile import NamedTemporaryFile
from urllib.request import urlopen

from PyInstaller.archive.readers import CArchiveReader


RAW = "https://raw.githubusercontent.com"
LIBUSB = "87a55632db62c9bdc58cd31d3ccfa673f1bb017f"
LIBUSB_PACKAGE = "09711f4056efd55f5591ecfad1826c83b411c7c2"
LIBUSB_DLL_SHA = "698752cd7f4634c36a7e5dd18006ef27b839fd851db571b3991c750351d8bf55"

# Windows binary versions follow the python.org CPython 3.14.10 Windows SBOM.
# The PSF also supplies the zlib and Tcl/Tk DLLs in the runtime ZIP.
UPSTREAM_NOTICES = (
    ("pyserial-LICENSE.txt", f"{RAW}/pyserial/pyserial/v3.5/LICENSE.txt",
     "f91cb9813de6a5b142b8f7f2dede630b5134160aedaeaf55f4d6a7e2593ca3f3"),
    ("libusb-COPYING.txt", f"{RAW}/libusb/libusb/{LIBUSB}/COPYING",
     "5df07007198989c622f5d41de8d703e7bef3d0e79d62e24332ee739a452af62a"),
    ("Tcl-license.terms", f"{RAW}/python/cpython-bin-deps/tcltk-9.0.4.0/amd64/tcllicense.terms",
     "41613eabfc08921a7da9c4bfd7f3ce5d5406f55214b253d89f392ed86eebeb8f"),
    ("Tk-license.terms", f"{RAW}/python/cpython-bin-deps/tcltk-9.0.4.0/amd64/tklicense.terms",
     "0d1e4405f6273f091732764ed89b57066be63ce64869be6c71ea337dc4f2f9b5"),
    ("LibTomMath-LICENSE.txt", f"{RAW}/libtom/libtommath/v1.3.0/LICENSE",
     "2fa64b163659f41965c9815882a8296d3d03ff546b76153e11445f9bdecf955a"),
    ("OpenSSL-LICENSE.txt", f"{RAW}/openssl/openssl/openssl-3.5.9/LICENSE.txt",
     "7d5450cb2d142651b8afa315b5f238efc805dad827d91ba367d8516bc9d49e7a"),
    ("libffi-LICENSE.txt", f"{RAW}/libffi/libffi/v3.4.4/LICENSE",
     "2c9c2acb9743e6b007b91350475308aee44691d96aa20eacef8e199988c8c388"),
    ("xz-COPYING.txt", f"{RAW}/python/cpython-source-deps/xz-5.2.5/COPYING",
     "bcb02973ef6e87ea73d331b3a80df7748407f17efdb784b61b47e0e610d3bb5c"),
    ("SQLite-LICENSE.md", f"{RAW}/sqlite/sqlite/version-3.50.4/LICENSE.md",
     "a7a58d6022c090c528e3167026167b3141d682efc6a3c188b473ba59f1788fc7"),
    ("Expat-COPYING.txt", f"{RAW}/python/cpython/v3.14.10/Modules/expat/COPYING",
     "31b15de82aa19a845156169a17a5488bf597e561b2c318d159ed583139b25e87"),
    ("zlib-ng-LICENSE.md", f"{RAW}/zlib-ng/zlib-ng/2.2.4/LICENSE.md",
     "6c9f0d975b41afaa34d22f55bb8986ce69e5cb7ad327cb2b28820cd425edf5ee"),
    ("zlib-LICENSE.txt", f"{RAW}/madler/zlib/v1.3.2/LICENSE",
     "e32ff4e00d9d94930537635291da39e7e612703334bf6fde8c7f1686fe8a45a2"),
    ("HACL-LICENSE.txt", f"{RAW}/hacl-star/hacl-star/8ba599b2f6c9701b3dc961db895b0856a2210f76/LICENSE",
     "c5accbbd8546e94c34aed24afe689a617627d18eed5a6c48277e48db57c23851"),
    ("Inno-LZMA-SDK.txt", f"{RAW}/jrsoftware/issrc/is-6_7_3/Components/Lzma2/lzma.txt",
     "ab14139964693ac041f34319728bb96e0c924498e7dfcd1eabcde76c9caf15b8"),
    ("Inno-7z-C.txt", f"{RAW}/jrsoftware/issrc/is-6_7_3/Components/Lzma2/7zC.txt",
     "e5cc6089348474fc82631365932b1aa09df26a8cfc9f320bbb2509a7b3fc7a0c"),
)

SOURCE_ARCHIVES = (
    ("libusb-1.0.30-source.tar.gz", f"https://codeload.github.com/libusb/libusb/tar.gz/{LIBUSB}",
     "26733c3eee2475c062e14f80a62ece4b33ee3b33fc0c88b2758964412a42b7e0"),
    ("libusb-package-1.0.30.1-source.tar.gz",
     f"https://codeload.github.com/pyocd/libusb-package/tar.gz/{LIBUSB_PACKAGE}",
     "4d3921a0c303f078b014ef73fc221a2a5a003375627dd298257a0bd7190e2760"),
)

PYTHON_PACKAGES = {
    # Import name, distribution name, upstream license, notice shipped with the wheel.
    "importlib_resources": ("importlib-resources", "Apache-2.0", "LICENSE"),
    "intelhex": ("intelhex", "BSD-3-Clause", "LICENSE.txt"),
    "libusb_package": ("libusb-package", "Apache-2.0 (Python wrapper)", "LICENSE"),
    "serial": ("pyserial", "BSD-3-Clause", None),  # The 3.5 wheel omits LICENSE.txt.
    "usb": ("pyusb", "BSD-3-Clause", "LICENSE"),
    "websockets": ("websockets", "BSD-3-Clause", "LICENSE"),
}


def sha256(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def verified_download(cache, name, url, expected):
    path = cache / name
    if not path.is_file():
        with NamedTemporaryFile(dir=cache, delete=False) as file:
            download = Path(file.name)
            try:
                with urlopen(url, timeout=60) as response:
                    shutil.copyfileobj(response, file)
            except Exception:
                file.close()
                download.unlink()
                raise
        try:
            if sha256(download) != expected:
                raise ValueError(f"SHA-256 mismatch from {url}")
            os.replace(download, path)
        finally:
            download.unlink(missing_ok=True)
    if sha256(path) != expected:
        raise ValueError(f"SHA-256 mismatch in cached file {path}. Refresh this file.")
    return path


def copy_wheel_notice(package, name, destination):
    wheel = distribution(package)
    sources = [wheel.locate_file(file) for file in wheel.files if file.name == name and
               any(part.endswith(".dist-info") for part in file.parts)]
    if len(sources) != 1:
        raise ValueError(f"Expected a full {name} in the {package} wheel.")
    shutil.copyfile(sources[0], destination)
    return wheel.version


def check_bundle(bundle, work):
    archive = CArchiveReader(bundle / "VirtualDevice-Agent.exe")
    modules = archive.open_embedded_archive("PYZ.pyz").toc
    cli_modules = ("esptool", "esp_pylib", "virtualdevice.agent.probe", "virtualdevice.agent.esp32_session")
    if any(name.startswith(cli_modules) for name in (*archive.toc, *modules)):
        raise ValueError("The desktop installer contains an ESP32 CLI-only module.")
    if any(file.name.lower().startswith(cli_modules) for file in bundle.rglob("*")):
        raise ValueError("The desktop installer contains an ESP32 CLI-only file.")

    # The TOC identifies modules by source file even if the wheel uses a different project name.
    _, pure = ast.literal_eval((work / "PYZ-00.toc").read_text(encoding="utf-8"))
    (collected,) = ast.literal_eval((work / "COLLECT-00.toc").read_text(encoding="utf-8"))
    for name, origin, kind in (*pure, *collected):
        if "site-packages" not in Path(origin).parts:
            continue
        root = name.replace("\\", ".").split(".")[0]
        if kind == "DATA" and ".dist-info" in name and root.split("-")[0] == "websockets":
            continue
        if root not in PYTHON_PACKAGES and name != "libusb-1.0.dll":
            raise ValueError(f"Frozen third-party file has no reviewed notice: {name} ({origin})")
    if not PYTHON_PACKAGES.keys() <= modules.keys():
        raise ValueError("Frozen Agent is missing an expected runtime module.")

    internal = bundle / "_internal"
    for name in ("python314.dll", "tcl90.dll", "tcl9tk90.dll", "libtommath.dll"):
        if not (internal / name).is_file():
            raise ValueError(f"Frozen Agent is missing {name}.")
    for name in ("libusb_package/libusb-1.0.dll", "libusb-1.0.dll"):
        if sha256(internal / name) != LIBUSB_DLL_SHA:
            raise ValueError("Frozen libusb DLL differs from the wheel covered by the corresponding source.")


def stage_notices(bundle, compiler_dir, cache, work):
    check_bundle(bundle, work)
    notices = bundle / "licenses"
    source = notices / "source"
    source.mkdir(parents=True)
    cache.mkdir(parents=True, exist_ok=True)
    cpython_license = Path(sys.base_prefix) / "LICENSE.txt"
    shutil.copyfile(cpython_license, notices / "CPython-LICENSE.txt")
    windows_terms = cpython_license.read_text(encoding="utf-8").split(
        "Additional Conditions for this Windows binary build", 1
    )[1].split("--------------------------------------------------------------------------", 1)[0]
    (notices / "Microsoft-Distributable-Code.txt").write_text(
        "Additional Conditions for this Windows binary build" + windows_terms, encoding="utf-8"
    )
    shutil.copyfile(compiler_dir / "license.txt", notices / "Inno-Setup-LICENSE.txt")
    for name, url, expected in (*UPSTREAM_NOTICES, *SOURCE_ARCHIVES):
        folder = source if name.endswith(".tar.gz") else notices
        shutil.copyfile(verified_download(cache, name, url, expected), folder / name)
    mpdecimal_url = "https://www.bytereef.org/software/mpdecimal/releases/mpdecimal-4.0.0.tar.gz"
    mpdecimal = verified_download(cache, "mpdecimal-4.0.0.tar.gz", mpdecimal_url,
                                  "942445c3245b22730fd41a67a7c5c231d11cb1b9936b9c0f76334fb7d0b4468c")
    with tarfile.open(mpdecimal) as archive:
        (notices / "mpdecimal-COPYRIGHT.txt").write_bytes(
            archive.extractfile("mpdecimal-4.0.0/COPYRIGHT.txt").read()
        )

    rows = []
    for package, license_name, filename in PYTHON_PACKAGES.values():
        destination = f"{package}-{filename or 'LICENSE.txt'}"
        version = distribution(package).version
        if filename:
            copy_wheel_notice(package, filename, notices / destination)
        if package == "pyserial" and version != "3.5":
            raise ValueError("The pyserial notice must be updated for this version.")
        if package == "libusb-package" and version != "1.0.30.1":
            raise ValueError("The libusb source must be updated for this version.")
        rows.append(f"- {package} {version} — {license_name}. licenses/{destination}")
    for package, version, filename in (
        ("PyInstaller", "6.22.3", "COPYING.txt"),
        ("pyinstaller-hooks-contrib", "2026.10", "LICENSE"),
    ):
        if copy_wheel_notice(package, filename, notices / f"{package}-{filename}") != version:
            raise ValueError(f"Update the packaging notices for the installed {package} version.")

    source_lines = [
        f"{folder}/{name}\n  {url}\n  SHA-256 {expected}"
        for folder, files in (("licenses", UPSTREAM_NOTICES), ("licenses/source", SOURCE_ARCHIVES))
        for name, url, expected in files
    ]
    overview = (Path(__file__).with_name("THIRD-PARTY-NOTICES.txt")).read_text(encoding="utf-8")
    (bundle / "THIRD-PARTY-NOTICES.txt").write_text(
        overview.format(python_packages="\n".join(rows), upstream_sources="\n\n".join(source_lines)),
        encoding="utf-8",
    )


if __name__ == "__main__":
    stage_notices(*(Path(argument) for argument in sys.argv[1:]))

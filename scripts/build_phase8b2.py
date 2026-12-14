"""Build and validate the STM32CubeIDE Phase 8B.2 application with its Arm GNU toolchain."""

import argparse
import json
import os
import re
import struct
import subprocess
from hashlib import sha256
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
APP = REPO / "STM32_Application_"
LINKER = APP / "STM32F103RBTX_FLASH.ld"
APP_VERSION = "1.1.0-dev"
GCC_VERSION = "GNU Tools for STM32 14.3.rel1.20251027-0700) 14.3.1 20250623"
FLASH_ORIGIN = 0x08004000
FLASH_END = 0x08020000
RAM_ORIGIN = 0x20000000
RAM_END = 0x20005000
USART2_VECTOR_OFFSET = (16 + 38) * 4
CPU = ["-mcpu=cortex-m3", "-mthumb", "-mfloat-abi=soft"]
INCLUDES = (
    "Core/Inc",
    "Drivers/STM32F1xx_HAL_Driver/Inc",
    "Drivers/STM32F1xx_HAL_Driver/Inc/Legacy",
    "Drivers/CMSIS/Device/ST/STM32F1xx/Include",
    "Drivers/CMSIS/Include",
)
ENV = {
    key: value
    for key, value in os.environ.items()
    if key.upper()
    not in {
        "COMPILER_PATH",
        "CPATH",
        "C_INCLUDE_PATH",
        "GCC_EXEC_PREFIX",
        "LIBRARY_PATH",
        "DEPENDENCIES_OUTPUT",
        "SUNPRO_DEPENDENCIES",
    }
} | {"LC_ALL": "C", "SOURCE_DATE_EPOCH": "0"}


def run(*args: str | Path) -> str:
    return subprocess.run(
        list(args),
        cwd=APP,
        env=ENV,
        check=True,
        stdout=subprocess.PIPE,
        text=True,
        encoding="utf-8",
    ).stdout.strip()


def digest(path: Path, *, source: bool = False) -> str:
    content = path.read_bytes()
    if source:
        content = content.replace(b"\r\n", b"\n")
    return sha256(content).hexdigest()


def toolchain_fingerprint(gcc: Path, objcopy: Path) -> str:
    files = {"gcc": gcc, "objcopy": objcopy}
    for program in ("cc1", "as", "ld", "collect2"):
        files[program] = Path(run(gcc, *CPU, f"-print-prog-name={program}"))
    for name in (
        "nano.specs",
        "nosys.specs",
        "libgcc.a",
        "libc_nano.a",
        "libm.a",
        "libnosys.a",
        "crt0.o",
        "crti.o",
        "crtn.o",
        "crtbegin.o",
        "crtend.o",
    ):
        files[name] = Path(run(gcc, *CPU, f"-print-file-name={name}"))
    header_roots = {
        "gcc": Path(run(gcc, "-print-file-name=include")),
        "newlib": Path(run(gcc, "-print-sysroot")) / "include",
    }
    for name, directory in header_roots.items():
        if not directory.is_dir():
            raise SystemExit(f"Unresolved toolchain headers: {directory}")
        files.update(
            {
                f"{name}/{file.relative_to(directory).as_posix()}": file
                for file in directory.rglob("*.h")
            }
        )
    return fingerprint({name: digest(path) for name, path in files.items()})


def fingerprint(entries: dict[str, str]) -> str:
    return sha256(json.dumps(entries, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def source_hashes(sources: list[Path]) -> dict[str, str]:
    headers = {file for folder in INCLUDES for file in (APP / folder).rglob("*.h")}
    inputs = headers | set(sources) | {LINKER, APP / "STM32_Application_.ioc", Path(__file__)}
    return {file.relative_to(REPO).as_posix(): digest(file, source=True) for file in inputs}


def check_image(
    sections_text: str,
    symbols_text: str,
    image: bytes,
    build_id: str,
) -> dict[str, str | int]:
    pattern = re.compile(
        r"^\s*\d+\s+(\S+)\s+([a-f\d]+)\s+([a-f\d]+)\s+([a-f\d]+)\s+.*\n\s+([^\n]+)",
        re.MULTILINE,
    )
    sections = {
        name: (int(size, 16), int(vma, 16), int(lma, 16), flags.split(", "))
        for name, size, vma, lma, flags in pattern.findall(sections_text)
    }
    vector_size, vector_vma, vector_lma, _ = sections[".isr_vector"]
    if (
        vector_vma != FLASH_ORIGIN
        or vector_lma != FLASH_ORIGIN
        or vector_size < USART2_VECTOR_OFFSET + 4
    ):
        raise SystemExit("Invalid application vector table placement")
    ram_top = RAM_ORIGIN
    flash_top = FLASH_ORIGIN
    for name, (size, vma, lma, flags) in sections.items():
        if "ALLOC" in flags and size:
            if RAM_ORIGIN <= vma < vma + size <= RAM_END:
                ram_top = max(ram_top, vma + size)
            elif not FLASH_ORIGIN <= vma < vma + size <= FLASH_END:
                raise SystemExit(f"Section outside application memory: {name}")
        if "LOAD" in flags and size:
            if not FLASH_ORIGIN <= lma < lma + size <= FLASH_END:
                raise SystemExit(f"Load section outside the application partition: {name}")
            flash_top = max(flash_top, lma + size)
    if flash_top - FLASH_ORIGIN != len(image) or image.count(bytes.fromhex(build_id)) != 1:
        raise SystemExit("Image extent or embedded build ID differs from build evidence")

    symbols = {
        name: int(address, 16)
        for address, name in re.findall(r"^([a-f\d]+) \w (\w+)$", symbols_text, re.MULTILINE)
    }
    msp, reset = struct.unpack_from("<II", image)
    (irq,) = struct.unpack_from("<I", image, USART2_VECTOR_OFFSET)
    text_size, text_origin, _, _ = sections[".text"]
    if msp != RAM_END or msp % 8:
        raise SystemExit("Invalid initial MSP")
    for value, name in ((reset, "Reset_Handler"), (irq, "USART2_IRQHandler")):
        if (value & 1) == 0 or not text_origin <= (value & ~1) < text_origin + text_size:
            raise SystemExit(f"Invalid Thumb vector for {name}")
        if value & ~1 != symbols[name]:
            raise SystemExit(f"Vector does not match ELF symbol {name}")
    return {
        "flash_origin": f"0x{FLASH_ORIGIN:08X}",
        "flash_end_exclusive": f"0x{flash_top:08X}",
        "flash_load_bytes": len(image),
        "ram_bytes_including_linker_reservations": ram_top - RAM_ORIGIN,
        "initial_msp": f"0x{msp:08X}",
        "thumb_reset_vector": f"0x{reset:08X}",
        "thumb_usart2_vector": f"0x{irq:08X}",
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--toolchain-bin", required=True, type=Path)
    parser.add_argument("--output", default=APP / "Debug/phase8b2", type=Path)
    args = parser.parse_args()
    suffix = ".exe" if os.name == "nt" else ""
    bin_dir = args.toolchain_bin.resolve()
    gcc, objcopy, objdump, nm, size = (
        bin_dir / f"arm-none-eabi-{tool}{suffix}"
        for tool in ("gcc", "objcopy", "objdump", "nm", "size")
    )
    version = run(gcc, "--version").splitlines()[0]
    if not version.endswith(GCC_VERSION):
        raise SystemExit(f"Expected the reviewed GNU Tools for STM32 14.3.rel1, got {version}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+~-]{0,31}", APP_VERSION):
        raise SystemExit("Application version violates the Phase 8B wire contract")

    sources = sorted(
        list((APP / "Core/Src").glob("*.c"))
        + list((APP / "Core/Startup").glob("*.s"))
        + list((APP / "Drivers/STM32F1xx_HAL_Driver/Src").glob("*.c"))
    )
    inputs = source_hashes(sources)
    source_hash = fingerprint(inputs)
    toolchain_hash = toolchain_fingerprint(gcc, objcopy)
    full_id = fingerprint(
        {
            "recipe": "stm32-phase-8b2-v1",
            "source_sha256": source_hash,
            "toolchain_sha256": toolchain_hash,
        }
    )
    build_id = full_id[:32]
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=True)
    evidence = output / "build_evidence.json"
    evidence.unlink(missing_ok=True)
    header = output / "runtime_build_identity.h"
    byte_literals = ", ".join(f"0x{byte:02x}" for byte in bytes.fromhex(build_id))
    header.write_text(
        f'#define RUNTIME_APPLICATION_VERSION "{APP_VERSION}"\n'
        f"#define RUNTIME_BUILD_ID_BYTES {{{byte_literals}}}\n",
        encoding="ascii",
        newline="\n",
    )

    objects = []
    for source in sources:
        relative_source = source.relative_to(APP)
        obj = output / relative_source.with_suffix(".o")
        obj.parent.mkdir(parents=True, exist_ok=True)
        flags = []
        if source.suffix == ".c":
            flags = [
                "-std=c11",
                "-Os",
                "-ffunction-sections",
                "-fdata-sections",
                "-fstack-usage",
                "-Wall",
                "-Wextra",
                "-Werror",
                "-Werror=date-time",
                "-DSTM32F103xB",
                "-DUSE_HAL_DRIVER",
                "--specs=nano.specs",
                "-I",
                output,
                *[f"-I{folder}" for folder in INCLUDES],
            ]
        run(gcc, *CPU, *flags, "-c", relative_source, "-o", obj)
        objects.append(obj)

    elf, binary, hex_file, map_file, listing = (
        output / f"phase8b2_application.{suffix}" for suffix in ("elf", "bin", "hex", "map", "list")
    )
    print(
        run(
            gcc,
            *CPU,
            f"-T{LINKER.name}",
            "--specs=nosys.specs",
            "--specs=nano.specs",
            "-static",
            f"-Wl,-Map={map_file},--gc-sections,--fatal-warnings,--build-id=none",
            "-Wl,--print-memory-usage",
            "-o",
            elf,
            *objects,
            "-lc",
            "-lm",
        )
    )
    run(objcopy, "-O", "binary", elf, binary)
    run(objcopy, "-O", "ihex", elf, hex_file)
    listing.write_text(run(objdump, "-h", "-d", elf) + "\n", encoding="utf-8")
    print(run(size, elf))
    image = binary.read_bytes()
    checks = check_image(run(objdump, "-h", elf), run(nm, "-n", elf), image, build_id)
    if source_hashes(sources) != inputs:
        raise SystemExit("Sources changed while the build was running")
    evidence.write_text(
        json.dumps(
            {
                "application_version": APP_VERSION,
                "protocol_version": 1,
                "build_id": build_id,
                "build_identity_sha256": full_id,
                "source_sha256": source_hash,
                "toolchain_sha256": toolchain_hash,
                "toolchain": version,
                "memory_and_vectors": checks,
                "outputs": {
                    file.name: {"bytes": file.stat().st_size, "sha256": digest(file)}
                    for file in (binary, elf, hex_file, map_file, listing)
                },
            },
            indent=2,
        )
        + "\n",
        encoding="utf-8",
        newline="\n",
    )
    print(f"Build identity {build_id}. Evidence: {evidence}")


if __name__ == "__main__":
    main()

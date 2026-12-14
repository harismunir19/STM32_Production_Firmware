
import argparse
import hashlib
import json
import struct
import subprocess
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
BOOT = ROOT / "STM32_Bootloader_"

FLASH_START = 0x08000000
FLASH_SIZE = 16 * 1024
FLASH_END = FLASH_START + FLASH_SIZE

RAM_START = 0x20000000
RAM_END = 0x20005000

REQUIRED_COMPILER = "GNU Tools for STM32 14.3.rel1"


def sha256_file(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(command):
    subprocess.run(
        [str(item) for item in command],
        cwd=ROOT,
        check=True,
    )


def main():
    parser = argparse.ArgumentParser(
        description="Build STM32F103RBT6 bootloader"
    )

    parser.add_argument(
        "--toolchain-bin",
        required=True,
        type=Path,
    )

    parser.add_argument(
        "--output",
        type=Path,
        default=BOOT / "Debug/production-build",
    )

    args = parser.parse_args()

    toolchain = args.toolchain_bin.resolve()
    output = args.output.resolve()

    gcc = toolchain / "arm-none-eabi-gcc.exe"
    objcopy = toolchain / "arm-none-eabi-objcopy.exe"
    size_tool = toolchain / "arm-none-eabi-size.exe"

    for tool in (gcc, objcopy, size_tool):
        if not tool.is_file():
            raise FileNotFoundError(tool)

    compiler_version = subprocess.check_output(
        [str(gcc), "--version"],
        text=True,
    ).splitlines()[0]

    if REQUIRED_COMPILER not in compiler_version:
        raise RuntimeError(
            f"Unexpected compiler: {compiler_version}"
        )

    if output.exists() and any(output.iterdir()):
        raise RuntimeError(
            f"Output directory is not empty: {output}"
        )

    output.mkdir(parents=True, exist_ok=True)

    objects_dir = output / "objects"
    objects_dir.mkdir()

    linker = BOOT / "STM32F103RBTX_FLASH.ld"

    include_dirs = [
        BOOT / "Core/Inc",
        BOOT / "Drivers/STM32F1xx_HAL_Driver/Inc",
        BOOT / "Drivers/STM32F1xx_HAL_Driver/Inc/Legacy",
        BOOT / "Drivers/CMSIS/Device/ST/STM32F1xx/Include",
        BOOT / "Drivers/CMSIS/Include",
    ]

    sources = [
        BOOT / "Core/Src/bootloader.c",
        BOOT / "Core/Src/main.c",
        BOOT / "Core/Src/stm32f1xx_hal_msp.c",
        BOOT / "Core/Src/stm32f1xx_it.c",
        BOOT / "Core/Src/syscalls.c",
        BOOT / "Core/Src/sysmem.c",
        BOOT / "Core/Src/system_stm32f1xx.c",
    ]

    hal_dir = BOOT / "Drivers/STM32F1xx_HAL_Driver/Src"

    hal_sources = [
        "stm32f1xx_hal.c",
        "stm32f1xx_hal_cortex.c",
        "stm32f1xx_hal_dma.c",
        "stm32f1xx_hal_exti.c",
        "stm32f1xx_hal_flash.c",
        "stm32f1xx_hal_flash_ex.c",
        "stm32f1xx_hal_gpio.c",
        "stm32f1xx_hal_gpio_ex.c",
        "stm32f1xx_hal_pwr.c",
        "stm32f1xx_hal_rcc.c",
        "stm32f1xx_hal_rcc_ex.c",
    ]

    sources.extend(
        hal_dir / name for name in hal_sources
    )

    sources.append(
        BOOT / "Core/Startup/startup_stm32f103rbtx.s"
    )

    for source in [*sources, linker]:
        if not source.is_file():
            raise FileNotFoundError(source)

    for directory in include_dirs:
        if not directory.is_dir():
            raise FileNotFoundError(directory)

    common_flags = [
        "-mcpu=cortex-m3",
        "-mthumb",
        "-mfloat-abi=soft",
        "-DSTM32F103xB",
        "-DUSE_HAL_DRIVER",
        "-ffunction-sections",
        "-fdata-sections",
        "-Os",
        f"-ffile-prefix-map={ROOT}=.",
    ]

    for directory in include_dirs:
        common_flags.extend(["-I", str(directory)])

    objects = []

    for index, source in enumerate(sources):
        obj = objects_dir / f"{index:02d}_{source.stem}.o"

        if source.suffix.lower() == ".s":
            language_flags = [
                "-x",
                "assembler-with-cpp",
            ]
        else:
            language_flags = [
                "-std=gnu11",
                "-Wall",
                "-Wextra",
            ]

        print(f"Compiling: {source.name}")

        run([
            gcc,
            *common_flags,
            *language_flags,
            "-c",
            source,
            "-o",
            obj,
        ])

        objects.append(obj)

    elf = output / "STM32_Bootloader_.elf"
    binary = output / "STM32_Bootloader_.bin"
    hex_file = output / "STM32_Bootloader_.hex"
    map_file = output / "STM32_Bootloader_.map"

    run([
        gcc,
        "-mcpu=cortex-m3",
        "-mthumb",
        "-mfloat-abi=soft",
        *objects,
        "-T",
        linker,
        "--specs=nano.specs",
        "--specs=nosys.specs",
        "-Wl,--gc-sections",
        "-Wl,--print-memory-usage",
        f"-Wl,-Map={map_file}",
        "-Wl,--start-group",
        "-lc",
        "-lm",
        "-Wl,--end-group",
        "-o",
        elf,
    ])

    run([objcopy, "-O", "binary", elf, binary])
    run([objcopy, "-O", "ihex", elf, hex_file])
    run([size_tool, elf])

    data = binary.read_bytes()

    if not 8 <= len(data) <= FLASH_SIZE:
        raise RuntimeError(
            f"Invalid bootloader size: {len(data)}"
        )

    initial_msp, reset_vector = struct.unpack_from(
        "<II", data
    )

    reset_address = reset_vector & ~1
    image_end = FLASH_START + len(data)

    if not RAM_START < initial_msp <= RAM_END:
        raise RuntimeError("Initial MSP outside RAM")

    if initial_msp & 7:
        raise RuntimeError("Initial MSP is not aligned")

    if not reset_vector & 1:
        raise RuntimeError("Reset vector is not Thumb")

    if not FLASH_START <= reset_address < image_end:
        raise RuntimeError(
            "Reset vector outside bootloader image"
        )

    source_files = set(sources)
    source_files.add(linker)

    for directory in include_dirs:
        source_files.update(directory.rglob("*.h"))

    source_digest = hashlib.sha256()

    for source in sorted(source_files):
        relative = source.relative_to(ROOT).as_posix()
        source_digest.update(relative.encode("utf-8"))
        source_digest.update(b"\0")
        source_digest.update(
            bytes.fromhex(sha256_file(source))
        )

    commit = subprocess.check_output(
        ["git", "rev-parse", "HEAD"],
        cwd=ROOT,
        text=True,
    ).strip()

    evidence = {
        "component": "bootloader",
        "target_mcu": "STM32F103RBT6",
        "source_commit": commit,
        "source_sha256": source_digest.hexdigest(),
        "toolchain": compiler_version,
        "compiler_sha256": sha256_file(gcc),
        "optimization": "-Os",
        "memory_and_vectors": {
            "flash_origin": f"0x{FLASH_START:08X}",
            "partition_end_exclusive": f"0x{FLASH_END:08X}",
            "flash_end_exclusive": f"0x{image_end:08X}",
            "flash_load_bytes": len(data),
            "maximum_size": FLASH_SIZE,
            "initial_msp": f"0x{initial_msp:08X}",
            "thumb_reset_vector": f"0x{reset_vector:08X}",
        },
        "outputs": {
            path.name: {
                "bytes": path.stat().st_size,
                "sha256": sha256_file(path),
            }
            for path in (
                binary,
                elf,
                hex_file,
                map_file,
            )
        },
    }

    evidence_file = output / "build_evidence.json"

    evidence_file.write_text(
        json.dumps(evidence, indent=2) + "\n",
        encoding="utf-8",
    )

    print("\nBootloader build successful")
    print(f"Binary size: {len(data)} bytes")
    print(f"Initial MSP: 0x{initial_msp:08X}")
    print(f"Reset vector: 0x{reset_vector:08X}")
    print(f"SHA-256: {sha256_file(binary)}")
    print(f"Evidence: {evidence_file}")


if __name__ == "__main__":
    main()

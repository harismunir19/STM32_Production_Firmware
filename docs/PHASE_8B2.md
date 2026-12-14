# Phase 8B.2 UART development application

The local branch `dev/phase-8b2-uart` is ready for source and build review. It is based on `e0768c2`, whose firmware source matches the tagged `v1.0.0` commit `b0e2b48c33bd27e4b9069715cbfb0d6cde274ed1`. The scope ends at development firmware and build evidence. Physical acceptance and release approval are pending.

## CubeMX configuration and boot path

| Setting | Application value |
| --- | --- |
| MCU | STM32F103RBT6, LQFP64 |
| USART2 | Asynchronous TX/RX, 115200 baud, 8 data bits, no parity, one stop bit, no flow control, 16× sampling |
| PA2 | Default USART2 TX, alternate-function push-pull |
| PA3 | Default USART2 RX, input with no pull |
| PA5 | Existing push-pull LED output. Starts high and toggles every 1000 ms using a wrap-safe tick check. |
| PA13 and PA14 | SWDIO and SWCLK |
| NVIC | Priority group 4, USART2 preemption priority 5 and subpriority 0, SysTick priority 15. No DMA IRQs for USART2. |
| Clock | Existing nominal 8 MHz HSI directly drives SYSCLK, HCLK and APB1. The UART divisor is 69 (`BRR=0x0045`), giving about 115942 baud (+0.64% nominal) before oscillator and peer error. |

On the documented NUCLEO-F103RB MB1136 VCP route, SB13 and SB14 connect the target PA2/PA3 to the ST-LINK and SB62 and SB63 are open. The board revision, bridge population and physical baud margin still require a bench check. The 8 MHz HSI tolerance from DS5319 Table 24 adds to the nominal divisor error. [ST UM1724, USART routing](https://www.st.com/resource/en/user_manual/um1724-.pdf#page=26) · [ST DS5319](https://www.st.com/resource/en/datasheet/stm32f103rb.pdf#page=54)

The tagged bootloader validates MSP alignment and bounds and the Thumb reset address. For handover it deinitializes clocks and HAL, disables and clears IRQ banks, stops SysTick, clears pending SysTick and PendSV, writes VTOR, sets the application MSP and branches. Application `Reset_Handler` calls `SystemInit` before C initialization and `SystemInit` writes VTOR to `0x08004000`. The application then initializes HAL, clocks, GPIO and USART2 before arming RX. Both linker scripts and the bootloader and startup sources retain the existing partition and vector configuration.

## Responder and wire behavior

- USART2 IRQs use Cube's HAL dispatcher. RX callbacks capture one byte and its tick in a fixed 256-slot ring with 255 usable entries, then re-arm. TX uses one fixed reply buffer until the HAL completes transmission. Foreground work is budgeted at 64 ingress bytes per pass. The 25 ms TX deadline bounds a stalled IRQ transfer. IRQ masking covers short shared-state and HAL handoff operations. Parsing and CRC run with interrupts enabled.
- The foreground parser uses a 91-byte buffer. It recognizes `FT`, bounds the little-endian payload size at 64 before collecting the challenge or payload, validates CRC-32/ISO-HDLC, then dispatches. CRC-invalid, nonrequest and oversized candidates are discarded. A partial candidate expires 100 ms after its first magic byte. On line errors, overrun, ring overflow or re-arm failure, the application drops queued RX and partial state and re-arms from the foreground. Later attempts start with a fresh host challenge.
- Commands are `PING` and `GET_RUNTIME_INFO`. Replies use version 1 framing and echo all 16 challenge bytes from that request. Runtime UID words are emitted in HAL word order 2, 1, 0, with each word in big-endian order. The response includes readiness, length-prefixed ASCII application version, 16 build ID bytes and the little-endian CRC. Readiness becomes true after initialization and successful RX arming. Invalid factory UID patterns yield an empty busy response. The responder exposes no programming, configuration, provisioning or debug commands.
- The protocol examples fix the success path. For malformed envelopes, the firmware drops nonrequest frames and checks request version before command and command before payload size validity for bounded, CRC-valid requests. A short challenge is incomplete and gets no reply. Every complete 16-byte challenge is opaque. An unknown command receives status `01` with its raw command byte. Python's host decoder accepts only its two command enum values, so the native test compares that diagnostic frame at the raw byte level. A coordinated documentation-only clarification to `docs/UART_PROTOCOL.md` can record this division and the diagnostic precedence. The shipped host only sends defined commands.

| Python fixture | Exact hexadecimal frame |
| --- | --- |
| PING request | `46540101800000101112131415161718191a1b1c1d1e1f326308dd` |
| PING reply | `46540101000000101112131415161718191a1b1c1d1e1f62bb1947` |
| Runtime request | `46540102800000101112131415161718191a1b1c1d1e1ff82ea172` |
| Runtime reply | `46540102002700101112131415161718191a1b1c1d1e1f0102030490abcdef123456780109312e312e302d646576000102030405060708090a0b0c0d0e0fa69f5fd5` |

The example runtime reply uses the Python fixture UID `0102030490abcdef12345678` and fixture build `000102030405060708090a0b0c0d0e0f`. The HAL-stub test also compares a complete wire reply using the actual build ID generated for this candidate.

## Build and validation commands

Use Python 3.12 and GNU Tools for STM32 14.3.rel1 from STM32CubeIDE 2.2.0. The Windows run used `14.3.1 20250623`, distribution `14.3.rel1.20251027-0700`. From the firmware root, pointed at the separate Flashing Tool checkout, run the following in PowerShell.

```powershell
$toolchain = Get-ChildItem -LiteralPath 'C:/ST/STM32CubeIDE_2.2.0/STM32CubeIDE/plugins' `
    -Directory -Filter '*14.3.rel1.win32*' | Select-Object -First 1
$armBin = Join-Path $toolchain.FullName 'tools/bin'
$flashingTool = 'C:/Users/haris.munir/Desktop/Flashing_Tool'
$python = Join-Path $flashingTool '.venv/Scripts/python.exe'
& $python scripts/build_phase8b2.py --toolchain-bin $armBin
& $python tests/check_runtime_protocol.py --flashing-tool $flashingTool
& $python scripts/build_phase8b2.py --toolchain-bin $armBin `
    --output STM32_Application_/Debug/phase8b2-rebuild
```

The script compiles the Cube project sources and links using the existing application script. The native tests use host GCC on PATH (MSYS2 GCC 16.2.0 in this run). The canonical procedure uses the build script to generate the identity header and compile it into the same build. Open the resulting ELF in CubeIDE for inspection. An independent managed IDE build has different inputs and requires its own reviewed build identity.

CubeMX 6.18.1 (database `DB.6.0.181`) was run in disposable application directories using `java -jar STM32CubeMX.exe -q <script>`. The full `project generate` command produced the application C/H files and stalled at IDE project metadata generation. Those project-layout C/H files preserved all 82 marked user-code sections across six files. The custom responder files, linker script, startup assembly and `SystemInit` source compared byte-for-byte with the pre-generation copy. The standalone `generate code` command completed and emitted a split GPIO/USART layout. The application uses the project-layout output and the existing IDE metadata. The UART HAL C/header match STM32Cube FW_F1 V1.8.7. [ST CubeMX command-line guide](https://dev.st.com/stm32cube-docs/stm32cubemx/6.18.0/en/docs/markup/CubeMX_CLI.html)

## Build results

The build passed with `-Wall -Wextra -Werror` and fatal linker warnings. Flash load addresses span `[0x08004000, 0x08005854)`, using 6,228 bytes of 112 KiB (5.43%). The ELF reports 6,180 bytes of text and read-only data, 48 bytes of initialized RAM and 1,596 bytes of zero-initialized RAM. Including the linker reservations for 512 bytes of heap and 1,024 bytes of stack, RAM use is 3,184 bytes of 20 KiB (15.55%). The firmware transport and parser use fixed storage throughout.

The vector table starts at `0x08004000`. The initial MSP is `0x20005000`, aligned to 8 bytes. The Thumb reset word is `0x080047F1`, and the USART2 Thumb vector is `0x080047D5`. Both resolve to their corresponding linked symbols. The ELF disassembly confirms that `SystemInit` writes `0x08004000` to SCB VTOR before application initialization. The build checker verified every allocated VMA and flash load address against the linker ranges and located the embedded build ID in the BIN.

The outputs are under `STM32_Application_/Debug/phase8b2/`. A second output directory produced identical BIN, ELF and HEX files and the same build ID. The linker map and disassembly listing contain build paths.

| Output | Bytes | SHA-256 |
| --- | ---: | --- |
| `phase8b2_application.bin` | 6228 | `93d496704bc85937fa2484231219ca0766ac9386631d458c7e2edd0f1db80af5` |
| `phase8b2_application.elf` | 21732 | `c6c8482cb8b57a02c938d16588191b43b9f8ce09503f31526d13dcf46fb37595` |
| `phase8b2_application.hex` | 17603 | `cd7ab9ec512ff8081957129706db24beb021d0f7278c173c56011f22627b3231` |
| `phase8b2_application.map` | 169969 | `6971e79bf8b967772d13a0174e97b576da03a93f9874c09d4db2435014e6f037` |
| `phase8b2_application.list` | 105594 | `8bc5a04c5c65319d268f930a225d89141f9f0c7122871e1ca63e6400cca5a07f` |

`build_evidence.json` records the output fingerprints and the source and toolchain fingerprints. The candidate identity is application `1.1.0-dev`, build `f28b9ce7b9ec8eeabb71d40318ff1172`, protocol `1`.

## Test results

- The native C parser matched the Python oracle in 75 cases. These included golden PING and runtime replies, all split points of the runtime request, bad CRC, malformed magic, 65- and 256-byte oversize declarations, unknown commands, wrong version, wrong envelope status, unexpected payloads, truncated challenges, repeated and back-to-back requests, expiry, tick wrap, invalid factory UID, initializing state and maximum version length.
- The HAL-stub transport test passed the initial RX arm failure, fragmentation, queued replies while TX is active, line error, overrun, ring overflow, RX work budget and forced TX expiry across a tick wrap. It compared the actual candidate's identity bytes against the Python oracle.
- Flashing Tool Ruff lint and format checks and `pip check` passed. The native Windows GUI run of `tests/integration/test_desktop.py` passed all 13 tests.
- The unchanged Flashing Tool full pytest suite reported 347 passed, two skipped and two failures. `test_runtime_mtls_submission_is_bound_and_failures_persist` and `test_valid_runtime_frame_without_trusted_release_metadata_is_inconclusive[False]` received HTTP 409 `runtime_prerequisite` at a fixture runtime start that expected HTTP 201. The focused rerun reported 26 passed and one failure in the second case. A diagnostic rerun passed all three API cases. The intermittent prerequisite result remains unresolved. The full run skipped the two opt-in hardware tests. The local v1.0.0 verification copies of the application and bootloader match the published reference hashes pinned by the test fixture.

## Changed files

| Area | Files |
| --- | --- |
| CubeMX and application entry | `STM32_Application_/STM32_Application_.ioc`, `STM32_Application_/Core/Src/main.c`, `STM32_Application_/Core/Src/stm32f1xx_hal_msp.c`, `STM32_Application_/Core/Src/stm32f1xx_it.c`, `STM32_Application_/Core/Inc/stm32f1xx_it.h`, `STM32_Application_/Core/Inc/stm32f1xx_hal_conf.h` |
| Application responder | `STM32_Application_/Core/Inc/runtime_protocol.h`, `STM32_Application_/Core/Src/runtime_protocol.c`, `STM32_Application_/Core/Inc/runtime_uart.h`, `STM32_Application_/Core/Src/runtime_uart.c` |
| Added vendor HAL | `STM32_Application_/Drivers/STM32F1xx_HAL_Driver/Inc/stm32f1xx_hal_uart.h`, `STM32_Application_/Drivers/STM32F1xx_HAL_Driver/Src/stm32f1xx_hal_uart.c` |
| Build | `scripts/build_phase8b2.py` |
| Host validation | `tests/check_runtime_protocol.py`, `tests/runtime_protocol_host.c`, `tests/runtime_uart_host.c`, `tests/hal_stub/stm32f1xx_hal.h` |
| Documentation | `README.md`, `docs/PHASE_8B2.md` |

## Build identity and backend registration

The build script normalizes CRLF to LF and fingerprints the application C/assembly/headers, IOC, linker script and build recipe. It separately fingerprints the toolchain programs, linked runtime inputs and compiler/newlib headers. The first 16 bytes of the combined SHA-256 are compiled into the read-only runtime identity. The clean rebuild verifies identity and output independently of UART. A development candidate is identified by its application BIN SHA-256 together with its version and build ID.

The backend uses `FLASHING_BACKEND_RUNTIME_RELEASE_BINDINGS` on the server. The immutable `repository_github_id` for `harismunir19/STM32_Production_Firmware` is `1491310864`. Set `release_github_id` and `manifest_sha256` only from the separately approved immutable development release and exact manifest bytes. Copy `application_sha256` from the agreed application BIN digest and set `expected.application_version`, `expected.build_id` and `expected.protocol_version` from `build_evidence.json`. Keep the binding list empty until the release and manifest exist and the owner reviews all values. [GitHub repository metadata](https://api.github.com/repos/harismunir19/STM32_Production_Firmware)

The CRC and challenge establish framing integrity and current-request association. The backend derives expected build metadata from reviewed source/build and release records. It also requires matching Phase 8A flash evidence and SWD UID for the reported target. Cryptographic device authentication and secure boot attestation require separate mechanisms.

## Owner review and remaining gates

1. Review the branch and build evidence. To add the local branch to the original firmware checkout, run `git fetch C:/Users/haris.munir/Desktop/Flashing_Tool/.local/STM32_Production_Firmware-8B2 dev/phase-8b2-uart:dev/phase-8b2-uart` from the original checkout. Inspect `git diff v1.0.0..dev/phase-8b2-uart -- STM32_Application_` and confirm that `git diff v1.0.0..dev/phase-8b2-uart -- STM32_Bootloader_` is empty.
2. Rebuild in a clean directory and compare the build identifier plus BIN, HEX and ELF digests with the evidence. In CubeIDE, inspect the linked executable, vector words and USART2 options. Review the HSI error budget for the nominated board and operating conditions.
3. Once separately approved for development, prepare a new immutable release and manifest through the existing release process. Pin the repository, release and asset identities. Verify the manifest's application fingerprint against the rebuilt BIN before registering the backend binding. Preserve the existing release and its artifacts.
4. Resolve the Python runtime API prerequisite test failures before accepting the end-to-end workflow. Once the release and installation are separately authorized, use the approved bench and Flashing Tool's `docs/AUTOMATED_RUNTIME_VERIFICATION.md` acceptance procedure. Verify the actual MB1136 revision and bridge routing, preserve the programming flags and grant lists in their disabled state during read-only verification, and record the Phase 8A operation followed by the Phase 8B runtime operation. Evidence is still required for physical handover, slow LED timing, VCP baud margin, UART error recovery and reply behavior.

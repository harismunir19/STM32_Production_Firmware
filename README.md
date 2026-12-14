# STM32 Production Firmware

Firmware repository for the Flashing Tool project.

## Target Hardware

- MCU: STM32F103RBT6
- Core: ARM Cortex-M3
- Internal Flash: 128 KB
- SRAM: 20 KB
- Programming Interface: SWD
- Programmer: ST-LINK

## Firmware Projects

### STM32_Bootloader_

- Start address: 0x08000000
- Flash allocation: 16 KB
- Validates the application vector table.
- Transfers execution to the application.

### STM32_Application_

- Start address: 0x08004000
- Flash allocation: 112 KB
- Provides LED-based runtime indication.
- The Phase 8B.2 development branch adds the read-only UART responder.
  [Build and review evidence](docs/PHASE_8B2.md)

## Programming Sequence

1. Program the bootloader.
2. Verify the bootloader.
3. Program the application.
4. Verify the application.
5. Reset the MCU.
6. Verify application execution.

## Release Management

Compiled firmware binaries are distributed through
versioned GitHub Releases.

The initial firmware is intended for development
and integration testing, not approved production use.

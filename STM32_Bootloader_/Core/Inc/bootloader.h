#ifndef BOOTLOADER_H
#define BOOTLOADER_H

#include "stm32f1xx_hal.h"
#include <stdbool.h>

/* Flash memory configuration */

#define BOOTLOADER_ADDRESS    0x08000000UL
#define APPLICATION_ADDRESS   0x08004000UL
#define FLASH_END_ADDRESS     0x08020000UL

/* SRAM configuration */

#define SRAM_START_ADDRESS    0x20000000UL
#define SRAM_END_ADDRESS      0x20005000UL

/* Public bootloader functions */

bool Bootloader_IsApplicationValid(void);

void Bootloader_JumpToApplication(void);

#endif

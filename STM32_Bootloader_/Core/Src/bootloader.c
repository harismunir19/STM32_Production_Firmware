#include "bootloader.h"

/*
 * Final application handover.
 *
 * Implemented in assembly to ensure that no C stack
 * operations occur after changing the main stack pointer.
 *
 * r0 = Application MSP
 * r1 = Application Reset Handler
 */

__attribute__((naked, noreturn))
static void Bootloader_StartApplication(
    uint32_t appStack,
    uint32_t appReset)
{
    __asm volatile
    (
        "movs r2, #0       \n"
        "msr control, r2   \n"
        "isb               \n"
        "msr basepri, r2   \n"
        "msr faultmask, r2 \n"
        "msr msp, r0       \n"
        "dsb               \n"
        "isb               \n"
        "cpsie i           \n"
        "bx r1             \n"
    );
}


/*
 * Check whether the application contains plausible
 * initial stack pointer and reset handler values.
 */

bool Bootloader_IsApplicationValid(void)
{
    uint32_t appStack =
        *(volatile uint32_t *)APPLICATION_ADDRESS;

    uint32_t appReset =
        *(volatile uint32_t *)(APPLICATION_ADDRESS + 4UL);

    uint32_t resetAddress = appReset & ~1UL;

    /* Validate initial stack pointer */

    if ((appStack <= SRAM_START_ADDRESS) ||
        (appStack > SRAM_END_ADDRESS))
    {
        return false;
    }

    /* Stack must be 8-byte aligned */

    if ((appStack & 0x07UL) != 0UL)
    {
        return false;
    }

    /* Cortex-M3 executes Thumb instructions */

    if ((appReset & 0x01UL) == 0UL)
    {
        return false;
    }

    /* Validate reset handler flash address */

    if ((resetAddress < APPLICATION_ADDRESS) ||
        (resetAddress >= FLASH_END_ADDRESS))
    {
        return false;
    }

    return true;
}


/*
 * Safely transfer execution from the bootloader
 * to the application firmware.
 */

void Bootloader_JumpToApplication(void)
{
    uint32_t appStack;
    uint32_t appReset;

    /* Do not jump to an invalid application */

    if (!Bootloader_IsApplicationValid())
    {
        return;
    }

    /* Jump must occur from Thread mode */

    if (__get_IPSR() != 0U)
    {
        return;
    }

    /* Read application vector table */

    appStack =
        *(volatile uint32_t *)APPLICATION_ADDRESS;

    appReset =
        *(volatile uint32_t *)(APPLICATION_ADDRESS + 4UL);

    /* Restore clock configuration */

    if (HAL_RCC_DeInit() != HAL_OK)
    {
        return;
    }

    /* Deinitialize HAL peripherals */

    if (HAL_DeInit() != HAL_OK)
    {
        return;
    }

    /* Disable global interrupts */

    __disable_irq();

    /* Stop SysTick completely */

    SysTick->CTRL = 0U;
    SysTick->LOAD = 0U;
    SysTick->VAL  = 0U;

    /* Disable and clear all implemented NVIC banks */

    uint32_t nvicBanks =
        (SCnSCB->ICTR & 0x0FUL) + 1UL;

    for (uint32_t i = 0U; i < nvicBanks; i++)
    {
        NVIC->ICER[i] = 0xFFFFFFFFUL;
        NVIC->ICPR[i] = 0xFFFFFFFFUL;
    }

    /* Clear pending SysTick and PendSV exceptions */

    SCB->ICSR = SCB_ICSR_PENDSTCLR_Msk |
                SCB_ICSR_PENDSVCLR_Msk;

    /* Relocate vector table to application */

    SCB->VTOR = APPLICATION_ADDRESS;

    /* Synchronize processor state */

    __DSB();
    __ISB();

    /* Set application MSP and jump to Reset Handler */

    Bootloader_StartApplication(appStack, appReset);
}

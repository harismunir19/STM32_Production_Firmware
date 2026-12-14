#include "runtime_uart.h"
#include "runtime_protocol.h"
#include "runtime_build_identity.h"

enum
{
    RX_RING_BYTES = 256,
    RX_POLL_BUDGET = 64,
    TX_DEADLINE_MS = 25
};

_Static_assert(RX_RING_BYTES == UINT8_MAX + 1U, "Ring indices wrap at 256");
_Static_assert(sizeof(RUNTIME_APPLICATION_VERSION) - 1 <= RUNTIME_MAX_VERSION_BYTES,
               "Application version exceeds the wire field");

static UART_HandleTypeDef *port;
static RuntimeIdentity identity = {
    .version = RUNTIME_APPLICATION_VERSION,
    .version_length = sizeof(RUNTIME_APPLICATION_VERSION) - 1,
    .build = RUNTIME_BUILD_ID_BYTES
};
static RuntimeParser parser;
static uint8_t rx_byte;
static uint8_t rx_ring[RX_RING_BYTES];
static uint32_t rx_ticks[RX_RING_BYTES];
static volatile uint8_t rx_head;
static volatile uint8_t rx_tail;
static volatile bool rx_fault;

static uint8_t reply[RUNTIME_MAX_FRAME];
static volatile bool tx_active;
static uint32_t tx_started_ms;

static uint32_t lock_irq(void)
{
    const uint32_t mask = __get_PRIMASK();
    __disable_irq();
    return mask;
}

void RuntimeUart_Start(UART_HandleTypeDef *uart)
{
    RuntimeProtocol_SetUid(&identity, HAL_GetUIDw0(), HAL_GetUIDw1(), HAL_GetUIDw2());
    const uint32_t mask = lock_irq();
    port = uart;
    __HAL_UART_CLEAR_OREFLAG(port);
    identity.ready = HAL_UART_Receive_IT(port, &rx_byte, 1) == HAL_OK;
    rx_fault = !identity.ready;
    __set_PRIMASK(mask);
}

void HAL_UART_RxCpltCallback(UART_HandleTypeDef *uart)
{
    if (uart != port || rx_fault)
    {
        return;
    }
    const uint8_t next = (uint8_t)(rx_head + 1U);
    /* HAL can invoke RxCplt before ErrorCallback on a byte with line errors. */
    if (uart->ErrorCode != HAL_UART_ERROR_NONE || next == rx_tail)
    {
        rx_fault = true;
        return;
    }
    rx_ring[rx_head] = rx_byte;
    rx_ticks[rx_head] = HAL_GetTick();
    rx_head = next;
    rx_fault = HAL_UART_Receive_IT(port, &rx_byte, 1) != HAL_OK;
}

void HAL_UART_ErrorCallback(UART_HandleTypeDef *uart)
{
    if (uart == port)
    {
        rx_fault = true;
    }
}

void HAL_UART_TxCpltCallback(UART_HandleTypeDef *uart)
{
    if (uart == port)
    {
        tx_active = false;
    }
}

static void service_transport(void)
{
    const uint32_t mask = lock_irq();
    if (rx_fault)
    {
        /* Interrupt-only configuration. HAL abort has no wait without DMA. */
        HAL_UART_AbortReceive(port);
        __HAL_UART_CLEAR_OREFLAG(port);
        rx_tail = rx_head;
        RuntimeProtocol_Reset(&parser);
        identity.ready = HAL_UART_Receive_IT(port, &rx_byte, 1) == HAL_OK;
        rx_fault = !identity.ready;
    }
    if (tx_active && HAL_GetTick() - tx_started_ms >= TX_DEADLINE_MS)
    {
        HAL_UART_AbortTransmit(port);
        tx_active = false;
    }
    __set_PRIMASK(mask);
}

static bool take_byte(uint8_t *byte, uint32_t *tick)
{
    const uint32_t mask = lock_irq();
    const bool available = !rx_fault && rx_head != rx_tail;
    if (available)
    {
        *byte = rx_ring[rx_tail];
        *tick = rx_ticks[rx_tail];
        ++rx_tail;
    }
    else
    {
        *tick = HAL_GetTick();
    }
    __set_PRIMASK(mask);
    return available;
}

void RuntimeUart_Poll(void)
{
    service_transport();
    if (tx_active)
    {
        return;
    }
    for (unsigned i = 0; i < RX_POLL_BUDGET; ++i)
    {
        uint8_t byte;
        uint32_t tick;
        if (!take_byte(&byte, &tick))
        {
            RuntimeProtocol_Expire(&parser, tick);
            return;
        }
        const size_t length = RuntimeProtocol_Feed(&parser, &identity, byte, tick, reply);
        if (length != 0)
        {
            const uint32_t mask = lock_irq();
            if (!rx_fault)
            {
                tx_started_ms = HAL_GetTick();
                tx_active = HAL_UART_Transmit_IT(port, reply, (uint16_t)length) == HAL_OK;
            }
            __set_PRIMASK(mask);
            return;
        }
    }
}

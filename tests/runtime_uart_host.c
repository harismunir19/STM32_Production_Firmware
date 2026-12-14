#include "runtime_uart.h"
#include "runtime_protocol.h"

#include <assert.h>
#include <stdio.h>
#include <string.h>

static UART_HandleTypeDef uart;
static uint32_t tick;
static uint32_t irq_mask;
static bool in_irq;
static bool fail_arm = true;
static uint8_t *rx;
static const uint8_t *tx;
static uint16_t tx_size;
static unsigned rx_recoveries;
static unsigned tx_aborts;

uint32_t __get_PRIMASK(void) { return irq_mask; }
void __disable_irq(void) { irq_mask = 1; }
void __set_PRIMASK(uint32_t mask) { irq_mask = mask; }
uint32_t HAL_GetTick(void) { return tick; }
uint32_t HAL_GetUIDw0(void) { return 0x12345678; }
uint32_t HAL_GetUIDw1(void) { return 0x90ABCDEF; }
uint32_t HAL_GetUIDw2(void) { return 0x01020304; }

void TestUart_ClearErrors(UART_HandleTypeDef *handle)
{
    assert(handle == &uart && irq_mask);
    handle->ErrorCode = HAL_UART_ERROR_NONE;
}

HAL_StatusTypeDef HAL_UART_Receive_IT(UART_HandleTypeDef *handle, uint8_t *byte, uint16_t size)
{
    assert(handle == &uart && (in_irq || irq_mask) && size == 1 && rx == NULL);
    if (fail_arm)
    {
        fail_arm = false;
        return HAL_BUSY;
    }
    handle->ErrorCode = HAL_UART_ERROR_NONE;
    rx = byte;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_UART_Transmit_IT(UART_HandleTypeDef *handle, uint8_t *data, uint16_t size)
{
    assert(handle == &uart && irq_mask && !in_irq && tx == NULL);
    tx = data;
    tx_size = size;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_UART_AbortReceive(UART_HandleTypeDef *handle)
{
    assert(handle == &uart && irq_mask);
    rx = NULL;
    ++rx_recoveries;
    return HAL_OK;
}

HAL_StatusTypeDef HAL_UART_AbortTransmit(UART_HandleTypeDef *handle)
{
    assert(handle == &uart && irq_mask);
    tx = NULL;
    ++tx_aborts;
    return HAL_OK;
}

static void receive(uint8_t byte)
{
    assert(!irq_mask && rx != NULL);
    *rx = byte;
    rx = NULL;
    in_irq = true;
    HAL_UART_RxCpltCallback(&uart);
    in_irq = false;
}

static void receive_bytes(const uint8_t *data, size_t length)
{
    for (size_t i = 0; i < length; ++i)
    {
        receive(data[i]);
    }
}

static void complete_tx(void)
{
    assert(!irq_mask && tx != NULL);
    tx = NULL;
    in_irq = true;
    HAL_UART_TxCpltCallback(&uart);
    in_irq = false;
}

static void check_reply(const uint8_t *expected, size_t length)
{
    assert(tx != NULL && tx_size == length && memcmp(tx, expected, length) == 0);
}

static size_t parse_hex(const char *hex, uint8_t *buffer)
{
    const size_t length = strlen(hex) / 2;
    assert(strlen(hex) == length * 2 && length <= RUNTIME_MAX_FRAME);
    for (size_t i = 0; i < length; ++i)
    {
        unsigned byte;
        assert(sscanf(hex + 2 * i, "%2x", &byte) == 1);
        buffer[i] = (uint8_t)byte;
    }
    return length;
}

int main(int argc, char *argv[])
{
    assert(argc == 3);
    uint8_t request[RUNTIME_MAX_FRAME];
    uint8_t reply[RUNTIME_MAX_FRAME];
    const size_t request_size = parse_hex(argv[1], request);
    const size_t reply_size = parse_hex(argv[2], reply);

    RuntimeUart_Start(&uart);
    assert(rx == NULL);
    RuntimeUart_Poll();
    assert(rx != NULL && rx_recoveries == 1);

    receive_bytes(request, request_size / 2);
    RuntimeUart_Poll();
    assert(tx == NULL);
    ++tick;
    receive_bytes(request + request_size / 2, request_size - request_size / 2);
    RuntimeUart_Poll();
    check_reply(reply, reply_size);
    const uint8_t *active_buffer = tx;
    receive_bytes(request, request_size);
    RuntimeUart_Poll();
    check_reply(reply, reply_size);
    assert(tx == active_buffer);
    complete_tx();
    RuntimeUart_Poll();
    check_reply(reply, reply_size);
    complete_tx();

    /* HAL reports a line error after RxCplt. A damaged stream must be discarded. */
    receive_bytes(request, 9);
    RuntimeUart_Poll();
    uart.ErrorCode = 1;
    receive(request[9]);
    in_irq = true;
    HAL_UART_ErrorCallback(&uart);
    in_irq = false;
    assert(rx == NULL);
    RuntimeUart_Poll();
    assert(rx != NULL && rx_recoveries == 2 && tx == NULL);
    receive_bytes(request + 10, request_size - 10);
    RuntimeUart_Poll();
    assert(tx == NULL);

    /* Overrun IRQ can also end RX before a receive-complete callback. */
    receive_bytes(request, 12);
    RuntimeUart_Poll();
    rx = NULL;
    uart.ErrorCode = 8;
    in_irq = true;
    HAL_UART_ErrorCallback(&uart);
    in_irq = false;
    RuntimeUart_Poll();
    assert(rx != NULL && rx_recoveries == 3 && tx == NULL);

    /* Fill the ring before foreground work. Even the valid queued request is dropped. */
    receive_bytes(request, request_size);
    for (size_t i = request_size; i < 256; ++i)
    {
        receive(0);
    }
    assert(rx == NULL);
    RuntimeUart_Poll();
    assert(rx != NULL && rx_recoveries == 4 && tx == NULL);

    for (unsigned i = 0; i < 64; ++i)
    {
        receive(0);
    }
    tick = UINT32_MAX - 10;
    receive_bytes(request, request_size);
    RuntimeUart_Poll();
    assert(tx == NULL);
    RuntimeUart_Poll();
    check_reply(reply, reply_size);
    tick += 24;
    RuntimeUart_Poll();
    check_reply(reply, reply_size);
    ++tick;
    RuntimeUart_Poll();
    assert(tx == NULL && tx_aborts == 1);
    receive_bytes(request, request_size);
    RuntimeUart_Poll();
    check_reply(reply, reply_size);
    complete_tx();
    puts("HAL-stub scenarios passed: initial arm failure, fragmentation, queued TX, line error, "
         "overrun, overflow, work budget and TX deadline across tick wrap.");
    return 0;
}

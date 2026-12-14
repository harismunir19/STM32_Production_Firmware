#ifndef RUNTIME_UART_H
#define RUNTIME_UART_H

#include "stm32f1xx_hal.h"

/* These calls run in the application foreground after MX_USART2_UART_Init. */
void RuntimeUart_Start(UART_HandleTypeDef *uart);
void RuntimeUart_Poll(void);

#endif

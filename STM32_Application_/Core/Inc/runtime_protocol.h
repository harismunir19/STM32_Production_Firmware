#ifndef RUNTIME_PROTOCOL_H
#define RUNTIME_PROTOCOL_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>

enum
{
    RUNTIME_UID_BYTES = 12,
    RUNTIME_BUILD_BYTES = 16,
    RUNTIME_MAX_VERSION_BYTES = 32,
    RUNTIME_MAX_FRAME = 91,
    RUNTIME_RX_TIMEOUT_MS = 100
};

typedef struct
{
    uint8_t uid[RUNTIME_UID_BYTES];
    const char *version;
    uint8_t version_length;
    uint8_t build[RUNTIME_BUILD_BYTES];
    bool ready;
} RuntimeIdentity;

typedef struct
{
    uint8_t frame[RUNTIME_MAX_FRAME];
    uint8_t used;
    uint8_t expected;
    uint32_t started_ms;
} RuntimeParser;

void RuntimeProtocol_SetUid(RuntimeIdentity *identity, uint32_t word0,
                            uint32_t word1, uint32_t word2);
void RuntimeProtocol_Reset(RuntimeParser *parser);
void RuntimeProtocol_Expire(RuntimeParser *parser, uint32_t now_ms);

/* Returns the encoded reply length, or zero when no reply is due. */
size_t RuntimeProtocol_Feed(RuntimeParser *parser, const RuntimeIdentity *identity,
                            uint8_t byte, uint32_t now_ms,
                            uint8_t reply[RUNTIME_MAX_FRAME]);

#endif

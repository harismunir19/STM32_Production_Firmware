#include "runtime_protocol.h"

#include <string.h>

enum
{
    MAGIC_FIRST = 0x46,
    MAGIC_SECOND = 0x54,
    VERSION = 1,
    PING = 1,
    GET_RUNTIME_INFO = 2,
    REQUEST = 0x80,
    OK = 0,
    UNSUPPORTED_COMMAND = 1,
    UNSUPPORTED_VERSION = 2,
    INVALID_REQUEST = 3,
    BUSY = 4,
    VERSION_OFFSET = 2,
    COMMAND_OFFSET = 3,
    STATUS_OFFSET = 4,
    LENGTH_OFFSET = 5,
    CHALLENGE_OFFSET = 7,
    CHALLENGE_BYTES = 16,
    HEADER_BYTES = CHALLENGE_OFFSET + CHALLENGE_BYTES,
    CRC_BYTES = 4,
    MAX_PAYLOAD = 64
};

_Static_assert(RUNTIME_MAX_FRAME == HEADER_BYTES + MAX_PAYLOAD + CRC_BYTES,
               "Frame buffer must match protocol bounds");
_Static_assert(RUNTIME_UID_BYTES + 2 + RUNTIME_MAX_VERSION_BYTES +
               RUNTIME_BUILD_BYTES <= MAX_PAYLOAD, "Identity must fit in a frame");

static uint32_t crc32(const uint8_t *bytes, size_t length)
{
    uint32_t crc = UINT32_MAX;
    for (size_t i = 0; i < length; ++i)
    {
        crc ^= bytes[i];
        for (unsigned bit = 0; bit < 8; ++bit)
        {
            crc = (crc >> 1) ^ ((crc & 1U) ? UINT32_C(0xEDB88320) : 0U);
        }
    }
    return crc ^ UINT32_MAX;
}

void RuntimeProtocol_SetUid(RuntimeIdentity *identity, uint32_t word0,
                            uint32_t word1, uint32_t word2)
{
    const uint32_t words[] = {word2, word1, word0};
    for (size_t i = 0; i < 3; ++i)
    {
        for (size_t j = 0; j < 4; ++j)
        {
            identity->uid[4 * i + j] = (uint8_t)(words[i] >> (24 - 8 * j));
        }
    }
}

static bool identity_available(const RuntimeIdentity *identity)
{
    uint8_t any_set = 0;
    uint8_t all_set = UINT8_MAX;
    for (size_t i = 0; i < RUNTIME_UID_BYTES; ++i)
    {
        any_set |= identity->uid[i];
        all_set &= identity->uid[i];
    }
    return any_set != 0 && all_set != UINT8_MAX && identity->version != NULL &&
           identity->version_length > 0 &&
           identity->version_length <= RUNTIME_MAX_VERSION_BYTES;
}

static size_t respond(const uint8_t *request, const RuntimeIdentity *identity,
                      uint8_t *reply)
{
    const uint8_t command = request[COMMAND_OFFSET];
    uint8_t status = OK;
    uint8_t payload_length = 0;
    if (request[VERSION_OFFSET] != VERSION)
    {
        status = UNSUPPORTED_VERSION;
    }
    else if (command != PING && command != GET_RUNTIME_INFO)
    {
        status = UNSUPPORTED_COMMAND;
    }
    else if (request[LENGTH_OFFSET] != 0 || request[LENGTH_OFFSET + 1] != 0)
    {
        status = INVALID_REQUEST;
    }
    else if (command == GET_RUNTIME_INFO)
    {
        if (identity_available(identity))
        {
            uint8_t *payload = reply + HEADER_BYTES;
            memcpy(payload, identity->uid, RUNTIME_UID_BYTES);
            payload[RUNTIME_UID_BYTES] = identity->ready ? 1U : 0U;
            payload[RUNTIME_UID_BYTES + 1] = identity->version_length;
            memcpy(payload + RUNTIME_UID_BYTES + 2, identity->version, identity->version_length);
            payload_length = RUNTIME_UID_BYTES + 2 + identity->version_length;
            memcpy(payload + payload_length, identity->build, RUNTIME_BUILD_BYTES);
            payload_length += RUNTIME_BUILD_BYTES;
        }
        else
        {
            status = BUSY;
        }
    }

    reply[0] = MAGIC_FIRST;
    reply[1] = MAGIC_SECOND;
    reply[VERSION_OFFSET] = VERSION;
    reply[COMMAND_OFFSET] = command;
    reply[STATUS_OFFSET] = status;
    reply[LENGTH_OFFSET] = payload_length;
    reply[LENGTH_OFFSET + 1] = 0;
    memcpy(reply + CHALLENGE_OFFSET, request + CHALLENGE_OFFSET, CHALLENGE_BYTES);
    const size_t crc_offset = HEADER_BYTES + payload_length;
    const uint32_t crc = crc32(reply, crc_offset);
    for (size_t i = 0; i < CRC_BYTES; ++i)
    {
        reply[crc_offset + i] = (uint8_t)(crc >> (8 * i));
    }
    return crc_offset + CRC_BYTES;
}

void RuntimeProtocol_Reset(RuntimeParser *parser)
{
    parser->used = 0;
    parser->expected = 0;
}

void RuntimeProtocol_Expire(RuntimeParser *parser, uint32_t now_ms)
{
    if (parser->used != 0 && now_ms - parser->started_ms >= RUNTIME_RX_TIMEOUT_MS)
    {
        RuntimeProtocol_Reset(parser);
    }
}

size_t RuntimeProtocol_Feed(RuntimeParser *parser, const RuntimeIdentity *identity,
                            uint8_t byte, uint32_t now_ms,
                            uint8_t reply[RUNTIME_MAX_FRAME])
{
    RuntimeProtocol_Expire(parser, now_ms);
    if (parser->used == 1 && byte != MAGIC_SECOND)
    {
        RuntimeProtocol_Reset(parser);
    }
    if (parser->used == 0)
    {
        if (byte == MAGIC_FIRST)
        {
            parser->frame[parser->used++] = byte;
            parser->started_ms = now_ms;
        }
        return 0;
    }

    parser->frame[parser->used++] = byte;
    if (parser->used == CHALLENGE_OFFSET)
    {
        const uint16_t length = (uint16_t)parser->frame[LENGTH_OFFSET] |
                                ((uint16_t)parser->frame[LENGTH_OFFSET + 1] << 8);
        if (length > MAX_PAYLOAD)
        {
            RuntimeProtocol_Reset(parser);
            return 0;
        }
        parser->expected = HEADER_BYTES + length + CRC_BYTES;
    }
    if (parser->used != parser->expected)
    {
        return 0;
    }

    const size_t crc_offset = parser->used - CRC_BYTES;
    uint32_t supplied_crc = 0;
    for (size_t i = 0; i < CRC_BYTES; ++i)
    {
        supplied_crc |= (uint32_t)parser->frame[crc_offset + i] << (8 * i);
    }
    RuntimeProtocol_Reset(parser);
    if (parser->frame[STATUS_OFFSET] != REQUEST ||
        crc32(parser->frame, crc_offset) != supplied_crc)
    {
        return 0;
    }
    return respond(parser->frame, identity, reply);
}

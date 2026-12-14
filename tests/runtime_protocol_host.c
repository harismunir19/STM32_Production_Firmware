#include "runtime_protocol.h"

#include <inttypes.h>
#include <stdio.h>
#include <string.h>

int main(int argc, char *argv[])
{
    RuntimeIdentity identity = {.version = "1.1.0-dev", .version_length = 9, .ready = true};
    RuntimeParser parser = {0};
    uint8_t reply[RUNTIME_MAX_FRAME];
    RuntimeProtocol_SetUid(&identity, 0x12345678, 0x90ABCDEF, 0x01020304);
    for (size_t i = 0; i < sizeof identity.build; ++i)
    {
        identity.build[i] = (uint8_t)i;
    }
    if (argc == 2 && strcmp(argv[1], "initializing") == 0)
    {
        identity.ready = false;
    }
    else if (argc == 2 && strcmp(argv[1], "busy-zero") == 0)
    {
        RuntimeProtocol_SetUid(&identity, 0, 0, 0);
    }
    else if (argc == 2 && strcmp(argv[1], "busy-ff") == 0)
    {
        RuntimeProtocol_SetUid(&identity, UINT32_MAX, UINT32_MAX, UINT32_MAX);
    }
    else if (argc == 2 && strcmp(argv[1], "max-version") == 0)
    {
        identity.version = "A0123456789abcdefghijklmnopqrstuvwxyz";
        identity.version_length = RUNTIME_MAX_VERSION_BYTES;
    }

    uint32_t tick;
    char token[3];
    while (scanf("%" SCNu32 " %2s", &tick, token) == 2)
    {
        if (strcmp(token, "-") == 0)
        {
            RuntimeProtocol_Expire(&parser, tick);
            continue;
        }
        unsigned input;
        if (sscanf(token, "%x", &input) != 1)
        {
            return 1;
        }
        const size_t length = RuntimeProtocol_Feed(&parser, &identity, (uint8_t)input, tick, reply);
        if (length != 0)
        {
            for (size_t i = 0; i < length; ++i)
            {
                printf("%02x", (unsigned)reply[i]);
            }
            putchar('\n');
        }
    }
    return ferror(stdin) || ferror(stdout);
}

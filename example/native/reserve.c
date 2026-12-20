#include <stdbool.h>
#include <stdint.h>
#include <inttypes.h>
#include <stdio.h>

/* RULE-STOCK-001. Pure; no persistence, retries or concurrency claims. */
static bool reserve(uint32_t stock, uint32_t request, uint32_t *remaining) {
    if (stock > 16 || request == 0 || request > stock)
        return false;
    *remaining = stock - request;
    return true;
}

int main(void) {
    for (uint32_t stock = 0; stock <= 16; ++stock) {
        for (uint32_t request = 0; request <= 16; ++request) {
            uint32_t remaining;
            int rc;
            if (reserve(stock, request, &remaining))
                rc = printf("%" PRIu32 " %" PRIu32 " %" PRIu32 "\n", stock, request, remaining);
            else
                rc = printf("%" PRIu32 " %" PRIu32 " reject\n", stock, request);
            if (rc < 0) return 1;
        }
    }
    return fflush(stdout) == EOF ? 1 : 0;
}

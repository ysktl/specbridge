#include <stdbool.h>
#include <stdint.h>
#include <inttypes.h>
#include <stdio.h>
#include <string.h>

/* RULE-STOCK-001. Pure; no persistence, retries or concurrency claims. */
static bool reserve(uint32_t stock, uint32_t request, uint32_t *remaining) {
    if (stock > 16 || request == 0 || request > stock)
        return false;
    *remaining = stock - request;
    return true;
}

/* Canonical decimal (`0` or no leading zero) that fits uint32. Anything else is not an input. */
static bool parse_uint32(const char *token, uint32_t *value) {
    uint64_t n = 0;
    if (token[0] == '\0' || (token[0] == '0' && token[1] != '\0'))
        return false;
    for (const char *p = token; *p; ++p) {
        if (*p < '0' || *p > '9')
            return false;
        n = n * 10 + (uint64_t)(*p - '0');
        if (n > UINT32_MAX)
            return false;
    }
    *value = (uint32_t)n;
    return true;
}

static int grid(void) {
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
    return 0;
}

/* Cases protocol v1: each input line `ID STOCK REQUEST`, each output line `ID (remaining|reject|invalid)`.
 * `invalid` means the tokens are not uint32 inputs; it is not a business rejection. A line that is not
 * three space-separated fields is a protocol error (exit 2), and nothing after it is answered. */
static int cases(const char *path) {
    FILE *in = fopen(path, "r");
    char line[128];
    int status = 0;
    if (!in) return 2;
    while (fgets(line, sizeof line, in)) {
        char *end = strchr(line, '\n');
        char *id, *stock_token, *request_token, *rest;
        uint32_t stock, request, remaining;
        int rc;
        if (!end) { status = 2; break; }
        *end = '\0';
        id = line;
        stock_token = strchr(id, ' ');
        if (!stock_token) { status = 2; break; }
        *stock_token++ = '\0';
        request_token = strchr(stock_token, ' ');
        if (!request_token || *id == '\0') { status = 2; break; }
        *request_token++ = '\0';
        rest = strchr(request_token, ' ');
        if (rest) { status = 2; break; }
        if (!parse_uint32(stock_token, &stock) || !parse_uint32(request_token, &request))
            rc = printf("%s invalid\n", id);
        else if (reserve(stock, request, &remaining))
            rc = printf("%s %" PRIu32 "\n", id, remaining);
        else
            rc = printf("%s reject\n", id);
        if (rc < 0) { status = 1; break; }
    }
    if (status == 0 && ferror(in)) status = 1;
    fclose(in);
    return status;
}

int main(int argc, char **argv) {
    int status;
    if (argc == 1)
        status = grid();
    else if (argc == 3 && strcmp(argv[1], "cases") == 0)
        status = cases(argv[2]);
    else
        return 2;
    if (fflush(stdout) == EOF) return 1;
    return status;
}

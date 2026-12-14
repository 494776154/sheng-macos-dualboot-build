#include <stdint.h>
#include <stddef.h>

#define FD_BASE 0xa7100000ull
#define FD_SIZE 0x300000ull
#define MAX_IMAGE 0xc000000ull

struct Params {
    uint64_t magic, android, firmware, payload, size, end;
};

static uint32_t be32(const uint8_t *p)
{
    return (uint32_t)p[0] << 24 | (uint32_t)p[1] << 16 |
           (uint32_t)p[2] << 8 | p[3];
}

static void address(uint8_t *p, uint32_t n, uintptr_t v)
{
    while (n) {
        p[--n] = v & 255u;
        v >>= 8;
    }
}

static int name_is(const uint8_t *p, size_t n, const char *name)
{
    while (n && *name) {
        if (*p++ != (uint8_t)*name++) return 0;
        --n;
    }
    return n && *p == 0 && *name == 0;
}

static int intersects(uintptr_t a, uintptr_t end, uintptr_t b, uintptr_t bend)
{
    return a < bend && b < end;
}

uintptr_t PickerPrepare(uint8_t *fdt, uintptr_t base, const struct Params *p)
{
    if (!fdt || p->end > MAX_IMAGE || p->firmware >= p->payload ||
        p->payload - p->firmware != FD_SIZE || p->payload > p->end ||
        p->size > p->end - p->payload || p->size < 24 ||
        intersects(base, base + p->end, 0xa7000000ull, 0xa8000000ull)) return 0;

    if (be32(fdt) != 0xd00dfeed) return 0;
    uint32_t total = be32(fdt + 4), structure = be32(fdt + 8);
    uint32_t strings = be32(fdt + 12), strings_size = be32(fdt + 32);
    uint32_t structure_size = be32(fdt + 36);
    if (total < 40 || total > (8u << 20) || structure < 40 || strings < 40 ||
        structure > total || structure_size > total - structure ||
        strings > total || strings_size > total - strings ||
        intersects((uintptr_t)fdt, (uintptr_t)fdt + total, 0xa7000000ull, 0xa8000000ull)) return 0;

    uint32_t end = structure + structure_size, pos = structure;
    uint8_t *start_value = NULL, *end_value = NULL;
    uint32_t start_width = 0, end_width = 0;
    unsigned depth = 0, chosen = 0;
    while (end - pos >= 4) {
        uint32_t tag = be32(fdt + pos);
        pos += 4;
        if (tag == 1) {
            unsigned next = pos;
            while (next < end && fdt[next]) ++next;
            if (next == end) return 0;
            ++depth;
            if (depth == 2 && name_is(fdt + pos, next - pos + 1, "chosen")) chosen = depth;
            pos = (next + 4) & ~3u;
        } else if (tag == 2) {
            if (!depth) return 0;
            if (chosen == depth) {
                chosen = 0;
                break;
            }
            --depth;
        } else if (tag == 3) {
            if (end - pos < 8) return 0;
            uint32_t n = be32(fdt + pos), name = be32(fdt + pos + 4);
            pos += 8;
            if (n > end - pos || name >= strings_size) return 0;
            if (chosen && depth == chosen) {
                const uint8_t *key = fdt + strings + name;
                if (name_is(key, strings_size - name, "linux,initrd-start")) {
                    if (start_value) return 0;
                    start_value = fdt + pos;
                    start_width = n;
                } else if (name_is(key, strings_size - name, "linux,initrd-end")) {
                    if (end_value) return 0;
                    end_value = fdt + pos;
                    end_width = n;
                }
            }
            pos += (n + 3) & ~3u;
        } else if (tag == 9) {
            break;
        } else if (tag != 4) {
            return 0;
        }
        if (pos > end) return 0;
    }

    uintptr_t payload = base + p->payload, payload_end = payload + p->size;
    if (!start_value || !end_value || (start_width != 4 && start_width != 8) ||
        (end_width != 4 && end_width != 8) ||
        (start_width == 4 && payload > UINT32_MAX) ||
        (end_width == 4 && payload_end > UINT32_MAX)) return 0;

    address(start_value, start_width, payload);
    address(end_value, end_width, payload_end);
    return base + p->firmware;
}

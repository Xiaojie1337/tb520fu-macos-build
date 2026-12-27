/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * Included by the staged machine layer. HMAC-SHA256 is XNU's own early
 * provider. No user context gets any of the boot CPU's register values.
 */
#include <arm64/LapisPAuth.h>

extern const uint64_t lapis_el1_pac[15];

static void
lapis_pac_derive(uint64_t label, uint64_t identity, uint64_t *out)
{
    const uint64_t input[2]={label, identity};
    if (__improbable(lapis_el1_pac[14] != 1)) {
        panic("Lapis hardware entropy is unavailable");
    }
    cchmac(&ccsha256_ltc_di, 32, &lapis_el1_pac[10], sizeof(input), input, (unsigned char *)out);
}

void
lapis_pac_user_a(uint64_t region, uint64_t *result)
{
    lapis_pac_derive(1, region, result);
}

void
lapis_pac_prepare(struct lapis_pac_state *state, uint64_t region, uint64_t process)
{
    uint64_t generic[4];
    lapis_pac_user_a(region, state->jump);
    lapis_pac_derive(2, process, state->process);
    lapis_pac_derive(3, process, generic);
    memcpy(state->generic, generic, sizeof(state->generic));
    cc_clear(sizeof(generic), generic);
}

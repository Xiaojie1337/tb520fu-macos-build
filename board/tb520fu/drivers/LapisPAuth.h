/* SPDX-License-Identifier: BSD-2-Clause-Patent
 * TB520FU native AArch64 key domains. XNU supplies the inherited ROP and
 * dyld shared-region identifiers. Only the 80-byte hardware image lives in
 * this additional zone. No secret is taken from the disk image.
 */
#ifndef LAPIS_PAUTH_H
#define LAPIS_PAUTH_H
#include <corecrypto/cc.h>
#include <corecrypto/ccsha2.h>
#include <corecrypto/cchmac.h>

struct lapis_pac_state {
    uint64_t jump[4];       /* IA, DA: one domain per shared region */
    uint64_t process[4];    /* IB, DB: follows task ROP inheritance */
    uint64_t generic[2];    /* GA: separate label, also follows task ROP */
};
_Static_assert(sizeof(struct lapis_pac_state)==80, "Lapis architectural image");
void lapis_pac_user_a(uint64_t region, uint64_t *result);
void lapis_pac_prepare(struct lapis_pac_state *state, uint64_t region, uint64_t process);
#endif

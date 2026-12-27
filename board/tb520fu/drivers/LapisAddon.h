// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Upstream-Ref: UniXNU/UniXNU@0c1bac3d51a3009dca1708b15a5198f4b43d057a
// Single-entry NGPUADD2 subset for TB520FU PRC 1.5.10.186.
// The caller supplies its own zlib allocators and an unshared output buffer.
// No filename from the addon is ever used for a file operation.
#pragma once
#include <stdint.h>
#include <stddef.h>
#if defined(KERNEL)
#include <libkern/zlib.h>
#include <libkern/crypto/sha2.h>
#else
#include <zlib.h>
#include <openssl/evp.h>
#endif

enum { LAPIS_NVT_LENGTH=245760, LAPIS_NVT_PACK_LIMIT=262144 };
static inline uint64_t lapis_read_le64(const uint8_t *p)
{
    uint64_t v=0;
    for (unsigned i=0;i<8;++i) v|=(uint64_t)p[i]<<(8*i);
    return v;
}

static inline bool lapis_fw_digest(const uint8_t *bytes)
{
    static const uint8_t expected[32]={
        0xd9,0xdd,0x38,0xf8,0xb7,0xa7,0x2d,0xab,0x95,0x2e,0xab,0xd7,0x5d,0x91,0xae,0xc6,
        0x32,0x5a,0x7d,0xc9,0x1d,0xe8,0xa7,0xfb,0x1b,0x59,0x73,0xb5,0x7b,0x9b,0x82,0x8d
    };
    uint8_t digest[32];
#if defined(KERNEL)
    SHA256_CTX context;
    SHA256_Init(&context);
    SHA256_Update(&context,bytes,LAPIS_NVT_LENGTH);
    SHA256_Final(digest,&context);
#else
    unsigned int size=0;
    if (EVP_Digest(bytes,LAPIS_NVT_LENGTH,digest,&size,EVP_sha256(),nullptr)!=1 ||
        size!=sizeof(digest)) return false;
#endif
    return __builtin_memcmp(expected,digest,sizeof(expected))==0;
}

static inline bool lapis_load_touch_resource(const uint8_t *blob, uint64_t n,
    uint8_t *out, size_t room, alloc_func alloc, free_func release, voidpf ctx)
{
    static const char entry[]="EFI/UniXNU/firmware/Lapis/novatek_ts_tianma_fw.bin";
    const size_t head=48+((sizeof(entry)+7u)&~size_t(7));
    if (!blob || !out || room!=LAPIS_NVT_LENGTH || !alloc || !release ||
        n<=head || n>head+LAPIS_NVT_PACK_LIMIT) return false;
    if (__builtin_memcmp(blob,"NGPUADD2",8)!=0 || lapis_read_le64(blob+8)!=1 ||
        lapis_read_le64(blob+16)!=n ||
        lapis_read_le64(blob+24)!=(sizeof(entry)|(uint64_t(0644)<<32)) ||
        lapis_read_le64(blob+32)!=LAPIS_NVT_LENGTH ||
        __builtin_memcmp(blob+48,entry,sizeof(entry))!=0) return false;
    const uint64_t packed=lapis_read_le64(blob+40);
    if (!packed || packed>n-head || n-head-packed>=8 || (n&7u)) return false;
    for (size_t i=48+sizeof(entry);i<head;++i) if (blob[i]) return false;
    for (uint64_t i=head+packed;i<n;++i) if (blob[i]) return false;
    z_stream s={};
    s.zalloc=alloc;
    s.zfree=release;
    s.opaque=ctx;
    s.next_in=(Bytef *)(uintptr_t)(blob+head);
    s.avail_in=static_cast<uInt>(packed);
    s.next_out=out;
    s.avail_out=static_cast<uInt>(room);
    if (inflateInit(&s)!=Z_OK) return false;
    const int status=inflate(&s,Z_FINISH);
    const bool complete=status==Z_STREAM_END && s.total_in==packed && !s.avail_in &&
                        s.total_out==room && !s.avail_out;
    const int end=inflateEnd(&s);
    return complete && end==Z_OK && lapis_fw_digest(out);
}

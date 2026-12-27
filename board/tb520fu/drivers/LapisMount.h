// SPDX-License-Identifier: BSD-2-Clause-Patent
// Origin-Commit: 4c507c15b5932aa0f6319bbe3704688d684a1dbd
// Upstream-Ref: UniXNU/UniXNU@0c1bac3d51a3009dca1708b15a5198f4b43d057a
// Lapis install for the macOS 26C5035r APFS layout. Include only in kern_exec.c.
// This runs after the kernel's own root verification. All mounts invoke the
// normal syscall and retain the kernel, filesystem, MAC and entitlement checks.
#pragma once
#if !CONFIG_FIRMLINKS || !CONFIG_UNION_MOUNTS || !XNU_TARGET_OS_OSX
#error Lapis requires the macOS development VFS profile
#endif
#include "LapisVolumePins.h"

extern int native_verified_block_root_authorized(dev_t);
extern int native_verified_block_volume_device(const char *, dev_t *, char *, size_t);
extern int native_verified_block_manifest_sha384(dev_t, const char *, uint8_t *);
extern int native_ram_block_volume_seed(const char *, dev_t *, char *, size_t,
    uint64_t *, uint64_t *, uint8_t *);
extern unsigned native_ufs_store_gpt_check(void);
extern void IOSleep(unsigned int);

enum lapis_role { LAPIS_OS, LAPIS_SYSTEM, LAPIS_APP, LAPIS_DATA, LAPIS_COUNT };
#define LAPIS_DATA_PATH "/System/Volumes/Data"
#define LAPIS_APP_PATH "/System/Volumes/Preboot/Cryptexes/App"
#define LAPIS_PREBOOT_DIR "/private/var/ngpu/preboot"
#define LAPIS_PREBOOT_PATH "/System/Volumes/Preboot"
struct lapis_media {
	dev_t device;
	char path[64];
};
struct lapis_boot {
	proc_t process;
	user_addr_t scratch;
	vfs_context_t context;
	struct lapis_media media[LAPIS_COUNT];
	mount_t base;
	mount_t system;
	mount_t data;
	unsigned linked;
};

static bool
lapis_device_name(const char *path, size_t cap)
{
	if (cap < 7 || memcmp(path, "/dev/", 5) || !path[5]) {
		return false;
	}
	for (size_t i = 5; i < cap; ++i) {
		char c = path[i];
		if (!c) {
			return true;
		}
		if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'z') ||
		    (c >= 'A' && c <= 'Z') || c == '-' || c == '_')) {
			return false;
		}
	}
	return false;
}

/* Resolve again after mount. Never use a BSD path or an APFS UUID as proof
 * of ownership. On Data the second call checks the active persistent store. */
static __attribute__((noinline)) int
lapis_resolve(enum lapis_role role, struct lapis_media *volume)
{
	if (!volume) {
		return EINVAL;
	}
	*volume = (struct lapis_media){ .device = NODEV };
	if ((unsigned)role >= LAPIS_COUNT) {
		return EINVAL;
	}
	const char *uuid = lapis_volume_uuid[role];
	struct lapis_media m = { .device = NODEV };
	if (role == LAPIS_DATA) {
		uint64_t address = 0, length = 0;
		uint8_t seed[32] = {0};
		/* Check the live primary and backup tables even for a resumed store.
		 * Never retry an I/O failure as a late IOMedia publication. */
		if (native_ufs_store_gpt_check() != 0) {
			return EIO;
		}
		if (!native_ram_block_volume_seed(uuid, &m.device, m.path, sizeof(m.path),
		    &address, &length, seed)) {
			return ENODEV;
		}
		if (address || length != (UINT64_C(192) << 30) ||
		    memcmp(seed, lapis_seed_id, sizeof(seed))) {
			return EAUTH;
		}
	} else {
		uint8_t digest[48] = {0};
		if (!native_verified_block_volume_device(uuid, &m.device, m.path, sizeof(m.path))) {
			return ENODEV;
		}
		if (!native_verified_block_root_authorized(m.device) ||
		    !native_verified_block_manifest_sha384(m.device, uuid, digest) ||
		    memcmp(digest, lapis_envelope[role], sizeof(digest))) {
			return EAUTH;
		}
	}
	if (m.device == NODEV || !lapis_device_name(m.path, sizeof(m.path))) {
		return EINVAL;
	}
	*volume = m;
	return 0;
}

static int
lapis_confirm(struct lapis_boot *b, enum lapis_role role, vnode_t vp)
{
	if (!vp || !vnode_isvroot(vp) || !vnode_isdir(vp)) {
		return ENOTDIR;
	}
	mount_t mp = vnode_mount(vp);
	if (!mp || strcmp(vfs_statfs(mp)->f_fstypename, "apfs") ||
	    !!(vfs_flags(mp) & MNT_RDONLY) != (role != LAPIS_DATA) ||
	    !!(vfs_flags(mp) & MNT_UNION) != (role == LAPIS_SYSTEM)) {
		return EAUTH;
	}
	vnode_t node = vfs_devvp(mp);
	if (!node) {
		return ENODEV;
	}
	dev_t actual = vnode_specrdev(node);
	vnode_put(node);
	struct lapis_media now;
	int error = lapis_resolve(role, &now);
	if (error) {
		return error;
	}
	return (actual == now.device && actual == b->media[role].device &&
	       !strcmp(now.path, b->media[role].path)) ? 0 : EAUTH;
}

/* 26C5035r APFS user mount argument layout from the pinned UniXNU profile.
 * Scratch is the first process's existing, checked, single user page. */
static __attribute__((noinline)) int
lapis_mount_apfs(struct lapis_boot *b, enum lapis_role role, const char *point, int extra, vnode_t *root)
{
	uint64_t flags = role == LAPIS_DATA ? 0 : MNT_RDONLY;
	struct mount_args request = { .type = b->scratch + 0x100, .path = b->scratch + 0x120,
	    .flags = (int)flags | extra, .data = b->scratch + 0x200 };
	uint8_t payload[0x150] = {0};
	user64_addr_t spec = b->scratch + 0x160;
	uint16_t mode = 1;
	uint32_t anonymous_owner = 99;
	int32_t result = 0;
	const char *path = b->media[role].path;
	int error;
	*root = NULLVP;
	if (strlen(point) >= 0x40 || !lapis_device_name(path, 64)) {
		return EINVAL;
	}
	memcpy(payload, &spec, sizeof(spec));
	memcpy(payload + 8, &flags, sizeof(flags));
	memcpy(payload + 16, &mode, sizeof(mode));
	memcpy(payload + 0x144, &anonymous_owner, sizeof(anonymous_owner));
	memcpy(payload + 0x148, &anonymous_owner, sizeof(anonymous_owner));
	if ((error = copyout("apfs", request.type, 5)) ||
	    (error = copyout(point, request.path, strlen(point) + 1)) ||
	    (error = copyout(path, spec, strlen(path) + 1)) ||
	    (error = copyout(payload, request.data, sizeof(payload)))) {
		return error;
	}
	error = mount(b->process, &request, &result);
	if (!error) {
		error = vnode_lookup(point, VNODE_LOOKUP_NOFOLLOW_ANY, root, b->context);
	}
	if (!error) {
		error = lapis_confirm(b, role, *root);
	}
	return error;
}

static int
lapis_firmlink(struct lapis_boot *b, const char *src, const char *dst)
{
	vnode_t source = NULLVP, target = NULLVP, checked = NULLVP;
	int error = vnode_lookup(src, VNODE_LOOKUP_NOFOLLOW_ANY, &source, b->context);
	if (!error) {
		error = vnode_lookup(dst, VNODE_LOOKUP_NOFOLLOW_ANY, &target, b->context);
	}
	if (!error && (!vnode_isdir(source) || !vnode_isdir(target) ||
	    (vnode_mount(source) != b->base && vnode_mount(source) != b->system) ||
	    vnode_mount(target) != b->data || source == target)) {
		error = EXDEV;
	}
	if (!error) {
		error = vnode_setasfirmlink(source, target);
	}
	if (!error) {
		error = vnode_getfirmlink(source, &checked);
	}
	if (!error && checked != target) {
		error = EIO;
	}
	if (checked) {
		vnode_put(checked);
	}
	if (target) {
		vnode_put(target);
	}
	if (source) {
		vnode_put(source);
	}
	return error;
}

static __attribute__((noinline)) int
lapis_link_data(struct lapis_boot *b)
{
	vnode_t list = NULLVP;
	off_t size = 0;
	int resid = 0;
	const size_t expected = 689;
	char *buffer = NULL, *dst = NULL;
	bool linked_private = false;
	uint8_t digest[32];
	SHA256_CTX hash;
	int error = vnode_lookup("/usr/share/firmlinks", VNODE_LOOKUP_NOFOLLOW_ANY, &list, b->context);
	if (error) {
		return error;
	}
	if (vnode_vtype(list) != VREG || (vnode_mount(list) != b->base && vnode_mount(list) != b->system)) {
		error = EAUTH;
		goto done;
	}
	error = vnode_size(list, &size, b->context);
	if (error || size != (off_t)expected) {
		if (!error) {
			error = EINVAL;
		}
		goto done;
	}
	buffer = kalloc_data(expected + 1, Z_WAITOK | Z_ZERO);
	dst = kalloc_data(MAXPATHLEN, Z_WAITOK | Z_ZERO);
	if (!buffer || !dst) {
		error = ENOMEM;
		goto done;
	}
	error = vn_rdwr(UIO_READ, list, buffer, (int)expected, 0, UIO_SYSSPACE,
	    0, vfs_context_ucred(b->context), &resid, b->process);
	if (error || resid) {
		if (!error) {
			error = EIO;
		}
		goto done;
	}
	SHA256_Init(&hash);
	SHA256_Update(&hash, buffer, expected);
	SHA256_Final(digest, &hash);
	if (memcmp(digest, lapis_firmlink_id, sizeof(digest))) {
		error = EAUTH;
		goto done;
	}
	for (char *line = buffer, *next = NULL; line && *line; line = next) {
		next = strchr(line, '\n');
		if (next) {
			*next++ = 0;
		}
		char *relative = strchr(line, '\t');
		if (!relative || line[0] != '/') {
			error = EINVAL;
			break;
		}
		*relative++ = 0;
		if (!*relative || strcmp(line + 1, relative) || relative[0] == '/' ||
		    strlcpy(dst, LAPIS_DATA_PATH "/", MAXPATHLEN) >= MAXPATHLEN ||
		    strlcat(dst, relative, MAXPATHLEN) >= MAXPATHLEN) {
			error = EINVAL;
			break;
		}
		/* This production system ships no internal Apple directory. */
		if (!strcmp(line, "/AppleInternal")) {
			continue;
		}
		error = lapis_firmlink(b, line, dst);
		if (error) {
			break;
		}
		b->linked++;
		linked_private |= !strcmp(line, "/private");
	}
	if (!error && (!linked_private || b->linked != 18)) {
		error = ENOENT;
	}
done:
	if (buffer) {
		kfree_data(buffer, expected + 1);
	}
	if (dst) {
		kfree_data(dst, MAXPATHLEN);
	}
	vnode_put(list);
	return error;
}

static int
lapis_data_dir(struct lapis_boot *b, const char *path)
{
	struct mkdir_args request = { .path = b->scratch + 0x400, .mode = 0755 };
	int32_t result = 0;
	vnode_t vp = NULLVP;
	size_t len = strlen(path) + 1;
	/* Use a path rooted in the actual Data mount while preparing it. */
	if (len > MAXPATHLEN ||
	    strncmp(path, LAPIS_DATA_PATH "/private/var/", sizeof(LAPIS_DATA_PATH "/private/var/") - 1)) {
		return EINVAL;
	}
	int error = copyout(path, request.path, len);
	if (error) {
		return error;
	}
	error = mkdir(b->process, &request, &result);
	if (error && error != EEXIST) {
		return error;
	}
	error = vnode_lookup(path, VNODE_LOOKUP_NOFOLLOW_ANY, &vp, b->context);
	if (!error) {
		if (!vnode_isdir(vp) || vnode_mount(vp) != b->data) {
			error = EXDEV;
		}
		vnode_put(vp);
	}
	return error;
}

static int
lapis_bind(struct lapis_boot *b, const char *src, const char *dst, int flags)
{
	struct mount_args req = { .type = b->scratch + 0x100, .path = b->scratch + 0x120,
	    .flags = MNT_RDONLY | flags, .data = b->scratch + 0x200 };
	int32_t result = 0;
	vnode_t node = NULLVP;
	int error;
	if (strlen(dst) >= 0xe0 || strlen(src) >= 0x200) {
		return ENAMETOOLONG;
	}
	error = vnode_lookup(src, VNODE_LOOKUP_NOFOLLOW_ANY, &node, b->context);
	if (error) {
		return error;
	}
	bool valid = vnode_isdir(node) && vnode_mount(node) == (flags ? b->data : b->system);
	vnode_put(node);
	if (!valid) {
		return EXDEV;
	}
	if ((error = copyout("bindfs", req.type, 7)) ||
	    (error = copyout(dst, req.path, strlen(dst) + 1)) ||
	    (error = copyout(src, req.data, strlen(src) + 1))) {
		return error;
	}
	error = mount(b->process, &req, &result);
	if (error) {
		return error;
	}
	error = vnode_lookup(dst, VNODE_LOOKUP_NOFOLLOW_ANY, &node, b->context);
	if (error) {
		return error;
	}
	mount_t mp = vnode_mount(node);
	if (!vnode_isvroot(node) || !vnode_isdir(node) || !mp ||
	    strcmp(vfs_statfs(mp)->f_fstypename, "bindfs") || !(vfs_flags(mp) & MNT_RDONLY) ||
	    !!(vfs_flags(mp) & MNT_UNION) != !!flags) {
		error = EAUTH;
	}
	vnode_put(node);
	return error;
}

static int
lapis_lookup_file(struct lapis_boot *b, const char *path, mount_t expected)
{
	vnode_t node = NULLVP;
	int error = vnode_lookup(path, 0, &node, b->context);
	if (!error) {
		if (vnode_vtype(node) != VREG || !(vfs_flags(vnode_mount(node)) & MNT_RDONLY) ||
		    (expected && vnode_mount(node) != expected)) {
			error = EAUTH;
		}
		vnode_put(node);
	}
	return error;
}

static int
lapis_preboot(struct lapis_boot *b)
{
	static const char *const dirs[] = {
		LAPIS_DATA_PATH "/private/var/ngpu",
		LAPIS_DATA_PATH LAPIS_PREBOOT_DIR,
		LAPIS_DATA_PATH LAPIS_PREBOOT_DIR "/Cryptexes",
		LAPIS_DATA_PATH LAPIS_PREBOOT_DIR "/Cryptexes/OS",
		LAPIS_DATA_PATH LAPIS_PREBOOT_DIR "/Cryptexes/OS/System",
		LAPIS_DATA_PATH LAPIS_PREBOOT_DIR "/Cryptexes/OS/usr",
		LAPIS_DATA_PATH LAPIS_PREBOOT_DIR "/Cryptexes/App"
	};
	for (size_t i = 0; i < sizeof(dirs) / sizeof(dirs[0]); ++i) {
		int error = lapis_data_dir(b, dirs[i]);
		if (error) {
			return error;
		}
	}
	int error = lapis_bind(b, LAPIS_DATA_PATH LAPIS_PREBOOT_DIR, LAPIS_PREBOOT_PATH, MNT_UNION);
	if (!error) {
		error = lapis_bind(b, "/System", LAPIS_PREBOOT_PATH "/Cryptexes/OS/System", 0);
	}
	if (!error) {
		error = lapis_bind(b, "/usr", LAPIS_PREBOOT_PATH "/Cryptexes/OS/usr", 0);
	}
	if (!error) {
		error = lapis_lookup_file(b, "/System/Cryptexes/OS/System/Library/Frameworks/"
		    "JavaScriptCore.framework/Versions/A/Resources/Info.plist", NULL);
	}
	return error;
}

static __attribute__((noinline)) int
lapis_prepare_volumes(proc_t p, user_addr_t scratch)
{
	struct lapis_boot b = { .process = p, .scratch = scratch, .context = vfs_context_current() };
	vnode_t base = NULLVP, system = NULLVP, data = NULLVP, app = NULLVP;
	const char *stage = "init identity";
	int error = 0;
	unsigned waits = 0;
	/* Preflight the same Boolean entitlement required by bindfs_mount.
	 * Keep the independent syscall checks at every actual mount. */
	if (!p || p != initproc || p != current_proc() || proc_pid(p) != 1 ||
	    !b.context || vfs_context_proc(b.context) != p) {
		error = EPERM;
		goto done;
	}
	stage = "AMFI registration";
	if (!amfi || !amfi->OSEntitlements.queryEntitlementBooleanWithProc) {
		error = ENXIO;
		goto done;
	}
	stage = "bindfs authorization";
	if (!IOCurrentTaskHasEntitlement("com.apple.private.bindfs-allow")) {
		error = EPERM;
		goto done;
	}
	stage = "media";
	/* The APFS children of the other containers may publish after root.
	 * Share one finite wait across them and never retry a digest mismatch. */
	for (unsigned i = 0; i < LAPIS_COUNT; ++i) {
		for (;;) {
			error = lapis_resolve((enum lapis_role)i, &b.media[i]);
			if (error != ENODEV || waits == 100) {
				break;
			}
			++waits;
			IOSleep(50);
		}
		if (error) {
			printf("Lapis APFS: media %u error %d\n", i, error);
			goto done;
		}
		for (unsigned j = 0; j < i; ++j) {
			if (b.media[i].device == b.media[j].device || !strcmp(b.media[i].path, b.media[j].path)) {
				error = EAUTH;
				goto done;
			}
		}
	}
	stage = "root";
	error = vnode_lookup("/", 0, &base, b.context);
	if (!error) {
		error = lapis_confirm(&b, LAPIS_OS, base);
	}
	if (error) {
		goto done;
	}
	b.base = vnode_mount(base);
	if (base != rootvnode || !(vfs_flags(b.base) & MNT_ROOTFS)) {
		error = EAUTH;
		goto done;
	}
	stage = "SystemOS";
	error = lapis_mount_apfs(&b, LAPIS_SYSTEM, "/", MNT_UNION, &system);
	if (error) {
		goto done;
	}
	b.system = vnode_mount(system);
	if (b.system == b.base || system != rootvnode || vnode_mountedhere(base) != b.system) {
		error = EAUTH;
		goto done;
	}
	stage = "Data";
	error = lapis_mount_apfs(&b, LAPIS_DATA, LAPIS_DATA_PATH, 0, &data);
	if (error) {
		goto done;
	}
	b.data = vnode_mount(data);
	stage = "firmlinks";
	error = lapis_link_data(&b);
	if (error) {
		goto done;
	}
	stage = "Hardware";
	if ((error = lapis_data_dir(&b, LAPIS_DATA_PATH "/private/var/db/hardware-volume")) ||
	    (error = lapis_firmlink(&b, "/System/Volumes/Hardware", LAPIS_DATA_PATH "/private/var/db/hardware-volume"))) {
		goto done;
	}
	stage = "VM";
	if ((error = lapis_data_dir(&b, LAPIS_DATA_PATH "/private/var/vm")) ||
	    (error = lapis_firmlink(&b, "/System/Volumes/VM", LAPIS_DATA_PATH "/private/var/vm"))) {
		goto done;
	}
	stage = "Preboot";
	error = lapis_preboot(&b);
	if (error) {
		goto done;
	}
	stage = "App";
	error = lapis_mount_apfs(&b, LAPIS_APP, LAPIS_APP_PATH, MNT_DONTBROWSE, &app);
	if (!error) {
		error = lapis_lookup_file(&b, "/Applications/Safari.app/Contents/Info.plist", vnode_mount(app));
	}
	if (error) {
		goto done;
	}
	stage = "recheck";
	if ((error = lapis_confirm(&b, LAPIS_OS, base)) ||
	    (error = lapis_confirm(&b, LAPIS_SYSTEM, system)) ||
	    (error = lapis_confirm(&b, LAPIS_DATA, data)) ||
	    (error = lapis_confirm(&b, LAPIS_APP, app))) {
		goto done;
	}
	stage = "launchd";
	error = lapis_lookup_file(&b, "/sbin/launchd", b.base);
done:
	printf("Lapis APFS: %s, links %u, status %d\n", stage, b.linked, error);
	if (app) {
		vnode_put(app);
	}
	if (data) {
		vnode_put(data);
	}
	if (system) {
		vnode_put(system);
	}
	if (base) {
		vnode_put(base);
	}
	return error;
}

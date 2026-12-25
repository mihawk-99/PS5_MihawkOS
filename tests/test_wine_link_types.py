#!/usr/bin/env python3
# SPDX-License-Identifier: LGPL-2.1-or-later
"""Run patch 1055's if_get_physical, if_type_from_link, if_wireless_medium,
if_phys_medium and the off-Linux media connection state (whole in the patch's
hunks) against a model of getifaddrs and SIOCGIFMEDIA. The model lists what a
PS5 reports: eth0, wlan0 and wlan1 all IFT_ETHER with a 6-byte address, lo0
IFT_LOOP, each also with an AF_INET address listed first, and no media word
(the ioctl fails); and a macOS-style en1, IFT_ETHER whose media word is
802.11.

- The wired port is MIB_IF_TYPE_ETHERNET with NdisPhysicalMedium802_3 and its
  hardware address; it was MIB_IF_TYPE_OTHER with no address and an
  unspecified medium before the patch.
- An interface whose media word is 802.11, wlanN interfaces without a media
  word, and any IFT_IEEE80211 one, are IF_TYPE_IEEE80211 with
  NdisPhysicalMediumNative802_11; a media word that is not 802.11 wins over
  the name, and a name that is only wlan-like (wlanx, wlan0foo) stays
  Ethernet.
- Loopback is MIB_IF_TYPE_LOOPBACK with an unspecified medium, an unknown
  interface stays MIB_IF_TYPE_OTHER with no address, an address too long for
  IF_PHYSICAL_ADDRESS is dropped, and a getifaddrs failure fails the call.
- Off Linux, the medium is connected when a valid link status says active,
  else while the interface runs; NotMediaConnected follows the state."""
from pathlib import Path
import os
import re
import shlex
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parents[1]
PATCH = ROOT / "wine/patches/1055-nsiproxy-report-the-link-type-and-medium-of-bsd-interfaces.patch"
NDIS = "dlls/nsiproxy.sys/ndis.c"


def new_side(text, path):
    """The new side of every hunk that changes path, in order."""
    diff = text.split("diff --git a/" + path + " ", 1)[1].split("\ndiff --git ", 1)[0]
    lines = []
    for hunk in diff.split("\n@@")[1:]:
        lines += [x[1:] for x in hunk.splitlines()[1:] if x.startswith((" ", "+")) or x == ""]
    return "\n".join(lines)


def function(source, signature):
    """The definition that starts with signature, through its closing brace."""
    match = re.search(r"^" + re.escape(signature), source, re.M)
    assert match, signature
    end = source.index("\n{", match.start()) + 2
    depth = 1
    while depth:
        depth += (source[end] == "{") - (source[end] == "}")
        end += 1
    return source[match.start():end]


TEXT = PATCH.read_text()
SOURCE = new_side(TEXT, NDIS)
# The getifaddrs branch's functions; the hunks also show Linux's if_get_physical.
BSD = SOURCE[SOURCE.index("#elif defined (HAVE_GETIFADDRS) && defined (HAVE_NET_IF_DL_H)"):]
CODE = "\n\n".join(function(BSD, signature) for signature in (
    "static BOOL if_is_wlan_name(",
    "static IFTYPE if_type_from_link(",
    "static int if_wireless_medium(",
    "static NTSTATUS if_get_physical(",
    "static UINT if_phys_medium(",
))
# The getifaddrs branch comes before the sysctl one, so BSD hosts take it.
assert SOURCE.index("#elif defined (HAVE_GETIFADDRS) && defined (HAVE_NET_IF_DL_H)") < \
    SOURCE.index("#elif defined (HAVE_SYS_SYSCTL_H) && defined (HAVE_NET_IF_DL_H)")
# The static data reports the medium; the dynamic data, off Linux, the link.
assert "stat->phys_medium_type = if_phys_medium( entry->if_type );" in SOURCE
assert "stat->media_type = NdisMedium802_3;" in SOURCE
CONNECTED = re.search(r"#elif defined\(IFF_RUNNING\)\n(.*?)\n#else\n", SOURCE, re.S)
assert CONNECTED, "no IFF_RUNNING media state"
NOT_CONNECTED = "data->flags.not_media_conn = data->media_conn_state == MediaConnectStateDisconnected;"
assert NOT_CONNECTED in SOURCE
CONNECTED = CONNECTED.group(1) + "\n    " + NOT_CONNECTED

HARNESS = r'''
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

typedef unsigned int UINT, IFTYPE, NTSTATUS;
typedef int BOOL;
#define TRUE 1
#define FALSE 0
typedef unsigned char u_char, UCHAR;
typedef unsigned short USHORT;
#define STATUS_SUCCESS 0
#define STATUS_TOO_MANY_OPENED_FILES 0xc000011f
#define ARRAY_SIZE(a) (sizeof(a) / sizeof((a)[0]))
#define MIB_IF_TYPE_OTHER 1
#define MIB_IF_TYPE_ETHERNET 6
#define MIB_IF_TYPE_TOKENRING 9
#define MIB_IF_TYPE_FDDI 15
#define MIB_IF_TYPE_PPP 23
#define MIB_IF_TYPE_LOOPBACK 24
#define MIB_IF_TYPE_SLIP 28
#define IF_TYPE_IEEE80211 71
enum { NdisMedium802_3 = 0 };
enum { NdisPhysicalMediumUnspecified = 0, NdisPhysicalMediumNative802_11 = 9, NdisPhysicalMedium802_3 = 14 };
enum { MediaConnectStateUnknown, MediaConnectStateConnected, MediaConnectStateDisconnected };
enum { IfOperStatusUp = 1, IfOperStatusDown = 2, IfOperStatusUnknown = 4 };
/* FreeBSD's net/if_types.h. */
#define IFT_ETHER 0x6
#define IFT_ISO88024 0x8
#define IFT_ISO88025 0x9
#define IFT_FDDI 0xf
#define IFT_PPP 0x17
#define IFT_LOOP 0x18
#define IFT_SLIP 0x1c
#define IFT_IEEE80211 0x47
#define AF_INET 2
#define AF_LINK 18
#define IFF_RUNNING 0x40
#define PF_INET 2
#define SOCK_DGRAM 2
#define HAVE_NET_IF_DL_H 1
#define SIOCGIFMEDIA 1
/* FreeBSD's net/if_media.h. */
#define IFM_ETHER 0x20
#define IFM_IEEE80211 0x80
#define IFM_AVALID 1
#define IFM_ACTIVE 2

typedef struct { USHORT Length; UCHAR Address[32]; } IF_PHYSICAL_ADDRESS;
struct sockaddr { u_char sa_len, sa_family; char sa_data[14]; };
struct sockaddr_dl
{
    u_char sdl_len, sdl_family;
    unsigned short sdl_index;
    u_char sdl_type, sdl_nlen, sdl_alen, sdl_slen;
    char sdl_data[46];
};
#define LLADDR(s) ((char *)((s)->sdl_data + (s)->sdl_nlen))
struct ifaddrs { struct ifaddrs *ifa_next; char *ifa_name; struct sockaddr *ifa_addr; };

static struct ifaddrs *model;
static int fail, freed, sockets;
/* The media word each interface's driver reports, by name; -1 for none. */
static int media_of(const char *name)
{
    if (!strcmp(name, "en1")) return IFM_IEEE80211;
    if (!strcmp(name, "wlan2")) return IFM_ETHER;
    if (!strcmp(name, "wlan3")) return IFM_IEEE80211;
    return -1;
}
static int media_status = -1;
static int socket(int domain, int type, int protocol)
{
    assert(domain == PF_INET && type == SOCK_DGRAM && !protocol);
    sockets++;
    return 7;
}
static int close(int fd) { assert(fd == 7); sockets--; return 0; }
static BOOL if_get_media(int fd, const char *name, int *media, int *status)
{
    assert(fd == 7);
    if (media_status != -1) { *media = IFM_ETHER; *status = media_status; return TRUE; }
    if (media_of(name) == -1) return FALSE;
    *media = media_of(name);
    *status = 0;
    return TRUE;
}
static int getifaddrs(struct ifaddrs **list)
{
    if (fail) return -1;
    *list = model;
    return 0;
}
static void freeifaddrs(struct ifaddrs *list) { assert(list == model); freed++; }

/*CODE*/

#define COUNT 10
static struct sockaddr inet = { .sa_len = sizeof(struct sockaddr), .sa_family = AF_INET };
static struct sockaddr_dl links[COUNT];
static struct ifaddrs entries[2 * COUNT];

static void add(int i, const char *name, u_char type, u_char alen)
{
    struct sockaddr_dl *dl = &links[i];
    u_char k;

    dl->sdl_len = sizeof(*dl);
    dl->sdl_family = AF_LINK;
    dl->sdl_index = i + 1;
    dl->sdl_type = type;
    dl->sdl_nlen = strlen(name);
    dl->sdl_alen = alen;
    memcpy(dl->sdl_data, name, dl->sdl_nlen);
    for (k = 0; k < alen && dl->sdl_nlen + k < sizeof(dl->sdl_data); k++) LLADDR(dl)[k] = 0x80 + i * 16 + k;
    /* The interface's AF_INET address first, as a PS5 lists them for eth0. */
    entries[2 * i] = (struct ifaddrs){ &entries[2 * i + 1], (char *)name, &inet };
    entries[2 * i + 1] = (struct ifaddrs){ i + 1 < COUNT ? &entries[2 * i + 2] : NULL, (char *)name, (struct sockaddr *)dl };
}

static void check(const char *name, UINT type, USHORT length, int index, UINT medium)
{
    IF_PHYSICAL_ADDRESS addr;
    UINT got;
    USHORT k;

    memset(&addr, 0xcc, sizeof(addr));
    freed = 0;
    assert(if_get_physical(name, &got, &addr) == STATUS_SUCCESS);
    assert(freed == 1 && !sockets);
    if (got != type || addr.Length != length)
    {
        fprintf(stderr, "%s: type %u length %u, want type %u length %u\n", name, got, addr.Length, type, length);
        exit(1);
    }
    for (k = 0; k < length; k++) assert(addr.Address[k] == (UCHAR)(0x80 + index * 16 + k));
    for (k = length; k < sizeof(addr.Address); k++) assert(!addr.Address[k]);
    assert(if_phys_medium(got) == medium);
}

static UINT connected(int oper_status, short flags, int link_status)
{
    struct { int oper_status, media_conn_state; struct { int not_media_conn; } flags; }
        stub = { oper_status, -1, { -1 } }, *data = &stub;
    struct { short ifr_flags; } req = { flags };
    struct { char if_unix_name[16]; } eth0 = { "eth0" }, *entry = &eth0;
    int fd = 7;

    media_status = link_status;
    /*CONNECTED*/
    media_status = -1;
    assert(data->flags.not_media_conn == (data->media_conn_state == MediaConnectStateDisconnected));
    return data->media_conn_state;
}

int main(void)
{
    IF_PHYSICAL_ADDRESS addr;
    UINT type;

    add(0, "eth0", IFT_ETHER, 6);
    add(1, "lo0", IFT_LOOP, 0);
    add(2, "wlan0", IFT_ETHER, 6);
    add(3, "wlan1", IFT_ETHER, 6);
    add(4, "wlanx", IFT_ETHER, 6);
    add(5, "ath0", IFT_IEEE80211, 40);
    add(6, "en1", IFT_ETHER, 6);
    add(7, "wlan2", IFT_ETHER, 6);
    add(8, "wlan3", IFT_ETHER, 6);
    add(9, "wlan0foo", IFT_ETHER, 6);
    model = &entries[0];

    /* What a PS5 lists. */
    check("eth0", MIB_IF_TYPE_ETHERNET, 6, 0, NdisPhysicalMedium802_3);
    check("lo0", MIB_IF_TYPE_LOOPBACK, 0, 1, NdisPhysicalMediumUnspecified);
    check("wlan0", IF_TYPE_IEEE80211, 6, 2, NdisPhysicalMediumNative802_11);
    check("wlan1", IF_TYPE_IEEE80211, 6, 3, NdisPhysicalMediumNative802_11);
    /* Only wlanN is wireless; an IFT_IEEE80211 link is, whatever its name. Its
     * address is too long for IF_PHYSICAL_ADDRESS and is left out. */
    check("wlanx", MIB_IF_TYPE_ETHERNET, 6, 4, NdisPhysicalMedium802_3);
    check("ath0", IF_TYPE_IEEE80211, 0, 5, NdisPhysicalMediumNative802_11);
    check("wlan0foo", MIB_IF_TYPE_ETHERNET, 6, 9, NdisPhysicalMedium802_3);
    /* A media word decides when the driver reports one: macOS-style Wi-Fi on
     * an Ethernet link, and a wlanN whose medium is Ethernet. */
    check("en1", IF_TYPE_IEEE80211, 6, 6, NdisPhysicalMediumNative802_11);
    check("wlan2", MIB_IF_TYPE_ETHERNET, 6, 7, NdisPhysicalMedium802_3);
    check("wlan3", IF_TYPE_IEEE80211, 6, 8, NdisPhysicalMediumNative802_11);
    /* An interface getifaddrs doesn't list, or lists only by prefix. */
    check("eth", MIB_IF_TYPE_OTHER, 0, 0, NdisPhysicalMediumUnspecified);
    check("eth00", MIB_IF_TYPE_OTHER, 0, 0, NdisPhysicalMediumUnspecified);
    assert(if_type_from_link("ppp0", IFT_PPP, -1) == MIB_IF_TYPE_PPP);
    assert(if_type_from_link("x0", 0xf5, -1) == MIB_IF_TYPE_OTHER);
    assert(if_type_from_link("wlan", IFT_ETHER, -1) == MIB_IF_TYPE_ETHERNET);
    assert(if_type_from_link("lo0", IFT_LOOP, 1) == MIB_IF_TYPE_LOOPBACK);

    /* getifaddrs failing fails the call, with nothing filled in. */
    fail = 1;
    memset(&addr, 0xcc, sizeof(addr));
    assert(if_get_physical("eth0", &type, &addr) == STATUS_TOO_MANY_OPENED_FILES);
    assert(type == MIB_IF_TYPE_OTHER && addr.Length == 0);

    /* Without a media word (a PS5), the medium is connected while the
     * interface runs. */
    assert(connected(IfOperStatusUp, IFF_RUNNING | 1, -1) == MediaConnectStateConnected);
    assert(connected(IfOperStatusDown, 0, -1) == MediaConnectStateDisconnected);
    assert(connected(IfOperStatusUp, 1, -1) == MediaConnectStateDisconnected);
    assert(connected(IfOperStatusUnknown, IFF_RUNNING, -1) == MediaConnectStateUnknown);
    /* A valid link status wins over IFF_RUNNING; an invalid one doesn't. */
    assert(connected(IfOperStatusUp, IFF_RUNNING | 1, IFM_AVALID) == MediaConnectStateDisconnected);
    assert(connected(IfOperStatusUp, 1, IFM_AVALID | IFM_ACTIVE) == MediaConnectStateConnected);
    assert(connected(IfOperStatusUp, IFF_RUNNING | 1, 0) == MediaConnectStateConnected);

    puts("link types passed: Ethernet and 802.11 interfaces report their type, medium and address");
    return 0;
}
'''


def run():
    code = HARNESS.replace("/*CODE*/", CODE).replace("/*CONNECTED*/", CONNECTED)
    with tempfile.TemporaryDirectory() as directory:
        source_path, exe = Path(directory) / "link_types.c", Path(directory) / "link_types"
        source_path.write_text(code)
        command = shlex.split(os.environ.get("CC", "cc")) + shlex.split(os.environ.get("CFLAGS", "-O2"))
        command += ["-std=gnu11", "-Wall", "-Wno-unused-function", "-Wno-unused-variable"]
        subprocess.run(command + [str(source_path), "-o", str(exe)], check=True)
        subprocess.run([str(exe)], check=True)


run()

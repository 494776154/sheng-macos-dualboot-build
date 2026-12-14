#include <Uefi.h>
#include <stdint.h>
#include "BootResetCore.h"

EFI_STATUS EFIAPI HyperOsOnce(EFI_HANDLE Image, EFI_SYSTEM_TABLE *SystemTable)
{
    (void)Image;
    const struct br_arbiter arbiter = {
        (volatile uint32_t *)(UINTN)0x0c400000,
        (volatile uint32_t *)(UINTN)0x0c42d000,
        0
    };
    volatile uint32_t *observer = (volatile uint32_t *)(UINTN)0x0c440000;
    volatile uint32_t *channel = (volatile uint32_t *)(UINTN)0x0c500000;
    struct br_found normal, mailbox;
    uint8_t before, after;
    uint32_t verified;

    if (br_find(&arbiter, &normal) || normal.owner != arbiter.ee ||
        br_find_ppid(&arbiter, BR_SDAM2_PPID, &mailbox) || mailbox.owner != arbiter.ee) {
        return EFI_UNSUPPORTED;
    }
    if (br_set_reboot_reason(observer, channel, &arbiter, normal.apid, BR_REBOOT_NORMAL,
                             &before, &after) ||
        br_set_dualboot_magic(observer, channel, &arbiter, mailbox.apid,
                              BR_DUALBOOT_MAGIC, &verified)) {
        return EFI_DEVICE_ERROR;
    }

    __asm__ volatile("dsb sy" ::: "memory");
    SystemTable->RuntimeServices->ResetSystem(EfiResetCold, EFI_SUCCESS, 0, NULL);
    return EFI_DEVICE_ERROR;
}

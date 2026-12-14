/* SPDX-License-Identifier: MIT
 * Sheng SPMI mailbox read/consume sequence adapted from SharkyWoA
 * UEFI-sheng BootShim.Dualboot.S at e7e41eade8b81c1d2c8e67955d0651e403ba3429.
 * This shim lives after the stock Android Image and preserves its entry ABI.
 */
.section .text.entry,"ax"
.globl PickerEntry
PickerEntry:
    b       .Lstart
    .balign 8
Params:
    .ascii  "SHENGPK1"
    .quad   0  /* signed offset to stock Android entry */
    .quad   0  /* offset to firmware descriptor */
    .quad   0  /* offset to packed macOS FAT */
    .quad   0  /* packed macOS FAT size */
    .quad   0  /* 16-byte-aligned top of temporary stack */

.Lstart:
    movz    x4, #0x0c40, lsl #16
    ldr     w5, [x4]
    lsr     w5, w5, #28
    cmp     w5, #7
    b.ne    .Lmenu
    ldr     w6, [x4, #4]
    and     w6, w6, #0x7ff
    cbz     w6, .Lmenu
    cmp     w6, #1024
    b.hi    .Lmenu
    add     x7, x4, #0x2000
    ldr     x11, =0x0c42d000
    mov     w8, #0
.Lapid:
    ldr     w10, [x7, x8, lsl #2]
    ubfx    w10, w10, #8, #12
    cmp     w10, #0x085
    b.ne    .Lnext
    ldr     w10, [x11, x8, lsl #2]
    tst     w10, #7
    b.eq    .Lobserve
.Lnext:
    add     w8, w8, #1
    cmp     w8, w6
    b.lo    .Lapid
    b       .Lmenu

.Lobserve:
    ldr     x5, =0x0c440000
    add     x5, x5, x8, lsl #5
    ldr     w6, =0x08000703
    str     w6, [x5]
    dsb     sy
    movz    w7, #1, lsl #16
.Lread:
    ldr     w9, [x5, #8]
    tbnz    w9, #0, .Lread_done
    subs    w7, w7, #1
    b.ne    .Lread
    b       .Lmenu
.Lread_done:
    tst     w9, #0xe
    b.ne    .Lmenu
    ldr     w9, [x5, #0x18]
    ldr     w10, =0x594b4853
    cmp     w9, w10
    b.ne    .Lmenu
    ldr     x5, =0x0c500000
    add     x5, x5, x8, lsl #12
    str     wzr, [x5, #0x10]
    mov     w6, #0x0703
    str     w6, [x5]
    dsb     sy
    movz    w7, #1, lsl #16
.Lclear:
    ldr     w9, [x5, #8]
    tbnz    w9, #0, .Landroid
    subs    w7, w7, #1
    b.ne    .Lclear
.Landroid:
    adr     x12, PickerEntry
    adr     x13, Params
    ldr     x13, [x13, #8]
    add     x12, x12, x13
    br      x12

.Lmenu:
    mov     x19, x0
    mov     x20, x1
    mov     x21, x2
    mov     x22, x3
    mov     x23, sp
    adr     x24, PickerEntry
    adr     x25, Params
    ldr     x26, [x25, #40]
    add     x26, x24, x26
    mov     sp, x26
    mov     x1, x24
    mov     x2, x25
    bl      PickerPrepare
    mov     x16, x0
    mov     sp, x23
    mov     x0, x19
    mov     x1, x20
    mov     x2, x21
    mov     x3, x22
    cbz     x16, .Landroid

    /* Copy the 3 MiB FD, already checked disjoint by PickerPrepare. */
    ldr     x5, =0xa7100000
    mov     x4, #0x300000
    mov     x6, x5
.Lcopy:
    ldp     x7, x8, [x16], #16
    stp     x7, x8, [x6], #16
    subs    x4, x4, #16
    b.ne    .Lcopy
    dsb     sy
    mrs     x9, ctr_el0
    ubfx    x9, x9, #16, #4
    mov     x10, #4
    lsl     x9, x10, x9
    mov     x8, x5
.Lclean:
    dc      cvac, x8
    add     x8, x8, x9
    cmp     x8, x6
    b.lo    .Lclean
    ldr     w6, [x0, #4]     /* the DTB totalsize is big-endian */
    rev     w6, w6
    add     x6, x0, x6
    sub     x10, x9, #1
    bic     x8, x0, x10
.Lclean_fdt:
    dc      cvac, x8
    add     x8, x8, x9
    cmp     x8, x6
    b.lo    .Lclean_fdt
    dsb     sy
    ic      iallu
    dsb     sy
    isb
    br      x5
.ltorg

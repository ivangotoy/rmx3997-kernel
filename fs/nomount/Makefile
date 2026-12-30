# Keep baseline optimization, stack protector, FullLTO and strict CFI.
obj-$(CONFIG_NOMOUNT) += nomount.o
ccflags-y += -std=gnu11 -Wno-declaration-after-statement
# What NoMount's own Makefile detects, as it is in this 5.15 tree.
ccflags-y += -DNM_HAS_KSTAT_ATTRIBUTES -DNM_HAS_KSTAT_ATTRIBUTES_MASK -DNM_HAS_ITERATE

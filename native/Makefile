# Pure-Linux ARMv7 Native Daemons for XiaomoCamera (MT6737T)
# Build on-device inside Debian 11 armhf (with clang + lld) or via Android NDK / LLVM cross-compiler.
#
# Required Android bionic libraries (from device /system/lib/):
#   libc.so, libdl.so, libm.so

CC      ?= clang
LD      ?= ld.lld
SYS_LIB ?= /system/lib

CFLAGS  := -target armv7a-linux-androideabi24 -mfloat-abi=softfp -mfpu=neon \
           -O3 -fPIE -nostdinc -fno-builtin -Wno-incompatible-library-redeclaration
LDFLAGS := -pie -z noexecstack --dynamic-linker=/system/bin/linker --export-dynamic -e _start

.PHONY: all clean

all: xiaomo-camd mox_repart

xiaomo-camd: xiaomo-camd.c
	$(CC) $(CFLAGS) -c $< -o $@.o
	$(LD) $(LDFLAGS) $@.o $(SYS_LIB)/libc.so $(SYS_LIB)/libdl.so $(SYS_LIB)/libm.so -o $@
	rm -f $@.o

mox_repart: mox_repart.c
	$(CC) $(CFLAGS) -c $< -o $@.o
	$(LD) $(LDFLAGS) $@.o $(SYS_LIB)/libc.so -o $@
	rm -f $@.o

clean:
	rm -f xiaomo-camd xiaomo-camd.o mox_repart mox_repart.o

# Standalone host contract harness. Does not link or modify production runtime code.
B ?= build
CC ?= clang
CFLAGS ?= -O1 -g -Wall -Wextra -Werror -std=c11

.PHONY: donor-runtime-contract
donor-runtime-contract: $(B)/t_donor_runtime_mock
	$(B)/t_donor_runtime_mock

$(B)/t_donor_runtime_mock: t_donor_runtime_mock.c ../../../include/zn_donor_contract.h | $(B)
	$(CC) $(CFLAGS) -I../../../include -o $@ t_donor_runtime_mock.c

$(B):
	mkdir -p $(B)

# Developer entry points. valkeyduet itself needs no build: bin/valkeyduet is the whole tool.
#
#   make lint               syntax of the tool and the scripts; shellcheck if it is installed
#   make test               all failure scenarios (two Valkey containers on this machine)
#   make test T="t01 t02"   only these scenarios
#   make clean              remove what an interrupted test run left behind
#
# The runtime is Podman, or Docker where there is no Podman; VALKEYDUET_RUNTIME=docker forces Docker.

SHELL := /bin/bash
SCRIPTS := $(wildcard test/*.sh)

.PHONY: lint unit test clean

lint:
	python3 -m py_compile bin/valkeyduet test/probe.py
	@for f in $(SCRIPTS); do echo "bash -n $$f"; bash -n "$$f" || exit 1; done
	@if command -v shellcheck >/dev/null 2>&1; then \
	  echo "shellcheck -S warning $(SCRIPTS)"; shellcheck -S warning $(SCRIPTS); \
	elif [ -n "$(STRICT)" ]; then \
	  echo "shellcheck not found (STRICT is set)" >&2; exit 1; \
	else \
	  echo "shellcheck not found: skipped"; \
	fi

unit:
	python3 test/test_operations.py

test: unit
	test/scenarios.sh $(T)

# Only the rig's own containers (vd-a, vd-b and its helpers), volumes, networks and work directory.
clean:
	@. test/lib.sh && rig_clean && echo "removed the test containers, volumes and networks"
	rm -rf .work bin/__pycache__ test/__pycache__

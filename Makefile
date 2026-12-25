# Developer entry points. valkeyduet itself needs no build: bin/valkeyduet is the whole tool.
#
#   make lint               syntax of the tool and the scripts; shellcheck if it is installed
#   make test               all failure scenarios (two Valkey containers on this machine)
#   make test T="t01 t02"   only these scenarios
#   make compare            see which nodes accept writes after four commands and check Sentinel majority
#   make routing            run the load balancer examples; needs HAProxy, keepalived and Linux for all of it
#   make witness            automatic failover with a witness (two Valkey containers on this machine)
#   make witness-faults T="f1:20"   try to break that failover (Docker only; test/witness-faults.py --list)
#   make clean              list retained runs, then use make clean RUN=<run-id>
#
# The runtime is Podman, or Docker where there is no Podman; VALKEYDUET_RUNTIME=docker forces Docker.

SHELL := /bin/bash
SCRIPTS := $(wildcard test/*.sh)

.PHONY: lint unit test clean compare routing witness witness-faults

lint:
	python3 -m py_compile bin/valkeyduet bin/duetwitness test/probe.py test/balancer.py test/witness_client.py test/witness_model.py test/witness-faults.py test/witness_faults_inside.py
	@for f in $(SCRIPTS); do echo "bash -n $$f"; bash -n "$$f" || exit 1; done
	@if command -v shellcheck >/dev/null 2>&1; then \
	  echo "shellcheck -S warning $(SCRIPTS)"; shellcheck -S warning $(SCRIPTS); \
	elif [ -n "$(STRICT)" ]; then \
	  echo "shellcheck not found (STRICT is set)" >&2; exit 1; \
	else \
	  echo "shellcheck not found: skipped"; \
	fi

unit:
	python3 -B test/test_replay.py
	python3 -B test/test_write_limit.py
	python3 test/test_verify.py
	python3 test/test_operations.py
	python3 test/test_serve.py
	python3 -B test/test_routing_examples.py
	python3 test/test_promotion.py
	python3 test/test_session.py
	python3 test/test_start.py
	python3 test/test_sandbox.py
	python3 test/test_compare_roles.py
	python3 test/test_compare_sentinel.py
	python3 test/test_witness.py
	python3 test/test_witness_node.py
	python3 -B test/test_witness_faults.py
	python3 -B test/test_witness_model.py

compare:
	test/compare-roles.sh
	test/compare-sentinel.sh

routing:
	test/routing.sh $(PART)

test: unit
	test/scenarios.sh $(T)

witness:
	test/witness.sh $(T)

witness-faults:
	test/witness-faults.py $(T)

clean:
	python3 test/sandbox.py clean

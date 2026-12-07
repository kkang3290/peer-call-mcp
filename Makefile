PYTHON ?= python3
ROOT := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))

.PHONY: test

test:
	$(PYTHON) -I -W error::ResourceWarning -m unittest discover -s "$(ROOT)tests" -v

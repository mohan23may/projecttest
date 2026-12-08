# Delivery checks (section 11). `make validate` reproduces the deploy/infra/workflow checks of CI's deploy job;
# see scripts/validate-deploy.sh for the tools and optional inputs (CRD_DIR, KUBE_APISERVER, ...).
PYTHON ?= python3

.PHONY: validate validate-strict test-perf thin-slice

validate:
	PYTHON=$(PYTHON) scripts/validate-deploy.sh

validate-strict:
	STRICT=1 FETCH_CRDS=1 FETCH_UPSTREAM=1 PYTHON=$(PYTHON) scripts/validate-deploy.sh

test-perf:
	$(PYTHON) -m pytest -q perf/tests

# Needs API_URL and OPERATOR_KEY (and THIN_SLICE_TOKEN outside AUTH_MODE=mock).
thin-slice:
	PYTHON=$(PYTHON) scripts/thin-slice.sh

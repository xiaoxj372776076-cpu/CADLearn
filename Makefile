PYTHON ?= $(or $(wildcard .venv/bin/python),$(shell command -v python3.12 2>/dev/null),python3)
SITE_PYTHON ?= $(or $(shell command -v python3.12 2>/dev/null),python3)
BOOTSTRAP_PYTHON ?= python3.12
NODE ?= node
PORT ?= 8765
ATLAS_PORT ?= 8877
export PYTHONPATH := $(CURDIR)/src
export MPLCONFIGDIR := $(CURDIR)/.local/matplotlib

.NOTPARALLEL:
.PHONY: help setup doctor site-prepare site-check snapshot-refresh clone-check serve test inspect run report check experiment preview atlas atlas-new assets-check atlas-preview atlas-start atlas-status atlas-stop assembly-motion assembly-videos assembly-check assembly-sequences assembly-sequences-check assembly-sequences-ui-check assembly-sequences-viewer-check author-manuals-check assembly-catalog assembly-catalog-check assembly-catalog-ui-check step-audit public-check

help:
	@printf '%s\n' 'Website: make serve | atlas-start | atlas-status | atlas-stop | site-check | clone-check' 'Public scope: make public-check' 'Source trajectories: make assembly-sequences | assembly-sequences-check | author-manuals-check' 'Research: make setup | doctor | test | check | atlas | assets-check | assembly-videos | assembly-check' 'Snapshot: make snapshot-refresh (only after intentional, verified changes).'

setup:
	$(BOOTSTRAP_PYTHON) -m venv .venv
	.venv/bin/python -m pip install --disable-pip-version-check -r requirements.txt
	.venv/bin/python -m pip install --disable-pip-version-check --no-deps -e .

doctor:
	$(PYTHON) -B tools/doctor.py --profile rebuild

site-prepare:
	$(SITE_PYTHON) -B tools/prepare_site.py

site-check: site-prepare
	$(SITE_PYTHON) -B tools/doctor.py --profile site
	$(SITE_PYTHON) -B tools/check_repository.py

snapshot-refresh: site-prepare
	$(SITE_PYTHON) -B tools/check_repository.py --refresh

public-check:
	$(SITE_PYTHON) -B tools/export_public.py --audit

clone-check:
	$(SITE_PYTHON) -B tools/verify_clean_clone.py

serve: site-check
	$(SITE_PYTHON) -B tools/serve_cad_atlas.py serve --port $(ATLAS_PORT)

test:
	$(PYTHON) -B -m unittest discover -s tests -v
	$(PYTHON) -B -m unittest discover -s experiments/step-recovery-10/tests -v

inspect:
	$(PYTHON) -B -m cadlearn inspect --output experiments/step-recovery-10/evidence/input-inspection.json

run:
	$(PYTHON) -B -m cadlearn run --surface-samples 128 --timeout 240

report:
	$(PYTHON) -B -m cadlearn report

check:
	$(PYTHON) -B -m cadlearn check

experiment: inspect test run report check

preview: site-check
	$(SITE_PYTHON) -B tools/serve_cad_atlas.py serve --port $(PORT)

atlas:
	$(PYTHON) -B tools/build_cad_atlas.py

atlas-new:
	$(PYTHON) -B tools/build_cad_atlas.py --new-only

assets-check:
	$(PYTHON) -B tools/check_cad_atlas.py

atlas-preview: site-check
	$(SITE_PYTHON) -B tools/serve_cad_atlas.py serve --port $(PORT)

atlas-start: site-check
	$(SITE_PYTHON) -B tools/serve_cad_atlas.py start --port $(ATLAS_PORT)

atlas-status:
	$(SITE_PYTHON) -B tools/serve_cad_atlas.py status

atlas-stop:
	$(SITE_PYTHON) -B tools/serve_cad_atlas.py stop

assembly-motion:
	$(PYTHON) -B tools/build_assembly_motion.py

assembly-videos:
	$(PYTHON) -B tools/build_assembly_motion.py --videos

assembly-check:
	$(PYTHON) -B tools/check_assembly_motion.py

assembly-sequences:
	$(SITE_PYTHON) -B tools/build_assembly_sequences.py --minimum 500 --progress --measure-resources

assembly-sequences-check:
	$(SITE_PYTHON) -B tools/build_assembly_sequences.py --check --minimum 500 --progress --measure-resources

assembly-sequences-ui-check:
	$(NODE) --check web/assembly-sequences.js
	$(NODE) --test tests/sequence_viewer_controls.test.cjs tests/sequence_viewer_audit.test.cjs

assembly-sequences-viewer-check:
	$(NODE) --expose-gc tools/audit_sequence_viewer.cjs

author-manuals-check:
	$(SITE_PYTHON) -B tools/check_ikea_evidence.py

assembly-catalog:
	$(SITE_PYTHON) -B tools/build_assembly_catalog.py

assembly-catalog-check:
	$(SITE_PYTHON) -B tools/build_assembly_catalog.py --check

assembly-catalog-ui-check:
	$(NODE) --check web/assembly-catalog.js
	$(NODE) --test tests/assembly_catalog.test.cjs

step-audit:
	$(PYTHON) -B tools/audit_gallery_step.py --jobs 3 --timeout 180

.PHONY: help install synthetic run-synthetic run-openstack run-bgl ui test clean docker-build docker-pipeline docker-ui

PY ?= python
DATA ?= data/raw
OUT ?= data/processed

help:
	@echo "LogPulse"
	@echo "  make install         install python dependencies"
	@echo "  make fetch           download OpenStack + BGL from loghub"
	@echo "  make synthetic       generate logs with a planted failure (no download)"
	@echo "  make run-synthetic   full pipeline on the synthetic logs"
	@echo "  make run-openstack   full pipeline on real OpenStack logs"
	@echo "  make run-bgl         full pipeline on real BGL logs (500k line subset)"
	@echo "  make ui              streamlit dashboard"
	@echo "  make test            contract + parser tests"
	@echo "  make docker-build / docker-pipeline / docker-ui"

install:
	$(PY) -m pip install -r requirements.txt

fetch:
	bash scripts/download_data.sh $(DATA)

synthetic:
	$(PY) scripts/make_synthetic.py --out $(DATA)/synthetic

run-synthetic:
	$(PY) scripts/run_pipeline.py --dataset openstack \
		--logs $(DATA)/synthetic/openstack_synthetic.log \
		--labels $(DATA)/synthetic/anomaly_labels.txt \
		--out $(OUT)/synthetic --window 1min -v

run-openstack:
	$(PY) scripts/run_pipeline.py --dataset openstack \
		--logs '$(DATA)/OpenStack/*.log' \
		--labels $(DATA)/OpenStack/anomaly_labels.txt \
		--out $(OUT)/openstack --window 1min -v

run-bgl:
	$(PY) scripts/run_pipeline.py --dataset bgl \
		--logs $(DATA)/BGL/BGL.log --limit 500000 \
		--out $(OUT)/bgl --window 5min -v

ui:
	streamlit run ui/app.py

test:
	$(PY) -m pytest tests/ -q

clean:
	rm -rf $(OUT) .pytest_cache
	find . -name __pycache__ -type d -exec rm -rf {} +

docker-build:
	docker compose build

docker-pipeline:
	docker compose run --rm pipeline

docker-ui:
	docker compose up ui

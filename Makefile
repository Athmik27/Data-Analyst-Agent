.PHONY: install test eval eval-compare serve ui mcp demo docker-up clean

install:
	pip install -e ".[all]"

test:
	python -m pytest -q

eval:
	python -m evals.run_evals --min-accuracy 0.9 --min-grounded 0.95

eval-compare:
	python -m evals.run_evals --compare

serve:
	dab serve --port 8000

ui:
	streamlit run ui/app.py

mcp:
	dab mcp

demo:
	dab init-db
	dab ask "Why did revenue drop in Q3?"

docker-up:
	docker compose up --build

clean:
	rm -rf var evals/results .pytest_cache build *.egg-info

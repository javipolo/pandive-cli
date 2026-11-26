IMAGE ?= pandive-cli
TAG   ?= latest
BINDIR ?= $(HOME)/.local/bin
CONFDIR ?= $(or $(XDG_CONFIG_HOME),$(HOME)/.config)/pandive-cli

.DEFAULT_GOAL := help

.PHONY: help build install config completion lint test hooks clean

help: ## Show this help
	@grep -E '^[a-zA-Z_-]+:.*?## ' $(MAKEFILE_LIST) | \
		awk 'BEGIN{FS=":.*?## "}{printf "  \033[36m%-10s\033[0m %s\n", $$1, $$2}'

build: ## Build the container image with podman
	podman build -t $(IMAGE):$(TAG) .

install: build ## Build, then install the pandive-cli wrapper (+ pdive link) on PATH
	install -D -m 0755 pandive-cli $(BINDIR)/pandive-cli
	ln -sf pandive-cli $(BINDIR)/pdive
	@echo "installed $(BINDIR)/pandive-cli and $(BINDIR)/pdive (ensure $(BINDIR) is on your PATH)"

config: ## Install the example config to ~/.config/pandive-cli (won't overwrite)
	@mkdir -p $(CONFDIR)
	@if [ -f $(CONFDIR)/config ]; then \
		echo "exists, not overwriting: $(CONFDIR)/config"; \
	else \
		install -m 0600 config.example $(CONFDIR)/config; \
		echo "wrote $(CONFDIR)/config — edit it with your paths"; \
	fi

completion: ## Regenerate completions/pandive-cli.bash from the CLI parser
	python -m pandive.cli completion bash > completions/pandive-cli.bash
	@echo "wrote completions/pandive-cli.bash"

lint: ## Lint the codebase with ruff (config in pyproject.toml)
	ruff check .

test: ## Run the test suite with pytest
	python -m pytest

hooks: ## Enable the project git hooks (.githooks) — regenerates completion on commit
	chmod +x .githooks/*
	git config core.hooksPath .githooks
	@echo "git hooks enabled (core.hooksPath=.githooks)"

clean: ## Remove the container image
	-podman rmi $(IMAGE):$(TAG)

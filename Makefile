.PHONY: all install format format-check analyze test test-ci fix upgrade clean goredirects projects sitemap

DOMAIN := bramp.net
EXTERNAL_REPOS_DIR := external
REPOS_FILE := $(EXTERNAL_REPOS_DIR)/repos.txt
OUT_DIR := public
GOREDIRECTS_BIN := bin/goredirects

all: $(OUT_DIR) projects sitemap goredirects

install:
	@true

format:
	@true

format-check:
	python3 scripts/validate_repo.py --format-check

analyze:
	python3 scripts/validate_repo.py --analyze

$(OUT_DIR): index.html robots.txt keybase.txt BingSiteAuth.xml favicon.ico
	mkdir -p $(OUT_DIR)/.well-known
	cp index.html robots.txt keybase.txt BingSiteAuth.xml favicon.ico $(OUT_DIR)/
	cp keybase.txt $(OUT_DIR)/.well-known/keybase.txt

projects: $(OUT_DIR) sites.json $(REPOS_FILE) scripts/generate_projects_page.py
	python3 scripts/generate_projects_page.py --sites sites.json --repos $(REPOS_FILE) --output $(OUT_DIR)/projects/index.html

sitemap: $(OUT_DIR) sites.json scripts/generate_sitemap.py
	python3 scripts/generate_sitemap.py --sites sites.json --output $(OUT_DIR)/sitemap.xml --projects-output $(OUT_DIR)/sitemap-projects.xml

goredirects: $(OUT_DIR)
	@mkdir -p $(EXTERNAL_REPOS_DIR) bin
	@while read -r url dir; do \
		case "$$url" in \#*|"") continue ;; esac; \
		if [ -z "$$dir" ]; then dir=$$(basename "$$url" .git); fi; \
		if [ ! -d "$(EXTERNAL_REPOS_DIR)/$$dir" ]; then \
			GIT_TERMINAL_PROMPT=0 git clone --depth 1 --no-tags --single-branch "$$url" "$(EXTERNAL_REPOS_DIR)/$$dir"; \
		fi; \
	done < $(REPOS_FILE)
	cd $(EXTERNAL_REPOS_DIR)/goredirects && go build -o ../../$(GOREDIRECTS_BIN) .
	./$(GOREDIRECTS_BIN) $(DOMAIN) $(EXTERNAL_REPOS_DIR) $(OUT_DIR)

test:
	python3 scripts/test_urls.py --sites sites.json --repos $(REPOS_FILE)

test-ci: format-check analyze projects sitemap
	python3 scripts/validate_repo.py --check-output $(OUT_DIR)

fix: format

upgrade:
	@echo "Workflow action SHAs in .github/workflows are updated weekly by Dependabot."

clean:
	rm -rf $(OUT_DIR) bin
	find $(EXTERNAL_REPOS_DIR) -mindepth 1 -maxdepth 1 -type d -exec rm -rf {} +

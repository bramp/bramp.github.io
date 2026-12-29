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
	@python3 -c "import pathlib, sys; exts={'.md','.json','.py','.yml','.yaml','.html','.txt'}; skip={'.git','public','external','bin'}; bad=[str(p) for p in sorted(pathlib.Path('.').rglob('*')) if p.is_file() and not skip.intersection(p.parts) and p.suffix in exts and b'\r\n' in p.read_bytes()]; sys.exit('CRLF line endings in: ' + ', '.join(bad) if bad else 0)"

analyze:
	python3 -c "import json, pathlib; json.loads(pathlib.Path('sites.json').read_text(encoding='utf-8'))"
	python3 -m py_compile scripts/*.py
	@python3 -c "import pathlib, re, sys; pin=re.compile(r'uses:\s+[^\s@]+@[0-9a-f]{40}\s+#\s*v\S+'); ev=chr(36)+'{{ github.event.'; errs=[]; [errs.append(f'{wf}: missing top-level permissions: contents: read') for wf in sorted(pathlib.Path('.github/workflows').glob('*.yml')) if not re.search(r'^permissions:\s*\n\s+contents:\s*read\b', wf.read_text(encoding='utf-8'), re.M)]; [errs.append(f'{wf}: job {jb[0]} missing timeout-minutes') for wf in sorted(pathlib.Path('.github/workflows').glob('*.yml')) for t in [wf.read_text(encoding='utf-8')] if 'jobs:' in t for parts in [re.split(r'(?m)^  ([a-zA-Z0-9_-]+):\s*'+chr(36), t.split('jobs:',1)[1])] for jb in zip(parts[1::2], parts[2::2]) if 'timeout-minutes:' not in jb[1] and not re.search(r'(?m)^    uses:\s*\./', jb[1])]; [errs.append(f'{wf}:{i}: action not SHA-pinned -> {s}') for wf in sorted(pathlib.Path('.github/workflows').glob('*.yml')) for i,ln in enumerate(wf.read_text(encoding='utf-8').splitlines(),1) for s in [ln.strip()] if (s.startswith('uses:') or s.startswith('- uses:')) and not re.search(r'uses:\s*\./', s) and not pin.search(ln)]; [errs.append(f'{wf}:{i}: untrusted github.event interpolation in run:') for wf in sorted(pathlib.Path('.github/workflows').glob('*.yml')) for lines in [wf.read_text(encoding='utf-8').splitlines()] for i,ln in enumerate(lines,1) if ev in ln and (re.match(r'^\s*run:\s*', ln) or any(re.match(r'^\s*run:\s*', lines[j]) and (len(ln)-len(ln.lstrip()) > len(lines[j])-len(lines[j].lstrip())) and all(not lines[k].strip() or (len(lines[k])-len(lines[k].lstrip()) > len(lines[j])-len(lines[j].lstrip())) for k in range(j+1,i)) for j in range(i-1)))]; sys.exit('\n'.join(errs) if errs else 0)"

$(OUT_DIR): index.html robots.txt keybase.txt BingSiteAuth.xml favicon.ico
	mkdir -p $(OUT_DIR)/.well-known
	cp index.html robots.txt keybase.txt BingSiteAuth.xml favicon.ico $(OUT_DIR)/
	cp keybase.txt $(OUT_DIR)/.well-known/keybase.txt

projects: $(OUT_DIR) sites.json $(REPOS_FILE) scripts/generate_projects_page.py
	python3 scripts/generate_projects_page.py --sites sites.json --repos $(REPOS_FILE) --output $(OUT_DIR)/projects/index.html

sitemap: $(OUT_DIR) sites.json scripts/generate_sitemap.py
	python3 scripts/generate_sitemap.py --sites sites.json --output $(OUT_DIR)/sitemap.xml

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
	@python3 -c "import pathlib, xml.etree.ElementTree as ET; proj=pathlib.Path('$(OUT_DIR)/projects/index.html'); sm=pathlib.Path('$(OUT_DIR)/sitemap.xml'); assert proj.is_file() and proj.stat().st_size > 0, 'missing projects/index.html'; root=ET.parse(sm).getroot(); print(f'CI check OK: {proj} and {sm} ({len(root)} URLs)')"

fix: format

upgrade:
	@echo "Workflow action SHAs in .github/workflows are updated weekly by Dependabot."

clean:
	rm -rf $(OUT_DIR) bin
	find $(EXTERNAL_REPOS_DIR) -mindepth 1 -maxdepth 1 -type d -exec rm -rf {} +

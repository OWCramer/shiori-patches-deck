# Shiori Patches for Steam Deck.
#   make            build the frontend
#   make test       backend tests (any machine with Python 3 and OpenSSL)
#   make zip        out/Shiori Patches.zip, the layout Decky's "Install from ZIP" takes
#   make deploy     copy to the Deck over SSH and restart Decky (DECK=deck@steamdeck.local)
NAME   := Shiori Patches
FOLDER := shiori-patches
DECK   ?= deck@steamdeck.local
FILES  := dist main.py plugin.json package.json py_modules LICENSE README.md

.PHONY: all test zip deploy clean
all:
	pnpm install --frozen-lockfile
	pnpm build

test:
	python3 -m unittest discover tests

zip: all
	rm -rf out && mkdir -p "out/$(FOLDER)"
	cp -R $(FILES) "out/$(FOLDER)/"
	[ -d bin ] && cp -R bin "out/$(FOLDER)/" || true
	find out -name __pycache__ -prune -exec rm -rf {} +
	find out -name '*.map' -delete
	cd out && zip -qr "$(NAME).zip" "$(FOLDER)"

deploy: zip
	ssh $(DECK) 'mkdir -p ~/shiori-patches-staging'
	rsync -a --delete "out/$(FOLDER)/" $(DECK):~/shiori-patches-staging/
	ssh -t $(DECK) 'sudo rm -rf ~/homebrew/plugins/$(FOLDER) && sudo cp -R ~/shiori-patches-staging ~/homebrew/plugins/$(FOLDER) && sudo systemctl restart plugin_loader'

clean:
	rm -rf dist out

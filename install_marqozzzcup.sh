#!/bin/sh
# MarqozzzCUP - instalator wtyczki dla Enigma2 (Python 3)
echo "=== MarqozzzCUP Installer v3 ==="

URL="https://raw.githubusercontent.com/marqozzz/MarqozzzCUP-/main/MarqozzzCUP-plugin.zip"
EXT="/usr/lib/enigma2/python/Plugins/Extensions"
DEST="$EXT/MarqozzzCUP"
TMP="/tmp/marqozzzcup_install"
ZIP="$TMP/plugin.zip"

blad() {
    echo ""
    echo "BŁĄD: $1"
    echo "Nic nie zostało zmienione."
    rm -rf "$TMP"
    exit 1
}

# 1. Czy to dekoder, na którym wtyczka zadziała
[ -d "$EXT" ] || blad "nie znaleziono Enigma2 ($EXT)."
if ! command -v python3 >/dev/null 2>&1; then
    blad "ten system ma starego Pythona 2, a wtyczka wymaga Pythona 3. Zainstaluj nowszą wersję systemu dekodera."
fi

# 2. Pobranie (wget, a gdy zawiedzie - Python)
rm -rf "$TMP"
mkdir -p "$TMP/new" || blad "brak miejsca w /tmp."
echo "Pobieranie wtyczki..."
wget -q -O "$ZIP" "$URL" 2>/dev/null
if [ ! -s "$ZIP" ]; then
    python3 -c "import sys,urllib.request as u; open(sys.argv[2],'wb').write(u.urlopen(sys.argv[1],timeout=30).read())" "$URL" "$ZIP" 2>/dev/null
fi
[ -s "$ZIP" ] || blad "nie udało się pobrać wtyczki. Sprawdź internet oraz datę i godzinę w dekoderze."

# 3. Rozpakowanie obok i sprawdzenie, zanim ruszymy starą wersję
python3 -c "import sys,zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" "$ZIP" "$TMP/new" 2>/dev/null \
    || blad "pobrany plik jest uszkodzony. Spróbuj ponownie."
python3 -c "import sys; compile(open(sys.argv[1],'rb').read(),'plugin.py','exec')" "$TMP/new/plugin.py" 2>/dev/null \
    || blad "pobrana wtyczka jest niekompletna. Spróbuj ponownie."

# 4. Podmiana; przy niepowodzeniu wraca stara wersja
rm -rf "$TMP/old"
[ -d "$DEST" ] && { cp -r "$DEST" "$TMP/old" || blad "brak miejsca w /tmp na kopię starej wersji."; }
rm -rf "$DEST"
if ! { mkdir -p "$DEST" && cp "$TMP/new/"* "$DEST/" && [ -s "$DEST/plugin.py" ]; }; then
    rm -rf "$DEST"
    if [ -d "$TMP/old" ]; then cp -r "$TMP/old" "$DEST"; fi
    blad "nie udało się zapisać wtyczki (brak miejsca w pamięci dekodera?)."
fi
chmod 755 "$DEST/plugin.py"
chmod 644 "$DEST/__init__.py" "$DEST/icon.png" 2>/dev/null
WERSJA=$(sed -n 's/^CURRENT_VERSION = "\(.*\)"/\1/p' "$DEST/plugin.py")
rm -rf "$TMP"

echo ""
echo "MarqozzzCUP v$WERSJA zainstalowany!"
echo "Po restarcie interfejsu: Menu => Wtyczki => MarqozzzCUP"
init 4 && sleep 2 && init 3

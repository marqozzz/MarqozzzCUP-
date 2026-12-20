# MarqozzzCUP – Marqozzz Channel Update Plugin for Enigma2

Wtyczka do tunerów z systemem **Enigma2**, która instaluje i aktualizuje polskie **listy kanałów** oraz **picony** prosto z pilota – bez komputera i bez FTP.

*Enigma2 plugin that installs and updates Polish channel lists (Hot Bird 13°E, Astra 19.2°E) and picons straight from the remote control.*

**Strona: [marqozzzcup.pl](https://marqozzzcup.pl)** – listy do pobrania, picony, częstotliwości kanałów i poradniki.

## Co potrafi

- **Listy kanałów @marqozzz** – Hot Bird 13°E oraz Hot Bird 13°E + Astra 19,2°E, z bukietami Canal+ i Polsat Box ułożonymi w kolejności operatora.
- **Listy autorstwa Bzyk83** – oryginały i informacje znajdziesz na [stronie autora](https://enigma2.hswg.pl/listy-kanalow-e2-by-bzyk83/).
- **Picony** – komplet logo dopasowany do list, z podglądem przed instalacją, wyborem miejsca zapisu i pytaniem o nadpisanie istniejących plików.
- **Daty aktualizacji** przy każdej liście i **kopia zapasowa** dotychczasowej listy przed instalacją nowej.
- **Wczytanie listy bez restartu** albo restart Enigma2 – do wyboru po instalacji.
- **Samoaktualizacja** – wtyczka sama informuje o nowej wersji.

## Instalacja

1. Połącz się z tunerem przez Telnet/SSH (np. PuTTY) jako `root` albo otwórz w przeglądarce OpenWebif → **Dodatki → Terminal**.
2. Wklej polecenie i zatwierdź Enterem:

   ```sh
   wget -O /tmp/install.sh "https://raw.githubusercontent.com/marqozzz/MarqozzzCUP-/main/install_marqozzzcup.sh" && sh /tmp/install.sh
   ```

3. Po instalacji interfejs Enigma2 uruchomi się ponownie sam.
4. Otwórz **Menu → Pluginy → MarqozzzCUP** i wybierz listę albo picony.

**Wymagania:** obraz Enigma2 z Pythonem 3. Instalacja sprawdzona na różnych dekoderach z obrazem EGAMI.

## Picony

Picony bazują na projekcie Chocholousek (wariant „transparent”). Projekt nie jest już aktualizowany, dlatego nowe i zmienione logo przygotowuje marqozzz w tym samym stylu.

## Strona i kontakt

- Strona: [marqozzzcup.pl](https://marqozzzcup.pl) – opis wtyczki, listy kanałów, picony, [częstotliwości](https://marqozzzcup.pl/kanaly/) i [jak wgrać listę](https://marqozzzcup.pl/jak-wgrac-liste-kanalow-enigma2/).
- Telegram: [@MarqozzzCUP](https://t.me/MarqozzzCUP) – informacje o aktualizacjach, pytania i zgłoszenia.

## Historia zmian

Zmiany list, picon i wtyczki: [CHANGELOG.md](CHANGELOG.md).

## Ważne

Lista kanałów to tylko uporządkowany spis kanałów i częstotliwości – **nie daje dostępu do kanałów kodowanych**. Kanały płatne odbierzesz wyłącznie z ważną kartą lub abonamentem operatora. Nazwy i logotypy kanałów należą do ich właścicieli.

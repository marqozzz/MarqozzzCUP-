# MarqozzzCUP – Marqozzz Channel Update Plugin for Enigma2

Wtyczka do tunerów z systemem **Enigma2**, która instaluje i aktualizuje polskie **listy kanałów** oraz **picony** prosto z pilota – bez komputera i bez FTP.

*Enigma2 plugin that installs and updates Polish channel lists (Hot Bird 13°E, Astra 19.2°E) and picons straight from the remote control.*

**Strona: [marqozzzcup.pl](https://marqozzzcup.pl)** – listy do pobrania, picony, częstotliwości kanałów i poradniki.

## Co potrafi

- **Listy kanałów @marqozzz** – Hot Bird 13°E oraz Hot Bird 13°E + Astra 19,2°E, z bukietami Canal+ i Polsat Box ułożonymi w kolejności operatora.
- **Listy autorstwa Bzyk83** – oryginały i informacje znajdziesz na [stronie autora](https://enigma2.hswg.pl/listy-kanalow-e2-by-bzyk83/).
- **Picony** – komplet logo dopasowany do list, z podglądem przed instalacją, wyborem miejsca zapisu i pytaniem o nadpisanie istniejących plików.
- **Daty aktualizacji** przy każdej liście.
- **Kopia zapasowa i przywracanie** – przed każdą instalacją wtyczka zapisuje całą dotychczasową listę. W menu „Kopie listy” wrócisz do jednej z 3 ostatnich albo do najstarszej. Gdy zapis się nie uda, poprzednia lista wraca sama.
- **Twoje ustawienia zostają** – wtyczka pyta, czy zostawić własne Ulubione, i zachowuje blokady kontroli rodzicielskiej.
- **Wczytanie listy bez restartu** albo restart Enigma2 – do wyboru po instalacji.
- **Obsługa kanałów IPTV (w trakcie testów)** – wersja lekka (12 KB) do kanałów TVP VOD i zwykłych strumieni albo pełna ze streamlinkiem (30–50 MB, także YouTube), którą wtyczka instaluje sama, jeśli dekoder ma co najmniej 70 MB wolnego miejsca.
- **Zgłoszenie problemu** – log wtyczki można wysłać autorowi, ale tylko po obejrzeniu całej treści i potwierdzeniu.
- **Samoaktualizacja** – wtyczka sama informuje o nowej wersji.

## Instalacja

1. Otwórz w przeglądarce OpenWebif → **Dodatki → Terminal** albo połącz się przez Telnet/SSH (np. PuTTY). Login: `root`. Na OpenPLi użyj Telnetu lub SSH.
2. Wklej polecenie i zatwierdź Enterem:

   ```sh
   wget -O /tmp/install.sh "https://raw.githubusercontent.com/marqozzz/MarqozzzCUP-/main/install_marqozzzcup.sh" && sh /tmp/install.sh
   ```

3. Po komunikacie „zainstalowany” interfejs Enigma2 uruchomi się ponownie sam. Przy błędzie instalator poda przyczynę i niczego nie zmieni.
4. Otwórz **Menu → Wtyczki → MarqozzzCUP** i wybierz listę albo picony.

Instrukcja ze zrzutami ekranu i rozwiązaniami problemów: [marqozzzcup.pl/plugin/instalacja](https://marqozzzcup.pl/plugin/instalacja/).

## Na czym działa

Potrzebny jest system z **Pythonem 3.6 lub nowszym**. Sprawdzisz to w Terminalu poleceniem `python3 -V`.

| System | Python | Wtyczka |
|---|---|---|
| OpenATV 8.0 | 3.14 | ✅ działa |
| OpenATV 7.6 | 3.13 | ✅ działa |
| OpenPLi 10.0 | 3.12 | ✅ działa |
| OpenPLi 9.2 | 3.9 | ✅ działa |
| OpenViX 6.9 | 3.14 | ✅ działa |
| EGAMI 11.0 | 3.13 | ✅ działa |
| OpenPLi 8.3 | 2.7 | ❌ wgraj nowszy system |
| OpenATV 6.4 | 2.7 | ❌ wgraj nowszy system |

Test z 23.12.2026: oryginalne systemy uruchomione w emulatorze, bez tunera i anteny. EGAMI sprawdzone także na dekoderach.

## Picony

Picony bazują na projekcie Chocholousek (wariant „transparent”). Projekt nie jest już aktualizowany, dlatego nowe i zmienione logo przygotowuje marqozzz w tym samym stylu.

## Prywatność

- Przy otwarciu wtyczki i pobieraniu na serwer autora trafia losowy numer dekodera, wersja wtyczki, kraj i nazwa pobieranej listy lub picon. Służy to tylko do liczenia pobrań i czynnych dekoderów. Numer nie pochodzi z adresu MAC ani z numeru seryjnego, a adres IP nie jest zapisywany.
- Log trafia do autora tylko po Twojej zgodzie. Hasła, adresy IP i adresy strumieni są w nim zamazane, a po 30 dniach zgłoszenie jest usuwane.

## Strona i kontakt

- Strona: [marqozzzcup.pl](https://marqozzzcup.pl) – opis wtyczki, listy kanałów, picony, [częstotliwości](https://marqozzzcup.pl/kanaly/) i [jak wgrać listę](https://marqozzzcup.pl/jak-wgrac-liste-kanalow-enigma2/).
- Telegram: [@MarqozzzCUP](https://t.me/MarqozzzCUP) – informacje o aktualizacjach, pytania i zgłoszenia.

## Historia zmian

Zmiany list, picon i wtyczki: [CHANGELOG.md](CHANGELOG.md).

## Ważne

Lista kanałów to tylko uporządkowany spis kanałów i częstotliwości – **nie daje dostępu do kanałów kodowanych**. Kanały płatne odbierzesz wyłącznie z ważną kartą lub abonamentem operatora. Nazwy i logotypy kanałów należą do ich właścicieli.

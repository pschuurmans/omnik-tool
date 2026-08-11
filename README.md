# omnik-tool

Lokale configuratie- en status-tool voor **Omnik (Omniksol)** string-omvormers
(zoals de Omniksol 3k-TL) met een ingebouwde WiFi-data-logger.

Omnik heeft zijn Android-app ("Omnik Portal") en cloudportaal stopgezet. Deze
tool biedt een lokale, offline manier om met je omvormer te communiceren: het
protocol is omgekeerd geanalyseerd uit die oude app. Geen cloud, geen account,
geen wifi van de omvormer nodig — zolang je omvormer online is op je netwerk.
(Niet door Omnik ondersteund; gebruik alleen voor je eigen omvormer.)

---

## Installatie

Geen dependencies — alleen Python 3.8+ (standaardbibliotheek).

```bash
git clone https://github.com/pschuurmans/omnik-tool.git
cd omnik-tool
python3 omnik.py --help
```

---

## Snel aan de slag

**1. Vind je omvormer op het netwerk** (de omvormer moet online zijn):

```bash
python3 omnik.py find
```

Dit stuurt een UDP-probe uit en toont een tabel met `IP`, `MAC` en `SN`
(serienummer). Je hebt `IP` en `SN` nodig voor de andere commando's.

**2. Bekijk de live status:**

```bash
python3 omnik.py status 10.0.0.135
```

Voorbeeldoutput:

```
IP               : 10.0.0.135
Serial           : NLDN123456789012
Type             : omnik3000tl  (rated 3000 W)
Main firmware    : DE1-V1.0-0061-4
Active country   : Germany  (firmware code: DE1)
Now              : 2270 W
Today            : 4.71 kWh
Total            : 38780.70 kWh
Alarm            : none
```

**3. Stel een land/grid-standaard in (blijvend):**

```bash
python3 omnik.py countries                       # toon alle landcodes
python3 omnik.py set-country 10.0.0.135 --sn 305987721 cGermany4105
```

Na het instellen leest de tool de live status terug en toont de actieve
landcode.

---

## Commando-overzicht

| Commando | Beschrijving |
|---|---|
| `find` | vind Omnik-loggers op je LAN (UDP) |
| `status <ip>` | live vermogen/today/total/alarm + actief land |
| `countries` | toon alle landcodes + naamnote |
| `set-country <ip> --sn <sn> <land>` | wijzig land/grid-standaard (blijvend) |
| `set-threshold <ip> --sn <sn> <kind> <waarde>` | pas een beschermingsdrempel aan |
| `clear-data <ip> --sn <sn>` | energie-tellers op nul |
| `fault-remove <ip> --sn <sn>` | fout wissen |
| `monitor <ip> [-i 5]` | continue live uitlezen om de N seconden |

`set-threshold` kiest uit: `max-voltage`, `min-voltage`, `max-frequency`,
`min-frequency`, `max-power`. Voorbeelden:

```bash
python3 omnik.py set-threshold 10.0.0.135 --sn 305987721 max-voltage 253
python3 omnik.py monitor 10.0.0.135 -i 5
```

---

## Over de landcodes — belangrijk en eerlijk

- **Wat elke code exact doet, is nergens door Omnik gedocumenteerd en wordt
  door deze tool niet uitgelezen** — het gedrag zit in de firmware van de
  omvormer zelf. Deze repo doet daarover **geen uitspraken**.
- Sommige eigenaren gebruiken de landkeuze om te experimenteren met ander
  net-gedrag (bijv. als hun omvormer gevoelig reageert op netspanning in hun
  wijk). Dat is een bewuste, eigen keuze. Kies een andere code, **observeer
  je eigen omvormer** (via `status`/`monitor` of het display) en beoordeel
  zelf of het gedrag past bij jouw situatie en lokale netcode.
- Naast de gebruikelijke keuzes (zoals `cBelgium`) staan er **twee
  `cHolland`-keuzes** in de lijst (waarden `17` en `23`) en **drie
  Duitsland-varianten** (`cGermany4105`, `cGermany0126`, `cGermanyBDEW`). De
  namen verwijzen naar verschillende netstandaarden.
- Een losse drempelwaarde via `set-threshold` gaat na een (nachtelijke)
  uitschakeling van de omvormer **vaak verloren**; de **landkeuze blijft
  wél behouden**.

---

## Hoe het werkt (protocol — kort)

1. **Discovery (UDP).** De tool stuurt de string `WIFIKIT-214028-READ` naar
   de broadcast-adressen op poort `48899`. De WiFi-module antwoordt met
   `ip,mac,sn` (3 komma-gescheiden velden).
2. **Status (HTTP).** `GET http://<ip>/js/status.js` geeft JavaScript met een
   `webData="..."`-string: `sn, firmware, slave_fw, type, ratedW, nowW,
   todayE, totalE, alarm, utime`. Het firmwareveld draagt de landcode
   (`NL1`/`161`/`BE1`/`DE1`/...).
3. **Schrijven (TCP 8899).** De tool bouwt een hexframe `68 … 16` met het
   serienummer en de opdracht, en stuurt dat naar poort 8899. Voor het land
   (`3a 3a 01 00 00 01 13 15` + waarde + checksum) en voor de
   spannings/frequentie/vermogensdrempels (functiecodes `04`–`0b`).

Zie de broncode (`omnik.py`, functies `build_frame`, `build_country_command`,
`build_threshold_command`) voor de exacte byte-opbouw.

> Tip: de **actieve landcode** lees je af aan het firmwareveld van `webData`
> (`status`-commando). De TCP-respons op een schrijfopdracht is geen
> betrouwbare bevestiging van welke code actief is.

---

## Bijdragen

Verbeteringen en ondersteuning voor andere Omnik-modellen zijn welkom als PR of
issue.

## Licentie

MIT

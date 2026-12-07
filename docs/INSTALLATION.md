# Installera EMS på en egen CM10

Om CM10 fortfarande har sitt originalsystem börjar du med [servicestarten](CM10-SERVICESTART.md). Följ stegen nedan via SSH när Linux, nätverk och den lokala åtkomsten är klara.

## 1. Kontrollera förutsättningarna

- En CM10 med fungerande Linux, nätverk och den RS485-port som är avsedd för växelriktaren. Det här receptet använder ett **64-bitars användarland** med Python 3.13. Kontrollera med `getconf LONG_BIT`. På referensenheten kördes EMS i ett separat 64-bitars användarland trots att värdsystemets användarland var 32-bitars. Den miljön och enhetens OS ligger utanför paketet.
- Den provade växelriktaren är Growatt MID 15KTL3-XH med DN1.0/ZBDC och APX. Registerprofilen kontrollerar firmware innan mätningar används för styrning.
- RS485-porten behöver fungera i Linux och vara tillgänglig som `/dev/cm10-rs485`. Koden verifierar 9600 baud, 8N1 och Modbus-adress 1. Om originalsystemet saknar UART-stöd eller enhetsalias behöver den delen lösas för den aktuella enheten innan du fortsätter.
- Bekräfta att Growatts energimätare visar rätt import och export och att bara en styrenhet ska skicka batterikommandon till växelriktaren. Se [Growatts manual för MID TL3-XH](https://nl.growatt.com/upload/file/MID_11-30KTL3-XH_User_Manual_EN_202307.pdf).

## 2. Installera programfilerna

Exemplen utgår från Debian med systemd. Kör från roten i källpaketet. Om tjänstekontot redan finns används det befintliga kontot.

```sh
sudo apt-get update
sudo apt-get install -y python3 python3-venv ca-certificates tzdata
id ems-cm10 >/dev/null 2>&1 || sudo useradd --system --user-group --home-dir /var/lib/ems-cm10 --shell /usr/sbin/nologin ems-cm10
sudo install -d /opt/ems-cm10
sudo cp -a backend cm10 core deploy frontend ui requirements.txt requirements-test.txt /opt/ems-cm10/
sudo python3 -m venv /opt/ems-cm10/.venv
sudo /opt/ems-cm10/.venv/bin/python -m pip install -r /opt/ems-cm10/requirements.txt
sudo install -d -o ems-cm10 -g ems-cm10 -m 0700 /var/lib/ems-cm10 /var/lib/ems-cm10/load-forecast
sudo install -d -o root -g ems-cm10 -m 0750 /etc/ems-cm10
```

Byggt gränssnitt finns i `ui/`. Om du bygger om det, kör `npm ci` och `npm run build` i katalogen `frontend/` och för över innehållet i `frontend/dist/` till `ui/`. Den äldre installatören för referensenhetens chroot ingår inte i den här installationsvägen.

## 3. Fyll i egna inställningar

Kopiera exemplen först och fyll sedan i dem på CM10. Fält med `null` eller tom text i exemplen behöver värden från den egna anläggningen.

```sh
sudo install -o ems-cm10 -g ems-cm10 -m 0600 deploy/examples/bess_settings.example.json /var/lib/ems-cm10/bess_settings.json
sudo install -o ems-cm10 -g ems-cm10 -m 0600 deploy/examples/site.example.json /var/lib/ems-cm10/load-forecast/site.json
sudo install -o root -g ems-cm10 -m 0640 deploy/examples/solcast.example.json /etc/ems-cm10/solcast.json
sudo install -o root -g root -m 0644 deploy/examples/environment.example /etc/ems-cm10/environment
```

- **Elpris.** Ange elområde, valuta och den egna prisberäkningen i `bess_settings.json`. Nord Pool hämtas direkt. Användaren behöver inget separat Nord Pool-konto för den hämtning som används här.
- **Solprognos.** Registrera ett eget konto för Hobbyist i [Solcast Toolkit](https://toolkit.solcast.com.au/), lägg till takanläggningen och hämta dess **Rooftop Resource ID** och API-nyckel. Skriv ID i `site` och nyckeln i `api_key` i den lokala filen `/etc/ems-cm10/solcast.json`. På den här profilen hämtar en instans prognosen och sparar ett anrop för historiska produktionsuppskattningar per UTC-dygn. Samma nyckel ska ha en aktiv hämtare. [Solcasts API för hemanläggningar](https://docs.solcast.com.au/docs/section/rooftop-sites-hobbyist)
- **Väder och tid.** Ange ortens koordinater och tidszon i `site.json`. Tidszonen i `/etc/ems-cm10/environment` ska vara densamma. Sätt också `EMS_MET_CONTACT` till en kontaktadress eller projektlänk så att EMS kan identifiera sig hos MET Norway. Förbrukningsmodellen behöver lokala mätvärden och väder över flera dygn. [MET Norways API-villkor](https://docs.api.met.no/doc/TermsOfService)
- **Batteri och nät.** Ange användbar batterikapacitet, min/max-SOC, antal vakna moduler när hela batteriet arbetar, laddnings- och urladdningsgränser, huvudsäkring samt högsta tillåtna nätimport och export. Effektgränserna anges i **kW**, kapaciteten i **kWh** och SOC i **procent**. Ta värdena från den egna utrustningen och installationens avtal.

### Kontrollera Growatt före styrning

Utgå från installatörens inställningar för **Load First**, batteri, energimätare och effektgränser. Kontrollera att växelriktarens **Peak Shaving** är aktiverat om anläggningen ska använda peak import och peak export. I den Growatt GEN4-registerkarta som användes för CM10 är aktiveringen holdingregister **3306**, med importgränsen i **3307** och exportgränsen i **3308**. Båda gränserna använder steg om 0,1 kW. Den provade EMS-versionen läser och kan skriva de numeriska gränserna. Aktiveringen på 3306 sätts på växelriktaren och skrivs inte av EMS. Kontrollera även att rätt mätare används och att respektive effektgräns faktiskt verkar på anläggningen. [Growatts dokumentation](https://en.growatt.com/products/mid-11-30ktl3-xh)

## 4. Starta och kontrollera läsvyn

```sh
sudo install -m 0644 deploy/systemd/* /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now cm10-rs485-read.service cm10-load-history.service cm10-solcast.service cm10-load-forecast.timer cm10-ems.service
curl -fsS http://127.0.0.1:8081/api/cm10/telemetry
curl -fsS http://127.0.0.1:8081/api/cm10/load-forecast
```

Öppna gränssnittet på CM10:s loopback via en SSH-tunnel från din dator. Byt `cm10-värd` och användarnamnet till enhetens egna uppgifter.

```sh
ssh -N -L 8081:127.0.0.1:8081 användare@cm10-värd
```

Öppna sedan `http://127.0.0.1:8081`. I **Diagnostik** ska RS485 visa färska mätningar och skrivtillståndet vara spärrat. Jämför momentan effekt, batteriets SOC och importriktning med växelriktaren. Om rätt LED-enheter finns kan du ange `Environment=BESS_STATUS_INDICATOR=1` i ett systemd-tillägg för `cm10-ems.service` och starta `cm10-indicator.service`.

Under de första dygnen visar EMS **Samlar historik · Load First** och avstår från prisoptimering. Lastprognosens referensprofil kräver minst tre dygn med tillräcklig täckning. Vädermodellen behöver dessutom matchande temperaturhistorik och tillräcklig variation. Automatisk dämpning av solprognosen bygger också upp sin egen historik. Gränssnittet och mätloggningen kan användas direkt.

## 5. Aktivera styrning efter verifierat prov

Modbusläsaren startar med FC03/FC04, och EMS skickar enbart förhandsvisningar. När rätt registerprofil, effektgränser, SOC och ett förhandsvisat schema har verifierats kan installatören välja att aktivera styrningen.

Det kräver två uttryckliga inställningar. RS485-tjänsten behöver startas med ett rotägt skrivtillstånd via `--write-permit-file`. EMS-tjänsten behöver `BESS_RS485_COMMAND_MODE=execute`. Se kontraktet i `cm10/rtu_commands.py`. Fältet `ha_bess_paused` i skrivtillståndet är ett äldre fältnamn för bekräftelsen att en annan styrenhet är avstängd. Det medför ingen HA-anslutning. Skrivtillståndet kontrolleras för varje skrivoperation. Ta bort skrivtillståndet eller gå tillbaka till förhandsvisning om styrningen ska stoppas.

## Tester

Kör från projektroten i en virtuell miljö med `requirements-test.txt` installerad.

```sh
PYTHONPATH="$PWD:$PWD/backend" python -m pytest -q cm10/tests cm10/integration_tests core/bess/tests/unit
```

CM10-driftsättningen och ett isolerat prov utan nätåtkomst har verifierats på referensenheten. Systemd-receptet i detta paket är avsett för pilotinstallation på ett nytt 64-bitars användarland. Prova först läsvyn med den faktiska hårdvaran.

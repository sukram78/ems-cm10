# EMS på CM10

Fristående energistyrning på CM10. EMS läser växelriktaren över RS485, sparar historiken lokalt och kombinerar mätvärdena med Nord Pool-priser, Solcast och en väderanpassad förbrukningsprognos. Gränssnittet körs på CM10.

Det här är ett **pilotpaket** för CM10 med Growatt MID 15KTL3-XH, den verifierade DN1.0/ZBDC-registerprofilen och APX-batteri. Andra växelriktare och firmwarevarianter behöver provas separat. Installationen startar med Modbusläsning och förhandsvisning av kommandon. Vid tom historik används Load First medan förbrukningsmodellen lär sig.

- [Från serviceport till Linux och SSH](docs/CM10-SERVICESTART.md)
- [Installera EMS via SSH](docs/INSTALLATION.md)
- [Startunderlag för en AI-assistent](AGENTS.md)
- [Testunderlag och verifierad räckvidd](docs/VALIDATION.md)
- [Licens och ursprung](NOTICE.md)

Paketet innehåller källkod, byggt gränssnitt, exempelkonfigurationer och systemd-tjänster. Skapa egna lokala konfigurationsfiler från exemplen under [deploy/examples](deploy/examples/).

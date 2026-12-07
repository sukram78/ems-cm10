# Ursprungsprojekt och ändringar

EMS på CM10 bygger på Johan Zanders [BESS Battery Manager](https://github.com/johanzander/bess-manager). Den källversion som CM10-projektet utgår från distribuerades med Apache License 2.0. Licenstexten finns i [LICENSE](LICENSE).

CM10-anpassningen omfattar bland annat direkt RS485, lokal lagring och förbrukningsprognos, direkt hämtning av elpris och solprognos, samt det svenska energiflödesgränssnittet. Growatt-register har kontrollerats mot [SolaX Modbus Growatt-plugin](https://github.com/wills106/homeassistant-solax-modbus) och den verifierade växelriktaren. Solcasts dämpningsmodell bygger på den beskrivna standardmodellen i [BJReplay Solcast för HA](https://github.com/BJReplay/ha-solcast-solar/blob/v4.5.2/README.md#automated-dampening).

Väderdata hämtas från [MET Norway](https://www.met.no/), [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/). Solcast och Nord Pool har egna villkor för sina data. Anslut varje anläggning med sina egna uppgifter.

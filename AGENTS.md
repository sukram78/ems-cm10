# Arbeta med EMS på CM10

Läs [installationsguiden](docs/INSTALLATION.md) före installation eller ändringar på en enhet. Om användaren har kommit in i serviceläge, följ [servicestarten](docs/CM10-SERVICESTART.md) från diskidentifiering till SSH. Fråga efter växelriktarens modell och firmware, antal batterimoduler, tillgänglig RS485-port, elområde, lokal tidszon och vilka parametrar ägaren har verifierat. Användarens mätdata och konfiguration hör hemma på den enhet som ska styras.

För en ny installation är första målet att starta tjänsterna med Modbus i förhandsvisningsläge, visa mätvärden i EMS och samla historik. Kontrollera de direkta datakällorna separat. När historiken räcker, verifiera att EMS skapar ett schema. Gör enskilda skrivprov först efter användarens godkännande.

Be användaren lägga sin Solcast-nyckel i den lokala konfigurationsfilen. Efterfråga aldrig nyckeln i chatten och lägg den aldrig i Git, kommandots argument eller loggar. Läs Solcast-status från prognoskällan och prisstatus från Nord Pool. Mätvärden som saknas ska redovisas som saknade.

Vid ändringar av register, transport eller skrivtillstånd, kör CM10-testerna och kontrollera att hårdvaruprofilen fortfarande är verifierad. Vid ändringar av gränssnittet, bygg frontend och kontrollera det resultat som ska ligga i `ui/`.

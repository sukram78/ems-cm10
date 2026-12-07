# Pilotens testunderlag

På referensenheten har EMS körts fristående med Growatt över RS485, Nord Pool och Solcast direkt samt lokal förbrukningshistorik. En avslutad kvart har återskapats från de lokala energiräknarna i en instans utan nätåtkomst.

Pilotpaketet provades med en helt tom datakatalog på samma CM10. Testet använde en isolerad Linux-tjänst, förhandsvisade Modbuskommandon och en simulerad väderkälla. EMS startade schemaläggaren, redovisade noll dygns tillgänglig historik och gick till Load First. Testet gjorde inga skarpa skrivningar till växelriktaren.

Den paketerade testsviten gav **346 godkända tester**. Frontend byggdes separat med Vite.

Installationsreceptet för ett nytt operativsystem återstår att prova från serviceläge till driftsatt EMS på en andra enhet. Den delen av guiden bygger på arbetssättet från referensenheten och anger vilka steg en installatör behöver verifiera på sin hårdvara.
